"""分析师：读新书前 3 章，自己去资料库查真书，给出“进同类前三分之一”的可能性、证据和改法。
  python analyst.py book SITE ID            # 分析库里的一本（它自己和同作者的书先藏起来）
  python analyst.py file SITE 分类 FILE...   # 分析自己的稿子，一章一个文件
  python analyst.py test N [bank,none,shuffle] [--exam]   # N 本已知结果的书，比三种：有库、没库、成绩打乱的库
  python analyst.py report [--exam]
代码管计数、藏书、一火一冷的平衡；分析师只管看和判断。每次对话存在 reports/analyst/，不存别人的正文。"""
import hashlib, json, random, re, sys, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
import rate, book_profile, knowledge_bank as kb, library
R = Path(__file__).resolve().parent; LOG = R / "reports" / "analyst"; TURNS, READS, MINREAD, CLIP = 8, 8, 2, 12000
BASE = """你是网文市场分析师。估计一本新书按阅读量进同站同类前三分之一的可能性。只看给你的前 3 章和查到的真书，不要猜这是哪本书，也不要讨好作者。
先看起点概率，再看证据该往上调还是往下调。很多书火是因为推荐、书名、封面，正文看不出来，所以没有强证据就别离起点太远。"""
TOOLS = """
你有一个资料库，里面是真书的前 3 章和真实成绩（火=前三分之一，冷=后三分之一）。每次回一个 JSON，可以一次用几个工具：
{"do":[{"tool":"sample"},{"tool":"find","words":["三个字以上的词","再一个"]},{"tool":"read","id":"faloo-123"},{"tool":"compare","words":["词一","词二"]}]}
sample：这一类里随便抽几本火的和冷的。find：全文找，火的冷的一样多。read：读一本的前 3 章。compare：火的和冷的各有几成出现过这些词。
规矩：火的和冷的都要读，至少各 2 本，本数最多差 1。专门去找一次跟你想法相反的例子。"""
ANSWER = """
最后回一个 JSON：{"answer":{"p":1到99的整数,"for":[{"why":"看好的理由","ids":["读过的书"]}],"against":[{"why":"不看好的理由","ids":[]}],"fix":["具体改哪一段，怎么改"],"closest":["最像的书"]}}"""


def js(s):
    i = s.index("{"); return json.JSONDecoder().raw_decode(s[i:])[0]


