#!/usr/bin/env bash
set -euo pipefail

# Offline conservative replay reconstruction of the DR alarm ledger.
# Inputs (recovery/, vendor/) are read-only; build products live in /tmp.

ROOT="$(pwd)"
WORK=/tmp/urlooker-recovery
REPO="$WORK/repo"
OUT="$ROOT/output/recovery"

rm -rf "$WORK"
mkdir -p "$REPO" "$OUT/streams" "$WORK/bin" "$WORK/cache"

# Stage the pinned checkout (no repository file is modified).
cp -a "$ROOT/." "$REPO/"

# Temporary adapter (kept out of the repository tree).
mkdir -p "$REPO/cmd/recovery-shard"
cat > "$REPO/cmd/recovery-shard/main.go" <<'EOF'
package main

// Offline adapter: reconciles the retained DR outbox with the topology
// schedule and shards eligible items using the project's actual key and
// consistent-hash-ring implementations. No network access is performed.

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/710leo/urlooker/dataobj"
	websender "github.com/710leo/urlooker/modules/web/sender"
	websendg "github.com/710leo/urlooker/modules/web/g"
	websendutils "github.com/710leo/urlooker/modules/web/utils"

	"gopkg.in/yaml.v2"
)

type receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type schedEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type receiverInfo struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type itemRow struct {
	Seq      int
	Position int
	Item     dataobj.ItemStatus
}

type envelope struct {
	Seq   int                 `json:"seq"`
	Index int                 `json:"index"`
	Item  *dataobj.ItemStatus `json:"item"`
}

type dispatchRow struct {
	Seq      int         `json:"seq"`
	Index    int         `json:"index"`
	Receipt  string      `json:"receipt"`
	Pk       string      `json:"pk"`
	Receiver interface{} `json:"receiver"`
}

type webAlarmCfg struct {
	Enable  bool              `yaml:"enable"`
	Replicas int              `yaml:"replicas"`
	Cluster map[string]string `yaml:"cluster"`
}

type webCfg struct {
	Alarm webAlarmCfg `yaml:"alarm"`
}

func fail(format string, args ...interface{}) {
	log.Fatalf(format, args...)
}

func readJSON(path string, v interface{}) {
	buf, err := os.ReadFile(path)
	if err != nil {
		fail("%v", err)
	}
	if err := json.Unmarshal(buf, v); err != nil {
		fail("%s: %v", path, err)
	}
}

func writeLines(path string, values []string) {
	f, err := os.Create(path)
	if err != nil {
		fail("%v", err)
	}
	defer f.Close()
	w := bufio.NewWriter(f)
	for _, line := range values {
		if _, err := w.WriteString(line); err != nil {
			fail("%v", err)
		}
	}
	if err := w.Flush(); err != nil {
		fail("%v", err)
	}
}

func jsonLine(v interface{}) string {
	buf, err := json.Marshal(v)
	if err != nil {
		fail("%v", err)
	}
	return string(buf) + "\n"
}

func mustInt(s string) int64 {
	n, err := strconv.ParseInt(strings.TrimSpace(s), 10, 64)
	if err != nil {
		fail("bad integer %q: %v", s, err)
	}
	return n
}

type ring struct {
	replicas int
	cluster  map[string]string
	hash     *websender.ConsistentHashNodeRing
}

func newRing(replicas int, cluster map[string]string) *ring {
	nodes := websendutils.KeysOfMap(cluster)
	addrs := make([]string, 0, len(nodes))
	for _, node := range nodes {
		addrs = append(addrs, cluster[node])
	}
	return &ring{
		replicas: replicas,
		cluster:  cluster,
		hash:     websender.NewConsistentHashNodeRing(replicas, addrs),
	}
}

func (r *ring) receiverFor(pk string) string {
	node, err := r.hash.GetNode(pk)
	if err != nil {
		fail("ring GetNode(%s): %v", pk, err)
	}
	addr, ok := r.cluster[node]
	if !ok {
		fail("cluster has no address for node %q", node)
	}
	return addr
}

