"""收 17K 的书目数字。只存数字和书目，不存正文。起点返回 403，不碰。
  python3 crawl.py sample N LO HI   # 在编号 LO..HI 里随机抽 N 个去读，抽到什么算什么
  python3 crawl.py ids 1,2,3        # 读指定编号
  python3 crawl.py rank N LO        # 从排行榜页取编号不小于 LO 的书，最多 N 本
  python3 crawl.py status
每 6 秒一个请求。单本 403 记下原因跳过，连着两本 403 就停；429、验证码马上停（退出码 2）。读过的编号不重读，能断点续跑。
拿不到的数字留空，不当成 0。读不到的书也记一行，state 写原因。"""
import collections, csv, html, random, re, subprocess, sys, time
from pathlib import Path
from urllib.robotparser import RobotFileParser

BASE = "https://www.17k.com"
OUT = Path(__file__).parent / "data" / "books_17k.csv"
GAP = 6.0; AGENT = "webnovel-stats-collector/0.1 (independent personal research; obeys robots.txt)"
HEAD = ["book_id", "state", "source", "read_at", "title", "author", "category", "signed", "week_clicks", "month_clicks",
        "week_votes", "month_votes", "first_date", "last_date", "chapters", "vip_chapters", "words", "ch1_words", "ch1_path"]
_last = 0.0


class Stop(Exception):
    pass


def get(path):
    """返回 (状态码, 网页)。被拦就抛 Stop，不重试。"""
    global _last
    time.sleep(max(0.0, GAP - (time.time() - _last)))
    p = subprocess.run(["curl", "-sSL", "-A", AGENT, "--max-time", "25", "-w", "\n__%{http_code}", BASE + path], capture_output=True)
    _last = time.time()
    body, _, code = p.stdout.decode("utf8", "replace").rpartition("\n__")
    if code == "403": print("403", path, plain(body)[:300], flush=True)
    if code == "429" or (len(body) < 20000 and re.search("验证码|访问过于频繁|WAF", body)):
        raise Stop(f"{path} 被拦，状态码 {code}：{plain(body)[:300]}")
    if code == "000":
        raise Stop(f"{path} 连不上：{p.stderr.decode()[:200]}")
    return code, body


def plain(b):
    b = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->|<[^>]+>", " ", b, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(b)).strip()


def first(pat, s):
    m = re.search(pat, s, re.S)
    return m.group(1).strip() if m else ""


def parse_book(b):
    t = plain(b)
    num = lambda k: first(k + r"[：:]\s*(\d+)", t)
    lic = first(r"授权级别[：:]\s*(\S+)", t)
    return {"category": first(r"作品类别[：:]\s*(\S+)", t), "signed": "" if not lic else int("签约" in lic or "VIP" in lic.upper()),
            "week_clicks": num("本周点击"), "month_clicks": num("本月点击"), "week_votes": num("周推荐票"), "month_votes": num("月推荐票")}


def parse_list(b, book_id):
    chs = []
    for tag, inner in re.findall(r'(<a[^>]*href="/chapter/%s/\d+\.html"[^>]*>)(.*?)</a>' % book_id, b, re.S):
        chs.append({"path": first(r'href="([^"]+)"', tag), "words": first(r"字数[：:]\s*(\d+)", tag),
                    "date": first(r"更新日期[：:]\s*(\d{4}-\d\d-\d\d)", tag), "vip": bool(re.search(r'class="[^"]*vip', inner, re.I))})
    dates = [c["date"] for c in chs if c["date"]]
    words = [int(c["words"]) for c in chs if c["words"]]
    return {"title": plain(first(r"<h1[^>]*>(.*?)</h1>", b)), "author": plain(first(r"作者[：:]\s*(<a.*?</a>|[^<]+)", b)),
            "first_date": min(dates, default=""), "last_date": max(dates, default=""), "chapters": len(chs),
            "vip_chapters": sum(c["vip"] for c in chs), "words": sum(words) if words else "",
            "ch1_words": chs[0]["words"] if chs else "", "ch1_path": chs[0]["path"] if chs else ""}


def rows():
    return list(csv.DictReader(open(OUT, encoding="utf8"))) if OUT.exists() else []


def save(r):
    new = not OUT.exists()
    with open(OUT, "a", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, HEAD)
        if new: w.writeheader()
        w.writerow(r)


def read_one(b, source):
    r = {"book_id": b, "source": source, "read_at": time.strftime("%Y-%m-%d %H:%M")}
    code, page = get(f"/book/{b}.html")
    if code != "200": return {**r, "state": "http_" + code}
    r.update(parse_book(page))
    if not r["category"]: return {**r, "state": "no_book"}
    code, page = get(f"/list/{b}.html")
    if code != "200": return {**r, "state": "list_http_" + code}
    r.update(parse_list(page, b))
    return {**r, "state": "ok" if r["chapters"] else "no_chapters"}


def run(ids, source):
    code, robots = get("/robots.txt")
    if code != "200": raise Stop(f"robots.txt 状态码 {code}")
    rp = RobotFileParser(); rp.parse(robots.splitlines())
    for p in ("/book/1.html", "/list/1.html"):
        if not rp.can_fetch("*", BASE + p): raise Stop(f"robots.txt 不许抓 {p}")
    have, refused = {r["book_id"] for r in rows()}, 0
    for b in ids:
        if str(b) in have: continue
        r = read_one(b, source); save(r); have.add(str(b))
        refused = refused + 1 if r["state"].endswith("403") else 0
        if refused >= 2: raise Stop("连着两本 403")
        print(b, r["state"], *(f"{k}={r.get(k, '')}" for k in HEAD[4:18]), flush=True)


def main(a):
    if a[0] == "sample":
        n, lo, hi = map(int, a[1:4])
        run(random.Random(f"17k-{lo}-{hi}").sample(range(lo, hi + 1), n), "random")
    elif a[0] == "rank":
        code, page = get("/top/")
        if code != "200": raise Stop(f"排行榜状态码 {code}")
        ids = [int(x) for x in dict.fromkeys(re.findall(r"/book/(\d+)\.html", page)) if int(x) >= int(a[2])]
        print("排行榜上合格的", len(ids), flush=True); run(ids[:int(a[1])], "rank")
    elif a[0] == "ids": run([int(x) for x in a[1].split(",")], "picked")
    elif a[0] == "status": print(dict(collections.Counter(r["state"] for r in rows())))
    else: sys.exit(__doc__)


if __name__ == "__main__":
    try: main(sys.argv[1:] or ["status"])
    except Stop as e: print("停下：", e); sys.exit(2)
