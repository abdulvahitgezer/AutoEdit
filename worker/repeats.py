"""Akustik tekrar tespiti: aynı ifadenin kısa aralıkla iki kez söylendiği yerler.

Whisper yeniden başlamaları ("muhalefet seçimi önde biti— muhalefet seçimi önde bitirse") çoğu zaman
tek kez yazar ve tekrarın sesini komşu kelimeye yedirir. Bu modül metne bakmadan, sesin kendisine
0,3-4 sn kaydırılmış haliyle benzerliğine (MFCC kosinüs benzerliği) bakar: bir ifade tekrar edildiyse
kaydırma = tekrar süresi olduğunda ses kendisiyle çok benzer olur. Kesilecek bölge tam bir tekrar
süresi uzunluğundadır; kesim noktası iki kopya arasındaki en sessiz ana konur.
"""
import numpy as np
from scipy.fft import dct
from scipy.io import wavfile
from scipy.signal import stft

from common import load_mono, progress

HOP = 0.01


def features(x, sr):
    hop, win = int(sr * HOP), int(sr * 0.025)
    f, _t, Z = stft(x, sr, nperseg=win, noverlap=win - hop, nfft=512, boundary=None, padded=False)
    P = (np.abs(Z) ** 2).astype(np.float32)
    mel = lambda v: 2595 * np.log10(1 + v / 700)  # noqa: E731
    edges = np.linspace(mel(80), mel(min(7600, sr / 2 - 100)), 42)
    hz = 700 * (10 ** (edges / 2595) - 1)
    fb = np.zeros((40, len(f)), np.float32)
    for i in range(40):
        lo, c, hi = hz[i], hz[i + 1], hz[i + 2]
        fb[i] = np.clip(np.minimum((f - lo) / (c - lo), (hi - f) / (hi - c)), 0, None)
    C = dct(np.log(fb @ P + 1e-8), axis=0, norm="ortho")[1:14].T.astype(np.float32)
    k = 300  # 3 sn'lik kayan ortalamayı çıkar (oda / mikrofon rengi)
    cs = np.cumsum(np.vstack([np.zeros((1, C.shape[1]), np.float32), C]), axis=0)
    idx = np.arange(len(C))
    lo, hi = np.clip(idx - k // 2, 0, len(C)), np.clip(idx + k // 2, 0, len(C))
    C = C - (cs[hi] - cs[lo]) / np.maximum(hi - lo, 1)[:, None]
    C /= np.linalg.norm(C, axis=1, keepdims=True) + 1e-9
    energy = 10 * np.log10(P.sum(0) + 1e-12)
    return C, energy


def _runs(mask):
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def detect(x, sr, cfg, log=print):
    rc = cfg.get("repeats", {})
    thr, low = float(rc.get("similarity", 0.75)), float(rc.get("extend_similarity", 0.55))
    lag_min, lag_max = float(rc.get("min_lag_sec", 0.3)), float(rc.get("max_lag_sec", 4.0))
    min_len, sw = 0.2, int(0.4 / HOP)
    C, energy = features(x, sr)
    voiced = energy > np.percentile(energy, 30) + 6
    smooth_e = np.convolve(energy, np.ones(5) / 5, mode="same")
    found = []
    lags = range(int(lag_min / HOP), int(lag_max / HOP))
    for n, L in enumerate(lags):
        if n % 20 == 0:
            progress(0.9 * n / len(lags))
        s = np.einsum("ij,ij->i", C[:-L], C[L:])
        s = np.where(voiced[:-L] & voiced[L:], s, 0.0)
        sm = np.convolve(s, np.ones(sw) / sw, mode="same")
        for a, b in _runs(sm > low):  # düşük eşikle uzat, yüksek eşiği geçen tepeleri al
            peak = float(sm[a:b].max())
            if peak > thr and (sm[a:b] > thr).sum() * HOP >= min_len:
                found.append((peak, max(0, a - sw // 2), min(len(sm), b + sw // 2), L))
    found.sort(reverse=True)
    keep = []
    for v, a, b, L in found:  # aynı yeri kapsayan daha zayıf tespitleri at
        if any(not (b + L <= ka or a >= kb + kL) for _, ka, kb, kL in keep):
            continue
        keep.append((v, a, b, L))
    out = []
    for v, a, b, L in sorted(keep, key=lambda r: r[1]):
        hi = min(b, len(smooth_e) - L - 1)
        if hi <= a:
            continue
        # kesim noktası: [x, x+L) bölgesi tam bir tekrarı çıkarır; iki ucu da en sessiz olan x'i seç
        x0 = a + int(np.argmin(smooth_e[a:hi] + smooth_e[a + L:hi + L]))
        out.append({"start": round(a * HOP, 3), "end": round((b + L) * HOP, 3), "lag": round(L * HOP, 3),
                    "similarity": round(v, 3), "cut_start": round(x0 * HOP, 3), "cut_end": round((x0 + L) * HOP, 3)})
    progress(1.0)
    log(f"  Akustik tekrar taraması: {len(out)} olası tekrar")
    return out


def detect_file(path, cfg, log=print):
    try:
        sr, x = wavfile.read(path)
        x = x.astype(np.float32) / (32768.0 if x.dtype == np.int16 else 1.0)
        if x.ndim > 1:
            x = x.mean(axis=1)
    except ValueError:
        sr, x = 16000, load_mono(path, 16000, cfg)
    return {"repeats": detect(x, sr, cfg, log)}
