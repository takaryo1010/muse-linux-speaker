import os
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

HOME = os.path.expanduser("~")
d = np.load(HOME + "/wake-custom/dataset.npz", allow_pickle=False)
X, y, g, hard = d["X"], d["y"], d["g"], d["hard"]
mask = (y == 1) | (hard >= 1)
Xv, yv, gv, hv = X[mask], y[mask], g[mask], hard[mask]
print("verifier data", Xv.shape, "pos", int(yv.sum()), "hardneg", int((yv == 0).sum()), flush=True)
rng = np.random.default_rng(11)
uniq = np.unique(gv)
val_groups = set(rng.choice(uniq, size=len(uniq) // 5, replace=False).tolist())
is_val = np.array([gi in val_groups for gi in gv])
scaler = StandardScaler()
Xtr = scaler.fit_transform(Xv[~is_val])
Xva = scaler.transform(Xv[is_val])
w = np.where(yv[~is_val] == 0, 1.0 + 2.0 * hv[~is_val], 1.0)
clf = LogisticRegression(C=1.0, class_weight="balanced", max_iter=2000)
clf.fit(Xtr, yv[~is_val], sample_weight=w)
for name, Xs, ys in (("train", Xtr, yv[~is_val]), ("val", Xva, yv[is_val])):
    p = clf.predict_proba(Xs)[:, 1]
    print(f"[{name}] neg p99={np.quantile(p[ys==0],0.99):.4f} max={p[ys==0].max():.4f}", flush=True)
    for thr in (0.5, 0.7, 0.9, 0.95):
        rec = float(((p >= thr) & (ys == 1)).sum() / max(1, (ys == 1).sum()))
        fpr = float(((p >= thr) & (ys == 0)).sum() / max(1, (ys == 0).sum()))
        print(f"  thr={thr}: pos recall={rec:.4f} hardneg fpr={fpr:.5f}", flush=True)
np.savez(HOME + "/wake-custom/model/wake_verifier.npz",
         mean=scaler.mean_.astype(np.float32), scale=scaler.scale_.astype(np.float32),
         coef=clf.coef_[0].astype(np.float32), intercept=np.float32(clf.intercept_[0]))
print("saved wake_verifier.npz", flush=True)