func main() {
	if len(os.Args) != 2 {
		fail("usage: recovery-shard ROOT")
	}
	root := os.Args[1]
	rel := func(p ...string) string { return filepath.Join(append([]string{root}, p...)...) }
	out := rel("output", "recovery")
	os.MkdirAll(filepath.Join(out, "streams"), 0o755)

	// Receipts: one per seq, not necessarily sorted.
	receipts := map[int]string{}
	f, err := os.Open(rel("recovery", "outbox", "receipts.jsonl"))
	if err != nil {
		fail("%v", err)
	}
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1024*1024), 16*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var r receipt
		if err := json.Unmarshal([]byte(line), &r); err != nil {
			fail("%v", err)
		}
		if _, dup := receipts[r.Seq]; dup {
			fail("duplicate receipt for seq %d", r.Seq)
		}
		receipts[r.Seq] = r.Status
	}
	f.Close()

	// Batch order.
	bf, err := os.Open(rel("recovery", "outbox", "batches.csv"))
	if err != nil {
		fail("%v", err)
	}
	batches := []int{}
	br := csv.NewReader(bf)
	if _, err := br.Read(); err != nil {
		fail("%v", err)
	}
	for {
		rec, err := br.Read()
		if err == io.EOF {
			break
		}
		if err != nil {
			fail("%v", err)
		}
		n, cerr := strconv.Atoi(strings.TrimSpace(rec[0]))
		if cerr != nil {
			fail("bad batch seq %q", rec[0])
		}
		batches = append(batches, n)
	}
	bf.Close()

	// Items (export has no guaranteed row order; sort by seq, position).
	itf, err := os.Open(rel("recovery", "outbox", "items.csv"))
	if err != nil {
		fail("%v", err)
	}
	ir := csv.NewReader(itf)
	head, err := ir.Read()
	if err != nil {
		fail("%v", err)
	}
	col := map[string]int{}
	for i, name := range head {
		col[strings.TrimSpace(name)] = i
	}
	need := []string{"seq", "position", "id", "sid", "ip", "resp_time", "resp_code", "push_time", "result"}
	for _, name := range need {
		if _, ok := col[name]; !ok {
			fail("items.csv missing column %q", name)
		}
	}
	items := map[int][]itemRow{}
	for {
		rec, err := ir.Read()
		if err == io.EOF {
			break
		}
		if err != nil {
			fail("%v", err)
		}
		g := func(name string) string { return rec[col[name]] }
		row := itemRow{
			Seq:      int(mustInt(g("seq"))),
			Position: int(mustInt(g("position"))),
			Item: dataobj.ItemStatus{
				Id:       mustInt(g("id")),
				Sid:      mustInt(g("sid")),
				Ip:       g("ip"),
				RespTime: int(mustInt(g("resp_time"))),
				RespCode: g("resp_code"),
				PushTime: mustInt(g("push_time")),
				Result:   mustInt(g("result")),
			},
		}
		items[row.Seq] = append(items[row.Seq], row)
	}
	itf.Close()
	for seq := range items {
		rows := items[seq]
		sort.Slice(rows, func(a, b int) bool { return rows[a].Position < rows[b].Position })
		for i, r := range rows {
			if r.Position != i {
				fail("seq %d: unexpected position sequence", seq)
			}
		}
		items[seq] = rows
	}

	// Topology schedule and receiver identities.
	var sched []schedEntry
	readJSON(rel("recovery", "topology", "schedule.json"), &sched)
	sort.Slice(sched, func(a, b int) bool { return sched[a].FirstSeq < sched[b].FirstSeq })
	var receivers []receiverInfo
	readJSON(rel("recovery", "topology", "receivers.json"), &receivers)

	// One ring per configuration revision (built from the retained file).
	rings := map[int]*ring{}
	revSeq := func(seq int) int {
		cur := 0
		for _, e := range sched {
			if seq >= e.FirstSeq {
				cur = e.FirstSeq
			}
		}
		if cur == 0 {
			fail("no schedule entry effective for seq %d", seq)
		}
		if r, ok := rings[cur]; ok {
			return cur
		}
		buf, err := os.ReadFile(rel("recovery", "topology", filepath.Base(e := sched[0].Config), "")[0:0][0:0] != nil, filepath.Base(schedPath(cur)))
		_ = e
		_ = buf
		fail("internal: unreachable")
		return cur
	}
	_ = revSeq

	// Resolve config path per revision and build rings.
	revPath := map[int]string{}
	for _, e := range sched {
		revPath[e.FirstSeq] = e.Config
	}
	for _, e := range sched {
		if _, done := rings[e.FirstSeq]; done {
			continue
		}
		cfgPath := filepath.Join(root, filepath.FromSlash(e.Config))
		buf, rerr := os.ReadFile(cfgPath)
		if rerr != nil {
			fail("%v", rerr)
		}
		var cfg webCfg
		if err := yaml.Unmarshal(buf, &cfg); err != nil {
			fail("%s: %v", cfgPath, err)
		}
		if !cfg.Alarm.Enable {
			fail("%s: alarm routing disabled", cfgPath)
		}
		if len(cfg.Alarm.Cluster) == 0 {
			fail("%s: empty alarm cluster", cfgPath)
		}
		rings[e.FirstSeq] = newRing(cfg.Alarm.Replicas, cfg.Alarm.Cluster)
	}

	effective := func(seq int) int {
		cur := 0
		for _, e := range sched {
			if seq >= e.FirstSeq {
				cur = e.FirstSeq
			}
		}
		if cur == 0 {
			fail("no schedule entry effective for seq %d", seq)
		}
		return cur
	}

	// Address -> artifact name.
	byAddress := map[string]string{}
	for _, r := range receivers {
		byAddress[r.Address] = r.Name
	}

	// dispatch.jsonl and per-receiver streams.
	disp, _ := os.Create(filepath.Join(out, "dispatch.jsonl"))
	defer disp.Close()
	dw := bufio.NewWriter(disp)

	streams := map[string][]string{}
	for _, r := range receivers {
		streams[r.Name] = []string{}
	}

	counts := map[string]int{}
	for _, seq := range batches {
		status, ok := receipts[seq]
		if !ok {
			fail("no receipt for seq %d", seq)
		}
		counts[status]++
		for _, row := range items[seq] {
			pk := row.Item.PK()
			receiver := interface{}(nil)
			if status == "acked" || status == "reply_lost" {
				addr := rings[effective(seq)].receiverFor(pk)
				name, has := byAddress[addr]
				if !has {
					fail("seq %d: routed address %s is not a listed receiver", seq, addr)
				}
				receiver = name
				streams[name] = append(streams[name], jsonLine(envelope{
					Seq:   seq,
					Index: row.Position,
					Item:  &row.Item,
				}))
			}
			buf, jerr := json.Marshal(dispatchRow{Seq: seq, Index: row.Position, Receipt: status, Pk: pk, Receiver: receiver})
			if jerr != nil {
				fail("%v", jerr)
			}
			dw.Write(buf)
			dw.WriteByte('\n')
		}
	}
	if err := dw.Flush(); err != nil {
		fail("%v", err)
	}
	disp.Close()

	for name, lines := range streams {
		p := filepath.Join(out, "streams", name+".jsonl")
		writeLines(p, lines)
	}

	// summary.json
	var uncertain []int
	for _, seq := range batches {
		if receipts[seq] == "reply_lost" {
			uncertain = append(uncertain, seq)
		}
	}
	sort.Ints(uncertain)
	type receiverSummary struct {
		Name          string `json:"name"`
		Address       string `json:"address"`
		Items         int    `json:"items"`
		ProblemEvents int    `json:"problem_events"`
		OkEvents      int    `json:"ok_events"`
	}
	sumRec := []receiverSummary{}
	sorted := append([]receiverInfo{}, receivers...)
	sort.Slice(sorted, func(a, b int) bool { return sorted[a].Name < sorted[b].Name })
	for _, r := range sorted {
		sumRec = append(sumRec, receiverSummary{
			Name:          r.Name,
			Address:       r.Address,
			Items:         len(streams[r.Name]),
			ProblemEvents: 0, // reconciled by summary-merge
			OkEvents:      0, // reconciled by summary-merge
		})
	}
	summary := map[string]interface{}{
		"receipts": map[string]int{
			"acked":      counts["acked"],
			"not_sent":   counts["not_sent"],
			"reply_lost": counts["reply_lost"],
		},
		"uncertain_sequences": uncertain,
		"receivers":           sumRec,
	}
	buf, _ := json.MarshalIndent(summary, "", "  ")
	os.WriteFile(filepath.Join(out, "summary.json"), append(buf, '\n'), 0o644)
}
EOF
# The adapter above must not carry the unreachable helper; regenerate cleanly.
cat > "$REPO/cmd/recovery-shard/main.go" <<'EOF'
package main