class Case:
    """一次分析。工具的结果全由代码给。"""
    def __init__(self, lib, site, genre, seed, use_bank=True): self.L, self.site, self.genre, self.seed, self.bank, self.read, self.log = lib, site, genre, seed, use_bank, {}, []
    def key(self, i): s, b = str(i).split("-", 1); return s, b
    def line(self, k): return f"{k[0]}-{k[1]}【{self.L.P[k]['res']}，超过 {self.L.P[k]['attention']:.0f}% 同类】开头：{self.L.read(*k)[0][:80]!r}"

    def left(self):
        have = [self.L.P[k]["res"] for k in self.read]; pool = [p["res"] for p in self.L.pool(self.site, self.genre).values()]; h, c = have.count("火"), have.count("冷")
        need = [f"{r}的再读 {min(MINREAD, pool.count(r)) - n} 本" for r, n in (("火", h), ("冷", c)) if n < min(MINREAD, pool.count(r))]
        if not need and abs(h - c) > 1 and pool.count("火" if h < c else "冷") > min(h, c): need = [f"{'火' if h < c else '冷'}的读少了"]
        return need

    def tool(self, a):
        t = a.get("tool"); P = self.L.pool(self.site, self.genre)
        if t == "sample":
            r = random.Random(f"{self.seed}-{len(self.log)}"); return "\n".join(self.line(k) for x in ("火", "冷") for k in r.sample(sorted(k for k, p in P.items() if p["res"] == x), min(3, sum(p["res"] == x for p in P.values()))))
        if t == "find":
            f = self.L.find([str(w) for w in a["words"]][:6], self.site, self.genre, 4); return "\n".join(self.line(x[:2]) for r in ("火", "冷") for x in f[r]) or "没找到"
        if t == "compare":
            w = [str(x) for x in a["words"]][:6]; out = []
            for x in ("火", "冷"): K = [k for k, p in P.items() if p["res"] == x]; n = sum(any(y in z for y in w for z in self.L.read(*k)) for k in K); out.append(f"{x}的 {len(K)} 本里 {n} 本出现过")
            return "，".join(out)
        if t == "read":
            k = self.key(a["id"])
            if k not in P: return "这一类里没有这本"
            if k not in self.read and len(self.read) >= READS: return f"最多读 {READS} 本"
            self.read[k] = 1; return f"{a['id']}【{P[k]['res']}】\n" + "\n\n".join(f"第{i}章\n{x}" for i, x in enumerate(self.L.read(*k), 1))[:CLIP]
        return "没有这个工具"

    def check(self, a):
        p = a["p"]; assert isinstance(p, int) and 1 <= p <= 99, "p 要 1 到 99 的整数"; assert all(isinstance(a[k], list) for k in ("for", "against", "fix", "closest")), "缺项"
        ids = {str(i) for x in a["for"] + a["against"] for i in x.get("ids", [])} | set(map(str, a["closest"])); bad = [i for i in ids if "-" not in i or self.key(i) not in self.read]; assert not self.bank or not bad, f"这些书你没读过，不能引用：{bad}"
        return a

    def run(self, chapters, ask, model):
        o = self.L.odds(self.site, self.genre); odds = f"起点：{self.site} 的{self.genre}，大约 {100 * self.L.start(self.site, self.genre):.0f}% 的书能进前三分之一。" + (f"资料库里这一类有 {o['books']} 本：火 {o['火']}，中 {o['中']}，冷 {o['冷']}。库里火的收多了，别拿这个当起点。" if self.bank else "")
        talk = odds + "\n\n【新书】\n" + "\n\n".join(f"第{i}章\n{t}" for i, t in enumerate(chapters, 1))[:CLIP]; sysm = BASE + (TOOLS if self.bank else "") + ANSWER; cost = 0
        for turn in range(TURNS):
            s, c = ask(sysm, talk + ("\n\n这是最后一次，直接给 answer。" if turn == TURNS - 1 else ""), model); cost += c
            try:
                j = js(s)
                if "answer" in j:
                    need = self.left() if self.bank and turn < TURNS - 1 else []
                    if not need: return {**self.check(j["answer"]), "cost": cost, "turns": turn + 1, "read": ["-".join(k) for k in self.read], "log": self.log}
                    back = "还不能下结论：" + "，".join(need)
                else:
                    assert self.bank, "没有资料库，直接给 answer"; back = ""
                    for a in j["do"][:6]:
                        try: r = self.tool(a)
                        except (AssertionError, KeyError, ValueError, TypeError) as e: r = f"用不了：{e}"
                        self.log.append(a); back += f"\n\n◆ {json.dumps(a, ensure_ascii=False)}\n{r}"
            except (ValueError, KeyError, AssertionError, TypeError, AttributeError) as e: back = f"格式不对：{e}"
            talk += f"\n\n【你上一步】\n{s[:1500]}\n【结果】{back}"
        return None


def make(site, book, P, arm, only=None):
    """藏好这本和同作者的书，再开库。arm: bank / none / shuffle"""
    B = rate.books(site); who = B[book]["author"]; hide = {(s, b) for s in library.SITES for b, r in rate.books(s).items() if r["author"] == who} | {(site, book)}; L = library.Library(P=P, hide=hide, only=only)
    if arm == "shuffle":
        r = random.Random(f"shuffle-{site}-{book}"); G = {}
        for k, p in sorted(L.P.items()): G.setdefault((k[0], p["genre"]), []).append(k)
        for K in G.values():
            v = [(L.P[k]["res"], L.P[k]["attention"]) for k in K]; r.shuffle(v)
            for k, (x, y) in zip(K, v): L.P[k]["res"], L.P[k]["attention"] = x, y
    return L


def text(site, book): return [t for t, in library.db().execute("select text from chapters where site=? and book_id=? order by n", (site, book))]


