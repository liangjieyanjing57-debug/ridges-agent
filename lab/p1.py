"""Public web pages only: what two project sites show to any visitor (robots.txt is read first and obeyed)."""
import re, sys, json, urllib.request, urllib.robotparser, time
UA = "Mozilla/5.0 (compatible; daily-watch research)"
def get(u, n=3):
    for k in range(n):
        try:
            r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=40); return r.status, r.headers.get("content-type"), r.read().decode("utf-8", "replace")
        except Exception as e: err = repr(e)[:160]; time.sleep(2)
    return None, None, err
def ok(base, u):
    s, c, t = get(base + "/robots.txt")
    if s is None: return True
    rp = urllib.robotparser.RobotFileParser(); rp.parse(t.splitlines()); a = rp.can_fetch(UA, u) and rp.can_fetch("ClaudeBot", u) and rp.can_fetch("*", u)
    return a
for base, paths in (("https://swarm124.com", ["/sitemap.xml", "/benchmark", "/"]), ("https://elobrowser.com", ["/", "/subnet", "/submit/", "/sitemap.xml"])):
    s, c, t = get(base + "/robots.txt"); print("ROBOTS", base, t[:2500].replace("\n", " | "))
    for p in paths:
        u = base + p
        if not ok(base, u): print("not allowed by robots:", u); continue
        s, c, t = get(u); print("PAGE", u, s, c, len(t or ""))
        tx = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t or "", flags=re.S); tx = re.sub(r"<[^>]+>", " ", tx); print("   TEXT", re.sub(r"\s+", " ", tx)[:3500])
        print("   SCRIPTS", re.findall(r'src="([^"]+\.js[^"]*)"', t or "")[:12]); print("   LINKS", sorted(set(re.findall(r'href="([^"#]+)"', t or "")))[:60])
