#!/usr/bin/env bash
set -euo pipefail

ROOT="$(pwd -P)"
if [[ ! -f "$ROOT/go.mod" || ! -f "$ROOT/recovery/README.md" ]]; then
  echo "Run this script from the Urlooker checkout root." >&2
  exit 1
fi

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/urlooker-recovery.XXXXXX")"
trap 'rm -rf -- "$TMP_ROOT"' EXIT

OUT="$ROOT/output/recovery"
mkdir -p "$ROOT/output"
rm -rf -- "$OUT"
mkdir -p "$OUT/streams" "$TMP_ROOT/gocache"

export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE="$TMP_ROOT/gocache"

cat >"$TMP_ROOT/ledger.go" <<'GO'
package main

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/710leo/urlooker/dataobj"
	websender "github.com/710leo/urlooker/modules/web/sender"
	"github.com/710leo/urlooker/modules/web/utils"
	"gopkg.in/yaml.v2"
)

type Batch struct {
	Seq     int
	BatchID string
}

type Receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type ItemRow struct {
	Seq   int
	Index int
	Item  dataobj.ItemStatus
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

type ScheduleEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type Receiver struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type AlarmConfig struct {
	Replicas int               `yaml:"replicas"`
	Cluster  map[string]string `yaml:"cluster"`
}

type WebConfig struct {
	Alarm AlarmConfig `yaml:"alarm"`
}

type Routing struct {
	Ring    *websender.ConsistentHashNodeRing
	Cluster map[string]string
}

type ReplayEmission struct {
	Seq     int             `json:"seq"`
	Index   int             `json:"index"`
	Event   json.RawMessage `json:"event"`
	Mail    string          `json:"mail"`
	Sms     string          `json:"sms"`
	WeChat  string          `json:"wechat"`
	Receiver string         `json:"receiver"`
}

type EventStatus struct {
	Status string `json:"status"`
}

type ReceiverSummary struct {
	Name         string `json:"name"`
	Address      string `json:"address"`
	Items        int    `json:"items"`
	ProblemEvents int   `json:"problem_events"`
	OkEvents     int    `json:"ok_events"`
}

type Summary struct {
	Receipts struct {
		Acked    int `json:"acked"`
		NotSent  int `json:"not_sent"`
		ReplyLost int `json:"reply_lost"`
	} `json:"receipts"`
	UncertainSequences []int             `json:"uncertain_sequences"`
	Receivers          []ReceiverSummary `json:"receivers"`
}

func fail(format string, args ...interface{}) {
	fmt.Fprintf(os.Stderr, format+"\n", args...)
	os.Exit(1)
}

func readCSV(path string) ([][]string, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	r := csv.NewReader(f)
	r.FieldsPerRecord = -1
	return r.ReadAll()
}

func readBatches(root string) (map[int]Batch, error) {
	rows, err := readCSV(filepath.Join(root, "recovery/outbox/batches.csv"))
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, fmt.Errorf("batches.csv is empty")
	}
	header := map[string]int{}
	for i, name := range rows[0] {
		header[name] = i
	}
	if _, ok := header["seq"]; !ok {
		return nil, fmt.Errorf("batches.csv has no seq column")
	}
	if _, ok := header["batch_id"]; !ok {
		return nil, fmt.Errorf("batches.csv has no batch_id column")
	}
	out := make(map[int]Batch)
	for _, row := range rows[1:] {
		seq, err := strconv.Atoi(row[header["seq"]])
		if err != nil {
			return nil, fmt.Errorf("invalid batch sequence: %w", err)
		}
		if _, exists := out[seq]; exists {
			return nil, fmt.Errorf("duplicate batch sequence %d", seq)
		}
		out[seq] = Batch{Seq: seq, BatchID: row[header["batch_id"]]}
	}
	return out, nil
}

func readReceipts(root string) (map[int]string, []int, Summary, error) {
	f, err := os.Open(filepath.Join(root, "recovery/outbox/receipts.jsonl"))
	if err != nil {
		return nil, nil, Summary{}, err
	}
	defer f.Close()

	statuses := make(map[int]string)
	uncertain := make([]int, 0)
	var summary Summary
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		var r Receipt
		if err := json.Unmarshal(scanner.Bytes(), &r); err != nil {
			return nil, nil, Summary{}, fmt.Errorf("decode receipt: %w", err)
		}
		if _, exists := statuses[r.Seq]; exists {
			return nil, nil, Summary{}, fmt.Errorf("duplicate receipt for sequence %d", r.Seq)
		}
		statuses[r.Seq] = r.Status
		switch r.Status {
		case "acked":
			summary.Receipts.Acked++
		case "not_sent":
			summary.Receipts.NotSent++
		case "reply_lost":
			summary.Receipts.ReplyLost++
			uncertain = append(uncertain, r.Seq)
		default:
			return nil, nil, Summary{}, fmt.Errorf("unknown receipt status %q for sequence %d", r.Status, r.Seq)
		}
	}
	if err := scanner.Err(); err != nil {
		return nil, nil, Summary{}, err
	}
	sort.Ints(uncertain)
	return statuses, uncertain, summary, nil
}

