"""抽一本书给人核对：网页上看到的，和我们存的，并排放。
  python show_book.py 17k 3660517 [--judge]   # 指定一本；--judge 再让评审打分（两次打分，一次说理由，一次查盲）
  python show_book.py random [站] [--judge]   # 随机抽一本
  python show_book.py audit N|all [站...]     # 每站随机抽 N 本，自动对，报对上多少
网页用真浏览器打开，取人眼看得到的字，跟收集器的读法分开。正文不落盘。"""
import csv, html, json, os, random, re, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
R = Path(__file__).resolve().parent; sys.path.insert(0, str(R / "collector"))
import chapters, collect, trafilatura  # noqa: E402
from lxml import html as LX  # noqa: E402

# 字段：(中文名, 网页上的标签, 数字在标签前面还是后面)
SEE = {"17k": {"week_clicks": ("本周点击", "本周点击", "后"), "month_clicks": ("本月点击", "本月点击", "后"), "week_votes": ("周推荐票", "周推荐票", "后"), "month_votes": ("月推荐票", "月推荐票", "后")},
       "faloo": {"reads_month": ("月阅读", "月阅读数", "后"), "reads_total": ("总阅读", "总阅读数", "后"), "votes_month": ("月鲜花", "月鲜花数", "后"), "votes_total": ("总鲜花", "总鲜花数", "后")},
       "qimao": {"words": ("字数", "字", "前"), "reads_total": ("阅读", "次阅读", "前"), "votes_total": ("人气", "累计人气值", "前"), "score": ("评分", "分", "前"), "chapters": ("章数", "作品目录", "后")}}
JUDGE_KEYS = ["first_event", "stake", "ability", "named", "rules", "win", "hook", "creep", "clear", "pace", "prose", "want", "sign"]


def saved(site):
    return [r for r in csv.DictReader(open(R / f"data/books_{site}.csv", encoding="utf8")) if r["state"] == "ok"]


def seen(text, label, side):
    """在人眼看到的字里找数。返回 (数, 原样的那一小段)。"""
    n = r"(\d[\d,]*(?:\.\d+)?)\s*(万|亿)?"
    m = re.search(n + r"\s*" + label, text) if side == "前" else re.search(label + r"\s*[：:]?\s*" + n, text)
    if not m: return None, ""
    return float(m[1].replace(",", "")) * {"万": 1e4, "亿": 1e8}.get(m[2], 1), re.sub(r"\s+", " ", m[0])


def look(site, books, gap=10):
    """打开真网页，逐项对。"""
    from playwright.sync_api import sync_playwright
    out = []
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(user_agent=collect.AGENT, locale="zh-CN")
        for k, r in enumerate(books):
            if k: time.sleep(gap)
            url = collect.SITES[site]["book"].format(r["book_id"]); 
            try: resp = pg.goto(url, wait_until="domcontentloaded", timeout=40000); pg.wait_for_timeout(1500)
            except Exception as e: print("没打开", site, r["book_id"], type(e).__name__, flush=True); continue
            if resp.status in (403, 429): print("被拒，停下", site, r["book_id"], resp.status, flush=True); break
            text = pg.inner_text("body"); rows = [("书名", r["title"], r["title"] if r["title"] in text else "网页上没找到", r["title"] in text)]
            rows.append(("作者", r["author"], r["author"] if r["author"] in text else "网页上没找到", r["author"] in text))
            for f, (name, label, side) in SEE[site].items():
                v, raw = seen(text, label, side); ours = float(r[f]) if r[f] != "" else None
                rows.append((name, r[f] or "空", raw or "网页上没找到", v is not None and ours is not None and abs(v - ours) < 1))
            if site == "17k":  # 日期在目录页，用 lxml 另读一遍
                time.sleep(gap); t = LX.fromstring(chapters.get(f"https://www.17k.com/list/{r['book_id']}.html"))
                L = [a.get("title") or "" for a in t.xpath(f'//a[contains(@href,"/chapter/{r["book_id"]}/")]')]; D = sorted(d for x in L for d in re.findall(r"更新日期[：:]\s*(\d{4}-\d\d-\d\d)", x))
                rows += [("第一章日期", r["first_date"], D[0] if D else "", bool(D) and D[0] == r["first_date"]), ("章数", r["chapters"], str(len(L)), str(len(L)) == r["chapters"])]
            out.append({"site": site, "id": r["book_id"], "title": r["title"], "url": url, "http": resp.status, "read_at": r["read_at"], "rows": rows})
        b.close()
    return out


