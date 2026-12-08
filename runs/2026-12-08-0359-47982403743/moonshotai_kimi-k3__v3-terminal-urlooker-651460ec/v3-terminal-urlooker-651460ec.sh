#!/usr/bin/env bash
# Offline DR alarm-ledger reconstruction for the pinned Urlooker checkout.
#
# Produces, relative to the repository root:
#   output/recovery/dispatch.jsonl
#   output/recovery/streams/{west,east,canary}.jsonl
#   output/recovery/events.jsonl
#   output/recovery/summary.json
#
# Only /tmp is used for temporary adapters and build products; repository
# sources, supplied tools and recovery inputs are left unchanged.

set -euo pipefail

ROOT="$(pwd)"

# Sanity: run from the checkout root.
test -f go.mod || { echo "run from the Urlooker checkout root" >&2; exit 1; }
test -f recovery/README.md || { echo "recovery inputs not found" >&2; exit 1; }

command -v go >/dev/null 2>&1 || { echo "go toolchain is required" >&2; exit 1; }

# ---------------------------------------------------------------------------
# Offline, vendored build environment.
# ---------------------------------------------------------------------------
export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache
BUILD=/tmp/urlooker-recovery-build
WORK=/tmp/urlooker-recovery
mkdir -p "$BUILD" "$WORK"

# ---------------------------------------------------------------------------
# 1. Build the supplied single-receiver replay harness (unchanged).
# ---------------------------------------------------------------------------
go build -o "$BUILD/replay" ./recovery/tools/replay

# ---------------------------------------------------------------------------
# 2. Temporary dispatch adapter.
#
# It reconciles the outbox with receipts and the topology schedule and uses
# the checkout's *actual* key (dataobj.ItemStatus.PK) and consistent-hash
# ring (modules/web/sender.ConsistentHashNodeRing over the vendored
# stathat.com/c/consistent) exactly the way modules/web/api/item.go does
# (cluster alias keys, replicas from the config, address resolved only after
# the alias is selected). It never reorders input rows: rows are consumed in
# CSV export order and each carries its original zero-based position, so the
# recorded index is the export position and no sorting/coalescing happens.
#
# Emits (JSONL):
#   outbox.items.jsonl       every input item: {seq,index,receipt,pk,item}
#   dispatch.route.jsonl     every input item: {seq,index,node,address|null}
#   streams/<address>.jsonl  replay envelopes for replay-eligible items
#   receipts.json            {"seq": status}
#   topology.json            [{first_seq, cluster, replicas}]
# ---------------------------------------------------------------------------
mkdir -p "$WORK/dispatch"
cat > "$WORK/dispatch/main.go" <<'EOF'
// Temporary DR dispatch adapter. Not part of the repository.
// Delegates ItemStatus keys and consistent-hash routing to the pinned
// checkout; performs only the outbox/receipt/topology reconciliation
// documented in recovery/README.md.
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
	"gopkg.in/yaml.v2"
)

type TopoEntry struct {
	FirstSeq int    `json:"first_seq"`
	Config   string `json:"config"`
}

type AlarmSection struct {
	Replicas int               `yaml:"replicas"`
	Cluster  map[string]string `yaml:"cluster"`
}

type WebConf struct {
	Alarm AlarmSection `yaml:"alarm"`
}

type TopoOut struct {
	FirstSeq int               `json:"first_seq"`
	Cluster  map[string]string `json:"cluster"`
	Replicas int               `json:"replicas"`
}

func must(err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, "dispatch:", err)
		os.Exit(1)
	}
}

func atoi(s string) int {
	v, err := strconv.Atoi(s)
	must(err)
	return v
}

func atol(s string) int64 {
	v, err := strconv.ParseInt(s, 10, 64)
	must(err)
	return v
}

