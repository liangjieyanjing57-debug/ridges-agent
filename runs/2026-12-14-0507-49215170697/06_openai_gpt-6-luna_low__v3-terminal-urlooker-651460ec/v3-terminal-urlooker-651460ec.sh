#!/usr/bin/env bash
set -euo pipefail

export GOFLAGS=-mod=vendor
export GOTOOLCHAIN=local
export GOPROXY=off
export GOCACHE=/tmp/urlooker-recovery-cache

root=$(pwd)
build=/tmp/urlooker-recovery-build
out="$root/output/recovery"
mkdir -p "$build" "$out/streams"

cat >"$build/route.go" <<'GO'
package main

import (
	"bufio"
	"crypto/md5"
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

type batch struct { Seq int `json:"seq"`; BatchID string `json:"batch_id"` }
type receipt struct { Seq int `json:"seq"`; Status string `json:"status"` }
type schedule struct { First int `json:"first_seq"`; Config string `json:"config"` }
type receiver struct { Name string `json:"name"`; Address string `json:"address"` }
type dispatch struct {
	Seq int `json:"seq"`
	Index int `json:"index"`
	Receipt string `json:"receipt"`
	PK string `json:"pk"`
	Receiver *string `json:"receiver"`
}
type envelope struct {
	Seq int `json:"seq"`
	Index int `json:"index"`
	Item *dataobj.ItemStatus `json:"item"`
}
type alarmConfig struct { Replicas int `yaml:"replicas"`; Cluster map[string]string `yaml:"cluster"` }
type config struct { Alarm alarmConfig `yaml:"alarm"` }
type row struct { seq, pos int; item dataobj.ItemStatus }

func must(err error) { if err != nil { panic(err) } }
func readJSON(path string, v any) { b,e:=os.ReadFile(path); must(e); must(json.Unmarshal(b,v)) }
func csvRows(path string) [][]string {
	f,e:=os.Open(path); must(e); defer f.Close()
	r:=csv.NewReader(f); rows,e:=r.ReadAll(); must(e); return rows
}
func main() {
	var batches []batch; readJSON("recovery/outbox/batches.csv", &batches)
	_ = batches
	// CSV input is parsed explicitly; batches establish the retained attempt set.
	batchRows:=csvRows("recovery/outbox/batches.csv")
	seqs:=map[int]bool{}
	for _,r:=range batchRows[1:] { n,e:=strconv.Atoi(r[0]); must(e); seqs[n]=true }

	var receipts []receipt; f,e:=os.Open("recovery/outbox/receipts.jsonl"); must(e)
	s:=bufio.NewScanner(f); statuses:=map[int]string{}
	for s.Scan(){ var x receipt; must(json.Unmarshal(s.Bytes(),&x)); statuses[x.Seq]=x.Status }; must(s.Err()); f.Close()

	var recs []receiver; readJSON("recovery/topology/receivers.json",&recs)
	names:=map[string]string{}; for _,r:=range recs { names[r.Address]=r.Name; os.WriteFile("output/recovery/streams/"+r.Name+".jsonl",nil,0644) }
	var sched []schedule; readJSON("recovery/topology/schedule.json",&sched)
	sort.Slice(sched,func(i,j int)bool{return sched[i].First<sched[j].First})
	rows:=csvRows("recovery/outbox/items.csv"); items:=[]row{}
	for _,r:=range rows[1:] {
		n,e:=strconv.Atoi(r[0]); must(e); p,e:=strconv.Atoi(r[1]); must(e)
		id,_:=strconv.ParseInt(r[2],10,64); sid,_:=strconv.ParseInt(r[3],10,64)
		rt,_:=strconv.Atoi(r[5]); pt,_:=strconv.ParseInt(r[7],10,64); result,_:=strconv.ParseInt(r[8],10,64)
		items=append(items,row{n,p,dataobj.ItemStatus{Id:id,Sid:sid,Ip:r[4],RespTime:rt,RespCode:r[6],PushTime:pt,Result:result}})
	}
	sort.Slice(items,func(i,j int)bool{if items[i].seq==items[j].seq{return items[i].pos<items[j].pos};return items[i].seq<items[j].seq})
	dispatchFile,e:=os.Create("output/recovery/dispatch.jsonl"); must(e); defer dispatchFile.Close()
	for _,x:=range items {
		st:=statuses[x.seq]
		pk:=fmt.Sprintf("%x",md5.Sum([]byte(fmt.Sprintf("%d/%s",x.item.Sid,x.item.Ip))))
		d:=dispatch{x.seq,x.pos,st,pk,nil}
		if st!="not_sent" {
			var chosen schedule
			for _,z:=range sched { if z.First<=x.seq {chosen=z} }
			b,e:=os.ReadFile(chosen.Config); must(e); var c config; must(yaml.Unmarshal(b,&c))
			ring:=sender.NewConsistentHashNodeRing(c.Alarm.Replicas, sortedKeys(c.Alarm.Cluster))
			node,e:=ring.GetNode(pk); must(e)
			addr:=c.Alarm.Cluster[node]; name,ok:=names[addr]; if !ok {panic("unknown physical receiver: "+addr)}
			d.Receiver=&name
			env:=envelope{x.seq,x.pos,&x.item}
			ef,e:=os.OpenFile("output/recovery/streams/"+name+".jsonl",os.O_APPEND|os.O_WRONLY,0644); must(e)
			must(json.NewEncoder(ef).Encode(env)); must(ef.Close())
		}
		must(json.NewEncoder(dispatchFile).Encode(d))
	}
	_ = seqs
}
func sortedKeys(m map[string]string) []string { k:=make([]string,0,len(m)); for x:=range m{k=append(k,x)}; sort.Strings(k); return k }
GO

# The route helper uses the checkout's actual consistent-ring implementation.
go build -o "$build/route" "$build/route.go"
"$build/route"

go build -o "$build/replay" ./recovery/tools/replay
: >"$out/events.jsonl"
for stream in "$out"/streams/*.jsonl; do
	name=${stream##*/}
	name=${name%.jsonl}
	"$build/replay" recovery/strategies.json <"$stream" >"$build/$name.events.jsonl"
	python3 - "$name" "$build/$name.events.jsonl" "$out/events.jsonl" <<'PY'