// Offline adapter: reconciles the retained DR outbox with the topology
// schedule and shards eligible items using the project's actual key and
// consistent-hash-ring implementations. No network access is performed.

import (
	"bufio"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/710leo/urlooker/dataobj"
	websender "github.com/710leo/urlooker/modules/web/sender"
	websendg "github.com/710leo/urlooker/modules/web/g"
	websendutils "github.com/710leo/urlooker/modules/web/utils"

	"gopkg.in/yaml.v2"
)

type receipt struct {
	Seq    int    `json:"seq"`
	Status string `json:"status"`
}

type schedEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type receiverInfo struct {
	Name    string `json:"name"`
	Address string `json:"address"`
}

type itemRow struct {
	Seq      int
	Position int
	Item     dataobj.ItemStatus
}

type envelope struct {
	Seq   int                 `json:"seq"`
	Index int                 `json:"index"`
	Item  *dataobj.ItemStatus `json:"item"`
}

type dispatchRow struct {
	Seq      int         `json:"seq"`
	Index    int         `json:"index"`
	Receipt  string      `json:"receipt"`
	Pk       string      `json:"pk"`
	Receiver interface{} `json:"receiver"`
}

type webAlarmCfg struct {
	Enable   bool              `yaml:"enable"`
	Replicas int               `yaml:"replicas"`
	Cluster  map[string]string `yaml:"cluster"`
}

