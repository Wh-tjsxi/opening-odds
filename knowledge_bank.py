"""参考书库：每本书一张卡片（开头怎么写的，用自己的话），成绩另外放。评新书时只取最像的几张，不整库塞进去。
  python knowledge_bank.py build [N]        # 给还没有卡片的书做卡片，最多 N 本。断了接着做
  python knowledge_bank.py near SITE ID     # 看一本书会取到哪些参考
  python knowledge_bank.py status
做卡片的时候不知道成绩。三成作者留作考题，永远不进书库（按作者名算，同一个作者只在一边）。正文不落盘。"""
import hashlib, json, re, sqlite3, sys, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import rate, book_profile
R = Path(__file__).resolve().parent; DB = R / "data" / "bank.sqlite"; SITES = ("faloo", "qimao"); EXAM = 0.30
CARD = """你在给一章小说正文做卡片，供以后查找相似的书。只根据正文，用你自己的话，不许抄原文，不写书名和人名。每项 40 字以内，没有就写 无。
只回一个 JSON：{"open":"开场是什么事","want":"主角要什么","hook":"让人想看下去的具体疑问或悬念","payoff":"这章兑现了什么","flaw":"最大的毛病","setup":"设定和身份，比如 重生、赘婿、系统、民国捉鬼","tags":["3到6个短标签"]}"""
KEYS = ("open", "want", "hook", "payoff", "flaw", "setup"); NAME = dict(zip(KEYS, ("开场", "目标", "悬念", "兑现", "毛病", "设定")))


def db():
    c = sqlite3.connect(DB, timeout=60); c.execute("create table if not exists cards(site, book_id, text_hash, model, card, cost, at, primary key(site, book_id))"); return c


def is_exam(author): return int(hashlib.sha256(("exam-v1" + author.strip()).encode()).hexdigest(), 16) % 1000 < EXAM * 1000


def result(p):
    """同站同类里的关注名次：前三分之一算火，后三分之一算冷。"""
    a = p.get("attention"); return None if a is None else "火" if a >= 66.7 else "冷" if a <= 33.3 else "中"


def words(card, genre): return " ".join([genre, *(str(card[k]) for k in KEYS), *map(str, card["tags"])])


def near(card, genre, items, k=5):
    """items: [{key, genre, res, card}]。同类优先，火的冷的各取 k 张最像的。同样的输入永远同样的结果。"""
    from sklearn.feature_extraction.text import TfidfVectorizer
    items = sorted((x for x in items if x["res"] in ("火", "冷")), key=lambda x: x["key"])
    if not items: return []
    M = TfidfVectorizer(analyzer="char", ngram_range=(2, 3), sublinear_tf=True).fit_transform([words(x["card"], x["genre"]) for x in items] + [words(card, genre)])
    sim = (M[:-1] @ M[-1].T).toarray().ravel(); o = sorted(range(len(items)), key=lambda i: (items[i]["genre"] != genre, -sim[i], items[i]["key"])); out = []
    for r in ("火", "冷"): out += [{**items[i], "sim": round(float(sim[i]), 3)} for i in [i for i in o if items[i]["res"] == r][:k]]
    return sorted(out, key=lambda x: -x["sim"])


def as_text(refs): return "\n".join(f"{n}. 【{x['res']}】{x['genre']}｜" + "；".join(f"{NAME[k]}：{x['card'][k]}" for k in KEYS) for n, x in enumerate(refs, 1))


def bank(P=None):
    P = P or book_profile.build()
    return [{"key": f"{s}-{b}", "genre": P[s, b]["genre"], "res": result(P[s, b]), "card": json.loads(c)} for s, b, c in db().execute("select site, book_id, card from cards") if (s, b) in P]


def parse(s):
    c = json.loads(re.search(r"\{.*\}", s, re.S)[0]); assert all(isinstance(c[k], str) and c[k] for k in KEYS) and isinstance(c["tags"], list); return {**{k: c[k][:80] for k in KEYS}, "tags": [str(t)[:12] for t in c["tags"]][:6]}


def copied(card, text, n=14):
    """卡片里有没有连着 n 个字跟正文一样，有就是抄了。"""
    z = lambda s: re.sub(r"[^\u4e00-\u9fff]", "", s); t = z(text); return any(z(card[k])[i:i + n] in t for k in KEYS for i in range(len(z(card[k])) - n + 1))


def build(limit=10 ** 6):
    from show_book import ask
    c = db(); have = {tuple(x) for x in c.execute("select site, book_id from cards")}; L = threading.Lock(); S = {"ok": 0, "bad": 0, "none": 0, "cost": 0.}
    todo = {s: [b for b, r in sorted(rate.books(s).items(), key=lambda x: hashlib.sha256(x[0].encode()).hexdigest()) if (s, b) not in have and r["author"] and not is_exam(r["author"]) and r["ch1_url"] and (s != "qimao" or r["ch1_chars"])][:limit // len(SITES)] for s in SITES}
    print("要做", {s: len(v) for s, v in todo.items()}, flush=True)
    def one(s, b, ps):
        t = "\n".join(ps)
        for _ in range(2):
            try:
                a, cost = ask(CARD, t[:9000], rate.MODEL); S["cost"] += cost; card = parse(a)
                if copied(card, t): continue
                with L: k = db(); k.execute("insert or replace into cards values(?,?,?,?,?,?,datetime('now','localtime'))", (s, b, hashlib.sha256(t.encode()).hexdigest()[:16], rate.MODEL, json.dumps(card, ensure_ascii=False), cost)); k.commit(); S["ok"] += 1
                return
            except (Exception, SystemExit) as e: err = f"{type(e).__name__} {str(e)[:80]}"
        S["bad"] += 1; print("没做成", s, b, locals().get("err", "抄了原文"), flush=True)
    with ThreadPoolExecutor(8) as ex, ThreadPoolExecutor(len(SITES)) as fx:
        def site(s):
            miss = 0
            for b in todo[s]:
                try: ps = rate.text_of(s, b); miss = 0
                except Exception as e:
                    ps = []; miss += 1; print("没读到", s, b, str(e)[:80], flush=True)
                    if "429" in str(e) or miss >= 2: print("停下", s, flush=True); return
                if len("".join(ps)) < 500: S["none"] += 1
                else: ex.submit(one, s, b, ps)
        list(fx.map(site, SITES))
    print("做成 %(ok)d，没做成 %(bad)d，正文太短或没有 %(none)d，花费估算 $%(cost).2f" % S); status()


def status():
    B = bank(); print("书库", len(B), "张：", {r: sum(x["res"] == r for x in B) for r in ("火", "中", "冷")})
    for s in SITES: a = rate.books(s).values(); print(s, "留作考题", sum(is_exam(r["author"]) for r in a), "/", len(a))


def main(a):
    if a[0] == "build": build(int(a[1]) if a[1:] else 10 ** 6)
    elif a[0] == "status": status()
    elif a[0] == "near":
        P = book_profile.build(); B = bank(P); me = next(x for x in B if x["key"] == f"{a[1]}-{a[2]}"); refs = near(me["card"], me["genre"], [x for x in B if x is not me])
        print("这本：", as_text([{**me, "res": "?"}])); print("\n取到的参考：\n" + as_text(refs)); print("\n一共", len(as_text(refs)), "字")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