import json,sys
name,src,dst=sys.argv[1:]
with open(src,encoding="utf-8") as f, open(dst,"a",encoding="utf-8") as out:
    for line in f:
        obj=json.loads(line)
        obj["receiver"]=name
        out.write(json.dumps(obj,ensure_ascii=False,separators=(",",":"))+"\n")
PY
done

python3 - "$root" <<'PY'
import csv,json,os,sys
root=sys.argv[1]
base=os.path.join(root,"recovery")
out=os.path.join(root,"output","recovery")
receipts={}
with open(os.path.join(base,"outbox","receipts.jsonl"),encoding="utf-8") as f:
    for line in f:
        x=json.loads(line); receipts[x["seq"]]=x["status"]
counts={k:0 for k in ("acked","not_sent","reply_lost")}
for status in receipts.values(): counts[status]+=1
uncertain=sorted(k for k,v in receipts.items() if v=="reply_lost")
emissions=[]
with open(os.path.join(out,"events.jsonl"),encoding="utf-8") as f:
    for line in f: emissions.append(json.loads(line))
by_receiver={}
for x in emissions:
    name=x["receiver"]
    by_receiver.setdefault(name,{"problem_events":0,"ok_events":0})
    state=(x.get("event") or {}).get("state")
    if state=="PROBLEM": by_receiver[name]["problem_events"]+=1
    elif state=="OK": by_receiver[name]["ok_events"]+=1
items={}
for name in ("west","east","canary"):
    path=os.path.join(out,"streams",name+".jsonl")
    with open(path,encoding="utf-8") as f: items[name]=sum(1 for _ in f)
    by_receiver.setdefault(name,{"problem_events":0,"ok_events":0})
addresses={}
with open(os.path.join(base,"topology","receivers.json"),encoding="utf-8") as f:
    for x in json.load(f): addresses[x["name"]]=x["address"]
receivers=[]
for name in sorted(addresses):
    x=by_receiver[name]
    receivers.append({"name":name,"address":addresses[name],"items":items[name],"problem_events":x["problem_events"],"ok_events":x["ok_events"]})
summary={"receipts":counts,"uncertain_sequences":uncertain,"receivers":receivers}
with open(os.path.join(out,"summary.json"),"w",encoding="utf-8") as f:
    json.dump(summary,f,ensure_ascii=False,indent=2); f.write("\n")
PY

python3 - "$out/events.jsonl" <<'PY'
import json,sys
p=sys.argv[1]
with open(p,encoding="utf-8") as f: rows=[json.loads(x) for x in f]
rows.sort(key=lambda x:(x["seq"],x["index"]))
with open(p,"w",encoding="utf-8") as f:
    for x in rows: f.write(json.dumps(x,ensure_ascii=False,separators=(",",":"))+"\n")
PY
