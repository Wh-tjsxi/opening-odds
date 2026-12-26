"""分析师的资料库：每本书的前 3 章原文 + 真实成绩。只在本机私下分析用，不外传、不上传到任何网站。
  python library.py get SITE [N]        # 收前 3 章，断了接着收
  python library.py status
给分析师的工具，全是代码算的：odds 起点概率，find 全文找书（火的冷的一样多），read 读整本开头。
留作考题的作者，三个工具都看不到。"""
import hashlib, os, sqlite3, sys
from pathlib import Path
import rate, book_profile, pairs, knowledge_bank as kb
R = Path(__file__).resolve().parent; DB = R / "data" / "library.sqlite"; SITES = ("faloo", "qimao")


def db(path=None):
    p = Path(path or DB); c = sqlite3.connect(p, timeout=60); os.chmod(p, 0o600)
    c.execute("create table if not exists chapters(site, book_id, n, url, text, hash, at, primary key(site, book_id, n))")
    c.execute("create virtual table if not exists fts using fts5(site unindexed, book_id unindexed, n unindexed, text, tokenize='trigram')"); return c


def save(c, site, book, O):
    for n, (u, ps) in enumerate(O, 1):
        t = "\n".join(ps); c.execute("delete from fts where site=? and book_id=? and n=?", (site, book, n))
        c.execute("insert or replace into chapters values(?,?,?,?,?,?,datetime('now','localtime'))", (site, book, n, u, t, hashlib.sha256(t.encode()).hexdigest()[:16])); c.execute("insert into fts values(?,?,?,?)", (site, book, n, t))
    c.commit()


def get(site, limit=10 ** 6):
    c = db(); have = {b for b, in c.execute("select distinct book_id from chapters where site=?", (site,))}; g = pairs.getter(site); bad = ok = none = 0
    todo = [r for b, r in sorted(rate.books(site).items(), key=lambda x: hashlib.sha256(x[0].encode()).hexdigest()) if b not in have and r.get("ch1_url") and (site != "qimao" or r["ch1_chars"])][:int(limit)]
    print(site, "要收", len(todo), "本", flush=True)
    for r in todo:
        try: O = pairs.opening(site, r, g); bad = 0
        except PermissionError as e: print(e, flush=True); none += 1; continue
        except Exception as e:
            bad += 1; print("没读到", site, r["book_id"], type(e).__name__, str(e)[:80], flush=True)
            if getattr(e, "code", 0) == 429 or bad >= 2: print("停下", site, flush=True); break
            continue
        if O: save(c, site, r["book_id"], O); ok += 1
        else: none += 1
        print(site, r["book_id"], [sum(map(len, ps)) for _, ps in O], flush=True)
    print(site, "收好", ok, "本，没有正文", none, "本", flush=True)


class Library:
    """分析师看到的书。hide：另外要藏起来的 (站, 书)。only：只许用这些书。考题作者永远藏着。"""
    def __init__(self, c=None, P=None, hide=(), only=None):
        self.c = c or db(); P = P or book_profile.build(); B = {s: rate.books(s) for s in SITES} if P and c is None else None
        have = {(s, b) for s, b in self.c.execute("select distinct site, book_id from chapters")}
        author = lambda s, b: B[s][b]["author"] if B and b in B[s] else P[s, b].get("author", "")
        self.P = {k: {**P[k], "res": kb.result(P[k])} for k in have if k in P and k not in set(hide) and (only is None or k in only) and author(*k) and not kb.is_exam(author(*k))}

        self.all = {k: kb.result(p) for k, p in P.items() if k not in set(hide)}; self.genre = {k: P[k]["genre"] for k in self.all}

    def start(self, site, genre):
        """起点概率：这一类所有有成绩的书里火的占几成。不看资料库，因为资料库里火的收多了。不到 8 本就按定义算三分之一。"""
        x = [r for k, r in self.all.items() if r and k[0] == site and self.genre[k] == genre]; return x.count("火") / len(x) if len(x) >= 8 else 1 / 3

    def pool(self, site=None, genre=None): return {k: p for k, p in self.P.items() if (not site or k[0] == site) and (not genre or p["genre"] == genre) and p["res"]}

    def odds(self, site, genre):
        x = [p["res"] for p in self.pool(site, genre).values()]; return {"books": len(x), **{r: x.count(r) for r in ("火", "中", "冷")}}

    def find(self, words, site=None, genre=None, k=5):
        """words：几个词，每个至少 3 个字。火的冷的各最多 k 本；哪边不够就如实给少的。"""
        w = [x.replace('"', "") for x in words if len(x.replace('"', "")) >= 3]; assert w, "每个词至少 3 个字"
        P = self.pool(site, genre); out = {"火": [], "冷": []}
        for s, b, n, _ in self.c.execute("select site, book_id, n, rank from fts where fts match ? order by rank, site, book_id, n", (" OR ".join(f'"{x}"' for x in w),)):
            r = P.get((s, b), {}).get("res")
            if r in out and len(out[r]) < k and (s, b) not in [x[:2] for x in out[r]]: out[r].append((s, b, n))
        return out

    def read(self, site, book):
        if (site, book) not in self.P: raise KeyError("没有这本，或者不许看")
        return [t for t, in self.c.execute("select text from chapters where site=? and book_id=? order by n", (site, book))]


def status():
    c = db(); L = Library()
    for s, b, n in c.execute("select site, count(distinct book_id), sum(length(text)) from chapters group by site"): print(s, b, "本，", n, "字")
    print("分析师能看", len(L.P), "本：", {r: sum(p["res"] == r for p in L.P.values()) for r in ("火", "中", "冷")})


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["get"]: get(*a[1:])
    elif a == ["status"]: status()
    else: sys.exit(__doc__)
