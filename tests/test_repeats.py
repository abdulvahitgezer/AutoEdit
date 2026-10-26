"""Akustik tekrar tespiti testi: sentetik bir "ifade" iki kez söylenir (yeniden başlama),
tespit edilen kesim tam bir tekrar süresi olmalı ve kesim sonrası ses tek söyleyiş gibi devam etmeli.

Çalıştırma:  <venv>/bin/python tests/test_repeats.py
"""
import os
import sys

import numpy as np
from scipy import signal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "worker"))
import repeats  # noqa: E402

SR = 16000


def phrase(seed, dur):
    """Konuşmaya benzeyen sentetik ses: hece hızında değişen filtreli gürültü."""
    rng = np.random.default_rng(seed)
    n = int(dur * SR)
    out = np.zeros(n, np.float32)
    syl = int(0.18 * SR)
    for i in range(0, n, syl):
        lo = rng.uniform(200, 900)
        sos = signal.butter(4, [lo, lo + rng.uniform(600, 2000)], btype="band", fs=SR, output="sos")
        seg = signal.sosfilt(sos, rng.standard_normal(min(syl, n - i))) * np.hanning(min(syl, n - i))
        out[i:i + len(seg)] = seg * rng.uniform(0.4, 1.0)
    return out / np.abs(out).max() * 0.3


def silence(dur, rng):
    return (0.002 * rng.standard_normal(int(dur * SR))).astype(np.float32)


def main():
    rng = np.random.default_rng(0)
    p = phrase(1, 1.4)       # tekrar edilen ifade (1,4 sn)
    rest = phrase(2, 3.0)    # cümlenin devamı
    other = phrase(3, 4.0)   # başka bir cümle (tekrar yok)
    # "ifade— ifade + devam" : ilk söyleyiş ile ikinci arasında 0,15 sn duraksama
    x = np.concatenate([silence(1.0, rng), other, silence(0.6, rng), p, silence(0.15, rng), p, rest, silence(1.0, rng)])
    t_first = 1.0 + 4.0 + 0.6
    period = 1.4 + 0.15
    res = repeats.detect(x, SR, {}, log=print)
    assert len(res) == 1, f"tek tekrar beklendi: {res}"
    r = res[0]
    print("tespit:", r)
    assert abs(r["lag"] - period) <= 0.03, f"tekrar süresi {r['lag']} ≠ {period}"
    assert t_first - 0.2 <= r["cut_start"] <= t_first + period + 0.2, "kesim ilk söyleyişin dışında başlıyor"
    # kesim sonrası: ifade bir kez + devam (kesim noktası çevresinde ses örtüşmeli)
    a, b = int(r["cut_start"] * SR), int(r["cut_end"] * SR)
    y = np.concatenate([x[:a], x[b:]])
    ref = np.concatenate([x[:int(t_first * SR)], p, rest])
    n = min(len(ref), len(y)) - SR
    c = np.corrcoef(y[int(t_first * SR):n], ref[int(t_first * SR):n])[0, 1]
    print(f"kesim sonrası tek söyleyişle benzerlik: {c:.3f}")
    assert c > 0.95, "kesim sonrası ses tek söyleyiş gibi değil"
    print("TEKRAR TESTİ BAŞARILI")


if __name__ == "__main__":
    main()