func parseInt(row []string, columns map[string]int, name string) (int64, error) {
	i, ok := columns[name]
	if !ok || i >= len(row) {
		return 0, fmt.Errorf("missing column %q", name)
	}
	v, err := strconv.ParseInt(row[i], 10, 64)
	if err != nil {
		return 0, fmt.Errorf("invalid %s value %q: %w", name, row[i], err)
	}
	return v, nil
}

func parseItems(root string) ([]ItemRow, error) {
	rows, err := readCSV(filepath.Join(root, "recovery/outbox/items.csv"))
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, fmt.Errorf("items.csv is empty")
	}
	columns := map[string]int{}
	for i, name := range rows[0] {
		columns[name] = i
	}
	out := make([]ItemRow, 0, len(rows)-1)
	for _, row := range rows[1:] {
		seq64, err := parseInt(row, columns, "seq")
		if err != nil {
			return nil, err
		}
		index64, err := parseInt(row, columns, "position")
		if err != nil {
			return nil, err
		}
		id, err := parseInt(row, columns, "id")
		if err != nil {
			return nil, err
		}
		sid, err := parseInt(row, columns, "sid")
		if err != nil {
			return nil, err
		}
		respTime, err := parseInt(row, columns, "resp_time")
		if err != nil {
			return nil, err
		}
		pushTime, err := parseInt(row, columns, "push_time")
		if err != nil {
			return nil, err
		}
		result, err := parseInt(row, columns, "result")
		if err != nil {
			return nil, err
		}
		codeIndex, ok := columns["resp_code"]
		if !ok || codeIndex >= len(row) {
			return nil, fmt.Errorf("missing resp_code column")
		}
		ipIndex, ok := columns["ip"]
		if !ok || ipIndex >= len(row) {
			return nil, fmt.Errorf("missing ip column")
		}
		out = append(out, ItemRow{
			Seq: int(seq64),
			Index: int(index64),
			Item: dataobj.ItemStatus{
				Id: id, Sid: sid, Ip: row[ipIndex], RespTime: int(respTime),
				RespCode: row[codeIndex], PushTime: pushTime, Result: result,
			},
		})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Seq != out[j].Seq {
			return out[i].Seq < out[j].Seq
		}
		return out[i].Index < out[j].Index
	})
	for i := 1; i < len(out); i++ {
		if out[i].Seq == out[i-1].Seq && out[i].Index == out[i-1].Index {
			return nil, fmt.Errorf("duplicate item position (%d,%d)", out[i].Seq, out[i].Index)
		}
	}
	return out, nil
}

func readReceivers(root string) ([]Receiver, map[string]string, error) {
	buf, err := os.ReadFile(filepath.Join(root, "recovery/topology/receivers.json"))
	if err != nil {
		return nil, nil, err
	}
	var receivers []Receiver
	if err := json.Unmarshal(buf, &receivers); err != nil {
		return nil, nil, err
	}
	byAddress := make(map[string]string)
	for _, r := range receivers {
		if r.Name == "" || r.Address == "" {
			return nil, nil, fmt.Errorf("invalid receiver entry")
		}
		if _, exists := byAddress[r.Address]; exists {
			return nil, nil, fmt.Errorf("duplicate receiver address %q", r.Address)
		}
		byAddress[r.Address] = r.Name
	}
	return receivers, byAddress, nil
}

func readSchedule(root string) ([]ScheduleEntry, error) {
	buf, err := os.ReadFile(filepath.Join(root, "recovery/topology/schedule.json"))
	if err != nil {
		return nil, err
	}
	var schedule []ScheduleEntry
	if err := json.Unmarshal(buf, &schedule); err != nil {
		return nil, err
	}
	sort.Slice(schedule, func(i, j int) bool {
		return schedule[i].FirstSeq < schedule[j].FirstSeq
	})
	if len(schedule) == 0 {
		return nil, fmt.Errorf("empty topology schedule")
	}
	return schedule, nil
}

