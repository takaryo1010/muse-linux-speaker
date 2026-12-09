"""Custom 'Hey Muse' wake word detector (synthetic-Japanese trained).

Self-contained: needs only numpy + onnxruntime. Uses the openWakeWord
frontend (melspectrogram + speech_embedding ONNX models) with the
same streaming buffering as openwakeword.utils.AudioFeatures, plus a
small classifier head (logistic regression or 1-hidden-layer MLP)
trained on synthetic Japanese TTS samples of the phrase.
Interface mirrors musegadget.wakeword.WakeWordDetector:
feed(bytes)->bool per chunk, reset(), close().

Two-stage cascade: a CNN head proposes (score >= threshold), and a
logistic verifier trained only on the phrase vs. its hardest synthetic
confusables must confirm. Firing rule over the last 3 classification
steps (~80 ms apart): the CNN is above threshold in at least 2 of them
and the verifier is above its threshold in at least 1. This suppresses
isolated spikes and confusable phrases (e.g. "hei, misutaa") while a
real phrase, whose windows overlap heavily, still triggers.
"""
import os
from collections import deque

import numpy as np

SR = 16000
STEP_SAMPLES = 1280           # frontend advances in 80 ms steps
N_FEATURES = 16               # embeddings per classifier window
REFRACTORY_SAMPLES = 8000     # 0.5 s muted after reset()