def calibrated(p):
    f = R / "data" / "analyst_cal.json"
    if not f.exists(): return None
    a, b = json.loads(f.read_text()); return 100 / (1 + np.exp(-(a + b * np.log(p / (100 - p)))))


def show(r):
    q = calibrated(r["p"]); print(f"进同类前三分之一的可能性：{r['p']}%" + (f"，校准后 {q:.0f}%" if q is not None else "（还没校准，也还没过验证，先别当真）"))
    for k, n in (("for", "看好"), ("against", "不看好")):
        for x in r[k]: print(f"  {n}：{x['why']}　{' '.join(map(str, x.get('ids', [])))}")
    for x in r["fix"]: print("  改：", x)
    print("  最像：", " ".join(map(str, r["closest"])), f"\n  读了 {len(r['read'])} 本，{r['turns']} 轮，约 ${r['cost']:.2f}")


def scores(exam): return LOG / ("exam.json" if exam else "test.json")


def frozen(exam):
    """第一次跑的时候把书单和成绩定死，以后收的书、涨的阅读都不影响这次测试。只存编号和数字。"""
    f = LOG / ("exam_frozen.json" if exam else "test_frozen.json")
    if not f.exists():
        P = book_profile.build(); K = [list(k) for k in library.db().execute("select distinct site, book_id from chapters order by 1, 2")]
        f.write_text(json.dumps({"P": [[*k, {x: p.get(x) for x in ("genre", "attention", "author")}] for k, p in P.items()], "have": K}, ensure_ascii=False), encoding="utf8")
    D = json.loads(f.read_text(encoding="utf8")); return {(s, b): p for s, b, p in D["P"]}, {tuple(k) for k in D["have"]}


def pick(n, exam, P, only):
    """按站、火中冷轮流取；已经在旧比赛里用过的考题书不算。"""
    f = R / "reports/strategy_pairs.json"; old = {(p["site"], p[w]) for p in (json.loads(f.read_text(encoding="utf8")) if f.exists() else []) for w in ("top", "low")}; G = {}
    for s, b, k in library.db().execute("select site, book_id, count(*) from chapters group by site, book_id"):
        r = rate.books(s).get(b)
        if r and r["author"] and (s, b) in only and (s, b) in P and kb.result(P[s, b]) and k == 3 and kb.is_exam(r["author"]) == exam and not (exam and (s, b) in old): G.setdefault((s, kb.result(P[s, b])), []).append((s, b))
    for v in G.values(): v.sort(key=lambda k: hashlib.sha256(f"analyst-{k}".encode()).hexdigest())
    out = []
    while len(out) < n and any(G.values()):
        for k in sorted(G):
            if G[k] and len(out) < n: out.append(G[k].pop(0))
    return out


def test(n, exam, arms=("bank", "none", "shuffle"), cap=25.):
    """arms：跑哪几种。cap：按 API 价格算，用到这么多就不再开新的。"""
    from show_book import Chat
    LOG.mkdir(parents=True, exist_ok=True); P, only = frozen(exam); F = scores(exam); D = json.loads(F.read_text(encoding="utf8")) if F.exists() else {}; lock = threading.Lock(); stop = []
    jobs = [(s, b, a) for s, b in pick(n, exam, P, only) for a in arms if f"{s}-{b}|{a}" not in D]; print("要跑", len(jobs), flush=True)
    def one(j):
        s, b, a = j
        if stop or sum(v["cost"] for v in D.values()) >= cap: return
        try:
            with Chat() as ask: r = Case(make(s, b, P, a, only), s, P[s, b]["genre"], f"{s}-{b}", a != "none").run(text(s, b), ask, rate.MODEL)
        except (Exception, SystemExit) as e:
            print("没跑成", j, type(e).__name__, str(e)[:120], flush=True)
            if re.search("limit|429|额度", str(e), re.I): stop.append(1); print("碰到上限，停下，以后接着跑", flush=True)
            return
        if not r: print("没给出答案", j, flush=True); return
        with lock: D[f"{s}-{b}|{a}"] = {**r, "real": P[s, b]["attention"], "hit": int(kb.result(P[s, b]) == "火"), "genre": P[s, b]["genre"]}; F.write_text(json.dumps(D, ensure_ascii=False), encoding="utf8"); print("好", s, b, a, f"${r['cost']:.2f}", flush=True)
    with ThreadPoolExecutor(4) as ex: list(ex.map(one, jobs))
    report(exam)


