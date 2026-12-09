import os
import numpy as np
import torch
import torch.nn as nn
from sklearn.preprocessing import StandardScaler

torch.set_num_threads(4)
HOME = os.path.expanduser("~")
d = np.load(HOME + "/wake-custom/dataset.npz", allow_pickle=False)
X, y, g, hard = d["X"], d["y"], d["g"], d["hard"]
print("dataset", X.shape, "pos", int(y.sum()), "neg", int((y == 0).sum()), flush=True)

rng = np.random.default_rng(7)
uniq = np.unique(g)
val_groups = set(rng.choice(uniq, size=len(uniq) // 5, replace=False).tolist())
is_val = np.array([gi in val_groups for gi in g])
Xtr, ytr, htr = X[~is_val], y[~is_val], hard[~is_val]
Xva, yva = X[is_val], y[is_val]
scaler = StandardScaler()
Xtr_s = scaler.fit_transform(Xtr).astype(np.float32)
Xva_s = scaler.transform(Xva).astype(np.float32)

def to_seq(A):
    return torch.from_numpy(A.reshape(-1, 16, 96).transpose(0, 2, 1))  # (N, 96, 16)

Xtr_t, ytr_t = to_seq(Xtr_s), torch.from_numpy(ytr.astype(np.float32))
Xva_t = to_seq(Xva_s)
w_t = torch.from_numpy((1.0 + 3.0 * htr).astype(np.float32))
pos_ratio = float((ytr == 0).sum() / max(1, (ytr == 1).sum()))
w_t = torch.where(ytr_t > 0.5, w_t * pos_ratio, w_t)

class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.c1 = nn.Conv1d(96, 96, 5, padding=2)
        self.c2 = nn.Conv1d(96, 96, 3, padding=1)
        self.fc = nn.Linear(96, 1)
    def forward(self, x):
        x = torch.relu(self.c1(x))
        x = torch.relu(self.c2(x))
        x = x.amax(dim=2)
        return self.fc(x).squeeze(1)

def report(tag, probs, ys):
    neg, pos = probs[ys == 0], probs[ys == 1]
    best = (0.0, 0.0)
    for thr in np.linspace(0.3, 0.9999, 500):
        if float((neg >= thr).mean()) <= 0.0002:
            rec = float((pos >= thr).mean())
            if rec > best[1]:
                best = (float(thr), rec)
    print(f"[{tag}] neg p99={np.quantile(neg,0.99):.4f} p999={np.quantile(neg,0.999):.4f} "
          f"max={neg.max():.4f} | thr@fpr<=0.02%: {best[0]:.4f} recall={best[1]:.4f}", flush=True)
    return best

net = Net()
opt = torch.optim.Adam(net.parameters(), lr=1e-3)
lossf = nn.BCEWithLogitsLoss(reduction="none")
N = Xtr_t.shape[0]
best_state, best = None, (0.0, 0.0)
for epoch in range(35):
    net.train()
    perm = torch.randperm(N)
    tot = 0.0
    for i in range(0, N, 512):
        idx = perm[i:i + 512]
        opt.zero_grad()
        out = net(Xtr_t[idx])
        loss = (lossf(out, ytr_t[idx]) * w_t[idx]).mean()
        loss.backward()
        opt.step()
        tot += float(loss) * len(idx)
    net.eval()
    with torch.no_grad():
        pv = torch.sigmoid(net(Xva_t)).numpy()
    b = report(f"epoch {epoch} (loss {tot/N:.4f})", pv, yva)
    if b[1] > best[1]:
        best = b
        best_state = {k: v.clone() for k, v in net.state_dict().items()}
print("best:", best, flush=True)
net.load_state_dict(best_state)
with torch.no_grad():
    pv = torch.sigmoid(net(Xva_t)).numpy()
thr, rec = report("final", pv, yva)
sd = net.state_dict()
os.makedirs(HOME + "/wake-custom/model", exist_ok=True)
np.savez(HOME + "/wake-custom/model/wake_head.npz",
         mean=scaler.mean_.astype(np.float32), scale=scaler.scale_.astype(np.float32),
         threshold=np.float32(thr), kind=np.array("cnn"),
         W1=sd["c1.weight"].numpy().astype(np.float32), b1=sd["c1.bias"].numpy().astype(np.float32),
         W2=sd["c2.weight"].numpy().astype(np.float32), b2=sd["c2.bias"].numpy().astype(np.float32),
         Wfc=sd["fc.weight"].numpy().astype(np.float32), bfc=sd["fc.bias"].numpy().astype(np.float32))
print("saved cnn wake_head.npz", flush=True)
