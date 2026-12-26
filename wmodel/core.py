"""数据、特征、指标、模型。只依赖 numpy。"""
import csv, hashlib, json
import numpy as np

JUDGE = ["hook", "creep", "clear", "pace", "prose", "want", "sign"]
STRUCT = ["first_event", "stake", "ability", "named", "rules", "win"]
CAP = 6000.0  # 没出现的按很晚才出现算


def load(path):
    with open(path, encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    ids = [r["book_id"] for r in rows]
    assert len(ids) == len(set(ids)), "book_id 重复"
    return rows


def est_age_days(book_id, anchor=(1048589139, 1052325172), days=272.0):
    """起点编号大致随时间递增。用两本已知时间的书（3月26日、12月23日）线性估计，距12月23日多少天。粗估。"""
    lo, hi = anchor
    return max(0.0, (hi - int(book_id)) / (hi - lo) * days)


def recency_weight(book_id, half_life=60.0):
    return 0.5 ** (est_age_days(book_id) / half_life)


def features(rows, cols):
    X = np.empty((len(rows), len(cols)))
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            v = r[c]
            if c in ("first_event", "stake", "ability"):
                X[i, j] = np.log1p(float(v) if v != "" else CAP)
            else:
                X[i, j] = float(v)
    return X


def auc(y, s):
    y, s = np.asarray(y), np.asarray(s, float)
    a, b = s[y == 1], s[y == 0]
    d = a[:, None] - b[None, :]
    return float((d > 0).mean() + 0.5 * (d == 0).mean())


def fit_logit(X, y, w, l2):
    """带权 L2 逻辑回归，牛顿法。截距不惩罚。返回可调用的打分函数。"""
    mu, sd = X.mean(0), X.std(0)
    sd = np.where(sd < 1e-9, 1, sd)
    Z = np.c_[np.ones(len(X)), (X - mu) / sd]
    b = np.zeros(Z.shape[1])
    R = l2 * np.eye(Z.shape[1]); R[0, 0] = 1e-6
    for _ in range(50):
        p = 1 / (1 + np.exp(-np.clip(Z @ b, -30, 30)))
        g = Z.T @ (w * (p - y)) + R @ b
        H = (Z * (w * p * (1 - p))[:, None]).T @ Z + R
        step = np.linalg.solve(H, g); b -= step
        if np.abs(step).max() < 1e-8:
            break
    f = lambda A: np.c_[np.ones(len(A)), (A - mu) / sd] @ b
    f.coef = b[1:]
    return f


def class_weights(rows, y, use_recency):
    w = np.array([recency_weight(r["book_id"]) if use_recency else 1.0 for r in rows])
    for c in (0, 1):  # 每组内部归一，时间权重不会变成分类线索
        w[y == c] /= w[y == c].mean()
    return w


def cv_auc(X, y, w, l2, k=4, reps=20, seed=0):
    rng, out = np.random.default_rng(seed), []
    for _ in range(reps):
        fold = np.empty(len(y), int)
        for c in (0, 1):
            idx = rng.permutation(np.where(y == c)[0]); fold[idx] = np.arange(len(idx)) % k
        for f in range(k):
            tr, te = fold != f, fold == f
            out.append(auc(y[te], fit_logit(X[tr], y[tr], w[tr], l2)(X[te])))
    return float(np.mean(out))


def perm_p(X, y, w, l2, obs, n=200, seed=1):
    rng = np.random.default_rng(seed)
    hits = sum(cv_auc(X, rng.permutation(y), np.ones(len(y)), l2, reps=4, seed=i) >= obs for i in range(n))
    return (hits + 1) / (n + 1)


def seal(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def heldout_allowed(gate_path):
    """只有验证过线，才允许动作者的两本书。"""
    try:
        with open(gate_path, encoding="utf8") as f:
            g = json.load(f)
    except FileNotFoundError:
        return False
    return bool(g.get("passed")) and g.get("fresh_validation") is True
