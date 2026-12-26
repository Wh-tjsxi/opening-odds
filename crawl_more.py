"""收飞卢、七猫的书目数字，每个站一个文件 data/books_{站}.csv。只存数字和书目，不存正文。
  python3 crawl_more.py faloo list N URL...     # 从列表页取编号，最多 N 本
  python3 crawl_more.py faloo sample N LO HI    # 随机抽编号，抽到什么算什么
  python3 crawl_more.py qimao list N URL...
每站每 6 秒一个请求。单本 403 记下跳过，连着两本就停；429、验证码马上停（退出码 2）。
拿不到的留空，不当成 0。读过的不重读。"""
import csv, html, random, re, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlsplit
from protego import Protego

D = Path(__file__).parent / "data"
GAP = 6.0
AGENT = "webnovel-stats-collector/0.1 (independent personal research; obeys robots.txt)"
HEAD = ["book_id", "state", "source", "read_at", "title", "author", "category", "signed", "status", "words", "chapters", "first_date",
        "last_date", "reads_total", "reads_month", "votes_total", "votes_month", "score", "ch1_chars", "ch1_url"]
SITES = {"faloo": ("https://b.faloo.com", "/{}.html", r"b\.faloo\.com/(\d+)\.html"),
         "qimao": ("https://www.qimao.com", "/shuku/{}/", r"/shuku/(\d+)/")}
_last = 0.0


class Stop(Exception):
    pass


def get(url):
    global _last
    time.sleep(max(0.0, GAP - (time.time() - _last)))
    p = subprocess.run(["curl", "-sSL", "-A", AGENT, "--max-time", "25", "-w", "\n__%{http_code}", url], capture_output=True)
    _last = time.time()
    raw, _, code = p.stdout.rpartition(b"\n__"); code = code.decode()
    b = raw.decode("gb18030" if re.search(rb"charset=[\"']?gb", raw[:4000], re.I) else "utf8", "replace")
    if code == "403": print("403", url, plain(b)[:200], flush=True)
    if code in ("429", "000") or (len(b) < 20000 and re.search("验证码|访问过于频繁|WAF", b)):
        raise Stop(f"{url} 状态码 {code} {plain(b)[:200]} {p.stderr.decode()[:100]}")
    return code, b


def plain(b):
    b = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->|<[^>]+>", " ", b, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(b)).strip()


def first(pat, s):
    m = re.search(pat, s, re.S)
    return m.group(1).strip() if m else ""


def wan(pat, t):
    """'21.3 万' -> 213000；没有就留空"""
    m = re.search(pat, t)
    return round(float(m.group(1)) * (10000 if m.group(2) else 1)) if m else ""


def parse_faloo(b, i):
    t, meta = plain(b), dict(re.findall(r'<meta[^>]*(?:property|name)="og:([^"]+)"[^>]*content="([^"]*)"', b))
    if not meta.get("novel:book_name"): return None
    num = lambda k: first(k + r"[：:]\s*(\d+)", t)
    chs = {int(x) for x in re.findall(r"/%s_(\d+)\.html" % i, b)}
    return {"title": html.unescape(meta["novel:book_name"]), "author": html.unescape(meta.get("novel:author", "")), "category": meta.get("novel:category", ""),
            "signed": int("签约小说" in t or "签约作者" in t.split("最新章节")[0]), "status": meta.get("novel:status", ""),
            "chapters": max(chs, default=0), "first_date": first(r'<a[^>]*/%s_1\.html"[^>]*?(20\d\d-\d\d-\d\d)' % i, b),
            "last_date": meta.get("novel:update_time", "")[:10], "reads_total": num("总阅读数"), "reads_month": num("月阅读数"),
            "votes_total": num("总鲜花数"), "votes_month": num("月鲜花数"), "ch1_url": f"https://b.faloo.com/{i}_1.html" if 1 in chs else ""}


def parse_qimao(b, i):
    t = plain(b); title = first(r"<title>\s*(.*?)免费阅读", b)
    if not title or "累计人气值" not in t: return None
    head = t[:t.find("作品介绍")] if "作品介绍" in t else t[:3000]
    ch1 = re.search(r"第[1一]章.*", t[t.find("查看更多徽章"):], re.S)
    return {"title": title, "author": first(r"作者[：:]\s*(\S+)", head), "category": first(r"作品\s+(\S+(?:\s+\S+)?)\s+作者[：:]", head),
            "signed": int(bool(re.search(r"(连载中|已完结|完结)\s*签约作品", head))), "status": first(r"(连载中|已完结|完结)", head),
            "words": wan(r"([\d.]+)\s*(万)?\s*字", head), "chapters": first(r"作品目录\s*(\d+)\s*章", t),
            "last_date": first(r"更新至.*?(20\d\d-\d\d-\d\d)", head), "reads_total": wan(r"([\d.]+)\s*(万)?\s*次阅读", head),
            "votes_total": wan(r"([\d.]+)\s*(万)?\s*累计人气值", head), "score": first(r"([\d.]+)\s*分", head),
            "ch1_chars": len(re.findall(r"[\u4e00-\u9fff]", ch1.group(0))) if ch1 else "", "ch1_url": f"https://www.qimao.com/shuku/{i}/"}


def rows(site):
    f = D / f"books_{site}.csv"
    return list(csv.DictReader(open(f, encoding="utf8"))) if f.exists() else []


def save(site, r):
    f = D / f"books_{site}.csv"; new = not f.exists()
    with open(f, "a", encoding="utf8", newline="") as g:
        w = csv.DictWriter(g, HEAD)
        if new: w.writeheader()
        w.writerow(r)


def main(site, mode, n, *rest):
    base, path, pat = SITES[site]; n = int(n)
    code, robots = get(base + "/robots.txt")
    if code != "200": raise Stop(f"robots.txt 状态码 {code}")
    rp = Protego.parse(robots); ok = lambda u: rp.can_fetch(u, AGENT) and rp.can_fetch(u, "ClaudeBot")
    if mode == "sample":
        lo, hi = map(int, rest); src = [("random", i) for i in random.Random(f"{site}-{lo}-{hi}").sample(range(lo, hi + 1), n)]
    else:
        src = []
        for u in rest:
            if urlsplit(u).netloc != urlsplit(base).netloc or not ok(u): raise Stop(f"不许抓 {u}")
            code, b = get(u); ids = list(dict.fromkeys(int(x) for x in re.findall(pat, b)))
            print("列表", u, code, len(ids), flush=True); src += [("list:" + urlsplit(u).path, i) for i in ids]
    have, refused, done = {r["book_id"] for r in rows(site)}, 0, 0
    for s, i in src:
        if done >= n: break
        if str(i) in have: continue
        u = base + path.format(i)
        if not ok(u): raise Stop(f"robots.txt 不许抓 {u}")
        code, b = get(u)
        got = (parse_faloo if site == "faloo" else parse_qimao)(b, i) if code == "200" else None
        r = {"book_id": i, "state": "http_" + code if code != "200" else "ok" if got else "no_book", "source": s,
             "read_at": time.strftime("%Y-%m-%d %H:%M"), **(got or {})}
        save(site, r); have.add(str(i)); done += 1
        print(i, r["state"], *(f"{k}={r.get(k, '')}" for k in HEAD[4:19]), flush=True)
        refused = refused + 1 if code == "403" else 0
        if refused >= 2: raise Stop("连着两本 403")


if __name__ == "__main__":
    if len(sys.argv) < 5: sys.exit(__doc__)
    try: main(*sys.argv[1:])
    except Stop as e: print("停下：", e); sys.exit(2)
