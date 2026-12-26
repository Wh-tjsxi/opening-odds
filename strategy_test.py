"""几种评法比一比：同站同类，一本火的配一本没人看的，看哪种评法挑得准。
  python strategy_test.py pick      # 先定名单，写进 reports/strategy_pairs.json，定了就不改
  python strategy_test.py run       # 评分，结果存 reports/strategy_scores.json，断了接着跑
  python strategy_test.py report
正文只在内存里。"""
import json, re, sys, threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
import rate
R = Path(__file__).resolve().parent; PAIRS, OUT = R / "reports/strategy_pairs.json", R / "reports/strategy_scores.json"
FIELD = {"qimao": "reads_total", "faloo": "reads_month"}; PER_SITE = 15
RUBRIC = """你替一个网文平台估计读者反应。只看给你的第一章正文，每段前有编号。照下面的标准打分，不要客气，整个范围都要用。
hook：2=前 10 段没有事发生；5=有事但常见，猜得到后面；8=前 5 段就有一个非知道答案不可的具体疑问。
drive：2=主角没有目标；5=有目标但不急；8=目标具体，有期限或代价，主角自己在推动。
payoff：2=没有任何兑现；5=有小兑现；8=铺垫以后有一次痛快又意外的兑现。
fresh：2=设定和同类书一样；5=老设定有一点新；8=一句话就能说清、没见过的新设定。
read：2=大段背景，读着累；5=顺但平；8=画面清楚，一口气读完。
next100：100 个常看这类书的手机读者，读完这章有几个会点第二章，0 到 100。
只回一个 JSON：{"hook":,"drive":,"payoff":,"fresh":,"read":,"next100":}"""
DUEL = """下面是两本同类网文的第一章，甲和乙。一本后来很多人看，一本没什么人看。只根据正文判断，哪一本更可能是很多人看的那本。
想的是常看这类书的手机读者会不会一直追下去，不是文笔高低。不许说分不出。只回一个 JSON：{"pick":"甲" 或 "乙"}"""

NOTE = """用你自己的话记下这章开头是怎么抓人或赶人的，不许抄原文，不写书名和人名，80 字以内。写清：开场是什么事，主角要什么，有没有兑现，最大的毛病。只回一个 JSON：{"note":"..."}"""
BANK = DUEL + "\n先看【参考书库】：同一个网站上别的书，已经知道结果。想想火的和冷的差在哪，再判断，但不要生搬硬套。"


def bank(P, i, n):
    """给第 i 对找参考：同一个站的别的对，同类的排前面。第 i 对自己的两本书永远不在里面。"""
    me = {P[i]["top"], P[i]["low"]}; o = [k for k in range(len(P)) if k != i and P[k]["site"] == P[i]["site"] and not me & {P[k]["top"], P[k]["low"]}]
    return sorted(o, key=lambda k: (P[k]["genre"] != P[i]["genre"], k))[:n]


def pick():
    if PAIRS.exists(): sys.exit("名单已经定了，不改")
    c = rate.db(); used = {(s, b) for s, b in c.execute("select distinct site, book_id from runs")}; out = []
    for s, f in FIELD.items():
        G = defaultdict(list)
        for b, r in rate.books(s).items():
            if (s, b) not in used and r["ch1_url"] and (s != "qimao" or r["ch1_chars"]) and r[f] != "" and r["category"]: G[r["category"].split()[0]].append((float(r[f]), b))
        for g in G.values(): g.sort(key=lambda x: (-x[0], x[1]))
        P, k = [], 0
        while len(P) < PER_SITE and k < 50:  # 每一类轮流出一对：最火的配最冷的，再往里收
            for g, v in sorted(G.items()):
                if len(P) < PER_SITE and k < len(v) // 3 and v[k][0] >= 3 * max(1, v[-1 - k][0]): P.append({"site": s, "genre": g, "top": v[k][1], "low": v[-1 - k][1], "top_n": v[k][0], "low_n": v[-1 - k][0]})
            k += 1
        out += P
    PAIRS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf8")
    for p in out: print(p["site"], p["genre"], f"{p['top_n']:.0f}", "对", f"{p['low_n']:.0f}")
    print(len(out), "对")


