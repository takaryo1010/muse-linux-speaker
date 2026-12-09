import os, sys
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

HOME = os.path.expanduser("~")
d = np.load(HOME + "/wake-custom/dataset.npz", allow_pickle=False)
X, y, g, hard = d["X"], d["y"], d["g"], d["hard"]
print("dataset", X.shape, "pos", int(y.sum()), "neg", int((y == 0).sum()),
      "hard", int(hard.sum()), flush=True)

rng = np.random.default_rng(7)
uniq = np.unique(g)
val_groups = set(rng.choice(uniq, size=len(uniq) // 5, replace=False).tolist())
is_val = np.array([gi in val_groups for gi in g])
Xtr, ytr, htr = X[~is_val], y[~is_val], hard[~is_val]
Xva, yva = X[is_val], y[is_val]
print("train", Xtr.shape, "val", Xva.shape, "val pos", int(yva.sum()), flush=True)

scaler = StandardScaler()
Xtr_s = scaler.fit_transform(Xtr)
Xva_s = scaler.transform(Xva)
w_base = 1.0 + 3.0 * htr

def report(name, p, ys):
    neg = p[ys == 0]; pos = p[ys == 1]
    best = (0.0, 0.0)
    for thr in np.linspace(0.30, 0.9999, 400):
        fpr = float((neg >= thr).mean())
        if fpr <= 0.0002:
            rec = float((pos >= thr).mean())
            if rec > best[1]:
                best = (float(thr), rec)
    rec1 = float((pos >= best[0]).mean()) if best[0] else 0.0
    print(f"[{name}] neg p99={np.quantile(neg,0.99):.4f} p999={np.quantile(neg,0.999):.4f} "
          f"max={neg.max():.4f} | best thr@fpr<=0.02%: {best[0]:.4f} recall={best[1]:.4f}", flush=True)
    return best

# --- logistic regression
lr = LogisticRegression(C=1.0, class_weight="balanced", max_iter=2000)
lr.fit(Xtr_s, ytr, sample_weight=w_base)
best_lr = report("LR", lr.predict_proba(Xva_s)[:, 1], yva)

# --- LR with hard-negative mining round
p_tr = lr.predict_proba(Xtr_s)[:, 1]
w2 = w_base.copy()
w2[(ytr == 0) & (p_tr > 0.5)] *= 4.0
lr2 = LogisticRegression(C=1.0, class_weight="balanced", max_iter=2000)
lr2.fit(Xtr_s, ytr, sample_weight=w2)
best_lr2 = report("LR+mining", lr2.predict_proba(Xva_s)[:, 1], yva)

# --- MLP
mlp = MLPClassifier(hidden_layer_sizes=(256,), activation="relu", alpha=1e-3,
                    batch_size=256, learning_rate_init=1e-3, max_iter=40,
                    random_state=3, early_stopping=False)
try:
    mlp.fit(Xtr_s, ytr, sample_weight=w_base)
except TypeError:
    mlp.fit(Xtr_s, ytr)
best_mlp = report("MLP", mlp.predict_proba(Xva_s)[:, 1], yva)

cands = [("lr2", lr2, best_lr2), ("lr", lr, best_lr), ("mlp", mlp, best_mlp)]
cands.sort(key=lambda c: -c[2][1])
kind, model, (thr, rec) = cands[0]
print("winner:", kind, "thr", round(thr, 4), "val recall", round(rec, 4), flush=True)

os.makedirs(HOME + "/wake-custom/model", exist_ok=True)
out = {"mean": scaler.mean_.astype(np.float32),
       "scale": scaler.scale_.astype(np.float32),
       "threshold": np.float32(thr),
       "kind": np.array(kind)}
if kind.startswith("lr"):
    out["coef"] = model.coef_[0].astype(np.float32)
    out["intercept"] = np.float32(model.intercept_[0])
else:
    out["W1"] = model.coefs_[0].astype(np.float32)
    out["b1"] = model.intercepts_[0].astype(np.float32)
    out["W2"] = model.coefs_[1].astype(np.float32)
    out["b2"] = model.intercepts_[1].astype(np.float32)
np.savez(HOME + "/wake-custom/model/wake_head.npz", **out)
print("saved wake_head.npz", flush=True)