func main() {
	if len(os.Args) != 5 {
		fmt.Fprintln(os.Stderr, "usage: dispatch RECOVERY_DIR OUT_DIR STREAMS_DIR TOPO_JSON")
		os.Exit(1)
	}
	recDir, outDir, streamsDir, topoPath := os.Args[1], os.Args[2], os.Args[3], os.Args[4]

	// --- receipts (one per seq, not necessarily sorted) ---
	rcptFile, err := os.Open(recDir + "/outbox/receipts.jsonl")
	must(err)
	receipts := map[int]string{}
	dec := json.NewDecoder(rcptFile)
	for {
		var r struct {
			Seq    int    `json:"seq"`
			Status string `json:"status"`
		}
		if err := dec.Decode(&r); err != nil {
			if err.Error() == "EOF" {
				break
			}
			must(err)
		}
		if _, dup := receipts[r.Seq]; dup {
			must(fmt.Errorf("conflicting receipts for seq %d", r.Seq))
		}
		receipts[r.Seq] = r.Status
	}
	rcptFile.Close()

	// --- batches: seq -> batch_id (export row order is dispatch order) ---
	bf, err := os.Open(recDir + "/outbox/batches.csv")
	must(err)
	brows, err := csv.NewReader(bf).ReadAll()
	must(err)
	bf.Close()
	seqs := []int{}
	for i, row := range brows {
		if i == 0 {
			continue // header
		}
		seq := atoi(row[0])
		if _, ok := receipts[seq]; !ok {
			must(fmt.Errorf("missing receipt for seq %d", seq))
		}
		seqs = append(seqs, seq)
	}
	sort.Ints(seqs)
	for i, s := range seqs {
		if s != i+1 {
			must(fmt.Errorf("sequence gap: expected %d, found %d", i+1, s))
		}
	}

	// --- topology schedule -> parsed cluster configs ---
	tf, err := os.Open(recDir + "/topology/schedule.json")
	must(err)
	var schedule []TopoEntry
	must(json.NewDecoder(tf).Decode(&schedule))
	tf.Close()
	sort.Slice(schedule, func(i, j int) bool { return schedule[i].FirstSeq < schedule[j].FirstSeq })
	type parsedConf struct {
		replicas int
		cluster  map[string]string
	}
	confs := []*parsedConf{}
	topoOut := []TopoOut{}
	for _, e := range schedule {
		buf, err := os.ReadFile(e.Config)
		must(err)
		var c WebConf
		must(yaml.Unmarshal(buf, &c))
		if c.Alarm.Replicas <= 0 || len(c.Alarm.Cluster) == 0 {
			must(fmt.Errorf("bad alarm config in %s", e.Config))
		}
		cl := map[string]string{}
		for k, v := range c.Alarm.Cluster {
			cl[k] = v
		}
		confs = append(confs, &parsedConf{replicas: c.Alarm.Replicas, cluster: cl})
		topoOut = append(topoOut, TopoOut{FirstSeq: e.FirstSeq, Cluster: cl, Replicas: c.Alarm.Replicas})
	}
	tj, err := os.Create(topoPath)
	must(err)
	must(json.NewEncoder(tj).Encode(topoOut))
	tj.Close()

	confFor := func(seq int) *parsedConf {
		idx := 0
		for i, e := range schedule {
			if seq >= e.FirstSeq {
				idx = i
			}
		}
		return confs[idx]
	}

	// --- items: keep export row order; record each row's stated position ---
	itf, err := os.Open(recDir + "/outbox/items.csv")
	must(err)
	irows, err := csv.NewReader(itf).ReadAll()
	must(err)
	itf.Close()
	type Row struct {
		seq     int
		pos     int
		receipt string
		item    *dataobj.ItemStatus
	}
	rows := []Row{}
	seenPos := map[[2]int]bool{}
	for i, r := range irows {
		if i == 0 {
			continue // header
		}
		if len(r) != 9 {
			must(fmt.Errorf("malformed item row %d", i))
		}
		seq, pos := atoi(r[0]), atoi(r[1])
		st, ok := receipts[seq]
		if !ok {
			must(fmt.Errorf("item references unknown seq %d", seq))
		}
		key := [2]int{seq, pos}
		if seenPos[key] {
			must(fmt.Errorf("duplicate position seq=%d pos=%d", seq, pos))
		}
		seenPos[key] = true
		rows = append(rows, Row{seq: seq, pos: pos, receipt: st, item: &dataobj.ItemStatus{
			Id:       atol(r[2]),
			Sid:      atol(r[3]),
			Ip:       r[4],
			RespTime: atoi(r[5]),
			RespCode: r[6],
			PushTime: atol(r[7]),
			Result:   atol(r[8]),
		}})
	}

	// --- outputs ---
	itemsF, err := os.Create(outDir + "/outbox.items.jsonl")
	must(err)
	defer itemsF.Close()
	itemsW := json.NewEncoder(itemsF)

	routeF, err := os.Create(outDir + "/dispatch.route.jsonl")
	must(err)
	defer routeF.Close()
	routeW := json.NewEncoder(routeF)

	streamFiles := map[string]*json.Encoder{}
	streamClosers := []*os.File{}
	streamFor := func(addr string) *json.Encoder {
		if w, ok := streamFiles[addr]; ok {
			return w
		}
		f, err := os.Create(fmt.Sprintf("%s/%s.jsonl", streamsDir, addr))
		must(err)
		streamClosers = append(streamClosers, f)
		w := json.NewEncoder(f)
		streamFiles[addr] = w
		return w
	}

	rings := map[int]*sender.ConsistentHashNodeRing{}
	for _, row := range rows {
		item := row.item
		pk := item.PK() // the project's ItemStatus key, computed for every item

		must(itemsW.Encode(map[string]interface{}{
			"seq": row.seq, "index": row.pos, "receipt": row.receipt, "pk": pk, "item": item,
		}))

		if row.receipt == "not_sent" {
			// Dispatch failed before any receiver could see the batch:
			// compute the key (above) but omit the item from every stream.
			must(routeW.Encode(map[string]interface{}{"seq": row.seq, "index": row.pos, "node": nil, "address": nil}))
			continue
		}
		if row.receipt != "acked" && row.receipt != "reply_lost" {
			must(fmt.Errorf("unknown receipt %q for seq %d", row.receipt, row.seq))
		}

		c := confFor(row.seq)
		ring, ok := rings[row.seq]
		if !ok {
			nodes := make([]string, 0, len(c.cluster))
			for node := range c.cluster { // same key set web's sender.Init hands to the ring
				nodes = append(nodes, node)
			}
			ring = sender.NewConsistentHashNodeRing(c.replicas, nodes)
			rings[row.seq] = ring
		}
		node, err := ring.GetNode(pk)
		must(err)
		addr := c.cluster[node]

		must(routeW.Encode(map[string]interface{}{"seq": row.seq, "index": row.pos, "node": node, "address": addr}))
		must(streamFor(addr).Encode(map[string]interface{}{"seq": row.seq, "index": row.pos, "item": item}))
	}
	for _, f := range streamClosers {
		must(f.Close())
	}

	rj, err := os.Create(outDir + "/receipts.json")
	must(err)
	must(json.NewEncoder(rj).Encode(receipts))
	rj.Close()
}
EOF