def run():
    from show_book import ask
    P = json.loads(PAIRS.read_text(encoding="utf8")); D = json.loads(OUT.read_text(encoding="utf8")) if OUT.exists() else {}; L = threading.Lock(); T = {}
    def fetch(s):
        for p in P:
            for b in (p["top"], p["low"]):
                if p["site"] == s:
                    try: T[s, b] = rate.text_of(s, b)
                    except Exception as e: print("没读到", s, b, type(e).__name__, str(e)[:80], flush=True); T[s, b] = []
    with ThreadPoolExecutor(2) as ex: list(ex.map(fetch, FIELD))
    print("第一章读到", sum(len("".join(t)) >= 500 for t in T.values()), "/", len(T), flush=True)
    num = lambda t: "\n".join(f"[{i}] {x}" for i, x in enumerate(t, 1)); js = lambda s: json.loads(re.search(r"\{.*\}", s, re.S)[0]); jobs = []
    Q = {v: rate.load(v)[0] for v in ("questions_v1", "questions_v2")}; cut = lambda t: "\n".join(t)[:6000]
    for i, p in enumerate(P):
        A, B = T[p["site"], p["top"]], T[p["site"], p["low"]]
        if min(len("".join(A)), len("".join(B))) < 500: continue
        for w, t in (("top", A), ("low", B)):
            h = "".join(t); talk = sum(map(len, re.findall(r"[“「\"][^”」\"]*[”」\"]", h))); D[f"{i}|{w}|text"] = [len(h), talk / len(h), len(h) / max(1, len(re.findall(r"[。！？!?…]+", h))), len(h) / len(t)]
            for v, q in Q.items(): jobs.append((f"{i}|{w}|{v}", rate.SYSTEM + "\n".join(f"{k}：{x}" for k, x in q.items()), num(t), lambda s, q=q, n=len(t): {k: a[0] for k, a in rate.parse(s, q, n).items()}))
            jobs.append((f"{i}|{w}|note", NOTE, num(t), lambda s: str(js(s)["note"])[:200]))
            jobs.append((f"{i}|{w}|rubric", RUBRIC, num(t), lambda s: {k: float(js(s)[k]) for k in ("hook", "drive", "payoff", "fresh", "read", "next100")}))
        # 两种顺序各问一次；答案换算成“选了火的那本”
        jobs.append((f"{i}|duel|1", DUEL, f"【甲】\n{cut(A)}\n\n【乙】\n{cut(B)}", lambda s: int({"甲": 1, "乙": 0}[js(s)["pick"]])))
        jobs.append((f"{i}|duel|2", DUEL, f"【甲】\n{cut(B)}\n\n【乙】\n{cut(A)}", lambda s: int({"甲": 0, "乙": 1}[js(s)["pick"]])))
    def do(j):
        k, sysm, body, f = j
        if k in D: return 0
        for _ in range(2):
            try: s, cost = ask(sysm, body, rate.MODEL); v = f(s); break
            except (Exception, SystemExit) as e: v = None; err = f"{type(e).__name__} {e}"
        if v is None: print("作废", k, err[:120], flush=True); return 0
        with L: D[k] = v; D["cost"] = D.get("cost", 0) + cost; OUT.write_text(json.dumps(D, ensure_ascii=False), encoding="utf8")
        return 1
    with ThreadPoolExecutor(10) as ex: print("新评", sum(ex.map(do, jobs)), "/", len(jobs), flush=True)
    jobs = []
    for i, p in enumerate(P):
        A, B = T[p["site"], p["top"]], T[p["site"], p["low"]]
        if min(len("".join(A)), len("".join(B))) < 500: continue
        N = "\n".join(f"{'火' if w == 'top' else '冷'}（{P[k]['genre']}）：{D[f'{k}|{w}|note']}" for k in bank(P, i, 7) for w in (("top", "low") if k % 2 else ("low", "top")) if f"{k}|{w}|note" in D)
        X = "\n\n".join(f"例（{'火' if w == 'top' else '冷'}，{P[k]['genre']}）\n{cut(T[P[k]['site'], P[k][w]])[:1500]}" for k in bank(P, i, 2) for w in (("top", "low") if k % 2 else ("low", "top")))
        for name, ref in (("bank", N), ("shots", X)):
            for o, (a, b, m) in enumerate(((A, B, {"甲": 1, "乙": 0}), (B, A, {"甲": 0, "乙": 1})), 1):
                jobs.append((f"{i}|{name}|{o}", BANK, f"【参考书库】\n{ref}\n\n【甲】\n{cut(a)}\n\n【乙】\n{cut(b)}", lambda s, m=m: m[js(s)["pick"]]))
    with ThreadPoolExecutor(10) as ex: print("参考书库", sum(ex.map(do, jobs)), "/", len(jobs), flush=True)
    report()