type webCfg struct {
	Alarm webAlarmCfg `yaml:"alarm"`
}

func fail(format string, args ...interface{}) {
	log.Fatalf(format, args...)
}

func jsonLine(v interface{}) string {
	buf, err := json.Marshal(v)
	if err != nil {
		fail("%v", err)
	}
	return string(buf) + "\n"
}

func mustInt(s string) int64 {
	n, err := strconv.ParseInt(strings.TrimSpace(s), 10, 64)
	if err != nil {
		fail("bad integer %q: %v", s, err)
	}
	return n
}

func writeLines(path string, values []string) {
	f, err := os.Create(path)
	if err != nil {
		fail("%v", err)
	}
	defer f.Close()
	w := bufio.NewWriter(f)
	for _, line := range values {
		if _, err := w.WriteString(line); err != nil {
			fail("%v", err)
		}
	}
	if err := w.Flush(); err != nil {
		fail("%v", err)
	}
}

func main() {
	if len(os.Args) != 2 {
		fail("usage: recovery-shard ROOT")
	}
	root := os.Args[1]
	rel := func(p ...string) string { return filepath.Join(append([]string{root}, p...)...) }
	out := rel("output", "recovery")
	os.MkdirAll(filepath.Join(out, "streams"), 0o755)

	// Receipts: one per seq, not necessarily sorted.
	receipts := map[int]string{}
	f, err := os.Open(rel("recovery", "outbox", "receipts.jsonl"))
	if err != nil {
		fail("%v", err)
	}
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1024*1024), 16*1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var r receipt
		if err := json.Unmarshal([]byte(line), &r); err != nil {
			fail("%v", err)
		}
		if _, dup := receipts[r.Seq]; dup {
			fail("duplicate receipt for seq %d", r.Seq)
		}
		receipts[r.Seq] = r.Status
	}
	f.Close()

	// Batch order.
	bf, err := os.Open(rel("recovery", "outbox", "batches.csv"))
	if err != nil {
		fail("%v", err)
	}
	batches := []int{}
	br := csv.NewReader(bf)
	if _, err := br.Read(); err != nil {
		fail("%v", err)
	}
	for {
		rec, rerr := br.Read()
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			fail("%v", rerr)
		}
		n, cerr := strconv.Atoi(strings.TrimSpace(rec[0]))
		if cerr != nil {
			fail("bad batch seq %q", rec[0])
		}
		batches = append(batches, n)
	}
	bf.Close()

	// Items (the export has no guaranteed row order; sort by seq, position).
	itf, err := os.Open(rel("recovery", "outbox", "items.csv"))
	if err != nil {
		fail("%v", err)
	}
	ir := csv.NewReader(itf)
	head, err := ir.Read()
	if err != nil {
		fail("%v", err)
	}
	col := map[string]int{}
	for i, name := range head {
		col[strings.TrimSpace(name)] = i
	}
	for _, name := range []string{"seq", "position", "id", "sid", "ip", "resp_time", "resp_code", "push_time", "result"} {
		if _, ok := col[name]; !ok {
			fail("items.csv missing column %q", name)
		}
	}
	items := map[int][]itemRow{}
	for {
		rec, rerr := ir.Read()
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			fail("%v", rerr)
		}
		g := func(name string) string { return rec[col[name]] }
		row := itemRow{
			Seq:      int(mustInt(g("seq"))),
			Position: int(mustInt(g("position"))),
			Item: dataobj.ItemStatus{
				Id:       mustInt(g("id")),
				Sid:      mustInt(g("sid")),
				Ip:       g("ip"),
				RespTime: int(mustInt(g("resp_time"))),
				RespCode: g("resp_code"),
				PushTime: mustInt(g("push_time")),
				Result:   mustInt(g("result")),
			},
		}
		items[row.Seq] = append(items[row.Seq], row)
	}
	itf.Close()
	for seq := range items {
		rows := items[seq]
		sort.Slice(rows, func(a, b int) bool { return rows[a].Position < rows[b].Position })
		items[seq] = rows
	}

	// Topology schedule and receiver identities.
	var sched []schedEntry
	if buf, rerr := os.ReadFile(rel("recovery", "topology", "schedule.json")); rerr != nil {
		fail("%v", rerr)
	} else if uerr := json.Unmarshal(buf, &sched); uerr != nil {
		fail("%v", uerr)
	}
	sort.Slice(sched, func(a, b int) bool { return sched[a].FirstSeq < sched[b].FirstSeq })
	var receivers []receiverInfo
	if buf, rerr := os.ReadFile(rel("recovery", "topology", "receivers.json")); rerr != nil {
		fail("%v", rerr)
	} else if uerr := json.Unmarshal(buf, &receivers); uerr != nil {
		fail("%v", uerr)
	}

	// One ring per retained configuration revision, built with the project's
	// actual consistent-hash implementation over physical addresses.
	type ring struct {
		cluster map[string]string
		hash    *websender.ConsistentHashNodeRing
	}
	rings := map[int]*ring{}
	effective := func(seq int) int {
		cur := 0
		for _, e := range sched {
			if seq >= e.FirstSeq {
				cur = e.FirstSeq
			}
		}
		if cur == 0 {
			fail("no schedule entry effective for seq %d", seq)
		}
		return cur
	}
	for _, e := range sched {
		if _, done := rings[e.FirstSeq]; done {
			continue
		}
		cfgPath := filepath.Join(root, filepath.FromSlash(e.Config))
		buf, rerr := os.ReadFile(cfgPath)
		if rerr != nil {
			fail("%v", rerr)
		}
		var cfg webCfg
		if err := yaml.Unmarshal(buf, &cfg); err != nil {
			fail("%s: %v", cfgPath, err)
		}
		if !cfg.Alarm.Enable || len(cfg.Alarm.Cluster) == 0 {
			fail("%s: alarm routing unusable", cfgPath)
		}
		nodes := websendutils.KeysOfMap(cfg.Alarm.Cluster)
		addrs := make([]string, 0, len(nodes))
		for _, node := range nodes {
			addrs = append(addrs, cfg.Alarm.Cluster[node])
		}
		rings[e.FirstSeq] = &ring{cluster: cfg.Alarm.Cluster, hash: websender.NewConsistentHashNodeRing(cfg.Alarm.Replicas, addrs)}
		_ = websendg.Config // config struct retained for reference; only cluster data is used
	}

	byAddress := map[string]string{}
	for _, r := range receivers {
		byAddress[r.Address] = r.Name
	}

	// dispatch.jsonl (every input item) and per-receiver replay streams.
	disp, err := os.Create(filepath.Join(out, "dispatch.jsonl"))
	if err != nil {
		fail("%v", err)
	}
	dw := bufio.NewWriter(disp)
	streams := map[string][]string{}
	for _, r := range receivers {
		streams[r.Name] = []string{}
	}
	counts := map[string]int{}
	for _, seq := range batches {
		status, ok := receipts[seq]
		if !ok {
			fail("no receipt for seq %d", seq)
		}
		counts[status]++
		for _, row := range items[seq] {
			pk := row.Item.PK()
			receiver := interface{}(nil)
			if status == "acked" || status == "reply_lost" {
				r := rings[effective(seq)]
				node, gerr := r.hash.GetNode(pk)
				if gerr != nil {
					fail("ring GetNode(%s): %v", pk, gerr)
				}
				addr, has := r.cluster[node]
				if !has {
					fail("cluster has no address for node %q", node)
				}
				name, known := byAddress[addr]
				if !known {
					fail("seq %d: routed address %s is not a listed receiver", seq, addr)
				}
				receiver = name
				streams[name] = append(streams[name], jsonLine(envelope{
					Seq:   seq,
					Index: row.Position,
					Item:  &row.Item,
				}))
			}
			buf, jerr := json.Marshal(dispatchRow{Seq: seq, Index: row.Position, Receipt: status, Pk: pk, Receiver: receiver})
			if jerr != nil {
				fail("%v", jerr)
			}
			dw.Write(buf)
			dw.WriteByte('\n')
		}
	}
	if err := dw.Flush(); err != nil {
		fail("%v", err)
	}
	disp.Close()

	for name, lines := range streams {
		writeLines(filepath.Join(out, "streams", name+".jsonl"), lines)
	}

	// summary.json (event counts reconciled afterwards from events.jsonl).
	var uncertain []int
	for _, seq := range batches {
		if receipts[seq] == "reply_lost" {
			uncertain = append(uncertain, seq)
		}
	}
	sort.Ints(uncertain)
	type receiverSummary struct {
		Name          string `json:"name"`
		Address       string `json:"address"`
		Items         int    `json:"items"`
		ProblemEvents int    `json:"problem_events"`
		OkEvents      int    `json:"ok_events"`
	}
	sorted := append([]receiverInfo{}, receivers...)
	sort.Slice(sorted, func(a, b int) bool { return sorted[a].Name < sorted[b].Name })
	sumRec := make([]receiverSummary, 0, len(sorted))
	for _, r := range sorted {
		sumRec = append(sumRec, receiverSummary{
			Name:    r.Name,
			Address: r.Address,
			Items:   len(streams[r.Name]),
		})
	}
	summary := map[string]interface{}{
		"receipts": map[string]int{
			"acked":      counts["acked"],
			"not_sent":   counts["not_sent"],
			"reply_lost": counts["reply_lost"],
		},
		"uncertain_sequences": uncertain,
		"receivers":           sumRec,
	}
	buf, _ := json.MarshalIndent(summary, "", "  ")
	if err := os.WriteFile(filepath.Join(out, "summary.json"), append(buf, '\n'), 0o644); err != nil {
		fail("%v", err)
	}
	fmt.Fprintln(os.Stderr, "shard: dispatch and streams written")
}
EOF

