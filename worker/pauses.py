"""Enerji temelli kısa duraklama tespiti.

Whisper kelime zamanları duraklamaları göstermez (kelimeler genelde birbirine yapışık yazılır,
kelime arası nefes / kısa susma kelimenin içine katılır). Bu modül metne bakmadan, ses seviyesinin
konuşma seviyesinin belli bir dB altına indiği aralıkları 10 ms çözünürlükle bulur. Ayarlar elle
yapılmış iki kaba kurguyla (israil seçim, ateş ölçer ideoloji; 3.429 küçük/orta kesim) karşılaştırılarak seçildi.
"""
import numpy as np
from scipy.io import wavfile

from common import load_mono

HOP = 0.01


def _runs(mask):
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def detect(x, sr, cfg, log=print):
    sc = cfg["speech"]
    rel = float(sc.get("pause_rel_db", 16))
    hole = int(round(float(sc.get("pause_hole_ms", 0)) / 1000 / HOP))
    min_len = float(sc.get("pause_min_ms", 60)) / 1000
    hop = int(sr * HOP)
    m = len(x) // hop
    if m < 10:
        return []
    db = 20 * np.log10(np.sqrt((x[:m * hop].reshape(m, hop).astype(np.float64) ** 2).mean(1)) + 1e-9)
    speech = float(np.percentile(db, 90))
    merged = []
    for a, b in _runs(db < speech - rel):
        if merged and a - merged[-1][1] <= hole:  # sessizlik içindeki çok kısa tık/nefes başı
            merged[-1][1] = b
        else:
            merged.append([a, b])
    out = [[round(a * HOP, 3), round(b * HOP, 3)] for a, b in merged if (b - a) * HOP >= min_len]
    log(f"  Duraklama taraması: {len(out)} duraklama (konuşma seviyesinin {rel:.0f} dB altı)")
    return out


def params(cfg):
    """Duraklama listesinin hesaplandığı ayarlar: analizde saklanır, ayar değişirse yeniden hesaplanır."""
    sc = cfg["speech"]
    return {"rel_db": float(sc.get("pause_rel_db", 16)), "hole_ms": float(sc.get("pause_hole_ms", 0)),
            "min_ms": float(sc.get("pause_min_ms", 60))}


def detect_file(path, cfg, log=print):
    try:
        sr, x = wavfile.read(path)
        x = x.astype(np.float32) / (32768.0 if x.dtype == np.int16 else 1.0)
        if x.ndim > 1:
            x = x.mean(axis=1)
    except ValueError:
        sr, x = 16000, load_mono(path, 16000, cfg)
    return {"pauses": detect(x, sr, cfg, log), "pauses_cfg": params(cfg)}
