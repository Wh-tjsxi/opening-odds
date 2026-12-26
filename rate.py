"""第一章评分：是非题，问 5 遍，少数服从多数，结果锁住。
  python rate.py one SITE ID [--q questions_v1]    # 评一本。评过的直接拿锁住的结果，不再花钱
  python rate.py test SITE N [--q questions_v1]    # 抽 N 本各评两轮，看两轮一不一致
  python rate.py report SITE [--q questions_v1]    # 只看结果，不花钱
分数 = 答“是”的题数。3 比 2 的题标“拿不准”。锁在：正文指纹 + 题目版本 + 模型版本。正文不落盘。"""
import csv, hashlib, json, re, sqlite3, sys, time, tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
R = Path(__file__).resolve().parent; sys.path.insert(0, str(R / "collector"))
MODEL, K, WORKERS = "claude-sonnet-5-6", 5, 6
DB = R / "data" / "ratings.sqlite"
SYSTEM = """你在核对一章小说正文。每段前面有编号。只根据正文回答下面的是非题，不要猜作者意图，不要管写得好不好。
每题先找依据，再答。拿不准就答否。只回一个 JSON，键是题名，值是 [1或0, 依据所在的段号]，没有依据段号就写 0。不要抄原文，不要写别的话。
"""


def load(q):
    s = (R / "prompts" / f"{q}.toml").read_text(encoding="utf8"); return tomllib.loads(s)["q"], q + "-" + hashlib.sha256(s.encode()).hexdigest()[:8]


def db():
    c = sqlite3.connect(DB, timeout=60)
    c.execute("create table if not exists runs(site, book_id, text_hash, qver, model, round, k, answers, paras, cost, at, primary key(site, book_id, text_hash, qver, model, round, k))"); return c


def parse(s, qs, n):
    """答案不全、不是 0/1、段号超出范围，都算这一遍作废。"""
    a = json.loads(re.search(r"\{.*\}", s, re.S)[0]); assert set(a) == set(qs), "题目不全"
    for v in a.values(): assert v[0] in (0, 1) and 0 <= int(v[1]) <= n, v
    return {k: [int(v[0]), int(v[1])] for k, v in a.items()}


def vote(runs):
    """[{题: [0/1, 段号]}] -> {题: (多数答案, 答是的遍数, 最常指的段号)}"""
    out = {}
    for q in runs[0]:
        y = sum(r[q][0] for r in runs); ans = int(y * 2 > len(runs)); p = [r[q][1] for r in runs if r[q][0] == ans]; out[q] = (ans, y, max(set(p), key=p.count))
    return out


def text_of(site, book):
    import chapters, trafilatura, collect
    r = next(x for x in csv.DictReader(open(R / f"data/books_{site}.csv", encoding="utf8")) if x["book_id"] == book)
    u = r.get("ch1_url") or ("https://www.17k.com" + r["ch1_path"] if r.get("ch1_path") else "")
    t = trafilatura.extract(chapters.get(u), include_comments=False) if u else ""; time.sleep(collect.opt(site, "delay"))
    return [x.strip() for x in (t or "").split("\n") if x.strip()]


def rate(c, site, book, qs, qver, rounds, ask):
    """缺哪一遍补哪一遍。返回 (正文指纹, 花了多少)。"""
    ps = text_of(site, book)
    if len("".join(ps)) < 500: return None, 0
    h = hashlib.sha256("\n".join(ps).encode()).hexdigest()[:16]; body = "\n".join(f"[{i}] {p}" for i, p in enumerate(ps, 1)); sysm = SYSTEM + "\n".join(f"{k}：{v}" for k, v in qs.items())
    have = {tuple(x) for x in c.execute("select round, k from runs where site=? and book_id=? and text_hash=? and qver=? and model=?", (site, book, h, qver, MODEL))}
    def once(rk):
        for _ in range(2):
            try: s, cost = ask(sysm, body, MODEL); return rk, parse(s, qs, len(ps)), cost
            except (AssertionError, ValueError, TypeError, KeyError, IndexError, SystemExit) as e: err = e
        return rk, None, str(err)[:200]
    spent = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        for (r, k), a, cost in ex.map(once, [(r, k) for r in rounds for k in range(K) if (r, k) not in have]):
            if a is None: print("  作废一遍", site, book, r, k, cost, flush=True); continue
            c.execute("insert into runs values(?,?,?,?,?,?,?,?,?,?,datetime('now','localtime'))", (site, book, h, qver, MODEL, r, k, json.dumps(a), len(ps), cost)); c.commit(); spent += cost
    return h, spent


