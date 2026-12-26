"""数据准备：一本书 = 前几章的数字 + 真实成绩。
  python pairs.py get SITE [N]     # 读前 3 章，变成数字存下来。断了接着跑
  python pairs.py status
正文只在内存里。存的是：语言模型算出的数字、字数等基本数、正文指纹。成绩不在这里，训练时从 book_profile 取。"""
import hashlib, json, re, sqlite3, sys, time, urllib.error
from pathlib import Path
from urllib.parse import urljoin
import rate  # 先载入它，路径才对
import chapters as ch, lxml.html, trafilatura
from protego import Protego
R = Path(__file__).resolve().parent; DB = R / "data" / "pairs.sqlite"
SITES = ("faloo", "qimao"); CHAPTERS, CHUNK, DELAY, MIN = 3, 450, 8, 300
MODEL = "BAAI/bge-base-zh-v1.5"; REV = (R / "data" / "model_revision.txt")  # 版本钉死，换了就要全部重算


def db():
    c = sqlite3.connect(DB, timeout=60); c.execute("create table if not exists chapters(site, book_id, n, url, chars, text_hash, stats, vec blob, dim, model, at, primary key(site, book_id, n))"); return c


def chunks(ps):
    """按段落拼成不超过 CHUNK 字的块，太长的段落切开。"""
    out, cur = [], ""
    for p in ps:
        for x in [p[i:i + CHUNK] for i in range(0, len(p), CHUNK)]:
            if len(cur) + len(x) > CHUNK: out.append(cur); cur = ""
            cur += x
    return out + [cur] if cur else out


BEG = re.compile(r"求(个|一波|一下|点|各种)?(收藏|鲜花|月票|推荐票|评价|打赏|订阅|追读|催更|五星)")


def paras(page):
    """正文段落。去掉站方声明和求票求打赏的短句，那些不是故事。"""
    ps = [x.strip() for x in (trafilatura.extract(page, include_comments=False) or "").split("\n") if x.strip()]
    if "飞卢小说网声明" in ps: ps = ps[:ps.index("飞卢小说网声明")]
    return [x for x in ps if not (len(x) <= 60 and BEG.search(x))]


def next_url(page, url):
    """页面上写着“下一章”的普通链接。没有就是没有，不猜。"""
    for a in lxml.html.fromstring(page).iterfind(".//a[@href]"):
        if a.text_content().strip().startswith("下一章") and not a.get("href").startswith("javascript"): return urljoin(url, a.get("href"))


def first_url(site, r, get):
    if site != "qimao": return r["ch1_url"]
    b = r["book_id"]; m = re.search(r'continue_read_url:"([^"]+)"', get(f"https://www.qimao.com/shuku/{b}/")); u = m and m[1].replace("\\u002F", "/")
    return u if u and re.fullmatch(rf"https://www\.qimao\.com/shuku/{b}-\d+/", u) else None


def has_prev(page): return any(a.text_content().strip().startswith("上一章") and re.search(r"\d+-\d+", a.get("href")) for a in lxml.html.fromstring(page).iterfind(".//a[@href]"))


def opening(site, r, get, n=CHAPTERS):
    """[(网址, 段落)]。中间断了就只返回读到的。"""
    out, u, seen = [], first_url(site, r, get), set()
    while u and u not in seen and len(out) < n:
        seen.add(u); page = get(u); ps = paras(page)
        if site == "qimao" and not out and has_prev(page): break  # 不是第一章，不要
        if len("".join(ps)) < MIN: break
        out.append((u, ps)); u = next_url(page, u)
    return out


def getter(site):
    rp = {}
    def get(u):
        root = urljoin(u, "/robots.txt")
        if root not in rp: rp[root] = Protego.parse(ch.get(root)); time.sleep(DELAY)
        if not rp[root].can_fetch(u, ch.k.AGENT): raise PermissionError(f"robots.txt 不许读 {u}")
        try: return ch.get(u)
        finally: time.sleep(DELAY)
    return get


def main(site, limit=10 ** 6):
    from sentence_transformers import SentenceTransformer
    import numpy as np
    rev = REV.read_text().strip(); M = SentenceTransformer(MODEL, revision=rev, device="cpu"); c = db(); get = getter(site); bad = ok = 0
    have = {b for b, in c.execute("select book_id from chapters where site=?", (site,))}
    todo = [r for b, r in sorted(rate.books(site).items(), key=lambda x: hashlib.sha256(x[0].encode()).hexdigest()) if b not in have and r.get("ch1_url") and (site != "qimao" or r["ch1_chars"])][:int(limit)]
    print(site, "要读", len(todo), "本", flush=True)
    for r in todo:
        try: O = opening(site, r, get); bad = 0
        except PermissionError as e: print(e, flush=True); continue
        except Exception as e:
            bad += 1; print("没读到", site, r["book_id"], type(e).__name__, str(e)[:80], flush=True)
            if getattr(e, "code", 0) == 429 or bad >= 2: print("停下", site, flush=True); return
            continue
        rows = []
        for n, (u, ps) in enumerate(O, 1):
            t = "\n".join(ps); v = np.asarray(M.encode(chunks(ps), normalize_embeddings=True), dtype="float32")
            rows.append((site, r["book_id"], n, u, len(t), hashlib.sha256(t.encode()).hexdigest()[:16], json.dumps(ch.basic(t)), v.tobytes(), v.shape[1], f"{MODEL}@{rev[:12]}"))
        c.executemany("insert or replace into chapters values(?,?,?,?,?,?,?,?,?,?,datetime('now','localtime'))", rows); c.commit(); ok += bool(rows)
        print(site, r["book_id"], [x[4] for x in rows], flush=True)
    print(site, "存好", ok, "本", flush=True)


def status():
    for s, n, k in db().execute("select site, n, count(*) from chapters group by site, n"): print(s, f"第 {n} 章", k, "本")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["get"]: main(*a[1:])
    elif a == ["status"]: status()
    else: sys.exit(__doc__)
