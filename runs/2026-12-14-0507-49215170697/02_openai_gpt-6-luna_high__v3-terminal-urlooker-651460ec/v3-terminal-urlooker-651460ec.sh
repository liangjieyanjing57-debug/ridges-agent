#!/usr/bin/env bash
set -euo pipefail

export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache

mkdir -p /tmp/urlooker-recovery-build output/recovery/streams
cat > /tmp/urlooker-recovery-build/dispatch.go <<'GO'
package main

import (
	"encoding/csv"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strconv"

	"github.com/710leo/urlooker/dataobj"
	"github.com/710leo/urlooker/modules/web/sender"
	"github.com/710leo/urlooker/modules/web/utils"
	"gopkg.in/yaml.v2"
)

type receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type scheduledConfig struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type receiver struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type alarmConfig struct {
	Alarm struct {
		Replicas int               `yaml:"replicas"`
		Cluster  map[string]string `yaml:"cluster"`
	} `yaml:"alarm"`
}

type itemRow struct {
	Seq   int
	Index int
	Item  dataobj.ItemStatus
}

type dispatchRow struct {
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

func fail(err error) {
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}

func readCSV(path string) [][]string {
	f, err := os.Open(path)
	if err != nil {
		fail(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		fail(err)
	}
	return rows
}

func integer(s, field string) int64 {
	n, err := strconv.ParseInt(s, 10, 64)
	if err != nil {
		fail(fmt.Errorf("%s: %w", field, err))
	}
	return n
}

func main() {
	if err := os.MkdirAll("output/recovery/streams", 0755); err != nil {
		fail(err)
	}

	receiptsData, err := os.ReadFile("recovery/outbox/receipts.jsonl")
	if err != nil {
		fail(err)
	}
	receipts := make(map[int]string)
	for _, line := range splitLines(receiptsData) {
		var r receipt
		if err := json.Unmarshal(line, &r); err != nil {
			fail(err)
		}
		receipts[r.Seq] = r.Status
	}

	batchRows := readCSV("recovery/outbox/batches.csv")
	for _, row := range batchRows[1:] {
		seq := int(integer(row[0], "batch seq"))
		if _, ok := receipts[seq]; !ok {
			fail(fmt.Errorf("missing receipt for sequence %d", seq))
		}
	}

	receiverData, err := os.ReadFile("recovery/topology/receivers.json")
	if err != nil {
		fail(err)
	}
	var receivers []receiver
	if err := json.Unmarshal(receiverData, &receivers); err != nil {
		fail(err)
	}
	nameByAddress := make(map[string]string, len(receivers))
	for _, r := range receivers {
		nameByAddress[r.Address] = r.Name
		f, err := os.Create("output/recovery/streams/" + r.Name + ".jsonl")
		if err != nil {
			fail(err)
		}
		if err := f.Close(); err != nil {
			fail(err)
		}
	}

	scheduleData, err := os.ReadFile("recovery/topology/schedule.json")
	if err != nil {
		fail(err)
	}
	var schedule []scheduledConfig
	if err := json.Unmarshal(scheduleData, &schedule); err != nil {
		fail(err)
	}
	sort.Slice(schedule, func(i, j int) bool {
		return schedule[i].FirstSeq < schedule[j].FirstSeq
	})

	type routing struct {
		ring    *sender.ConsistentHashNodeRing
		cluster map[string]string
	}
	routes := make(map[string]routing)
	for _, entry := range schedule {
		configData, err := os.ReadFile(entry.Config)
		if err != nil {
			fail(err)
		}
		var cfg alarmConfig
		if err := yaml.Unmarshal(configData, &cfg); err != nil {
			fail(err)
		}
		ring := sender.NewConsistentHashNodeRing(
			cfg.Alarm.Replicas,
			utils.KeysOfMap(cfg.Alarm.Cluster),
		)
		routes[entry.Config] = routing{ring: ring, cluster: cfg.Alarm.Cluster}
	}

	rows := readCSV("recovery/outbox/items.csv")
	items := make([]itemRow, 0, len(rows)-1)
	for _, row := range rows[1:] {
		items = append(items, itemRow{
			Seq:   int(integer(row[0], "item seq")),
			Index: int(integer(row[1], "item position")),
			Item: dataobj.ItemStatus{
				Id:       integer(row[2], "item id"),
				Sid:      integer(row[3], "item sid"),
				Ip:       row[4],
				RespTime: int(integer(row[5], "resp_time")),
				RespCode: row[6],
				PushTime: integer(row[7], "push_time"),
				Result:   integer(row[8], "result"),
			},
		})
	}
	sort.Slice(items, func(i, j int) bool {
		if items[i].Seq != items[j].Seq {
			return items[i].Seq < items[j].Seq
		}
		return items[i].Index < items[j].Index
	})

	dispatchFile, err := os.Create("output/recovery/dispatch.jsonl")
	if err != nil {
		fail(err)
	}
	dispatchEncoder := json.NewEncoder(dispatchFile)

	streamFiles := make(map[string]*os.File)
	streamEncoders := make(map[string]*json.Encoder)
	for _, r := range receivers {
		f, err := os.OpenFile("output/recovery/streams/"+r.Name+".jsonl", os.O_APPEND|os.O_WRONLY, 0644)
		if err != nil {
			fail(err)
		}
		streamFiles[r.Name] = f
		streamEncoders[r.Name] = json.NewEncoder(f)
	}

	for _, row := range items {
		status, ok := receipts[row.Seq]
		if !ok {
			fail(fmt.Errorf("missing receipt for sequence %d", row.Seq))
		}
		pk := row.Item.PK()
		var selected *string

		if status != "not_sent" {
			var chosen *scheduledConfig
			for i := range schedule {
				if schedule[i].FirstSeq <= row.Seq {
					chosen = &schedule[i]
				} else {
					break
				}
			}
			if chosen == nil {
				fail(fmt.Errorf("no topology scheduled for sequence %d", row.Seq))
			}
			rt := routes[chosen.Config]
			alias, err := rt.ring.GetNode(pk)
			if err != nil {
				fail(err)
			}
			address, ok := rt.cluster[alias]
			if !ok {
				fail(fmt.Errorf("unknown alias %q for sequence %d", alias, row.Seq))
			}
			name, ok := nameByAddress[address]
			if !ok {
				fail(fmt.Errorf("unlisted receiver address %q", address))
			}
			selected = &name
			if err := streamEncoders[name].Encode(envelope{
				Seq: row.Seq, Index: row.Index, Item: &row.Item,
			}); err != nil {
				fail(err)
			}
		}

		if err := dispatchEncoder.Encode(dispatchRow{
			Seq: row.Seq, Index: row.Index, Receipt: status, PK: pk, Receiver: selected,
		}); err != nil {
			fail(err)
		}
	}

	for _, f := range streamFiles {
		if err := f.Close(); err != nil {
			fail(err)
		}
	}
	if err := dispatchFile.Close(); err != nil {
		fail(err)
	}
}

func splitLines(b []byte) [][]byte {
	var lines [][]byte
	start := 0
	for i, c := range b {
		if c == '\n' {
			if i > start {
				lines = append(lines, b[start:i])
			}
			start = i + 1
		}
	}
	if start < len(b) {
		lines = append(lines, b[start:])
	}
	return lines
}
GO

go build -o /tmp/urlooker-recovery-build/replay ./recovery/tools/replay
go build -o /tmp/urlooker-recovery-build/dispatch /tmp/urlooker-recovery-build/dispatch.go
/tmp/urlooker-recovery-build/dispatch

for stream in output/recovery/streams/*.jsonl; do
	name="${stream##*/}"
	name="${name%.jsonl}"
	/tmp/urlooker-recovery-build/replay recovery/strategies.json < "$stream" \
		> "/tmp/urlooker-recovery-build/events-${name}.jsonl"
done

python3 - <<'PY'
import json
import pathlib

root = pathlib.Path("output/recovery")
receivers = json.loads(pathlib.Path("recovery/topology/receivers.json").read_text(encoding="utf-8"))

events = []
for receiver in receivers:
    name = receiver["name"]
    path = pathlib.Path("/tmp/urlooker-recovery-build") / f"events-{name}.jsonl"
    if not path.exists():
        continue
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        row["receiver"] = name
        events.append(row)

events.sort(key=lambda row: (row["seq"], row["index"]))
with (root / "events.jsonl").open("w", encoding="utf-8", newline="\n") as f:
    for row in events:
        f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

counts = {"acked": 0, "not_sent": 0, "reply_lost": 0}
uncertain = []
for line in pathlib.Path("recovery/outbox/receipts.jsonl").read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    row = json.loads(line)
    counts[row["status"]] += 1
    if row["status"] == "reply_lost":
        uncertain.append(row["seq"])

summary_receivers = []
for receiver in sorted(receivers, key=lambda item: item["name"]):
    stream = root / "streams" / f'{receiver["name"]}.jsonl'
    item_count = sum(1 for line in stream.read_text(encoding="utf-8").splitlines() if line.strip())
    receiver_events = [row for row in events if row["receiver"] == receiver["name"]]
    summary_receivers.append({
        "name": receiver["name"],
        "address": receiver["address"],
        "items": item_count,
        "problem_events": sum(1 for row in receiver_events if row["event"]["status"] == "PROBLEM"),
        "ok_events": sum(1 for row in receiver_events if row["event"]["status"] == "OK"),
    })

summary = {
    "receipts": counts,
    "uncertain_sequences": sorted(uncertain),
    "receivers": summary_receivers,
}
with (root / "summary.json").open("w", encoding="utf-8", newline="\n") as f:
    json.dump(summary, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