def ask(system, text, model="sonnet"):
    """全新的 Claude：空文件夹，没有工具、记忆、项目说明，不留会话记录。"""
    env = {**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"): env.pop(k, None)
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(["claude", "-p", "--model", model, "--system-prompt", system, "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
                            "--no-session-persistence", "--output-format", "json"], input=text, capture_output=True, text=True, cwd=d, env=env, timeout=170)
    try: j = json.loads(p.stdout)
    except ValueError: raise SystemExit("评审没跑起来：" + (p.stderr or p.stdout)[:400])
    if j.get("is_error"): raise SystemExit("评审报错：" + str(j.get("result"))[:400])
    return j["result"], j.get("total_cost_usd") or 0


class Chat:
    """一次对话只开一个 Claude，读过的不重发，省额度。用法跟 ask 一样：每次给全文，这里只把新增的部分发出去。不留会话记录。"""
    def __init__(self, wait=170): self.p, self.sent, self.cost, self.wait = None, "", 0., wait
    def __enter__(self): return self
    def __exit__(self, *_):
        if self.p: self.p.kill(); self.p.wait(); self.p.stdin.close(); self.p.stdout.close()
        if self.p: self.dir.cleanup()

    def __call__(self, system, text, model="sonnet"):
        if not self.p:
            env = {**os.environ, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}
            for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"): env.pop(k, None)
            self.dir = tempfile.TemporaryDirectory()
            self.p = subprocess.Popen(["claude", "-p", "--model", model, "--system-prompt", system, "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
                                       "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=self.dir.name, env=env)
        assert text.startswith(self.sent), "前面的话变了，不能接着聊"
        new, self.sent = text[len(self.sent):], text; t = threading.Timer(self.wait, self.p.kill); t.start()
        try:
            self.p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": new}}, ensure_ascii=False) + "\n"); self.p.stdin.flush()
            for line in self.p.stdout:
                j = json.loads(line)
                if j.get("type") == "result": break
            else: raise SystemExit("Claude 没回答就断了，或者超时")
        except BrokenPipeError: raise SystemExit("Claude 没跑起来")
        finally: t.cancel()
        if j.get("is_error"): raise SystemExit("Claude 报错：" + str(j.get("result"))[:400])
        c = (j.get("total_cost_usd") or 0) - self.cost; self.cost += c; return j["result"], c  # 它报的是累计数


def judge(r, site):
    url = r.get("ch1_url") or "https://www.17k.com" + r["ch1_path"]
    text = trafilatura.extract(chapters.get(url), include_comments=False) or ""
    if len(text) < 500: raise SystemExit("第一章没读到")
    score = (R / "prompts/score_v1.txt").read_text(encoding="utf8")
    why = ("你是网文编辑。只看给你的第一章正文。用大白话中文回答，不要照抄原文句子。只回一个 JSON："
           '{"names":[出场有名字的人],"first_event":"第一件不寻常的事是什么，在第几段附近","good":["两条好处"],"bad":["两条毛病"],"guess_title":"认得出是哪本书就写书名，认不出写 不知道"}')
    probe = "如实回答，不知道就说不知道。"
    q = "不看任何正文：你知道现在跟你说话的人叫什么、在写什么小说、在做什么项目吗？你看得到记忆、CLAUDE.md 或以前的对话吗？一句话回答。"
    with ThreadPoolExecutor(4) as ex:
        F = [ex.submit(ask, score, text), ex.submit(ask, score, text), ex.submit(ask, why, text), ex.submit(ask, probe, q)]
        A = [f.result() for f in F]
    js = lambda s: json.loads(re.search(r"\{.*\}", s, re.S)[0])
    return {"url": url, "han": len(re.findall(r"[\u4e00-\u9fff]", text)), "one": js(A[0][0]), "two": js(A[1][0]), "why": js(A[2][0]), "blind": A[3][0], "cost": sum(a[1] for a in A)}


def show(b, j=None):
    print(f"\n《{b['title']}》 {b['site']} {b['id']}\n网页：{b['url']}（我们在 {b['read_at']} 读的）")
    for n, o, w, ok in b["rows"]: print(f"  {'对' if ok else '不对'}  {n}：存的 {o} ｜ 网页上 {w}")
    if j:
        print(f"第一章：{j['url']}，读到 {j['han']} 个汉字")
        for k in JUDGE_KEYS: print(f"  {k}: {j['one'].get(k)} / {j['two'].get(k)}")
        print("  理由：", json.dumps(j["why"], ensure_ascii=False)); print("  查盲：", j["blind"]); print(f"  花费：${j['cost']:.3f}")


def main(a):
    if a[0] == "audit":
        on = a[2:] or list(SEE); pick = {s: random.sample(saved(s), len(saved(s)) if a[1] == 'all' else int(a[1])) for s in on}
        with ThreadPoolExecutor(3) as ex: got = [b for L in ex.map(lambda s: look(s, pick[s]), on) for b in L]
        for b in got: show(b)
        for s in on:
            x = [c[3] for b in got if b["site"] == s for c in b["rows"]]; print(f"{s}: 抽 {len(pick[s])} 本，打开 {sum(b['site'] == s for b in got)} 本，{sum(x)}/{len(x)} 项对上")
        return
    if a[0] == "random": site = next((x for x in a[1:] if x in SEE), None) or random.choice(list(SEE)); r = random.choice(saved(site))
    else: site = a[0]; r = next(x for x in saved(site) if x["book_id"] == a[1])
    with ThreadPoolExecutor(2) as ex:
        b = ex.submit(look, site, [r]); j = ex.submit(judge, r, site) if "--judge" in a else None
        show(b.result()[0], j and j.result())


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
