#!/usr/bin/env bash
set -euo pipefail

cd "$(pwd)"
export GOFLAGS='-mod=vendor'
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache
mkdir -p "$GOCACHE"

tmp="$(mktemp -d /tmp/urlooker-recovery.XXXXXX)"
trap 'rm -rf "$tmp"' EXIT

rm -rf -- output/recovery
mkdir -p output/recovery

go build -o "$tmp/replay" ./recovery/tools/replay

cat > "$tmp/reconstruct.go" <<'GO'
package main

import (
	"bufio"
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"sort"
	"strconv"

	"github.com/710leo/urlooker/dataobj"
	webg "github.com/710leo/urlooker/modules/web/g"
	websender "github.com/710leo/urlooker/modules/web/sender"
	webutils "github.com/710leo/urlooker/modules/web/utils"
)

type Batch struct {
	Seq     int    `json:"seq"`
	BatchID string `json:"batch_id"`
}

type Receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type ScheduleEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type Receiver struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type ItemRow struct {
	Seq    int
	Index  int
	Item   dataobj.ItemStatus
	Receipt string
}

type Envelope struct {
	Seq   int                 `json:"seq"`
	Index int                 `json:"index"`
	Item  *dataobj.ItemStatus `json:"item"`
}

type DispatchRow struct {
	Seq      int     `json:"seq"`
	Index    int     `json:"index"`
	Receipt  string  `json:"receipt"`
	PK       string  `json:"pk"`
	Receiver *string `json:"receiver"`
}

type Emission struct {
	Seq     int            `json:"seq"`
	Index   int            `json:"index"`
	Event   *dataobj.Event `json:"event"`
	Mail    string         `json:"mail"`
	Sms     string         `json:"sms"`
	WeChat  string         `json:"wechat"`
	Receiver string        `json:"receiver"`
}

type ReceiverSummary struct {
	Name         string `json:"name"`
	Address      string `json:"address"`
	Items        int    `json:"items"`
	ProblemEvents int   `json:"problem_events"`
	OkEvents     int    `json:"ok_events"`
}

type Summary struct {
	Receipts          map[string]int `json:"receipts"`
	UncertainSequences []int         `json:"uncertain_sequences"`
	Receivers         []ReceiverSummary `json:"receivers"`
}

type ConfigRing struct {
	Ring    *websender.ConsistentHashNodeRing
	Cluster map[string]string
}

func fail(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func parseInt(s string, bits int) int64 {
	v, err := strconv.ParseInt(s, 10, bits)
	fail(err)
	return v
}

func readBatches(path string) []Batch {
	f, err := os.Open(path)
	fail(err)
	defer f.Close()

	r := csv.NewReader(f)
	_, err = r.Read()
	fail(err)
	var rows []Batch
	for {
		rec, err := r.Read()
		if err != nil {
			if err.Error() == "EOF" {
				break
			}
			fail(err)
		}
		rows = append(rows, Batch{Seq: int(parseInt(rec[0], 32)), BatchID: rec[1]})
	}
	return rows
}

func readReceipts(path string) map[int]string {
	f, err := os.Open(path)
	fail(err)
	defer f.Close()

	out := make(map[int]string)
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		var r Receipt
		fail(json.Unmarshal(scanner.Bytes(), &r))
		out[r.Seq] = r.Status
	}
	fail(scanner.Err())
	return out
}

func readItems(path string, receipts map[int]string) []ItemRow {
	f, err := os.Open(path)
	fail(err)
	defer f.Close()

	r := csv.NewReader(f)
	_, err = r.Read()
	fail(err)
	var rows []ItemRow
	for {
		rec, err := r.Read()
		if err != nil {
			if err.Error() == "EOF" {
				break
			}
			fail(err)
		}
		seq := int(parseInt(rec[0], 32))
		item := dataobj.ItemStatus{
			Id:       parseInt(rec[2], 64),
			Sid:      parseInt(rec[3], 64),
			Ip:       rec[4],
			RespTime: int(parseInt(rec[5], 32)),
			RespCode: rec[6],
			PushTime: parseInt(rec[7], 64),
			Result:   parseInt(rec[8], 64),
		}
		rows = append(rows, ItemRow{
			Seq: seq, Index: int(parseInt(rec[1], 32)), Item: item,
			Receipt: receipts[seq],
		})
	}
	return rows
}