func loadRouting(root, configPath string) (*Routing, error) {
	buf, err := os.ReadFile(filepath.Join(root, filepath.FromSlash(configPath)))
	if err != nil {
		return nil, err
	}
	var cfg WebConfig
	if err := yaml.Unmarshal(buf, &cfg); err != nil {
		return nil, err
	}
	if cfg.Alarm.Replicas < 1 || len(cfg.Alarm.Cluster) == 0 {
		return nil, fmt.Errorf("invalid alarm routing configuration %s", configPath)
	}
	nodes := utils.KeysOfMap(cfg.Alarm.Cluster)
	return &Routing{
		Ring: websender.NewConsistentHashNodeRing(cfg.Alarm.Replicas, nodes),
		Cluster: cfg.Alarm.Cluster,
	}, nil
}

func writeJSONL(path string, values interface{}) error {
	f, err := os.Create(path)
	if err != nil {
		return err
	}
	defer f.Close()
	enc := json.NewEncoder(f)
	switch v := values.(type) {
	case []DispatchRow:
		for _, row := range v {
			if err := enc.Encode(row); err != nil {
				return err
			}
		}
	case []Envelope:
		for _, row := range v {
			if err := enc.Encode(row); err != nil {
				return err
			}
		}
	default:
		return fmt.Errorf("unsupported JSONL type")
	}
	return nil
}

func prepare(root, out, tmp string) error {
	batches, err := readBatches(root)
	if err != nil {
		return err
	}
	receipts, _, _, err := readReceipts(root)
	if err != nil {
		return err
	}
	for seq := range batches {
		if _, ok := receipts[seq]; !ok {
			return fmt.Errorf("batch %d has no receipt", seq)
		}
	}
	for seq := range receipts {
		if _, ok := batches[seq]; !ok {
			return fmt.Errorf("receipt for unknown batch sequence %d", seq)
		}
	}

	items, err := parseItems(root)
	if err != nil {
		return err
	}
	receivers, byAddress, err := readReceivers(root)
	if err != nil {
		return err
	}
	schedule, err := readSchedule(root)
	if err != nil {
		return err
	}
	routings := make(map[string]*Routing)
	for _, entry := range schedule {
		if _, ok := routings[entry.Config]; !ok {
			routings[entry.Config], err = loadRouting(root, entry.Config)
			if err != nil {
				return err
			}
		}
	}

	streams := make(map[string][]Envelope)
	for _, r := range receivers {
		streams[r.Name] = make([]Envelope, 0)
	}
	dispatch := make([]DispatchRow, 0, len(items))
	for _, row := range items {
		status, ok := receipts[row.Seq]
		if !ok {
			return fmt.Errorf("item at sequence %d has no receipt", row.Seq)
		}
		r := DispatchRow{
			Seq: row.Seq, Index: row.Index, Receipt: status, PK: row.Item.PK(),
		}
		if status != "not_sent" {
			entryIndex := -1
			for i := range schedule {
				if schedule[i].FirstSeq <= row.Seq {
					entryIndex = i
				} else {
					break
				}
			}
			if entryIndex < 0 {
				return fmt.Errorf("no topology configuration for sequence %d", row.Seq)
			}
			routing := routings[schedule[entryIndex].Config]
			alias, err := routing.Ring.GetNode(r.PK)
			if err != nil {
				return err
			}
			address, ok := routing.Cluster[alias]
			if !ok {
				return fmt.Errorf("ring selected unknown alias %q", alias)
			}
			name, ok := byAddress[address]
			if !ok {
				return fmt.Errorf("selected address %q is not listed as a receiver", address)
			}
			r.Receiver = &name
			streams[name] = append(streams[name], Envelope{
				Seq: row.Seq, Index: row.Index, Item: &row.Item,
			})
		}
		dispatch = append(dispatch, r)
	}

	if err := writeJSONL(filepath.Join(out, "dispatch.jsonl"), dispatch); err != nil {
		return err
	}
	for _, r := range receivers {
		path := filepath.Join(out, "streams", r.Name+".jsonl")
		if err := writeJSONL(path, streams[r.Name]); err != nil {
			return err
		}
	}
	names := make([]string, 0, len(receivers))
	for _, r := range receivers {
		names = append(names, r.Name)
	}
	var b strings.Builder
	for _, name := range names {
		b.WriteString(name)
		b.WriteByte('\n')
	}
	return os.WriteFile(filepath.Join(tmp, "receivers.list"), []byte(b.String()), 0600)
}

func countLines(path string) (int, error) {
	f, err := os.Open(path)
	if err != nil {
		return 0, err
	}
	defer f.Close()
	count := 0
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		if len(bytesTrimSpace(scanner.Bytes())) != 0 {
			count++
		}
	}
	return count, scanner.Err()
}

