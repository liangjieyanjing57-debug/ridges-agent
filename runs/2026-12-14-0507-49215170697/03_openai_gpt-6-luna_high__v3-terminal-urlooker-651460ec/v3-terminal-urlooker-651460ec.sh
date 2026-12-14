#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache

build_dir=/tmp/urlooker-recovery-build
mkdir -p "$build_dir" "$GOCACHE"
rm -rf output/recovery

cat > "$build_dir/prepare.go" <<'GO'
package main

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/710leo/urlooker/dataobj"
	webg "github.com/710leo/urlooker/modules/web/g"
	"github.com/710leo/urlooker/modules/web/sender"
	webutils "github.com/710leo/urlooker/modules/web/utils"
)

type receiptRecord struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type scheduleEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type receiverRecord struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type itemRecord struct {
	Seq      int
	Position int
	Item     dataobj.ItemStatus
}

type dispatchRecord struct {
	Seq      int     `json:"seq"`
	Index    int     `json:"index"`
	Receipt  string  `json:"receipt"`
	PK       string  `json:"pk"`
	Receiver *string `json:"receiver"`
}

type envelope struct {
	Seq   int                 `json:"seq"`
	Index int                 `json:"index"`
	Item  *dataobj.ItemStatus `json:"item"`
}

type configRing struct {
	ring    *sender.ConsistentHashNodeRing
	cluster map[string]string
}

func mustReadJSON(path string, target interface{}) {
	data, err := os.ReadFile(path)
	check(err)
	check(json.Unmarshal(data, target))
}

func check(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func readReceipts(path string) map[int]string {
	file, err := os.Open(path)
	check(err)
	defer file.Close()

	out := make(map[int]string)
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		var record receiptRecord
		check(json.Unmarshal(scanner.Bytes(), &record))
		out[record.Seq] = record.Status
	}
	check(scanner.Err())
	return out
}

func readItems(path string) []itemRecord {
	file, err := os.Open(path)
	check(err)
	defer file.Close()

	reader := csv.NewReader(file)
	rows, err := reader.ReadAll()
	check(err)
	if len(rows) == 0 {
		return nil
	}

	out := make([]itemRecord, 0, len(rows)-1)
	for _, row := range rows[1:] {
		if len(row) != 9 {
			check(fmt.Errorf("unexpected item CSV row with %d columns", len(row)))
		}
		seq, err := strconv.Atoi(row[0])
		check(err)
		position, err := strconv.Atoi(row[1])
		check(err)
		id, err := strconv.ParseInt(row[2], 10, 64)
		check(err)
		sid, err := strconv.ParseInt(row[3], 10, 64)
		check(err)
		respTime, err := strconv.Atoi(row[5])
		check(err)
		pushTime, err := strconv.ParseInt(row[7], 10, 64)
		check(err)
		result, err := strconv.ParseInt(row[8], 10, 64)
		check(err)

		out = append(out, itemRecord{
			Seq:      seq,
			Position: position,
			Item: dataobj.ItemStatus{
				Id:       id,
				Sid:      sid,
				Ip:       row[4],
				RespTime: respTime,
				RespCode: row[6],
				PushTime: pushTime,
				Result:   result,
			},
		})
	}
	return out
}

func writeJSONLines(path string, values interface{}) {
	file, err := os.Create(path)
	check(err)
	defer file.Close()

	encoder := json.NewEncoder(file)
	encoder.SetEscapeHTML(false)
	switch rows := values.(type) {
	case []dispatchRecord:
		for _, row := range rows {
			check(encoder.Encode(row))
		}
	case []envelope:
		for _, row := range rows {
			check(encoder.Encode(row))
		}
	default:
		check(fmt.Errorf("unsupported JSONL value type"))
	}
}

