"""每本书一份档案，多个输出，不硬压成一个分。
  python book_profile.py build            # 全部重算，写 data/profiles.csv，并看各项结果是不是一回事
  python book_profile.py show SITE ID     # 看一本
分两边，不许混：
  开头（作者能改的）：是非题、对话占比、句长……
  结果（发出去以后才有的）：关注、喜爱、黏性、产量
结果都换成 0-100 的名次，只跟同一个站的书比；同类满 8 本就只跟同类比。没有的留空，不当成 0。
不给总分，因为权重是人拍的。要分高下用 better：每一层都不输、至少一层赢，才算更好；互有输赢就说分不出。"""
import csv, json, sys
from collections import defaultdict
from pathlib import Path
R = Path(__file__).resolve().parent; sys.path.insert(0, str(R)); sys.path.insert(0, str(R / "collector"))  # collector 在前，根目录还有个旧的 collect.py
import collect, rate  # noqa: E402
from wmodel.commerce import _pct  # noqa: E402

MIN_GENRE = 8
# 各站拿哪个数字当哪一层。飞卢的鲜花数自己对不上，不用；总阅读跟章数几乎一回事（0.97），改用月阅读
LAYERS = {"17k": {"attention": "month_clicks", "liking": "month_votes"}, "faloo": {"attention": "reads_month"}, "qimao": {"attention": "reads_total", "liking": "score"},
          "jjwxc": {"attention": "comments", "liking": "favs"}, "sfacg": {"attention": "reads_total", "liking": "favs"}, "fanqie": {"attention": "reads_now"}}
RESULT = ["attention", "liking", "stickiness", "output"]
num = lambda v: float(v) if v not in (None, "") else None


def latest():
    out = {}
    for s, b, day, d in collect.db().execute("select site, book_id, day, data from snaps where state='ok' order by day"):
        if s in LAYERS: out[s, b] = {**json.loads(d), "day": day}
    return out


def build():
    P = {}
    for (s, b), d in latest().items():
        L = LAYERS[s]; at, li = num(d.get(L["attention"])), num(d.get(L.get("liking", "")))
        # 黏性：每个看的人里有多少留下来。只有收藏和阅读都有的站才算得出
        st = num(d.get("favs")) / num(d["reads_total"]) if s == "sfacg" and num(d.get("reads_total")) and num(d.get("favs")) is not None else None
        P[s, b] = {"site": s, "book_id": b, "title": d.get("title", ""), "genre": (d.get("category") or "").split(" ")[0], "day": d["day"], "first_date": d.get("first_date", ""),
                   "raw_attention": at, "raw_liking": li, "raw_stickiness": st, "raw_output": num(d.get("words")) or num(d.get("chapters"))}
    G = defaultdict(list)
    for k, p in P.items(): G[k[0], p["genre"]].append(k)
    S = defaultdict(list)
    for k in P: S[k[0]].append(k)
    for k, p in P.items():
        g = G[k[0], p["genre"]]; big = bool(p["genre"]) and len(g) >= MIN_GENRE; p["compared_with"] = f"{k[0]}{'·' + p['genre'] if big else ''} {len(g) if big else len(S[k[0]])} 本"; p["_g"] = tuple(g if big else S[k[0]])
    for x in RESULT:
        for g in {p["_g"] for p in P.values()}:
            have = [k for k in g if P[k]["raw_" + x] is not None]
            for k, v in zip(have, _pct([P[k]["raw_" + x] for k in have]) if len(have) >= MIN_GENRE else ()):
                if P[k]["_g"] == g: P[k][x] = round(100 * v, 1)
    c = collect.db(); text = {(s, b): json.loads(d) for s, b, d in c.execute("select site, book_id, data from chapter_stats")}
    qs, qver = rate.load("questions_v1"); rc = rate.db()
    for s in LAYERS:
        for b, v in rate.got(rc, s, qver).items():
            if (s, b) in P and 0 in v: P[s, b].update({"q_" + q: a[0] for q, a in v[0].items()})
    for k, p in P.items():
        p.pop("_g"); p.update({"text_" + a: b for a, b in text.get(k, {}).items()}); 
    return P


def better(p, q, layers=("attention", "liking")):
    """1：p 更好；-1：q 更好；0：分不出。只比同一个站、同一堆里的书，两本都有数的层才比。不用权重。"""
    if p["compared_with"] != q["compared_with"]: return 0
    d = [p[x] - q[x] for x in layers if p.get(x) is not None and q.get(x) is not None]
    if not d or not any(d): return 0
    return 1 if min(d) >= 0 else -1 if max(d) <= 0 else 0


def main(a):
    if a[0] == "build": collect.import_csv()
    P = build()
    if a[0] == "show":
        p = P[a[1], a[2]]; print(f"《{p['title']}》 {a[1]} {a[2]}，跟 {p['compared_with']} 比")
        for x, n in zip(RESULT, ("关注", "喜爱", "黏性", "产量")): print(f"  {n}：{'没有数据' if p.get(x) is None else '超过 %.0f%% 的同类（原数 %s）' % (p[x], format(p['raw_' + x], 'g'))}")
        q = {k[2:]: v for k, v in p.items() if k.startswith("q_")}
        print("  开头，有：", "、".join(k for k, v in q.items() if v) or "还没评", "｜没有：", "、".join(k for k, v in q.items() if not v)); return
    head = list(dict.fromkeys(k for p in P.values() for k in p)); f = R / "data/profiles.csv"
    with open(f, "w", encoding="utf-8-sig", newline="") as g: w = csv.DictWriter(g, head); w.writeheader(); w.writerows(P.values())
    print(f"\n{f}：{len(P)} 本，{len(head)} 列")
    from scipy.stats import spearmanr
    for s in LAYERS:
        X = [p for k, p in P.items() if k[0] == s]
        if not X: continue
        print(f"{s} {len(X)} 本；有数的：", {x: sum(p["raw_" + x] is not None for p in X) for x in RESULT}, "评过开头：", sum("q_want" in p for p in X))
        for i, x in enumerate(RESULT):
            for y in RESULT[i + 1:]:
                Z = [(p["raw_" + x], p["raw_" + y]) for p in X if p["raw_" + x] is not None and p["raw_" + y] is not None]
                if len(Z) >= 20 and len({z[0] for z in Z}) > 1 and len({z[1] for z in Z}) > 1: r = spearmanr(*zip(*Z)); print(f"   {x} 和 {y}：名次相关 {r.statistic:.2f}（{len(Z)} 本）")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