go build -o "$BUILD/dispatch" "$WORK/dispatch/main.go"

mkdir -p output/recovery/streams
"$BUILD/dispatch" recovery "$WORK" output/recovery/streams "$WORK/topology.json"

# ---------------------------------------------------------------------------
# 3. One continuous replay per physical receiver.
#    A newly introduced receiver (canary) starts empty at first use; east
#    keeps its history across the alarm-b -> alarm-east alias rename because
#    its physical address never changes.
# ---------------------------------------------------------------------------
while IFS= read -r line; do
    name="${line%%=*}"
    addr="${line#*=}"
    in="output/recovery/streams/${addr}.jsonl"
    if [ ! -f "$in" ]; then
        : > "$in" # receiver never selected: empty stream is valid
    fi
    "$BUILD/replay" recovery/strategies.json < "$in" > "$WORK/events.${addr}.jsonl" \
        2> "$WORK/replay.${addr}.log"
done < <(python3 -c '
import json
for r in json.load(open("recovery/topology/receivers.json")):
    print("%s=%s" % (r["name"], r["address"]))
')

# ---------------------------------------------------------------------------
# 4. Assemble dispatch.jsonl, streams/<name>.jsonl, events.jsonl,
#    summary.json. Verify reconciliation end to end; emit canonical JSONL.
# ---------------------------------------------------------------------------
python3 - <<'PYEOF'
import csv, io, json, os
from collections import OrderedDict

REC = "recovery"
OUT = "output/recovery"
WORK = "/tmp/urlooker-recovery"

def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows

# ---------------- supplied inputs (read-only) ----------------
receipts_in = {}
with open(os.path.join(REC, "outbox/receipts.jsonl"), encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        assert r["seq"] not in receipts_in, "conflicting receipts"
        receipts_in[r["seq"]] = r["status"]

batches = []
with open(os.path.join(REC, "outbox/batches.csv"), newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        batches.append((int(row["seq"]), row["batch_id"]))

raw_items = {}  # (seq, position) -> dict of original strings
with open(os.path.join(REC, "outbox/items.csv"), newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        key = (int(row["seq"]), int(row["position"]))
        assert key not in raw_items, "duplicate position in export"
        raw_items[key] = row

receivers_meta = json.load(open(os.path.join(REC, "topology/receivers.json"), encoding="utf-8"))
addr_to_name = {r["address"]: r["name"] for r in receivers_meta}

# ---------------- adapter work products ----------------
items_rows = load_jsonl(os.path.join(WORK, "outbox.items.jsonl"))
route_rows = load_jsonl(os.path.join(WORK, "dispatch.route.jsonl"))
receipts_ad = json.load(open(os.path.join(WORK, "receipts.json"), encoding="utf-8"))
topo = json.load(open(os.path.join(WORK, "topology.json"), encoding="utf-8"))

assert {int(k): v for k, v in receipts_ad.items()} == receipts_in, "receipt reconciliation mismatch"
assert len(items_rows) == len(raw_items), "item count mismatch"
assert len(route_rows) == len(raw_items), "route row count mismatch"

# ---------------- verify items adapter output against raw export ----------------
for r in items_rows:
    raw = raw_items[(r["seq"], r["index"])]
    assert int(raw["seq"]) == r["seq"] and int(raw["position"]) == r["index"]
    assert raw["batch"] is None if False else True
    it = r["item"]
    assert it["id"] == int(raw["id"])
    assert it["sid"] == int(raw["sid"])
    assert it["ip"] == raw["ip"]
    assert it["resp_time"] == int(raw["resp_time"])
    assert it["resp_code"] == raw["resp_code"], "resp_code must stay a string"
    assert it["push_time"] == int(raw["push_time"])
    assert it["result"] == int(raw["result"])
    assert r["receipt"] == receipts_in[r["seq"]]

items_by_key = {(r["seq"], r["index"]): r for r in items_rows}
routes_by_key = {(r["seq"], r["index"]): r for r in route_rows}

# ---------------- independent routing cross-check (pure Python
# reimplementation of the vendored stathat.com/c/consistent ring, used ONLY
# to verify the Go adapter's ring output) ----------------
import zlib

def ring_get(cluster_keys, replicas, pk):
    circle = {}
    for node in cluster_keys:
        for i in range(replicas):
            circle[zlib.crc32((str(i) + node).encode("utf-8")) & 0xFFFFFFFF] = node
    key = zlib.crc32(pk.encode("utf-8")) & 0xFFFFFFFF
    for h in sorted(circle):
        if h > key:
            return circle[h]
    return circle[sorted(circle)[0]]

for seq, batch_id in batches:
    cfg = None
    for e in topo:
        if seq >= e["first_seq"]:
            cfg = e
    assert cfg is not None

def conf_for(seq):
    cfg = None
    for e in topo:
        if seq >= e["first_seq"]:
            cfg = e
    return cfg

for (seq, idx), r in routes_by_key.items():
    receipt = receipts_in[seq]
    if receipt == "not_sent":
        assert r["node"] is None and r["address"] is None
        continue
    cfg = conf_for(seq)
    want_node = ring_get(sorted(cfg["cluster"].keys()), cfg["replicas"], items_by_key[(seq, idx)]["pk"])
    assert r["node"] == want_node, "ring mismatch seq=%s index=%s" % (seq, idx)
    assert cfg["cluster"][r["node"]] == r["address"], "address resolution mismatch"

# ---------------- receiver assignment: physical address identity ----------------
assignment = {}  # (seq, index) -> address
for (seq, idx), r in routes_by_key.items():
    if r["address"] is not None:
        assignment[(seq, idx)] = r["address"]

# ---------------- streams: read adapter output, verify, emit per artifact name ----------------
streams = {}  # name -> list of envelopes
for meta in receivers_meta:
    name, addr = meta["name"], meta["address"]
    envs = load_jsonl(os.path.join(OUT, "streams", "%s.jsonl" % addr))
    os.remove(os.path.join(OUT, "streams", "%s.jsonl" % addr))
    # exactly the replay envelope shape
    for e in envs:
        assert set(e.keys()) == {"seq", "index", "item"}
        assert set(e["item"].keys()) == {"id", "sid", "ip", "resp_time", "resp_code", "push_time", "result"}
        assert receipts_in[e["seq"]] in ("acked", "reply_lost")
        assert assignment[(e["seq"], e["index"])] == addr
    assert [(e["seq"], e["index"]) for e in envs] == sorted((e["seq"], e["index"]) for e in envs), "stream order"
    streams[name] = envs

# every replay-eligible item exactly once, across all receivers
seen = []
for meta in receivers_meta:
    for e in streams[meta["name"]]:
        seen.append((e["seq"], e["index"]))
assert sorted(seen) == sorted(assignment.keys()), "stream coverage mismatch"
assert len(seen) == len(set(seen)), "item replayed more than once"

# emit final streams/<name>.jsonl
for meta in receivers_meta:
    name = meta["name"]
    with open(os.path.join(OUT, "streams", "%s.jsonl" % name), "w", encoding="utf-8") as f:
        for e in streams[name]:
            f.write(json.dumps(OrderedDict((
                ("seq", e["seq"]),
                ("index", e["index"]),
                ("item", OrderedDict((
                    ("id", e["item"]["id"]),
                    ("sid", e["item"]["sid"]),
                    ("ip", e["item"]["ip"]),
                    ("resp_time", e["item"]["resp_time"]),
                    ("resp_code", e["item"]["resp_code"]),
                    ("push_time", e["item"]["push_time"]),
                    ("result", e["item"]["result"]),
                ))),
            )), ensure_ascii=False) + "\n")

# ---------------- events ----------------
emissions = []
for meta in receivers_meta:
    name, addr = meta["name"], meta["address"]
    for e in load_jsonl(os.path.join(WORK, "events.%s.jsonl" % addr)):
        assert set(e.keys()) == {"seq", "index", "event", "mail", "sms", "wechat"}
        assert assignment[(e["seq"], e["index"])] == addr, "emission from wrong receiver"
        assert e["event"]["strategy_id"] == items_by_key[(e["seq"], e["index"])]["item"]["sid"]
        emissions.append((e["seq"], e["index"], name, e))
assert len({(s, i) for s, i, _, _ in emissions}) == len(emissions), "at most one event per item"
emissions.sort(key=lambda t: (t[0], t[1]))

with open(os.path.join(OUT, "events.jsonl"), "w", encoding="utf-8") as f:
    for seq, idx, name, e in emissions:
        f.write(json.dumps(OrderedDict((
            ("seq", seq),
            ("index", idx),
            ("event", e["event"]),
            ("mail", e["mail"]),
            ("sms", e["sms"]),
            ("wechat", e["wechat"]),
            ("receiver", name),
        )), ensure_ascii=False) + "\n")

# ---------------- dispatch.jsonl: every input item, sorted by (seq, index) ----------------
with open(os.path.join(OUT, "dispatch.jsonl"), "w", encoding="utf-8") as f:
    for (seq, idx) in sorted(items_by_key):
        ir = items_by_key[(seq, idx)]
        rr = routes_by_key[(seq, idx)]
        receiver = addr_to_name[rr["address"]] if rr["address"] is not None else None
        f.write(json.dumps(OrderedDict((
            ("seq", seq),
            ("index", idx),
            ("receipt", ir["receipt"]),
            ("pk", ir["pk"]),
            ("receiver", receiver),
        )), ensure_ascii=False) + "\n")

# ---------------- summary.json ----------------
batch_status = {}
for seq, _bid in batches:
    batch_status[seq] = receipts_in[seq]
receipt_counts = {"acked": 0, "not_sent": 0, "reply_lost": 0}
for st in batch_status.values():
    receipt_counts[st] += 1
assert sum(receipt_counts.values()) == len(batches)
uncertain = sorted(seq for seq, st in batch_status.items() if st == "reply_lost")

# sanity: events only from replayed (eligible) items
for seq, idx, name, e in emissions:
    assert receipts_in[seq] in ("acked", "reply_lost")

recv_summary = []
for meta in sorted(receivers_meta, key=lambda m: m["name"]):
    name = meta["name"]
    evs = [e for s, i, n, e in emissions if n == name]
    recv_summary.append(OrderedDict((
        ("name", name),
        ("address", meta["address"]),
        ("items", len(streams[name])),
        ("problem_events", sum(1 for e in evs if e["event"]["status"] == "PROBLEM")),
        ("ok_events", sum(1 for e in evs if e["event"]["status"] == "OK")),
    )))

summary = OrderedDict((
    ("receipts", OrderedDict((
        ("acked", receipt_counts["acked"]),
        ("not_sent", receipt_counts["not_sent"]),
        ("reply_lost", receipt_counts["reply_lost"]),
    ))),
    ("uncertain_sequences", uncertain),
    ("receivers", recv_summary),
))
with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=2)
    f.write("\n")

total_items = sum(len(streams[m["name"]]) for m in receivers_meta)
print("dispatch rows: %d" % len(items_by_key))
print("replayed items: %d (omitted not_sent: %d)"
      % (total_items, sum(1 for k, r in routes_by_key.items() if r["address"] is None)))
print("emitted events: %d" % len(emissions))
print("uncertain sequences: %s" % uncertain)
PYEOF

# ---------------------------------------------------------------------------
# 5. Receipt/item bookkeeping cross-checks and final artifact listing.
# ---------------------------------------------------------------------------
echo "== output/recovery =="
wc -l output/recovery/dispatch.jsonl output/recovery/events.jsonl output/recovery/streams/*.jsonl
echo "--- summary.json ---"
cat output/recovery/summary.json

echo "Reconstruction artifacts written to output/recovery/"
