"""stand-in for the last step, local only: reaches the signer over its socket, has one request signed and checks it; nothing is sent"""
import argparse,sys,time
sys.path.insert(0,__file__.rsplit("/scripts/",1)[0])
from carbon.chain.auth import BittensorMessageSigner
from carbon.chain.external_signer import connect_signer
p=argparse.ArgumentParser(); [p.add_argument(x) for x in ("--hotkey","--signer-socket","--challenge","--version","--envelope-dir","--state-dir","--rail","--wait-seconds")]; p.add_argument("--preflight-only",action="store_true"); a=p.parse_args()
s=connect_signer(a.hotkey,socket_path=a.signer_socket); h=BittensorMessageSigner(s).sign(b"{}",receiver="5DDLUnX2yicKLC1T5PN7bkwgU51buJt93XQFV1giqhDsGUTk",nonce_ns=time.time_ns()); print("signed and checked, headers:",sorted(h)); time.sleep(2); sys.exit(3 if a.preflight_only else 0)