func readJSON(path string, out interface{}) {
	buf, err := os.ReadFile(path)
	fail(err)
	fail(json.Unmarshal(buf, out))
}

func makeRings(schedule []ScheduleEntry) map[string]*ConfigRing {
	out := make(map[string]*ConfigRing)
	for _, entry := range schedule {
		if _, ok := out[entry.Config]; ok {
			continue
		}
		fail(webg.Parse(entry.Config))
		cluster := webg.Config.Alarm.Cluster
		out[entry.Config] = &ConfigRing{
			Ring:    websender.NewConsistentHashNodeRing(webg.Config.Alarm.Replicas, webutils.KeysOfMap(cluster)),
			Cluster: cluster,
		}
	}
	return out
}

func configForSeq(schedule []ScheduleEntry, seq int) string {
	selected := ""
	for _, entry := range schedule {
		if entry.FirstSeq <= seq && entry.FirstSeq > 0 {
			if selected == "" || entry.FirstSeq > firstSeqForConfig(schedule, selected, seq) {
				selected = entry.Config
			}
		}
	}
	if selected == "" {
		panic("no topology configuration for sequence")
	}
	return selected
}

func firstSeqForConfig(schedule []ScheduleEntry, config string, seq int) int {
	first := -1
	for _, entry := range schedule {
		if entry.Config == config && entry.FirstSeq <= seq && entry.FirstSeq > first {
			first = entry.FirstSeq
		}
	}
	return first
}

func writeJSONL(path string, values interface{}) {
	f, err := os.Create(path)
	fail(err)
	defer f.Close()
	enc := json.NewEncoder(f)
	switch rows := values.(type) {
	case []DispatchRow:
		for _, row := range rows {
			fail(enc.Encode(row))
		}
	case []Envelope:
		for _, row := range rows {
			fail(enc.Encode(row))
		}
	case []Emission:
		for _, row := range rows {
			fail(enc.Encode(row))
		}
	}
}

func replayReceiver(replayPath, receiverName, streamPath string) []Emission {
	stream, err := os.Open(streamPath)
	fail(err)
	defer stream.Close()

	cmd := exec.Command(replayPath, "recovery/strategies.json")
	cmd.Stdin = stream
	cmd.Stderr = os.Stderr
	var stdout bytes.Buffer
	cmd.Stdout = &stdout
	fail(cmd.Run())

	var emissions []Emission
	scanner := bufio.NewScanner(&stdout)
	scanner.Buffer(make([]byte, 64*1024), 16*1024*1024)
	for scanner.Scan() {
		var e Emission
		fail(json.Unmarshal(scanner.Bytes(), &e))
		e.Receiver = receiverName
		emissions = append(emissions, e)
	}
	fail(scanner.Err())
	return emissions
}