def report():
    from wmodel.core import fit_logit
    P = json.loads(PAIRS.read_text(encoding="utf8")); D = json.loads(OUT.read_text(encoding="utf8")); S = {}
    win = lambda a, b: 1. if a > b else .5 if a == b else 0.
    ok = [i for i in range(len(P)) if all(f"{i}|{w}|{v}" in D for w in ("top", "low") for v in ("text", "questions_v1", "questions_v2", "rubric")) and f"{i}|duel|1" in D and f"{i}|duel|2" in D]
    for v in ("questions_v1", "questions_v2"): S[v + " 数是的题"] = [win(sum(D[f"{i}|top|{v}"].values()), sum(D[f"{i}|low|{v}"].values())) for i in ok]
    dims = ("hook", "drive", "payoff", "fresh", "read"); S["有标准的打分，五项相加"] = [win(sum(D[f"{i}|top|rubric"][d] for d in dims), sum(D[f"{i}|low|rubric"][d] for d in dims)) for i in ok]
    S["估多少人点第二章"] = [win(D[f"{i}|top|rubric"]["next100"], D[f"{i}|low|rubric"]["next100"]) for i in ok]; S["两本对比，两种顺序"] = [(D[f"{i}|duel|1"] + D[f"{i}|duel|2"]) / 2 for i in ok]
    for n, t in (("bank", "对比，加参考书库（笔记）"), ("shots", "对比，加真实例子（正文）")): S[t] = [(D[f"{i}|{n}|1"] + D[f"{i}|{n}|2"]) / 2 for i in ok if f"{i}|{n}|1" in D and f"{i}|{n}|2" in D]
    def loo(vec):  # 每次留一对出来考，用别的对练
        X = {(i, w): vec(D, i, w) for i in ok for w in ("top", "low")}; r = []
        for i in ok:
            K = [k for k in X if k[0] != i]; f = fit_logit(np.array([X[k] for k in K], float), np.array([k[1] == "top" for k in K], int), np.ones(len(K)), 3.); a, b = f(np.array([X[i, "top"], X[i, "low"]], float)); r.append(win(a, b))
        return r
    S["不用 AI：字数、对话、句长、段长"] = loo(lambda D, i, w: D[f"{i}|{w}|text"])
    g = np.random.default_rng(0); print(f"\n{len(ok)} 对，瞎猜 50%。括号里是 95% 区间")
    for k, v in S.items():
        if len(v) != len(ok): print("  没评全", k, len(v)); continue
        v = np.array(v); m = [g.choice(v, len(v)).mean() for _ in range(4000)]; site = " ".join(f"{s} {np.mean([x for x, i in zip(v, ok) if P[i]['site'] == s]):.0%}" for s in FIELD); print(f"  {v.mean():4.0%} ({np.quantile(m, .025):.0%}-{np.quantile(m, .975):.0%})  {k}   [{site}]")
    print("对比时两种顺序答案一致：", f"{np.mean([D[f'{i}|duel|1'] == D[f'{i}|duel|2'] for i in ok]):.0%}")
    for v in ("questions_v1", "questions_v2"):
        print(v, "每题答是的比例，火的 / 冷的："); print("  " + "，".join(f"{q} {np.mean([D[f'{i}|top|{v}'][q] for i in ok]):.0%}/{np.mean([D[f'{i}|low|{v}'][q] for i in ok]):.0%}" for q in D[f"{ok[0]}|top|{v}"]))
    print("打分均值，火的 / 冷的：", "，".join(f"{d} {np.mean([D[f'{i}|top|rubric'][d] for i in ok]):.1f}/{np.mean([D[f'{i}|low|rubric'][d] for i in ok]):.1f}" for d in dims + ("next100",)))
    print("字数，火的 / 冷的：", *(round(np.median([D[f"{i}|{w}|text"][0] for i in ok])) for w in ("top", "low")), f" 花费估算 ${D.get('cost', 0):.2f}")


if __name__ == "__main__":
    {"pick": pick, "run": run, "report": report}[sys.argv[1]]() if len(sys.argv) > 1 else sys.exit(__doc__)
