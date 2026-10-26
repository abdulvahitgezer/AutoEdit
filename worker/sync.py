"""Kamera sesleri ile mikrofon kayıtlarını dalga formu (zarf) korelasyonuyla eşler.

Tüm video × ses çiftleri ölçülür (çok kameralı / çok mikrofonlu çekimler için).
offset_sec tanımı: sesteki t anı videoda (t + offset_sec) anına denk gelir.
"""
import os

import numpy as np
from scipy import signal

from common import load_mono, progress

ENV_SR = 1000  # zarf örnekleme hızı (1 ms çözünürlük)
_cache = {}


def _envelope(x, sr):
    # konuşma bandı + doğrultma + log sıkıştırma -> farklı mikrofonlar arasında dayanıklı
    sos = signal.butter(4, [300, min(3400, sr / 2 - 100)], btype="band", fs=sr, output="sos")
    y = np.abs(signal.sosfilt(sos, x))
    y = np.clip(signal.resample_poly(y, ENV_SR, sr), 0, None)
    y = np.log1p(50 * y / (np.percentile(y, 99) + 1e-9))
    return (y - y.mean()) / (y.std() + 1e-9)


def envelope(path, cfg):
    if path not in _cache:
        sr = int(cfg["sync"]["analysis_sample_rate"])
        _cache[path] = _envelope(load_mono(path, sr, cfg), sr)
    return _cache[path]


def offset_env(v, a):
    if len(v) < 3 * ENV_SR or len(a) < 3 * ENV_SR:
        return {"offset_sec": 0.0, "confidence": 0.0}
    corr = signal.correlate(v, a, mode="full", method="fft")
    lags = signal.correlation_lags(len(v), len(a), mode="full")
    # örtüşme miktarına göre normalize et (kısa örtüşmelerin sahte tepe üretmesini engeller)
    overlap = np.clip(np.minimum(len(v), lags + len(a)) - np.maximum(0, lags), 1, None)
    norm = corr / np.sqrt(overlap)
    norm[overlap < 3 * ENV_SR] = -np.inf
    i = int(np.argmax(norm))
    peak = norm[i]
    # güven = en yüksek tepe / ±1 sn dışındaki en yüksek ikinci tepe (gürültü tabanına göre)
    others = norm.copy()
    others[max(0, i - ENV_SR):i + ENV_SR] = -np.inf
    finite = norm[np.isfinite(norm)]
    base = np.median(finite)
    second = others.max() if np.isfinite(others).any() else base
    conf = float((peak - base) / max(second - base, 1e-9))
    return {"offset_sec": float(lags[i]) / ENV_SR, "confidence": conf}


def offset(video_path, audio_path, cfg):
    return offset_env(envelope(video_path, cfg), envelope(audio_path, cfg))


def matrix(videos, audios, cfg, log=print):
    """Her video × ses çifti için ofset ve güven. Okunamayan dosyalar atlanır."""
    ok_v, ok_a = [], []
    files = videos + audios
    for i, p in enumerate(files, 1):
        progress(0.9 * (i - 1) / len(files))  # zarf çıkarma işin çoğu; eşleme hızlı
        try:
            envelope(p, cfg)
            (ok_v if p in videos else ok_a).append(p)
        except Exception as exc:  # bozuk dosya / ses kanalı olmayan video
            log(f"  {os.path.basename(p)} okunamadı, atlandı: {str(exc).splitlines()[-1][:120]}")
    out = []
    thr = cfg["sync"]["min_confidence"]
    for a in ok_a:
        for v in ok_v:
            r = offset_env(_cache[v], _cache[a])
            r.update(video=v, audio=a, ok=r["confidence"] >= thr)
            mark = "✓" if r["ok"] else "·"
            log(f"  {mark} {os.path.basename(a)} ↔ {os.path.basename(v)}: "
                f"ofset {r['offset_sec']:+.3f}s, güven {r['confidence']:.2f}")
            out.append(r)
    return {"pairs": out, "durations": {p: len(_cache[p]) / ENV_SR for p in ok_v + ok_a}}