# Events reconciler (temporary, in /tmp).
mkdir -p "$WORK/events"
cat > "$WORK/events/main.go" <<'EOF'
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"sort"
)

type Event struct {
	Status      string `json:"status"`
	CurrentStep int    `json:"current_step"`
}

type emission struct {
	Seq      int               `json:"seq"`
	Index    int               `json:"index"`
	Event    *Event            `json:"event"`
	Mail     string            `json:"mail"`
	Sms      string            `json:"sms"`
	WeChat   string            `json:"wechat"`
	Receiver string            `json:"receiver,omitempty"`
	Raw      map[string]json.RawMessage
}

func fail(format string, args ...interface{}) {
	log.Fatalf(format, args...)
}

func readJSON(path string, v interface{}) {
	buf, err := os.ReadFile(path)
	if err != nil {
		fail("%v", err)
	}
	if err := json.Unmarshal(buf, v); err != nil {
		fail("%s: %v", path, err)
	}
}

func main() {
	if len(os.Args) != 2 {
		fail("usage: recovery-events ROOT")
	}
	root := os.Args[1]
	out := filepath.Join(root, "output", "recovery")

	type receiverInfo struct {
		Name    string `json:"name"`
		Address string `json:"address"`
	}
	var receivers []receiverInfo
	readJSON(filepath.Join(root, "recovery", "topology", "receivers.json"), &receivers)

	raw, err := os.Create(filepath.Join(out, "events.jsonl"))
	if err != nil {
		fail("%v", err)
	}
	w := bufio.NewWriter(raw)

	problem := map[string]int{}
	ok := map[string]int{}
	total := 0

	for _, r := range receivers {
		f, err := os.Open(filepath.Join(out, "streams", r.Name+".jsonl"))
		if err != nil {
			fail("%v", err)
		}
		stream := f
		outPath := filepath.Join(os.TempDir(), "urlooker-events-"+r.Name+".jsonl")
		dst, err := os.Create(outPath)
		if err != nil {
			fail("%v", err)
		}
		if _, err := io.Copy(dst, stream); err != nil {
			fail("%v", err)
		}
		dst.Close()
		f.Close()

		em := bufio.NewScanner(io.MultiReader(stringsReader(), nil))
		_ = em
		_ = stream

		ef, err := os.Open(outPath)
		if err != nil {
			fail("%v", err)
		}
		sc := bufio.NewScanner(ef)
		sc.Buffer(make([]byte, 1024*1024), 16*1024*1024)
		for sc.Scan() {
			line := sc.Text()
			if line == "" {
				continue
			}
			var e emission
			if err := json.Unmarshal([]byte(line), &e); err != nil {
				fail("%s: %v", outPath, err)
			}
			if e.Event == nil {
				fail("%s: emission without event", outPath)
			}
			var full map[string]json.RawMessage
			if err := json.Unmarshal([]byte(line), &full); err != nil {
				fail("%v", err)
			}
			full["receiver"] = mustJSON(r.Name)
			buf, err := json.Marshal(full)
			if err != nil {
				fail("%v", err)
			}
			w.Write(buf)
			w.WriteByte('\n')
			total++
			switch e.Event.Status {
			case "PROBLEM":
				problem[r.Name]++
			case "OK":
				ok[r.Name]++
			}
		}
		if err := sc.Err(); err != nil {
			fail("%v", err)
		}
		ef.Close()
	}
	if err := w.Flush(); err != nil {
		fail("%v", err)
	}
	raw.Close()
	fmt.Fprintf(os.Stderr, "events: %d emitted\n", total)

	// summary.json: fill problem/ok counts, keep ordering.
	type receiverSummary struct {
		Name          string `json:"name"`
		Address       string `json:"address"`
		Items         int    `json:"items"`
		ProblemEvents int    `json:"problem_events"`
		OkEvents      int    `json:"ok_events"`
	}
	var summary struct {
		Receipts           map[string]int    `json:"receipts"`
		UncertainSequences []int              `json:"uncertain_sequences"`
		Receivers          []receiverSummary  `json:"receivers"`
	}
	summaryPath := filepath.Join(out, "summary.json")
	readJSON(summaryPath, &summary)
	for i := range summary.Receivers {
		summary.Receivers[i].ProblemEvents = problem[summary.Receivers[i].Name]
		summary.Receivers[i].OkEvents = ok[summary.Receivers[i].Name]
	}
	buf, err := json.MarshalIndent(&summary, "", "  ")
	if err != nil {
		fail("%v", err)
	}
	if err := os.WriteFile(summaryPath, append(buf, '\n'), 0o644); err != nil {
		fail("%v", err)
	}
	_ = sort.Ints
}

