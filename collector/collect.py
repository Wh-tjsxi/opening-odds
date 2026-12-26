"""独立的网文数字收集器（Scrapy + Playwright）。只存数字和书目，不存正文。不需要开着 Claude。
  python collect.py run [SITE] [N]     # 照 sites.toml 跑：看列表、随机抽、读到期的书。不写站就所有开着的站一起跑
  python collect.py loop HOURS         # 每隔几小时跑一轮，Ctrl-C 停
  python collect.py add SITE URL...    # 只看列表页；或 add SITE --ids 1,2,3
  python collect.py pause|resume SITE
  python collect.py import | export | status | matrix
如实报身份，遵守 robots.txt，一次一个请求。连着两次 403，或一次 429，就停。队列和快照在 ../data/collector.sqlite。"""
import csv, datetime as dt, fcntl, json, random, re, sqlite3, subprocess, sys, time, tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent; ROOT = HERE.parent; sys.path.insert(0, str(ROOT))
import crawl, crawl_more  # noqa: E402  已有的解析
DB = ROOT / "data" / "collector.sqlite"
AGENT = "webnovel-stats-collector/0.1 (independent personal research; obeys robots.txt)"
CFG = tomllib.loads((HERE / "sites.toml").read_text(encoding="utf8")); SITES = CFG["site"]


def opt(site, k): return SITES[site].get(k, CFG["defaults"].get(k))


# ---------- 解析 ----------
def parse_17k(b, i):
    r = crawl.parse_book(b)
    return r if r["category"] else None


def parse_fanqie(b, i):
    g = lambda k: crawl.first(r'"%s"\s*:\s*"?([^",}]*)' % k, b)
    if not g("readCount"): return None
    t = g("lastPublishTime")
    return {"title": crawl.first(r"<title[^>]*>(.*?)(?:完整版|_|</title>)", b), "reads_now": g("readCount"), "words": g("wordNumber"), "chapters": g("chapterTotal"),
            "status": g("creationStatus"), "last_date": time.strftime("%Y-%m-%d", time.localtime(int(t))) if t.isdigit() else ""}


PARSERS = {"17k": parse_17k, "faloo": crawl_more.parse_faloo, "qimao": crawl_more.parse_qimao, "fanqie": parse_fanqie}


def raw(b):
    og = dict(re.findall(r'<meta[^>]*(?:property|name)="og:([^"]+)"[^>]*content="([^"]{0,120})"', b)); og.pop("description", None)
    t = crawl.plain(b); w = "字|字数|在读|阅读|收藏|推荐|月票|点击|人气"
    nums = re.findall(rf"[\d.,]+\s*[万亿]?\s*(?:总|周|月)?(?:{w})|(?:总|周|月|被)?(?:{w})数?[：:]\s*[\d.,]+\s*[万亿]?", t)
    return {k: v for k, v in (("og", og), ("nums", list(dict.fromkeys(nums))[:20])) if v}


def by_fields(b, spec):
    t, out = crawl.plain(b), {}
    for k, p in spec.items():
        low = p.startswith("min:"); p = p.removeprefix("min:"); src = b if p.startswith("html:") else t
        p = p.removeprefix("html:"); isnum = "<n>" in p; m = list(re.finditer(p.replace("<n>", r"([\d.,]*\d)\s*([万亿]?)"), src, re.S))
        if not m: continue
        if isnum: out[k] = round(float(m[0][1].replace(",", "")) * {"万": 1e4, "亿": 1e8}.get(m[0][2], 1))
        else: out[k] = min(x[1] for x in m) if low else crawl.plain(m[0][1])
    return out


def parse(site, b, i):
    s = SITES[site]; r = PARSERS[s["parser"]](b, i) if "parser" in s else by_fields(b, s.get("fields", {}))
    if opt(site, "raw") and r is not None: r = {**r, **raw(b)}
    return r if r and (not s.get("need") or r.get(s["need"]) not in (None, "")) else None


# ---------- 队列 ----------
def db():
    c = sqlite3.connect(DB, timeout=60)
    c.executescript("""create table if not exists books(site, book_id, source, added, primary key(site, book_id));
        create table if not exists snaps(site, book_id, day, read_at, state, data, primary key(site, book_id, day));
        create table if not exists lists(site, url, day, found, primary key(site, url, day));
        create table if not exists paused(site primary key);
        create table if not exists chapter_stats(site, book_id, url, read_at, data, primary key(site, book_id, url));""")
    return c


def add(c, site, ids, source):
    c.executemany("insert or ignore into books values(?,?,?,date('now','localtime'))", [(site, str(i), source) for i in ids]); c.commit()