func main() {
	if len(os.Args) != 2 {
		fail(fmt.Errorf("usage: reconstruct REPLAY_BINARY"))
	}
	replayPath := os.Args[1]

	batches := readBatches("recovery/outbox/batches.csv")
	receipts := readReceipts("recovery/outbox/receipts.jsonl")
	items := readItems("recovery/outbox/items.csv", receipts)

	var schedule []ScheduleEntry
	readJSON("recovery/topology/schedule.json", &schedule)
	sort.Slice(schedule, func(i, j int) bool { return schedule[i].FirstSeq < schedule[j].FirstSeq })
	rings := makeRings(schedule)

	var receiverList []Receiver
	readJSON("recovery/topology/receivers.json", &receiverList)
	addressToName := make(map[string]string)
	streams := make(map[string][]Envelope)
	stats := make(map[string]ReceiverSummary)
	for _, r := range receiverList {
		addressToName[r.Address] = r.Name
		streams[r.Name] = []Envelope{}
		stats[r.Name] = ReceiverSummary{Name: r.Name, Address: r.Address}
	}
	sort.Slice(receiverList, func(i, j int) bool { return receiverList[i].Name < receiverList[j].Name })

	sort.Slice(items, func(i, j int) bool {
		if items[i].Seq != items[j].Seq {
			return items[i].Seq < items[j].Seq
		}
		return items[i].Index < items[j].Index
	})

	dispatch := make([]DispatchRow, 0, len(items))
	for _, row := range items {
		pk := row.Item.PK()
		var receiverName *string
		if row.Receipt != "not_sent" {
			configPath := configForSeq(schedule, row.Seq)
			config := rings[configPath]
			alias, err := config.Ring.GetNode(pk)
			fail(err)
			address, ok := config.Cluster[alias]
			if !ok {
				fail(fmt.Errorf("ring selected unknown alias %q", alias))
			}
			name, ok := addressToName[address]
			if !ok {
				fail(fmt.Errorf("topology address %q has no receiver artifact", address))
			}
			receiverName = &name
			streams[name] = append(streams[name], Envelope{
				Seq: row.Seq, Index: row.Index, Item: &row.Item,
			})
			s := stats[name]
			s.Items++
			stats[name] = s
		}
		dispatch = append(dispatch, DispatchRow{
			Seq: row.Seq, Index: row.Index, Receipt: row.Receipt,
			PK: pk, Receiver: receiverName,
		})
	}

	fail(os.MkdirAll("output/recovery/streams", 0755))
	writeJSONL("output/recovery/dispatch.jsonl", dispatch)

	for _, receiver := range receiverList {
		name := receiver.Name
		sort.Slice(streams[name], func(i, j int) bool {
			if streams[name][i].Seq != streams[name][j].Seq {
				return streams[name][i].Seq < streams[name][j].Seq
			}
			return streams[name][i].Index < streams[name][j].Index
		})
		writeJSONL("output/recovery/streams/"+name+".jsonl", streams[name])
	}

	var emissions []Emission
	for _, receiver := range receiverList {
		streamPath := "output/recovery/streams/" + receiver.Name + ".jsonl"
		emissions = append(emissions, replayReceiver(replayPath, receiver.Name, streamPath)...)
	}
	sort.Slice(emissions, func(i, j int) bool {
		if emissions[i].Seq != emissions[j].Seq {
			return emissions[i].Seq < emissions[j].Seq
		}
		return emissions[i].Index < emissions[j].Index
	})
	for _, emission := range emissions {
		s := stats[emission.Receiver]
		switch emission.Event.Status {
		case "PROBLEM":
			s.ProblemEvents++
		case "OK":
			s.OkEvents++
		}
		stats[emission.Receiver] = s
	}
	writeJSONL("output/recovery/events.jsonl", emissions)

	counts := map[string]int{"acked": 0, "not_sent": 0, "reply_lost": 0}
	var uncertain []int
	for _, batch := range batches {
		status, ok := receipts[batch.Seq]
		if !ok {
			fail(fmt.Errorf("missing receipt for sequence %d", batch.Seq))
		}
		counts[status]++
		if status == "reply_lost" {
			uncertain = append(uncertain, batch.Seq)
		}
	}
	sort.Ints(uncertain)

	summary := Summary{
		Receipts: counts,
		UncertainSequences: uncertain,
		Receivers: make([]ReceiverSummary, 0, len(receiverList)),
	}
	for _, receiver := range receiverList {
		summary.Receivers = append(summary.Receivers, stats[receiver.Name])
	}
	buf, err := json.MarshalIndent(summary, "", "  ")
	fail(err)
	fail(os.WriteFile("output/recovery/summary.json", append(buf, '\n'), 0644))
}
GO

go build -o "$tmp/reconstruct" "$tmp/reconstruct.go"
"$tmp/reconstruct" "$tmp/replay" 
