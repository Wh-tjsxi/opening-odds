"""第一章处理，跟收数字的分开。正文只在内存里过一遍，只存量出来的数。
  python chapters.py SITE N                    # 量 N 本的第一章
  python chapters.py SITE N --with 模块:函数    # 换成自己的处理：函数收正文，返回一个 dict，不许把正文放进去
默认的处理不用模型，不花额度。"""
import importlib, json, re, ssl, sys, time, urllib.error, urllib.request
from urllib.parse import urljoin
import certifi, trafilatura
from protego import Protego
import collect as k


def basic(t):
    """字数、段数、对话占比、句长。"""
    ps = [p for p in t.split("\n") if p.strip()]; han = len(re.findall(r"[\u4e00-\u9fff]", t)); sents = [s for s in re.split(r"[。！？!?…]+", t) if s.strip()]
    talk = sum(map(len, re.findall(r"[“「\"][^”」\"]*[”」\"]", t)))
    return {"han": han, "paragraphs": len(ps), "dialogue_share": round(talk / max(1, len(t)), 3), "sentence_len": round(han / max(1, len(sents)), 1)}


def get(url):
    raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": k.AGENT}), timeout=30, context=ssl.create_default_context(cafile=certifi.where())).read()
    return raw.decode("gb18030" if re.search(rb"charset=[\"']?gb", raw[:4000], re.I) else "utf8", "replace")


def main(site, n, *rest):
    if not k.SITES[site].get("chapter"): sys.exit(f"{site} 的第一章没有接法，看能力表")
    f = basic
    if rest[:1] == ("--with",): m, g = rest[1].split(":"); f = getattr(importlib.import_module(m), g)
    c = k.db(); todo = []
    for b, d in c.execute("select book_id, data from snaps where site=? and state='ok' and book_id not in (select book_id from chapter_stats where site=?) group by book_id", (site, site)):
        d = json.loads(d); u = d.get("ch1_url") or d.get("ch1_path")
        if u: todo.append((b, urljoin(k.SITES[site]["book"], u)))
    if not todo: sys.exit("没有要量的")
    rp = Protego.parse(get(urljoin(todo[0][1], "/robots.txt")))
    for b, u in todo[:int(n)]:
        if not rp.can_fetch(u, k.AGENT): sys.exit(f"robots.txt 不许读 {u}")
        time.sleep(k.opt(site, "delay"))
        try: page = get(u)
        except urllib.error.HTTPError as e: sys.exit(f"停下：{e.code} {u}")
        text = trafilatura.extract(page, include_comments=False) or ""; r = f(text)
        c.execute("insert or replace into chapter_stats values(?,?,?,datetime('now','localtime'),?)", (site, b, u, json.dumps(r, ensure_ascii=False))); c.commit()
        print(site, b, r, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:]) if len(sys.argv) > 2 else sys.exit(__doc__)