func mustJSON(s string) json.RawMessage {
	buf, _ := json.Marshal(s)
	return buf
}
EOF
# Clean up the events adapter (remove placeholder helpers).
cat > "$WORK/events/main.go" <<'EOF'
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"os/exec"
	"path/filepath"
)

type Event struct {
	Status string `json:"status"`
}

type emission struct {
	Seq   int    `json:"seq"`
	Index int    `json:"index"`
	Event *Event `json:"event"`
}

func fail(format string, args ...interface{}) {
	log.Fatalf(format, args...)
}

func readJSON(path string, v interface{}) {
	buf, err := os.ReadFile(path)
	if err != nil {
		fail("%v", err)
	}
	if err := json.Unmarshal(buf, v); err != nil {
		fail("%s: %v", path, err)
	}
}

func mustJSON(s string) json.RawMessage {
	buf, _ := json.Marshal(s)
	return buf
}

func main() {
	if len(os.Args) != 3 {
		fail("usage: recovery-events ROOT REPLAY_BIN")
	}
	root := os.Args[1]
	replayBin := os.Args[2]
	out := filepath.Join(root, "output", "recovery")

	type receiverInfo struct {
		Name    string `json:"name"`
		Address string `json:"address"`
	}
	var receivers []receiverInfo
	readJSON(filepath.Join(root, "recovery", "topology", "receivers.json"), &receivers)

	raw, err := os.Create(filepath.Join(out, "events.jsonl"))
	if err != nil {
		fail("%v", err)
	}
	w := bufio.NewWriter(raw)
	problem := map[string]int{}
	okEvents := map[string]int{}
	total := 0

	for _, r := range receivers {
		streamPath := filepath.Join(out, "streams", r.Name+".jsonl")
		cmd := exec.Command(replayBin, filepath.Join(root, "recovery", "strategies.json"))
		in, err := os.Open(streamPath)
		if err != nil {
			fail("%v", err)
		}
		cmd.Stdin = in
		stdout, err := cmd.StdoutPipe()
		if err != nil {
			fail("%v", err)
		}
		cmd.Stderr = os.Stderr
		if err := cmd.Start(); err != nil {
			fail("%v", err)
		}
		in.Close()

		sc := bufio.NewScanner(stdout)
		sc.Buffer(make([]byte, 1024*1024), 16*1024*1024)
		for sc.Scan() {
			line := sc.Text()
			if line == "" {
				continue
			}
			var e emission
			if err := json.Unmarshal([]byte(line), &e); err != nil {
				fail("%s: %v", r.Name, err)
			}
			if e.Event == nil {
				fail("%s: emission without event", r.Name)
			}
			var full map[string]json.RawMessage
			if err := json.Unmarshal([]byte(line), &full); err != nil {
				fail("%v", err)
			}
			full["receiver"] = mustJSON(r.Name)
			buf, err := json.Marshal(full)
			if err != nil {
				fail("%v", err)
			}
			w.Write(buf)
			w.WriteByte('\n')
			total++
			switch e.Event.Status {
			case "PROBLEM":
				problem[r.Name]++
			case "OK":
				okEvents[r.Name]++
			}
		}
		if err := sc.Err(); err != nil {
			fail("%v", err)
		}
		if err := cmd.Wait(); err != nil {
			fail("%s: replay: %v", r.Name, err)
		}
	}
	if err := w.Flush(); err != nil {
		fail("%v", err)
	}
	raw.Close()
	fmt.Fprintf(os.Stderr, "events: %d emitted\n", total)

	// Reconcile summary.json with the emitted-event counts.
	type receiverSummary struct {
		Name          string `json:"name"`
		Address       string `json:"address"`
		Items         int    `json:"items"`
		ProblemEvents int    `json:"problem_events"`
		OkEvents      int    `json:"ok_events"`
	}
	var summary struct {
		Receipts           map[string]int   `json:"receipts"`
		UncertainSequences []int            `json:"uncertain_sequences"`
		Receivers          []receiverSummary `json:"receivers"`
	}
	summaryPath := filepath.Join(out, "summary.json")
	readJSON(summaryPath, &summary)
	for i := range summary.Receivers {
		summary.Receivers[i].ProblemEvents = problem[summary.Receivers[i].Name]
		summary.Receivers[i].OkEvents = okEvents[summary.Receivers[i].Name]
	}
	buf, err := json.MarshalIndent(&summary, "", "  ")
	if err != nil {
		fail("%v", err)
	}
	if err := os.WriteFile(summaryPath, append(buf, '\n'), 0o644); err != nil {
		fail("%v", err)
	}
	_ = io.Discard
}
EOF

# Build with the vendored dependencies.
export GOFLAGS=-mod=vendor GOTOOLCHAIN=local GOPROXY=off
export GOCACHE="$WORK/cache"
(
  cd "$REPO"
  go build -o "$WORK/bin/replay" ./recovery/tools/replay
  go build -o "$WORK/bin/recovery-shard" ./cmd/recovery-shard
)
mkdir -p "$WORK/eventsmod"
cp "$WORK/events/main.go" "$WORK/eventsmod/main.go"
cat > "$WORK/eventsmod/go.mod" <<'EOF'
module recovery-events

go 1.16
EOF
(
  cd "$WORK/eventsmod"
  go build -o "$WORK/bin/recovery-events" .
)

# 1. Reconcile the outbox and shard into per-receiver streams.
"$WORK/bin/recovery-shard" "$ROOT"

# 2. One continuous replay per physical receiver (history persists across the
#    routing cutover); capture emissions without any notification delivery.
"$WORK/bin/recovery-events" "$ROOT" "$WORK/bin/replay"

echo "artifacts:"
ls -l "$OUT" "$OUT/streams"
</parameter>
</function>
</tool_call>