def auc(p, y): p, y = np.array(p, float), np.array(y); a, b = p[y == 1], p[y == 0]; return float(((a[:, None] > b) + .5 * (a[:, None] == b)).mean()) if len(a) and len(b) else float("nan")


def report(exam=False):
    D = json.loads(scores(exam).read_text(encoding="utf8")); N = {"bank": "有库", "none": "没库", "shuffle": "成绩打乱"}; arms = [a for a in N if any(k.endswith("|" + a) for k in D)]
    K = sorted({k.split("|")[0] for k in D}); K = [k for k in K if all(f"{k}|{a}" in D for a in arms)]; y = np.array([D[f"{k}|{arms[0]}"]["hit"] for k in K]); g = np.random.default_rng(0); I = [g.integers(0, len(K), len(K)) for _ in range(2000)] if K else []; B = {}
    if not K: print("还没有几种都跑过的书"); return
    print(f"{'考试' if exam else '练习'}：{len(K)} 本{'、'.join(N[a] for a in arms)}都有，火的 {y.sum()} 本。瞎猜 AUC 0.50")
    for a in arms:
        p = np.array([D[f"{k}|{a}"]["p"] for k in K]); b = B[a] = np.array([auc(p[i], y[i]) for i in I]); n = N[a]
        print(f"  {n}：AUC {auc(p, y):.2f} ({np.nanquantile(b, .025):.2f}-{np.nanquantile(b, .975):.2f})，Brier {np.mean((p / 100 - y) ** 2):.3f}（只猜平均数 {np.mean((y.mean() - y) ** 2):.3f}），平均给 {p.mean():.0f}%，用量 ${sum(D[f'{k}|{a}']['cost'] for k in K):.2f}")
    for a in arms[1:]:
        d = B[arms[0]] - B[a]; print(f"  {N[arms[0]]}比{N[a]}：AUC 差 {np.nanmean(d):+.2f} ({np.nanquantile(d, .025):+.2f} 到 {np.nanquantile(d, .975):+.2f})，跨过 0 就是分不出")


def calibrate():
    """用练习书定刻度：真实有没有火，对分析师给的数，做一条逻辑曲线。考试的书不参加。"""
    from sklearn.linear_model import LogisticRegression
    D = [v for k, v in json.loads(scores(False).read_text(encoding="utf8")).items() if k.endswith("|bank")]; y = [v["hit"] for v in D]; assert len(D) >= 40 and 10 <= sum(y) <= len(y) - 10, f"练习书太少，才 {len(D)} 本"
    p = np.array([v["p"] for v in D]); m = LogisticRegression(C=1.).fit(np.log(p / (100 - p))[:, None], y); (R / "data/analyst_cal.json").write_text(json.dumps([float(m.intercept_[0]), float(m.coef_[0, 0])])); print("刻度存好，用了", len(D), "本")


def main(a):
    from show_book import Chat
    exam = "--exam" in a; a = [x for x in a if x != "--exam"]
    if a[0] == "test": test(int(a[1]), exam, *([a[2].split(",")] if a[2:] else []))
    elif a[0] == "report": report(exam)
    elif a[0] == "calibrate": calibrate()
    elif a[0] == "book":
        s, b = a[1:3]; P = book_profile.build()
        with Chat() as ask: r = Case(make(s, b, P, "bank"), s, P[s, b]["genre"], f"{s}-{b}").run(text(s, b), ask, rate.MODEL)
        show(r) if r else print("没给出答案")
        print("真实：超过", P[s, b]["attention"], "% 的同类")
    elif a[0] == "file":
        with Chat() as ask: r = Case(library.Library(), a[1], a[2], "file").run([Path(f).read_text(encoding="utf8") for f in a[3:]], ask, rate.MODEL)
        show(r) if r else print("没给出答案")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
