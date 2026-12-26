"""每天自动收书。系统每 10 分钟叫一次 tick，到点的站才跑，一次只跑一个站。
  python daily.py tick              # 给系统定时叫的
  python daily.py status            # 最近结果和以后 7 天的时间
  python daily.py try SITE          # 马上小跑一遍（每步 2 本），不算今天的份
  python daily.py off | on          # 全部暂停、恢复
每站每天一次，时间每天换档；每天的书也换一批。某站拒绝（403、429）就让它歇 3 天。电脑睡着时不跑，醒了当天补上。"""
import datetime as dt, fcntl, json, random, re, subprocess, sys
from pathlib import Path
R = Path(__file__).resolve().parent; STATE, LOGS = R / "data" / "auto.json", R / "data" / "logs"
SITES = ("faloo", "qimao", "jjwxc", "sfacg"); OPEN, SLOT, JITTER, LAST, REST, TRIES = 9 * 60, 195, 100, 23 * 60 + 30, 3, 2
IDS = {"jjwxc": (9000000, 10650000), "sfacg": (300000, 791900)}; REFUSED = re.compile(r"被拒|\b(403|429)\b.*(停下|https?:)|停下.*\b(403|429)\b|连着两本 403|状态码 (403|429)")


def start(site, day):
    """当天几点开始（从 0 点起的分钟）。四个站占四档，每天往后挪一档，所以跟昨天一定不同档；档内再随机挪一点。"""
    k = (SITES.index(site) + day.toordinal()) % len(SITES); return OPEN + SLOT * k + random.Random(f"{site}-{day}").randrange(JITTER + 1)


def batch(site, day, n=60):
    """当天这一批：飞卢换号段，七猫换列表页，晋江和 SF 换随机编号。"""
    d = day.toordinal()
    if site == "faloo": lo = 1300000 + (d * 37 % 52) * 5000 + d // 52 % 50; return ["sample", str(n), str(lo), str(lo + 4949)]
    if site == "qimao": p = list(range(1, 801)); random.Random("qimao-pages").shuffle(p); return ["list", str(n)] + [f"https://www.qimao.com/shuku/a-a-a-a-a-a-a-click-{p[(d * 4 + i) % 800]}/" for i in range(4)]
    return [str(x) for x in random.Random(f"{site}-{day}").sample(range(*IDS[site]), n)]


def steps(site, day, small=False):
    n, m = ("2", "2") if small else ("60", "30"); b = batch(site, day, int(n)); imp = ["collector/collect.py", "import"]
    if small and site == "qimao": b = b[:3]
    return {"faloo": [["signing.py", "check", "faloo"], ["signing.py", "find", "faloo", n], ["crawl_more.py", "faloo", *b], imp, ["library.py", "get", "faloo", m]],
            "qimao": [["crawl_more.py", "qimao", *b], imp, ["library.py", "get", "qimao", m]],
            "jjwxc": [["signing.py", "check", "jjwxc"], ["signing.py", "find", "jjwxc", n], ["collector/collect.py", "add", "jjwxc", "--ids", ",".join(b)], ["collector/collect.py", "run", "jjwxc", n]],
            "sfacg": [["collector/collect.py", "add", "sfacg", "--ids", ",".join(b)], ["collector/collect.py", "run", "sfacg", n]]}[site]


def execute(cmd, log):
    """真的跑一步。返回 (退出码, 输出)。最多两小时。"""
    try: p = subprocess.run(["/usr/bin/caffeinate", "-i", sys.executable, "-B", *cmd], cwd=R, capture_output=True, text=True, timeout=7200); code, out = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired: code, out = 124, "超时"
    with open(log, "a", encoding="utf8") as f: f.write(f"\n$ {' '.join(cmd)[:200]}\n{out}\n[退出码 {code}]\n")
    return code, out


def run_site(site, day, log, run=execute, small=False):
    """一步接一步。被拒就停下这个站后面的步骤。返回 ok / refused / failed。"""
    bad = False
    for cmd in steps(site, day, small):
        code, out = run(cmd, log)
        if any(REFUSED.search(l) for l in out.splitlines()): return "refused"
        bad |= code != 0 or "停下" in out
    return "failed" if bad else "ok"


def load(): return json.loads(STATE.read_text(encoding="utf8")) if STATE.exists() else {"from": "", "off": False, "days": {}, "rest": {}}
def save(s): t = STATE.with_suffix(".tmp"); t.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf8"); t.replace(STATE)


def due(s, now):
    """这会儿该跑哪个站：到点了、今天没成、没在歇。最多一个，早到点的先。"""
    day, m = now.date(), now.hour * 60 + now.minute; D = s["days"].get(str(day), {})
    if s["off"] or str(day) < s["from"] or m > LAST: return None
    ok = [x for x in SITES if start(x, day) <= m and s["rest"].get(x, "") <= str(day) and D.get(x, {}).get("result") not in ("ok", "refused") and D.get(x, {}).get("tries", 0) < TRIES]
    return min(ok, key=lambda x: start(x, day)) if ok else None


def tick(now=None, run=execute):
    now = now or dt.datetime.now(); LOGS.mkdir(parents=True, exist_ok=True)
    with open(R / "data" / ".lock_daily", "w") as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return "busy"
        s = load(); s["tick"] = now.isoformat(timespec="seconds"); site = due(s, now)
        if not site: save(s); return None
        day = str(now.date()); e = s["days"].setdefault(day, {}).setdefault(site, {"tries": 0}); e.update(tries=e["tries"] + 1, start=now.strftime("%H:%M"), result="running"); save(s)
        r = run_site(site, now.date(), LOGS / f"{day}.log", run); s = load(); e = s["days"][day][site]; e.update(result=r, end=dt.datetime.now().strftime("%H:%M"))
        if r == "refused": s["rest"][site] = str(now.date() + dt.timedelta(REST + 1))
        s["days"] = dict(sorted(s["days"].items())[-60:]); save(s); return site, r


def status():
    s = load(); print("已暂停" if s["off"] else "开着", "，从", s["from"] or "现在", "起，系统最近一次来看：", s.get("tick", "还没有"))
    for d, v in list(s["days"].items())[-5:]: print(" ", d, "，".join(f"{x} {e['start']} {e['result']}" for x, e in v.items()))
    for x, d in s["rest"].items():
        if d > str(dt.date.today()): print("  歇着：", x, "到", d)
    for i in range(7): d = dt.date.today() + dt.timedelta(i); print(" ", d, "计划", "，".join(f"{x} {start(x, d) // 60:02d}:{start(x, d) % 60:02d}" for x in sorted(SITES, key=lambda x: start(x, d))) if str(d) >= s["from"] else "还没开始")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["tick"]: print(dt.datetime.now().isoformat(timespec="seconds"), tick())
    elif a == ["status"]: status()
    elif a[:1] == ["try"] and a[1:] and a[1] in SITES: LOGS.mkdir(parents=True, exist_ok=True); print(a[1], run_site(a[1], dt.date.today(), LOGS / "try.log", small=True))
    elif a in (["on"], ["off"]): s = load(); s["off"] = a == ["off"]; save(s); status()
    else: sys.exit(__doc__)