def due(c, site, n, today=None):
    """先读没读过的；再读到了里程碑（开书第 3、7、14 天……）还没读的。"""
    today = today or dt.date.today(); d = dt.date.fromisoformat; ms, every = opt(site, "milestones"), opt(site, "every_days"); seen, new, old = {}, [], []
    for b, day, st, data in c.execute("select book_id, day, state, data from snaps where site=? order by day", (site,)):
        f = (json.loads(data).get("first_date") if data else "") or seen.get(b, ("", "", ""))[2]; seen[b] = (day, st, f)
    for b, added in c.execute("select book_id, added from books where site=? order by rowid", (site,)):
        if b not in seen: new.append(b); continue
        last, st, f = seen[b]
        if st in ("no_book", "http_404", "http_410"): continue
        base = d(f or added); passed = [m for m in ms if m <= (today - base).days]
        if (passed and d(last) < base + dt.timedelta(max(passed))) or (every and (today - d(last)).days >= every): old.append(b)
    return (old + new)[:n]


# ---------- 抓取 ----------
def crawl_site(site, urls=(), n=0):
    import scrapy
    from scrapy.crawler import CrawlerProcess
    from scrapy.exceptions import CloseSpider
    s = SITES[site]; lock = open(DB.parent / f".lock_{site}", "w")
    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError: print(site, "已经在跑"); return

    class Collector(scrapy.Spider):
        name = "collector"; handle_httpstatus_list = [403, 404, 410, 429]
        refused = 0; odd = 0; c = db()

        async def start(self):
            self.todo = self.plan()
            for r in self.next(): yield r

        def next(self):  # 上一个答复回来了才排下一个，说停就停
            if self.c.execute("select 1 from paused where site=?", (site,)).fetchone(): print(site, "已暂停"); return []
            r = next(self.todo, None); return [r] if r else []

        def plan(self):
            pw = lambda on: {"playwright": True, "playwright_page_goto_kwargs": {"wait_until": "networkidle"}} if on else {}
            for u in urls: yield scrapy.Request(u, self.on_list, errback=self.failed, meta=pw(s.get("js_list")))
            for i in due(self.c, site, n) if n else ():
                yield scrapy.Request(s["book"].format(i), self.on_book, errback=self.failed, cb_kwargs={"i": i}, meta=pw(s.get("js_book")))

        def failed(self, f):  # 单本书的怪错误跳过，连着三次才停；列表页出错照旧停
            self.odd += 1; i = f.request.cb_kwargs.get("i"); go = i is not None and self.odd < 3
            print(site, "跳过" if go else "停下：", f.request.url, f.type.__name__, str(f.value)[:200], flush=True)
            if go: self.c.execute("insert or replace into snaps values(?,?,date('now','localtime'),datetime('now','localtime'),?,?)", (site, i, "error", None)); self.c.commit(); return self.next()

        def check(self, r):
            self.refused = self.refused + 1 if r.status == 403 else 0
            if r.status == 429 or self.refused >= 2: print(site, "被拒", r.status, r.url, flush=True); raise CloseSpider("refused")

        def on_list(self, r):
            self.check(r); ids = list(dict.fromkeys(re.findall(s["ids"], r.text))) if r.status == 200 else []
            add(self.c, site, ids, r.url)
            self.c.execute("insert or replace into lists values(?,?,date('now','localtime'),?)", (site, r.url, json.dumps(ids))); self.c.commit()  # 名次顺序也留着
            print(site, "列表", r.status, r.url, len(ids), flush=True); return self.next()

        def on_book(self, r, i):
            self.odd = 0
            got = parse(site, r.text, i) if r.status == 200 else None; st = "ok" if got else "no_book" if r.status == 200 else f"http_{r.status}"
            self.c.execute("insert or replace into snaps values(?,?,date('now','localtime'),datetime('now','localtime'),?,?)",
                           (site, i, st, json.dumps(got, ensure_ascii=False) if got else None)); self.c.commit()
            print(site, i, st, json.dumps(got, ensure_ascii=False)[:330] if got else "", flush=True); self.check(r); return self.next()

    st = {"USER_AGENT": AGENT, "ROBOTSTXT_OBEY": True, "ROBOTSTXT_USER_AGENT": "webnovel-stats-collector", "CONCURRENT_REQUESTS": 1, "DOWNLOAD_DELAY": opt(site, "delay"),
          "DOWNLOAD_DELAY_JITTER": 0, "RETRY_ENABLED": False, "COOKIES_ENABLED": False, "DOWNLOAD_TIMEOUT": 40, "LOG_LEVEL": "ERROR", "TELNETCONSOLE_ENABLED": False}
    if s.get("js_list") or s.get("js_book"):
        h = "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler"
        st.update(DOWNLOAD_HANDLERS={"http": h, "https": h}, TWISTED_REACTOR="twisted.internet.asyncioreactor.AsyncioSelectorReactor")
    p = CrawlerProcess(st); p.crawl(Collector); p.start()


