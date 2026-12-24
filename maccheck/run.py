"""Mac側の入口。公式の署名役(carbon_miner_signer)と公式の提出プログラム(submit_v3_mainnet.py)を順番に動かすだけです。この入口は鍵ファイルを開きません（開くのは公式の署名役だけです）。"""
import datetime,json,os,signal,socket,stat,subprocess,sys,time
from pathlib import Path
D=Path.home()/"carbon116"; CODE=D/"code"; PY=sys.executable; LOG=D/"log"; SOCK=D/"s.sock"; KEY=Path.home()/".bittensor/wallets/miner/hotkeys/carbon"
T=json.loads((D/"targets.json").read_text())                                                                             # 名前: [部門, 版, 受付の住所]
ENV={**os.environ,"PYTHONPATH":str(CODE),"PYTHONDONTWRITEBYTECODE":"1","PYTHONWARNINGS":"ignore","PYTHONUNBUFFERED":"1","CARBON_CHAIN_NETWORK":"finney"}
def stop(m): print("\n止めました:",m); sys.exit(1)
def address():
    try: i=KEY.lstat()
    except OSError: stop(f"ホットキー carbon のファイルが見つかりません（{KEY}）")
    if not stat.S_ISREG(i.st_mode) or i.st_uid!=os.getuid(): stop("ホットキー carbon のファイルが普通のファイルではありません")
    if i.st_mode&0o077: os.chmod(KEY,0o600); print("ホットキー carbon のファイルを、自分だけが読めるようにしました（中身は変えていません）")
    return (D/"address").read_text().strip()                                                                        # 鍵が違えば、公式の署名役が --expect で止めます
def tee(f,line): sys.stdout.write(line); sys.stdout.flush(); f.write(line); f.flush()
def run(n,send):
    c,v,_=T[n]; a=address(); LOG.mkdir(mode=0o700,exist_ok=True); path=LOG/f"{n}-{'send' if send else 'check'}-{datetime.datetime.now():%m%d-%H%M%S}.log"
    fee=["--enable-fee-burns","finney","--max-single-fee-tao","0.013","--max-daily-fee-tao","0.05"] if send else []
    with open(path,"w") as f:
        if SOCK.exists() or SOCK.is_symlink():
            p=socket.socket(socket.AF_UNIX); p.settimeout(3)
            try: p.connect(str(SOCK)); stop("別の画面で動いています。そちらが終わってから、もう一度実行してください")
            except OSError: SOCK.unlink()
            finally: p.close()
        sl=open(str(path)+".signer","w"); s=subprocess.Popen([PY,"-B","-m","carbon_miner_signer","--wallet","miner","--hotkey","carbon","--expect",a,"--socket",str(SOCK)]+fee,env=ENV,cwd=CODE,stdout=sl,stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                if SOCK.exists() or s.poll() is not None: break
                time.sleep(.5)
            if not SOCK.exists(): tee(f,"署名役が動きません:\n"+open(str(path)+".signer").read()[-1500:]+"\n"); return 1
            tee(f,f"署名役が動きました。{'提出します' if send else '確認だけします（お金は動きません）'}: {c} {v}\n")
            cmd=[PY,"-B",str(CODE/"scripts/submit_v3_mainnet.py"),"--hotkey",a,"--signer-socket",str(SOCK),"--challenge",c,"--version",v,"--envelope-dir",str(D/"recipes"/n),"--state-dir",str(D/"state")]
            q=subprocess.Popen(cmd+(["--rail","tao","--wait-seconds","7200"] if send else ["--preflight-only"]),env=ENV,cwd=CODE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            try:
                for line in q.stdout: tee(f,line)
                r=q.wait()
            except KeyboardInterrupt:
                q.send_signal(signal.SIGINT); r=q.wait(); tee(f,"\nCtrl+C で止めました\n")
            tee(f,f"終了コード {r}"+("（3 は「まだモデルを置いていない」という意味で、確認では正常です）" if r==3 and not send else "")+"\n=== おわり\n"); return 0 if r in (0,3) else r
        finally:
            s.terminate()
            try: s.wait(10)
            except subprocess.TimeoutExpired: s.kill()
            sl.close()
def main():
    a=sys.argv[1:]; cmd=a[0] if a else ""; n=a[1] if len(a)>1 else next(iter(T))
    if n not in T: stop("名前は "+" か ".join(T)+" です")
    if cmd=="key": print("ホットキー carbon のファイルがあります。使うアドレス:",address()); return 0
    if cmd=="terms": return subprocess.call([PY,"-B","-m","carbon.development_session.submission_terms","--door",T[n][2]],env=ENV,cwd=CODE)
    if cmd=="check": return run(n,False)
    if cmd=="send":
        print(f"{n}（{T[n][0]} {T[n][1]}）を1回提出します。手数料 0.0125 TAO が、ホットキー carbon の残高から燃やされ、戻りません。")
        try: ok=input("提出するなら yes と入力: ").strip()=="yes"
        except EOFError: ok=False
        if not ok: print("やめました。お金は動いていません。"); return 0
        print("結果まで数分〜1時間ほどです。この画面を閉じず、Macのふたも閉じないでください。"); return run(n,True)
    if cmd=="log":
        g=sorted(LOG.glob("*.log"),key=lambda p:p.stat().st_mtime) if LOG.is_dir() else []
        if not g: print("まだ記録がありません"); return 0
        print(g[-1].name); print(g[-1].read_text()[-6000:]); return 0
    k=next(iter(T)); print(f"使い方: bash ~/carbon116/carbon terms | check {k} | send {k} | log"); return 1
if __name__=="__main__": sys.exit(main())