def got(c, site, qver, book=None):
    d = {}
    for b, r, a in c.execute("select book_id, round, answers from runs where site=? and qver=? and model=? order by round, k", (site, qver, MODEL)):
        if book in (None, b): d.setdefault(b, {}).setdefault(r, []).append(json.loads(a))
    return {b: {r: vote(v) for r, v in x.items() if len(v) == K} for b, x in d.items()}


def books(site): f = R / f"data/books_{site}.csv"; return {r["book_id"]: r for r in csv.DictReader(open(f, encoding="utf8")) if r["state"] == "ok"} if f.exists() else {}  # 这个站还没收过就是空的


def pick(site, n):
    """按阅读量从高到低隔开取，从爆到没人看都有；有第一章的才算。"""
    x = sorted((r for r in books(site).values() if r.get("ch1_url") and r.get("ch1_chars") != ""), key=lambda r: (-float(r["reads_total"] or 0), r["book_id"]))
    return [x[round(i * (len(x) - 1) / (n - 1))]["book_id"] for i in range(n)]


def show(site, book, v, qs):
    print(f"\n《{books(site)[book]['title']}》 {site} {book}：{sum(a for a, _, _ in v.values())}/{len(v)} 分")
    for q, (a, y, p) in v.items(): print(f"  {'是' if a else '否'} {y}/{K}{' 拿不准' if y in (2, 3) else ''}  第{p}段  {qs[q]}")


def report(c, site, qs, qver):
    g = {b: x for b, x in got(c, site, qver).items() if 0 in x and 1 in x}; B = books(site); n = len(g)
    if not n: print("还没有评过两轮的书"); return
    print(f"\n{qver} {MODEL}，{n} 本各两轮，每轮 {K} 遍\n题目              两轮一致   答是的比例  五遍全同")
    tot = 0
    for q in qs:
        same = sum(x[0][q][0] == x[1][q][0] for x in g.values()); tot += same; yes = sum(x[r][q][0] for x in g.values() for r in (0, 1)) / 2 / n; una = sum(x[r][q][1] in (0, K) for x in g.values() for r in (0, 1)) / 2 / n
        print(f"{q:16} {same}/{n} {same / n:4.0%}   {yes:4.0%}       {una:4.0%}{'   <- 不到 90%' if same / n < .9 else ''}{'   <- 几乎都一样，分不出书' if min(yes, 1 - yes) < .1 else ''}")
    s = {b: [sum(v[0] for v in x[r].values()) for r in (0, 1)] for b, x in g.items()}; d = [abs(a - b) for a, b in s.values()]
    print(f"合计一致 {tot}/{n * len(qs)} = {tot / n / len(qs):.0%}；总分完全相同 {d.count(0)}/{n} 本，最多差 {max(d)} 分")
    ids = list(s); f = lambda b: float(B[b]["reads_total"] or 0); P = [(a, b) for a in ids for b in ids if f(a) > f(b)]
    if P: print(f"只供参考：两本里挑阅读多的，对 {sum((s[a][0] > s[b][0]) + .5 * (s[a][0] == s[b][0]) for a, b in P) / len(P):.0%}（瞎猜 50%，书太少，不能下结论）")
    for b in sorted(ids, key=f, reverse=True): print(f"  {f(b):>9.0f} 阅读  {s[b][0]:>2} / {s[b][1]:>2} 分  {B[b]['title']}")
    print(f"花费估算 ${c.execute('select sum(cost) from runs where site=? and qver=?', (site, qver)).fetchone()[0]:.2f}")


def main(a):
    q = a[a.index("--q") + 1] if "--q" in a else "questions_v1"; qs, qver = load(q); c = db(); site = a[1]
    if a[0] == "report": return report(c, site, qs, qver)
    from show_book import ask
    if a[0] == "one":
        old = got(c, site, qver, a[2]).get(a[2], {})
        if 0 not in old: rate(c, site, a[2], qs, qver, [0], ask); old = got(c, site, qver, a[2]).get(a[2], {})
        else: print("锁住的结果，没有再问")
        show(site, a[2], old[0], qs) if 0 in old else print("没评成：正文读不到，或有作废的，再跑一次会补")
    elif a[0] == "test":
        for i, b in enumerate(pick(site, int(a[2])), 1): h, m = rate(c, site, b, qs, qver, [0, 1], ask); print(i, b, "没有正文" if h is None else f"${m:.3f}", flush=True)
        report(c, site, qs, qver)


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 2 else sys.exit(__doc__)