class CustomWakeWordDetector:
    def __init__(self, model_dir, threshold=None):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._mel = ort.InferenceSession(
            os.path.join(model_dir, "melspectrogram.onnx"),
            sess_options=opts, providers=["CPUExecutionProvider"])
        self._emb = ort.InferenceSession(
            os.path.join(model_dir, "embedding_model.onnx"),
            sess_options=opts, providers=["CPUExecutionProvider"])
        head = np.load(os.path.join(model_dir, "wake_head.npz"))
        self._mean = head["mean"]
        self._scale = head["scale"]
        self._kind = str(head["kind"]) if "kind" in head else "lr"
        if self._kind == "mlp":
            self._W1 = head["W1"]; self._b1 = head["b1"]
            self._W2 = head["W2"]; self._b2 = head["b2"]
        elif self._kind == "cnn":
            self._W1 = head["W1"]; self._b1 = head["b1"]
            self._W2 = head["W2"]; self._b2 = head["b2"]
            self._Wfc = head["Wfc"]; self._bfc = head["bfc"]
        else:
            self._coef = head["coef"]
            self._intercept = float(head["intercept"])
        self.threshold = float(head["threshold"]) if threshold is None else threshold
        ver_path = os.path.join(model_dir, "wake_verifier.npz")
        self._ver = None
        self.verifier_threshold = 0.5
        if os.path.exists(ver_path):
            v = np.load(ver_path)
            self._ver = (v["mean"], v["scale"], v["coef"],
                         float(v["intercept"]))
            if "threshold" in v:
                self.verifier_threshold = float(v["threshold"])
        self._init_buffers()
        self._latched = False
        self._refractory = 0
        self._win = deque(maxlen=3)

    # --- frontend (mirrors openwakeword AudioFeatures streaming) ---
    def _mel_spec(self, x):
        x = np.asarray(x, dtype=np.int16)[None, :].astype(np.float32)
        spec = np.squeeze(self._mel.run(None, {"input": x})[0])
        return spec / 10.0 + 2.0

    def _embeddings_batch(self, x):
        spec = self._mel_spec(x)
        windows = []
        for i in range(0, spec.shape[0], 8):
            w = spec[i:i + 76]
            if w.shape[0] == 76:
                windows.append(w)
        if not windows:
            return np.zeros((0, 96), dtype=np.float32)
        batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
        return self._emb.run(None, {"input_1": batch})[0].squeeze()

    def _init_buffers(self):
        self._raw = deque(maxlen=SR * 10)
        self._mel_buf = np.ones((76, 32))
        self._feat = self._embeddings_batch(np.zeros(160000, dtype=np.int16))
        self._acc = 0

    def _update_features(self, samples):
        self._raw.extend(samples.tolist())
        self._acc += len(samples)
        new_feats = 0
        if self._acc >= STEP_SAMPLES:
            n = self._acc
            segment = list(self._raw)[-n - 480:]
            self._mel_buf = np.vstack((self._mel_buf, self._mel_spec(segment)))
            if self._mel_buf.shape[0] > 970:
                self._mel_buf = self._mel_buf[-970:, :]
            for i in np.arange(n // STEP_SAMPLES - 1, -1, -1):
                ndx = -8 * i
                ndx = ndx if ndx != 0 else len(self._mel_buf)
                win = self._mel_buf[-76 + ndx:ndx].astype(np.float32)
                if win.shape[0] == 76:
                    emb = self._emb.run(
                        None, {"input_1": win[None, :, :, None]})[0].squeeze()
                    self._feat = np.vstack((self._feat, emb))
                    new_feats += 1
            if self._feat.shape[0] > 120:
                self._feat = self._feat[-120:, :]
            self._acc = 0
        return new_feats


    @staticmethod
    def _conv1d(x, W, b):
        ksz = W.shape[2]
        pad = ksz // 2
        xp = np.pad(x, ((0, 0), (pad, pad)))
        out = np.zeros((W.shape[0], x.shape[1]), dtype=np.float32)
        for k in range(ksz):
            out += W[:, :, k] @ xp[:, k:k + x.shape[1]]
        return out + b[:, None]

    # --- classifier head ---
    def _prob(self):
        if self._feat.shape[0] < N_FEATURES:
            return 0.0
        feats = self._feat[-N_FEATURES:].reshape(-1).astype(np.float32)
        z = (feats - self._mean) / self._scale
        if self._kind == "cnn":
            seq = z.reshape(N_FEATURES, 96).T.astype(np.float32)  # (96, T)
            h = np.maximum(self._conv1d(seq, self._W1, self._b1), 0.0)
            h = np.maximum(self._conv1d(h, self._W2, self._b2), 0.0)
            logit = float(h.max(axis=1) @ self._Wfc[0] + float(self._bfc[0]))
            return 1.0 / (1.0 + np.exp(-logit))
        if self._kind == "mlp":
            h = np.maximum(z @ self._W1 + self._b1, 0.0)
            logit = float((h @ self._W2 + self._b2)[0])
        else:
            logit = float(z @ self._coef + self._intercept)
        return 1.0 / (1.0 + np.exp(-logit))

    def _verifier_prob(self):
        if self._ver is None or self._feat.shape[0] < N_FEATURES:
            return 1.0
        mean, scale, coef, intercept = self._ver
        feats = self._feat[-N_FEATURES:].reshape(-1).astype(np.float32)
        z = (feats - mean) / scale
        logit = float(z @ coef + intercept)
        return 1.0 / (1.0 + np.exp(-logit))

    # --- WakeWordDetector-compatible interface ---
    def feed(self, pcm_bytes):
        samples = np.frombuffer(pcm_bytes, dtype=np.int16)
        if samples.size == 0:
            return False
        if self._refractory > 0:
            self._refractory -= samples.size
        new_feats = self._update_features(samples)
        if self._latched or self._refractory > 0 or new_feats == 0:
            return False
        above = self._prob() >= self.threshold
        confirmed = (self._ver is None or
                     self._verifier_prob() >= self.verifier_threshold)
        self._win.append((above, confirmed))
        fired = (sum(1 for a, _ in self._win if a) >= 2
                 and any(b for _, b in self._win))
        if fired:
            self._latched = True
        return bool(fired)

    def reset(self):
        self._init_buffers()
        self._latched = False
        self._refractory = REFRACTORY_SAMPLES
        self._win.clear()

    def close(self):
        self._mel = None
        self._emb = None
