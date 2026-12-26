"""分析师和资料库的检查：正文是编的，回答也是编的，不上网，不花额度。 python tests/test_analyst.py"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyst as a, knowledge_bank as kb, library

NAMES = [f"作者{i}" for i in range(200)]; OPEN = [n for n in NAMES if not kb.is_exam(n)]; EXAM = [n for n in NAMES if kb.is_exam(n)]
GOOD = {"p": 40, "for": [], "against": [], "fix": ["改开头"], "closest": []}


def lib(hide=()):
    """3 本火、3 本冷，另有 1 本考题作者的。"""
    c = library.db(Path(tempfile.mkdtemp()) / "l.sqlite"); P = {}
    for i in range(7):
        k = ("faloo", str(i)); P[k] = {"genre": "玄幻", "attention": 90. if i < 3 or i == 6 else 10., "author": EXAM[0] if i == 6 else OPEN[i]}
        library.save(c, *k, [(f"u{n}", [f"第{i}本书的第{n}章，山门外下着大雨。"]) for n in (1, 2, 3)])
    return library.Library(c, P, hide)


def script(*steps):
    """照着念的假 Claude。记下每次收到的话。"""
    got = []
    def ask(sysm, talk, model): got.append(talk); return json.dumps(steps[min(len(got), len(steps)) - 1], ensure_ascii=False), .01
    return ask, got


read = lambda *ids: {"do": [{"tool": "read", "id": f"faloo-{i}"} for i in ids]}
run = lambda ask, L=None: a.Case(L or lib(), "faloo", "玄幻", "t").run(["新书第一章"], ask, "假的")


def test_exam_and_target_hidden():
    L = lib(hide=[("faloo", "0")]); assert set(L.P) == {("faloo", str(i)) for i in range(1, 6)}
    for b in ("0", "6"):
        try: L.read("faloo", b); assert False, b
        except KeyError: pass
    assert all(x[1] not in ("0", "6") for r in L.find(["下着大雨"]).values() for x in r)


def test_starting_odds_ignore_the_library_mix():
    L = lib(); P = {("faloo", f"x{i}"): {"genre": "玄幻", "attention": 90. if i < 3 else 10., "author": OPEN[9]} for i in range(9)}
    L = library.Library(L.c, {**P, ("faloo", "0"): {"genre": "玄幻", "attention": 90., "author": OPEN[0]}}, [("faloo", "0")]); assert L.start("faloo", "玄幻") == 3 / 9 and L.start("faloo", "没有的类") == 1 / 3


def test_only_the_frozen_books():
    L = library.Library(lib().c, {("faloo", str(i)): {"genre": "玄幻", "attention": 90., "author": OPEN[i]} for i in range(6)}, only={("faloo", "1")}); assert set(L.P) == {("faloo", "1")}


def test_search_is_balanced():
    f = lib().find(["下着大雨"], k=2); assert len(f["火"]) == len(f["冷"]) == 2


def test_no_verdict_before_reading_both_sides():
    ask, got = script({"answer": GOOD}, read(0, 1), {"answer": GOOD}, read(3, 4), {"answer": GOOD})
    r = run(ask); assert r["turns"] == 5 and len(r["read"]) == 4 and "还不能下结论" in got[1] and "冷的再读 2 本" in got[3]


def test_cannot_cite_unread_book():
    bad = {**GOOD, "for": [{"why": "像", "ids": ["faloo-2"]}]}; ask, got = script(read(0, 1, 3, 4), {"answer": bad}, {"answer": GOOD})
    r = run(ask); assert r["turns"] == 3 and "没读过" in got[2]


def test_bad_probability_and_garbage_are_sent_back():
    ask, got = script(read(0, 1, 3, 4), {"answer": {**GOOD, "p": 120}}, {"没用": 1}, {"answer": GOOD}); r = run(ask); assert r["p"] == 40 and r["turns"] == 4


def test_gives_up_after_the_last_turn():
    ask, got = script({"do": [{"tool": "sample"}]}); assert run(ask) is None and len(got) == a.TURNS


def test_auc(): assert a.auc([3, 2, 1, 0], [1, 1, 0, 0]) == 1 and a.auc([1, 1], [1, 0]) == .5


if __name__ == "__main__":
    T = [(k, v) for k, v in list(globals().items()) if k.startswith("test_")]
    for k, v in T: v(); print("过", k)
    print(len(T), "项全过")