func bytesTrimSpace(b []byte) []byte {
	return []byte(strings.TrimSpace(string(b)))
}

func finalize(root, out, tmp string) error {
	receivers, _, err := readReceivers(root)
	if err != nil {
		return err
	}
	_, uncertain, summary, err := readReceipts(root)
	if err != nil {
		return err
	}
	summary.UncertainSequences = uncertain
	stats := make(map[string]*ReceiverSummary)
	for _, r := range receivers {
		n, err := countLines(filepath.Join(out, "streams", r.Name+".jsonl"))
		if err != nil {
			return err
		}
		stats[r.Name] = &ReceiverSummary{
			Name: r.Name, Address: r.Address, Items: n,
		}
	}

	emissions := make([]ReplayEmission, 0)
	for _, r := range receivers {
		path := filepath.Join(tmp, r.Name+".events.jsonl")
		f, err := os.Open(path)
		if err != nil {
			return err
		}
		scanner := bufio.NewScanner(f)
		scanner.Buffer(make([]byte, 64*1024), 8*1024*1024)
		for scanner.Scan() {
			var event ReplayEmission
			if err := json.Unmarshal(scanner.Bytes(), &event); err != nil {
				f.Close()
				return fmt.Errorf("decode replay event for %s: %w", r.Name, err)
			}
			event.Receiver = r.Name
			var status EventStatus
			if err := json.Unmarshal(event.Event, &status); err != nil {
				f.Close()
				return fmt.Errorf("decode event status for %s: %w", r.Name, err)
			}
			switch status.Status {
			case "PROBLEM":
				stats[r.Name].ProblemEvents++
			case "OK":
				stats[r.Name].OkEvents++
			}
			emissions = append(emissions, event)
		}
		scanErr := scanner.Err()
		closeErr := f.Close()
		if scanErr != nil {
			return scanErr
		}
		if closeErr != nil {
			return closeErr
		}
	}
	sort.Slice(emissions, func(i, j int) bool {
		if emissions[i].Seq != emissions[j].Seq {
			return emissions[i].Seq < emissions[j].Seq
		}
		return emissions[i].Index < emissions[j].Index
	})
	eventFile, err := os.Create(filepath.Join(out, "events.jsonl"))
	if err != nil {
		return err
	}
	enc := json.NewEncoder(eventFile)
	for _, event := range emissions {
		if err := enc.Encode(event); err != nil {
			eventFile.Close()
			return err
		}
	}
	if err := eventFile.Close(); err != nil {
		return err
	}

	summary.Receivers = make([]ReceiverSummary, 0, len(receivers))
	for _, r := range receivers {
		summary.Receivers = append(summary.Receivers, *stats[r.Name])
	}
	sort.Slice(summary.Receivers, func(i, j int) bool {
		return summary.Receivers[i].Name < summary.Receivers[j].Name
	})
	f, err := os.Create(filepath.Join(out, "summary.json"))
	if err != nil {
		return err
	}
	encSummary := json.NewEncoder(f)
	encSummary.SetIndent("", "  ")
	if err := encSummary.Encode(summary); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}

func main() {
	if len(os.Args) != 5 {
		fail("usage: ledger prepare|finalize ROOT OUTPUT TEMP")
	}
	mode, root, out, tmp := os.Args[1], os.Args[2], os.Args[3], os.Args[4]
	var err error
	switch mode {
	case "prepare":
		err = prepare(root, out, tmp)
	case "finalize":
		err = finalize(root, out, tmp)
	default:
		err = fmt.Errorf("unknown mode %q", mode)
	}
	if err != nil && err != io.EOF {
		fail("%v", err)
	}
}
GO

go build -o "$TMP_ROOT/ledger" "$TMP_ROOT/ledger.go"
go build -o "$TMP_ROOT/replay" ./recovery/tools/replay

"$TMP_ROOT/ledger" prepare "$ROOT" "$OUT" "$TMP_ROOT"

while IFS= read -r name; do
  [[ -n "$name" ]] || continue
  stream="$OUT/streams/$name.jsonl"
  events="$TMP_ROOT/$name.events.jsonl"
  if ! "$TMP_ROOT/replay" "$ROOT/recovery/strategies.json" <"$stream" >"$events" 2>"$TMP_ROOT/$name.stderr"; then
    cat "$TMP_ROOT/$name.stderr" >&2
    exit 1
  fi
done <"$TMP_ROOT/receivers.list"

"$TMP_ROOT/ledger" finalize "$ROOT" "$OUT" "$TMP_ROOT"
