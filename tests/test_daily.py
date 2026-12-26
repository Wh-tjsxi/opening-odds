"""自动收书的检查，不上网，不碰真的状态文件。 python tests/test_daily.py"""
import datetime as dt, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import daily as d

D0 = dt.date(2026, 12, 26); DAYS = [D0 + dt.timedelta(i) for i in range(730)]
at = lambda day, m: dt.datetime.combine(day, dt.time(m // 60, m % 60))


def test_times():
    for a, b in zip(DAYS, DAYS[1:]):
        t = sorted(d.start(s, a) for s in d.SITES); assert d.OPEN <= t[0] and t[-1] <= d.LAST and min(y - x for x, y in zip(t, t[1:])) >= 95
        for s in d.SITES: assert abs(d.start(s, a) - d.start(s, b)) >= 95, (s, a)
    for s in d.SITES: assert len({d.start(s, x) for x in DAYS[:60]}) >= 40


def test_batches():
    for s in ("jjwxc", "sfacg"):
        for a, b in zip(DAYS, DAYS[1:]): assert len(set(d.batch(s, a)) & set(d.batch(s, b))) <= 2
    f = [tuple(d.batch("faloo", x)[2:]) for x in DAYS]; assert len(set(f)) == len(f)
    for i in range(300): w = [tuple(map(int, x)) for x in f[i:i + 30]]; w.sort(); assert all(a[1] < b[0] for a, b in zip(w, w[1:]))
    q = [d.batch("qimao", x)[2:] for x in DAYS]; assert all(len({u for x in q[i:i + 200] for u in x}) == 800 for i in range(0, 400, 50))


class Fake:
    def __init__(self, out="好", code=0): self.out, self.code, self.calls = out, code, []
    def __call__(self, cmd, log): self.calls.append(cmd); return self.code, self.out


def sandbox(): t = Path(tempfile.mkdtemp()); (t / "data").mkdir(); d.R, d.STATE, d.LOGS = t, t / "data/auto.json", t / "data/logs"


def test_one_full_day():
    sandbox(); f = Fake(); ran = []
    for m in range(0, 1440, 10):
        r = d.tick(at(D0, m), f)
        if r: ran.append((r[0], m)); assert 0 <= m - d.start(r[0], D0) < 10
    assert sorted(x for x, _ in ran) == sorted(d.SITES), ran


def test_wake_up_late():  # 睡到 22:30 才醒：一次补一个，四个都补上，过了 23:30 不再开始
    sandbox(); f = Fake(); assert [d.tick(at(D0, 1350 + i * 10), f) is not None for i in range(5)] == [True] * 4 + [False]
    sandbox(); assert d.tick(at(D0, 1420), f) is None and not d.load()["days"]


def test_refused_rests():
    for out in ("jjwxc 被拒 429 https://x", "停下 faloo 403 HTTP Error 403", "停下： 连着两本 403", "停下： https://x 状态码 429 "):
        sandbox(); f = Fake(out); m = d.start("faloo", D0); s = d.load(); r = None
        for x in d.SITES:
            if x != "faloo": s["days"].setdefault(str(D0), {})[x] = {"tries": 1, "result": "ok", "start": ""}
        d.save(s); assert d.tick(at(D0, m), f) == ("faloo", "refused") and len(f.calls) == 1, out
        for i in range(1, 5):  # 别的站都算跑完，歇 3 天里不许再叫它，第 4 天才叫
            day = D0 + dt.timedelta(i); s = d.load(); s["days"][str(day)] = {x: {"tries": 1, "result": "ok", "start": ""} for x in d.SITES if x != "faloo"}
            assert d.due(s, at(day, d.LAST)) == ("faloo" if i == 4 else None), (out, i)


def test_numbers_are_not_refusals():
    sandbox(); assert d.run_site("sfacg", D0, None, Fake('sfacg 700403 ok {"reads_total": 429}\nqimao 1403 ok title=403 天')) == "ok"


def test_failed_retries_twice():
    sandbox(); f = Fake("断网", 1); r = [d.tick(at(D0, 1300 + i), f) for i in range(12)]; assert sum(x is not None for x in r) == 8 and all(x[1] == "failed" for x in r if x)


def test_switches():
    sandbox(); s = d.load(); s["from"] = str(D0 + dt.timedelta(1)); d.save(s); assert d.tick(at(D0, 1380), Fake()) is None and d.tick(at(D0 + dt.timedelta(1), 1380), Fake())
    s = d.load(); s["off"] = True; d.save(s); assert d.tick(at(D0 + dt.timedelta(2), 1380), Fake()) is None


def test_no_overlap():
    import fcntl
    sandbox(); lock = open(d.R / "data/.lock_daily", "w"); fcntl.flock(lock, fcntl.LOCK_EX); f = Fake(); assert d.tick(at(D0, 1380), f) == "busy" and not f.calls


if __name__ == "__main__":
    T = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for k, v in T: v(); print("过", k)
    print(len(T), "项全过")