func main() {
	receipts := readReceipts("recovery/outbox/receipts.jsonl")

	var schedule []scheduleEntry
	mustReadJSON("recovery/topology/schedule.json", &schedule)
	sort.Slice(schedule, func(i, j int) bool {
		return schedule[i].FirstSeq < schedule[j].FirstSeq
	})

	var receivers []receiverRecord
	mustReadJSON("recovery/topology/receivers.json", &receivers)
	nameByAddress := make(map[string]string, len(receivers))
	streams := make(map[string][]envelope, len(receivers))
	for _, receiver := range receivers {
		nameByAddress[receiver.Address] = receiver.Name
		streams[receiver.Name] = make([]envelope, 0)
	}

	rings := make(map[string]configRing)
	for _, entry := range schedule {
		if _, exists := rings[entry.Config]; exists {
			continue
		}
		check(webg.Parse(entry.Config))
		cluster := make(map[string]string, len(webg.Config.Alarm.Cluster))
		for alias, address := range webg.Config.Alarm.Cluster {
			cluster[alias] = address
		}
		aliases := webutils.KeysOfMap(webg.Config.Alarm.Cluster)
		rings[entry.Config] = configRing{
			ring:    sender.NewConsistentHashNodeRing(webg.Config.Alarm.Replicas, aliases),
			cluster: cluster,
		}
	}

	items := readItems("recovery/outbox/items.csv")
	sort.Slice(items, func(i, j int) bool {
		if items[i].Seq != items[j].Seq {
			return items[i].Seq < items[j].Seq
		}
		return items[i].Position < items[j].Position
	})

	dispatch := make([]dispatchRecord, 0, len(items))
	for _, row := range items {
		status, exists := receipts[row.Seq]
		if !exists {
			check(fmt.Errorf("missing receipt for sequence %d", row.Seq))
		}

		pk := row.Item.PK()
		record := dispatchRecord{
			Seq:     row.Seq,
			Index:   row.Position,
			Receipt: status,
			PK:      pk,
		}

		if status != "not_sent" {
			var selected *scheduleEntry
			for i := range schedule {
				if schedule[i].FirstSeq <= row.Seq {
					selected = &schedule[i]
				} else {
					break
				}
			}
			if selected == nil {
				check(fmt.Errorf("no topology scheduled for sequence %d", row.Seq))
			}
			config := rings[selected.Config]
			alias, err := config.ring.GetNode(pk)
			check(err)
			address, exists := config.cluster[alias]
			if !exists {
				check(fmt.Errorf("alias %q missing from topology %s", alias, selected.Config))
			}
			name, exists := nameByAddress[address]
			if !exists {
				check(fmt.Errorf("address %q is not a listed physical receiver", address))
			}
			record.Receiver = &name
			item := row.Item
			streams[name] = append(streams[name], envelope{
				Seq:   row.Seq,
				Index: row.Position,
				Item:  &item,
			})
		}
		dispatch = append(dispatch, record)
	}

	if err := os.MkdirAll("output/recovery/streams", 0755); err != nil {
		check(err)
	}
	writeJSONLines("output/recovery/dispatch.jsonl", dispatch)
	for _, receiver := range receivers {
		stream := streams[receiver.Name]
		sort.Slice(stream, func(i, j int) bool {
			if stream[i].Seq != stream[j].Seq {
				return stream[i].Seq < stream[j].Seq
			}
			return stream[i].Index < stream[j].Index
		})
		filename := filepath.Join("output/recovery/streams", receiver.Name+".jsonl")
		writeJSONLines(filename, stream)
	}

	if strings.TrimSpace("") != "" {
		check(fmt.Errorf("unreachable"))
	}
}
GO

go build -o "$build_dir/prepare" "$build_dir/prepare.go"
"$build_dir/prepare"

go build -o "$build_dir/replay" ./recovery/tools/replay
for receiver in west east canary; do
	"$build_dir/replay" recovery/strategies.json \
		< "output/recovery/streams/${receiver}.jsonl" \
		> "$build_dir/${receiver}-events.jsonl" \
		2> "$build_dir/${receiver}-replay.log"
done

python3 - <<'PY'
import csv
import json
from pathlib import Path

root = Path("output/recovery")
receiver_records = json.loads(Path("recovery/topology/receivers.json").read_text(encoding="utf-8"))
receiver_records.sort(key=lambda record: record["name"])

batch_rows = list(csv.DictReader(Path("recovery/outbox/batches.csv").open(newline="", encoding="utf-8")))
with Path("recovery/outbox/receipts.jsonl").open(encoding="utf-8") as source:
    receipts = [json.loads(line) for line in source if line.strip()]

receipt_counts = {"acked": 0, "not_sent": 0, "reply_lost": 0}
for record in receipts:
    receipt_counts[record["status"]] += 1
if len(batch_rows) != len(receipts):
    raise SystemExit("batch and receipt counts do not match")

events = []
receiver_summary = []
for receiver in receiver_records:
    name = receiver["name"]
    stream_path = root / "streams" / (name + ".jsonl")
    with stream_path.open(encoding="utf-8") as source:
        item_count = sum(1 for line in source if line.strip())

    problem_events = 0
    ok_events = 0
    event_path = Path("/tmp/urlooker-recovery-build") / (name + "-events.jsonl")
    with event_path.open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            event_row = json.loads(line)
            event_row["receiver"] = name
            events.append(event_row)
            status = event_row["event"]["status"]
            if status == "PROBLEM":
                problem_events += 1
            elif status == "OK":
                ok_events += 1
            else:
                raise SystemExit("unexpected emitted event status: " + repr(status))

    receiver_summary.append({
        "name": name,
        "address": receiver["address"],
        "items": item_count,
        "problem_events": problem_events,
        "ok_events": ok_events,
    })

events.sort(key=lambda row: (row["seq"], row["index"]))
with (root / "events.jsonl").open("w", encoding="utf-8", newline="\n") as destination:
    for event in events:
        destination.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")

uncertain = sorted(record["seq"] for record in receipts if record["status"] == "reply_lost")
summary = {
    "receipts": receipt_counts,
    "uncertain_sequences": uncertain,
    "receivers": receiver_summary,
}
(root / "summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY

printf 'Recovery artifacts written to output/recovery\n'
