import hashlib,os,sys
root,listing=sys.argv[1:3]; want={}
for line in open(listing):
    h,n=line.rstrip("\n").split("  ",1); want[n]=h
bad=[]
for n,h in want.items():
    try: ok=hashlib.sha256(open(os.path.join(root,n),"rb").read()).hexdigest()==h
    except OSError: ok=False
    if not ok: bad.append(n)
have={os.path.relpath(os.path.join(d,f),root) for d,_,fs in os.walk(root) for f in fs if f!=".DS_Store" and not f.endswith(".pyc")}
extra=sorted(have-set(want))
print(f"ファイル {len(want)} 個のうち、正しいもの {len(want)-len(bad)} 個"+(f"、違うもの {bad[:3]}" if bad else "")+(f"、余分なもの {extra[:3]}" if extra else "")); sys.exit(1 if bad or extra else 0)
