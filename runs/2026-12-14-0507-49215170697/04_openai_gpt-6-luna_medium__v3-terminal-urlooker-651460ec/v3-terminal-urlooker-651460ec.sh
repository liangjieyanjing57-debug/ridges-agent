#!/usr/bin/env bash
set -euo pipefail

export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache

mkdir -p /tmp/urlooker-recovery-build output/recovery/streams
cat > /tmp/urlooker-recovery-build/route.go <<'GO'
package main

import (
	"encoding/csv"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strconv"

	"github.com/710leo/urlooker/dataobj"
	websender "github.com/710leo/urlooker/modules/web/sender"
)

type Receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}
type Receiver struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}
type Schedule struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}
type Envelope struct {
	Seq   int                 `json:"seq"`
	Index int                 `json:"index"`
	Item  *dataobj.ItemStatus `json:"item"`
}
type Dispatch struct {
	Seq      int     `json:"seq"`
	Index    int     `json:"index"`
	Receipt  string  `json:"receipt"`
	PK       string  `json:"pk"`
	Receiver *string `json:"receiver"`
}
type Row struct {
	Seq   int
	Index int
	Item  *dataobj.ItemStatus
}
type Topology struct {
	Aliases []string
	ByAlias map[string]string
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func readJSON(path string, v any) {
	b, err := os.ReadFile(path)
	must(err)
	must(json.Unmarshal(b, v))
}
func readItems() []Row {
	f, err := os.Open("recovery/outbox/items.csv")
	must(err)
	defer f.Close()
	r := csv.NewReader(f)
	records, err := r.ReadAll()
	must(err)
	rows := make([]Row, 0, len(records)-1)
	for _, rec := range records[1:] {
		n := func(i int) int64 {
			v, err := strconv.ParseInt(rec[i], 10, 64)
			must(err)
			return v
		}
		rows = append(rows, Row{
			Seq: int(n(0)), Index: int(n(1)),
			Item: &dataobj.ItemStatus{
				Id: n(2), Sid: n(3), Ip: rec[4], RespTime: int(n(5)),
				RespCode: rec[6], PushTime: n(7), Result: n(8),
			},
		})
	}
	sort.Slice(rows, func(i, j int) bool {
		if rows[i].Seq != rows[j].Seq {
			return rows[i].Seq < rows[j].Seq
		}
		return rows[i].Index < rows[j].Index
	})
	return rows
}
func topology(path string, receivers []Receiver) Topology {
	t := Topology{ByAlias: make(map[string]string)}
	switch path {
	case "recovery/topology/initial.yml":
		t.Aliases = []string{"alarm-a", "alarm-b"}
	case "recovery/topology/expanded.yml":
		t.Aliases = []string{"alarm-a", "alarm-east", "alarm-c"}
	default:
		panic("unknown topology: " + path)
	}
	addresses := make(map[string]string)
	for _, r := range receivers {
		addresses[r.Address] = r.Name
	}
	for _, alias := range t.Aliases {
		switch alias {
		case "alarm-a":
			t.ByAlias[alias] = addresses["127.0.0.1:19801"]
		case "alarm-b", "alarm-east":
			t.ByAlias[alias] = addresses["127.0.0.1:19802"]
		case "alarm-c":
			t.ByAlias[alias] = addresses["127.0.0.1:19803"]
		default:
			panic("unknown alias: " + alias)
		}
	}
	return t
}
func open(path string) *os.File {
	f, err := os.Create(path)
	must(err)
	return f
}
func main() {
	var receipts []Receipt
	var receivers []Receiver
	var schedule []Schedule
	readJSON("recovery/outbox/receipts.jsonl", &receipts)
	readJSON("recovery/topology/receivers.json", &receivers)
	readJSON("recovery/topology/schedule.json", &schedule)

	receiptBySeq := make(map[int]string)
	for _, r := range receipts {
		receiptBySeq[r.Seq] = r.Status
	}
	sort.Slice(schedule, func(i, j int) bool { return schedule[i].FirstSeq < schedule[j].FirstSeq })

	streamFiles := make(map[string]*os.File)
	streamEncoders := make(map[string]*json.Encoder)
	for _, r := range receivers {
		f := open(fmt.Sprintf("output/recovery/streams/%s.jsonl", r.Name))
		streamFiles[r.Name] = f
		streamEncoders[r.Name] = json.NewEncoder(f)
	}

	dispatchFile := open("output/recovery/dispatch.jsonl")
	dispatchEncoder := json.NewEncoder(dispatchFile)
	rows := readItems()
	for _, row := range rows {
		status, ok := receiptBySeq[row.Seq]
		if !ok {
			panic(fmt.Sprintf("missing receipt for seq %d", row.Seq))
		}
		var selected *string
		if status != "not_sent" {
			cfg := schedule[0]
			for _, entry := range schedule {
				if entry.FirstSeq <= row.Seq {
					cfg = entry
				}
			}
			t := topology(cfg.Config, receivers)
			ring := websender.NewConsistentHashNodeRing(31, t.Aliases)
			alias, err := ring.GetNode(row.Item.PK())
			must(err)
			name, ok := t.ByAlias[alias]
			if !ok || name == "" {
				panic("no physical receiver for alias " + alias)
			}
			selected = &name
			must(streamEncoders[name].Encode(Envelope{Seq: row.Seq, Index: row.Index, Item: row.Item}))
		}
		must(dispatchEncoder.Encode(Dispatch{
			Seq: row.Seq, Index: row.Index, Receipt: status,
			PK: row.Item.PK(), Receiver: selected,
		}))
	}
	for _, f := range streamFiles {
		must(f.Close())
	}
	must(dispatchFile.Close())
}
GO

mkdir -p output/recovery/streams
go run /tmp/urlooker-recovery-build/route.go

go build -o /tmp/urlooker-recovery-build/replay ./recovery/tools/replay
: > output/recovery/events.jsonl
for receiver in $(python3 -c 'import json; print(" ".join(r["name"] for r in json.load(open("recovery/topology/receivers.json"))))'); do
	/tmp/urlooker-recovery-build/replay recovery/strategies.json \
		< "output/recovery/streams/${receiver}.jsonl" \
		> "/tmp/urlooker-recovery-build/${receiver}.events.jsonl"
done

python3 - <<'PY'
import csv
import json
from pathlib import Path

root = Path("output/recovery")
receivers = json.loads(Path("recovery/topology/receivers.json").read_text(encoding="utf-8"))
with Path("recovery/outbox/receipts.jsonl").open(encoding="utf-8") as f:
    receipts = [json.loads(line) for line in f if line.strip()]

counts = {"acked": 0, "not_sent": 0, "reply_lost": 0}
for receipt in receipts:
    counts[receipt["status"]] += 1

events = []
stats = {}
for receiver in receivers:
    name = receiver["name"]
    stream_path = root / "streams" / f"{name}.jsonl"
    with stream_path.open(encoding="utf-8") as f:
        item_count = sum(1 for line in f if line.strip())

    stat = {"name": name, "address": receiver["address"], "items": item_count,
            "problem_events": 0, "ok_events": 0}
    raw_path = Path("/tmp/urlooker-recovery-build") / f"{name}.events.jsonl"
    with raw_path.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            event = json.loads(line)
            event["receiver"] = name
            events.append(event)
            status = event["event"]["status"]
            if status == "PROBLEM":
                stat["problem_events"] += 1
            elif status == "OK":
                stat["ok_events"] += 1
    stats[name] = stat

events.sort(key=lambda event: (event["seq"], event["index"]))
with (root / "events.jsonl").open("w", encoding="utf-8", newline="\n") as f:
    for event in events:
        f.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")

uncertain = sorted(r["seq"] for r in receipts if r["status"] == "reply_lost")
summary = {
    "receipts": counts,
    "uncertain_sequences": uncertain,
    "receivers": sorted(stats.values(), key=lambda r: r["name"]),
}
(root / "summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY
