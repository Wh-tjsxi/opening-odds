"""盯签约：没签约的新书隔天再看，记下哪天、写到第几章的时候变成签约。
  python signing.py find SITE N     # 从最新的编号里随机找 N 个，真有书的放进名单
  python signing.py check [SITE]    # 把还没签约、还在更新的再看一遍（同一天不重看）
  python signing.py day [N]         # 每天跑这个：先 check，再每站 find N 个
  python signing.py report
签约发生在两次查看之间，所以章数是一个范围。第一次看就已经签了的，不知道是哪天签的，不算进去。只存数字。"""
import datetime as dt, random, re, sqlite3, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import rate  # 先载入它，路径才对
import chapters as ch, crawl_more as cm
from protego import Protego
R = Path(__file__).resolve().parent; DB = R / "data" / "signing.sqlite"; GAP, STALE = 8, 30
URL = {"faloo": "https://b.faloo.com/{}.html", "jjwxc": "https://www.jjwxc.net/onebook.php?novelid={}"}; TOP = {"faloo": (1560339, 3000), "jjwxc": (10652229, 15000)}  # 已知最大编号，往回看多远


def db():
    c = sqlite3.connect(DB, timeout=60); c.execute("create table if not exists looks(site, book_id, day, signed, chapters, words, free_chapters, last_date, primary key(site, book_id, day))"); return c


def parse(site, h, i):
    """没有书返回 None。signed: 1 签了，0 没签。free_chapters: 飞卢收费章节从第几章以后开始。"""
    t = cm.plain(h)
    if site == "jjwxc":
        m = re.search(r"签约状态[：:]\s*(已签约|未签约)", t)
        if not m: return None
        w = re.search(r"全文字数[：:]\s*([\d,]+)", t); n = [int(x) for x in re.findall(rf"novelid={i}&(?:amp;)?chapterid=(\d+)", h)]; d = [x for t in re.findall(r'title="([^"]*20\d\d-\d\d-\d\d \d\d:\d\d[^"]*)"', h) for x in re.findall(r"20\d\d-\d\d-\d\d", t)]  # 只认章节表里的日期，书评的不算
        v = [int(x) for x in re.findall(rf"onebook_vip\.php\?novelid={i}&(?:amp;)?chapterid=(\d+)", h)]
        return {"signed": int(m[1] == "已签约"), "chapters": max(n, default=0), "words": int(w[1].replace(",", "")) if w else None, "free_chapters": min(v) - 1 if v else None, "last_date": max(d, default="")}
    r = cm.parse_faloo(h, i)
    if not r: return None
    k = h.find("VIP章节部分"); f = [int(x) for x in re.findall(rf"/{i}_(\d+)\.html", h[:k])] if k > 0 else []
    return {"signed": int("独家签约小说" in t), "chapters": int(r["chapters"] or 0), "words": int(r["words"]) if r.get("words") else None, "free_chapters": f[-1] if f else None, "last_date": r.get("last_date", "")}


class Site:
    """一站一个请求，隔 GAP 秒。429 马上停，连着两次 403 停。"""
    def __init__(self, s): self.s, self.bad = s, 0; self.rp = Protego.parse(ch.get(URL[s].split("/", 3)[0] + "//" + URL[s].split("/")[2] + "/robots.txt")); time.sleep(GAP)
    def look(self, c, i):
        u = URL[self.s].format(i)
        if not self.rp.can_fetch(u, ch.k.AGENT): raise SystemExit(f"robots.txt 不许读 {u}")
        try: h = ch.get(u); self.bad = 0
        except Exception as e:
            self.bad += 1; code = getattr(e, "code", 0)
            if code == 429 or (code == 403 and self.bad >= 2) or self.bad >= 3: raise SystemExit(f"停下 {self.s} {code} {e}")
            return None
        finally: time.sleep(GAP)
        r = parse(self.s, h, i)
        if r: c.execute("insert or replace into looks values(?,?,date('now','localtime'),?,?,?,?,?)", (self.s, str(i), *(r[k] for k in ("signed", "chapters", "words", "free_chapters", "last_date")))); c.commit()
        return r


def find(site, n):
    c = db(); hi = max([TOP[site][0]] + [int(x) for x, in c.execute("select max(cast(book_id as int)) from looks where site=?", (site,)) if x]); have = {x for x, in c.execute("select distinct book_id from looks where site=?", (site,))}
    ids = random.Random(f"{site}-{dt.date.today()}").sample([i for i in range(hi - TOP[site][1], hi + 300) if str(i) not in have], int(n)); S = Site(site); got = [r for r in (S.look(c, i) for i in ids) if r]
    print(site, "找了", n, "个编号，有书", len(got), "，没签约", sum(not r["signed"] for r in got), flush=True)


def watch(c, site):
    """最近一次看还没签、30 天内更新过、今天没看过的。"""
    old = (dt.date.today() - dt.timedelta(STALE)).isoformat()
    return [b for b, in c.execute("select book_id from looks l where site=? and day=(select max(day) from looks where site=l.site and book_id=l.book_id) and signed=0 and (last_date='' or last_date>=?) and day<date('now','localtime') order by book_id", (site, old))]


def check(site):
    c = db(); W = watch(c, site); S = Site(site) if W else None; new = sum(bool(r and r["signed"]) for r in (S.look(c, b) for b in W)); print(site, "再看", len(W), "本，新签约", new, flush=True)


def events(c, site=None):
    """[(站, 书, 上次没签的日子和章数, 第一次见到签约的日子和章数)]"""
    H = {}
    for s, b, d, g, n in c.execute("select site, book_id, day, signed, chapters from looks order by day"): H.setdefault((s, b), []).append((d, g, n))
    out = []
    for (s, b), v in H.items():
        i = next((i for i, x in enumerate(v) if x[1]), None)
        if i and (not site or s == site): out.append((s, b, v[i - 1][0], v[i - 1][2], v[i][0], v[i][2]))
    return out


def report():
    c = db(); E = events(c)
    for s in URL:
        n = c.execute("select count(distinct book_id) from looks where site=?", (s,)).fetchone()[0]; f = sorted(x for x, in c.execute("select max(free_chapters) from looks where site=? and free_chapters is not null group by book_id", (s,)))
        print(s, "见过", n, "本，等着看的", c.execute("select count(*) from looks l where site=? and signed=0 and day=(select max(day) from looks where site=l.site and book_id=l.book_id)", (s,)).fetchone()[0], "，抓到签约", sum(e[0] == s for e in E), f"，收费前的免费章数中位 {f[len(f) // 2]}（{len(f)} 本）" if f else "")
    for s, b, d0, n0, d1, n1 in E: print(f"  {s} {b}：{d0}（第 {n0} 章）还没签，{d1}（第 {n1} 章）已签")


def day(n=60):
    def one(s):
        try: check(s); find(s, n)
        except SystemExit as e: print(e, flush=True)
    with ThreadPoolExecutor(2) as ex: list(ex.map(one, URL))
    report()


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["find"]: find(a[1], a[2])
    elif a[:1] == ["check"]: [check(s) for s in (a[1:] or URL)]
    elif a[:1] == ["day"]: day(int(a[1]) if a[1:] else 60)
    elif a == ["report"]: report()
    else: sys.exit(__doc__)