def run_site(site, n=None):
    s, c = SITES[site], db()
    if not s.get("book"): print(site, "还没有接法"); return
    if "sample" in s:
        q = s["sample"]; add(c, site, random.Random(f"{site}-{q['lo']}-{q['hi']}").sample(range(q["lo"], q["hi"] + 1), q["n"]), "random")
    fresh = {u for u, in c.execute("select url from lists where site=? and day > date('now','localtime',?)", (site, f"-{opt(site, 'list_days')} day"))}
    crawl_site(site, [u for u in s["lists"] if u not in fresh], n or opt(site, "per_run"))


def run_all():
    ps = [subprocess.Popen([sys.executable, "-B", __file__, "run", k]) for k, v in SITES.items() if v.get("enabled")]
    for p in ps: p.wait()


# ---------- 进出 ----------
def import_csv():
    c = db()
    for site in ("17k", "faloo", "qimao"):
        f = ROOT / "data" / f"books_{site}.csv"
        for r in csv.DictReader(open(f, encoding="utf8")) if f.exists() else ():
            d = {k: v for k, v in r.items() if v and k not in ("book_id", "state", "source", "read_at")}
            c.execute("insert or ignore into books values(?,?,?,?)", (site, r["book_id"], r["source"], r["read_at"][:10]))
            c.execute("insert or ignore into snaps values(?,?,?,?,?,?)", (site, r["book_id"], r["read_at"][:10], r["read_at"], r["state"], json.dumps(d, ensure_ascii=False) if d else None))
    c.commit(); status()


def export():
    rs = [{"site": s, "book_id": b, "source": q, "day": y, "state": t, **(json.loads(d) if d else {})} for s, b, q, y, t, d in db().execute(
        "select s.site, s.book_id, b.source, s.day, s.state, s.data from snaps s join books b using(site, book_id) order by 1, 2, 4")]
    head = list(dict.fromkeys(k for r in rs for k in r)); f = ROOT / "data" / "export.csv"
    with open(f, "w", encoding="utf-8-sig", newline="") as g: w = csv.DictWriter(g, head); w.writeheader(); w.writerows(rs)
    print(f, len(rs), "行")


def counts():
    return {r[0]: r[1:] for r in db().execute("""select b.site, count(distinct b.book_id), count(distinct case when s.state='ok' then s.book_id end), count(s.day), max(s.day)
        from books b left join snaps s using(site, book_id) group by b.site""")}


def status():
    for k, v in counts().items(): print(f"{k}: 队列 {v[0]}，读到 {v[1]}，快照 {v[2]}，最近 {v[3]}")


def matrix():
    n = counts(); out = ["# 各站能力表", "", f"{dt.date.today()} 由 `collect.py matrix` 生成，要改请改 `sites.toml`。", "",
                         "| 站 | 开着 | 读到几本 | 数字 | 日期 | 第一章 | robots.txt | 限制（分类） | 还要做 |", "|---|---|---|---|---|---|---|---|---|"]
    for k, s in SITES.items():
        a = s["cap"]; out.append(f"| {k} | {'是' if s.get('enabled') else '否'} | {n.get(k, (0, 0))[1]} | " + " | ".join(a[x] for x in ("figures", "dates", "chapter", "robots", "limit", "todo")) + " |")
    (HERE / "能力表.md").write_text("\n".join(out) + "\n", encoding="utf8"); print(HERE / "能力表.md")


def main(a):
    cmd, rest = (a or ["help"])[0], a[1:]
    if rest and cmd in ("run", "add", "pause", "resume") and rest[0] not in SITES: sys.exit(f"没有这个站：{rest[0]}")
    if cmd == "run": run_site(rest[0], int(rest[1]) if rest[1:] else None) if rest else run_all()
    elif cmd == "loop" and rest:
        while True: run_all(); print("下一轮在", rest[0], "小时后", flush=True); time.sleep(float(rest[0]) * 3600)
    elif cmd == "add" and rest[1:]: add(db(), rest[0], rest[2].split(","), "manual") if rest[1] == "--ids" else crawl_site(rest[0], rest[1:])
    elif cmd in ("pause", "resume") and rest:
        c = db(); c.execute("insert or ignore into paused values(?)" if cmd == "pause" else "delete from paused where site=?", (rest[0],)); c.commit()
    elif cmd in ("import", "export", "status", "matrix"): {"import": import_csv, "export": export, "status": status, "matrix": matrix}[cmd]()
    else: sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
