"""商业分 0-100。真实订阅数不公开，用公开指标代替，只在同一批（同分类、同时期开书）里比名次。"""
import re
import numpy as np
WEIGHT = {"hotsales": 0.35, "tickets": 0.35, "premium": 0.15, "favs": 0.15}  # 花钱的占 85%，先定死，不调
DIG = {c: i for i, c in enumerate("零一二三四五六七八九")}; DIG["两"] = 2

def cn(s):
    """十五万 -> 150000；五千 -> 5000；10 -> 10"""
    if re.fullmatch(r"\d+(\.\d+)?", s): return int(float(s))
    if "万" in s:
        a, b = s.split("万", 1); return cn(a or "一") * 10000 + (cn(b) if b else 0)
    t, n = 0, 0
    for c in s:
        if c in DIG: n = DIG[c]
        elif c in "十百千": t += (n or 1) * {"十": 10, "百": 100, "千": 1000}[c]; n = 0
        else: raise ValueError(s)
    return t + n

def badge(text):
    """徽章墙页面的文字 -> 最高月票、最高收藏、有没有精品徽章"""
    g = lambda pat: max([cn(x) for x in re.findall(pat, text)] or [0])
    return {"tickets": g(r"累积获得([\d.零一二三四五六七八九两十百千万]+)张月票"),
            "favs": g(r"累积获得([\d.零一二三四五六七八九两十百千万]+)个收藏"),
            "premium": int("精品频道" in text)}

def _pct(v):
    v = np.asarray(v, float); n = len(v)
    return np.array([0.0 if n < 2 else ((v < x).sum() + ((v == x).sum() - 1) / 2) / (n - 1) for x in v])

def scores(items):
    """items: [{cohort, hotsales_rank 或 None, tickets, favs, premium}]"""
    out = np.zeros(len(items))
    for c in {i["cohort"] for i in items}:
        ix = [k for k, i in enumerate(items) if i["cohort"] == c]
        col = {"hotsales": [0 if items[k]["hotsales_rank"] is None else 1000 - items[k]["hotsales_rank"] for k in ix],
               **{m: [items[k][m] for k in ix] for m in ("tickets", "favs", "premium")}}
        out[ix] = 100 * sum(w * _pct(col[m]) for m, w in WEIGHT.items())
    return out

def tier(i, age_days, idle_days):
    """五档，从爆到死。idle_days 是多少天没更新。
    top   上过畅销榜，或月票满一万
    high  有精品徽章，或月票满一千
    mid   有月票里程碑，没到一千
    low   开书满 60 天，没有月票里程碑，但还在更新，或有收藏里程碑
    dead  完全扑街：开书满 60 天，什么里程碑都没有，停更满 30 天
    不满 60 天又没起色的记 too_young，不下结论。"""
    if i["hotsales_rank"] is not None or i["tickets"] >= 10000: return "top"
    if i["premium"] or i["tickets"] >= 1000: return "high"
    if i["tickets"] > 0: return "mid"
    if age_days < 60: return "too_young"
    return "dead" if i["favs"] == 0 and idle_days >= 30 else "low"

QUOTA = {"top": 200, "high": 200, "mid": 200, "low": 200, "dead": 200}
