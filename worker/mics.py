"""Çok mikrofonlu kayıtta her mikrofonun sahibinin konuştuğu aralıkları bulur.

Her mikrofon diğer konuşmacının sesini de (daha kısık) alır. Bu yüzden "ses var" yetmez:
bir kanal, o anda kendi konuşma seviyesine göre en baskın kanalsa (ya da baskın kanala
dominance_db kadar yakınsa — üst üste konuşma) "konuşuyor" sayılır.
"""
import numpy as np

from common import load_mono, progress

SR = 16000
HOP = 0.01  # 10 ms çözünürlük


def _envelope(sources, n, cfg, log):
    """Timeline uzunluğunda dB zarfı; klip olmayan yerler NaN."""
    hop = int(SR * HOP)
    env = np.full(n, np.nan)
    for s in sources:
        src, dst, dur = float(s["src_start"]), float(s["dst_start"]), float(s["dur"])
        if src < 0:
            dst, dur, src = dst - src, dur + src, 0.0
        if dur <= 0:
            continue
        try:
            x = load_mono(s["path"], SR, cfg, start=src, duration=dur)
        except Exception as exc:
            log(f"  {s['path'].split('/')[-1]} okunamadı: {str(exc).splitlines()[-1][:100]}")
            continue
        m = len(x) // hop
        if not m:
            continue
        fr = x[:m * hop].reshape(m, hop).astype(np.float64)
        db = 20 * np.log10(np.sqrt((fr ** 2).mean(1)) + 1e-9)
        i = int(round(dst / HOP))
        db = db[:max(0, n - i)]
        env[i:i + len(db)] = db
    return env


def _runs(mask):
    """Boolean dizideki True koşuları: [(başlangıç, bitiş)) indeks."""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def _smooth(mask, bridge, min_len):
    """bridge'den kısa boşlukları kapat, min_len'den kısa konuşmaları at (kare = HOP)."""
    out = mask.copy()
    runs = _runs(out)
    for (a0, a1), (b0, _b1) in zip(runs, runs[1:]):
        if b0 - a1 <= bridge:
            out[a1:b0] = True
    for a, b in _runs(out):
        if b - a < min_len:
            out[a:b] = False
    return out


def detect(tracks, duration, cfg, log=print):
    """tracks: [{"track": n, "sources": [{"path","src_start","dur","dst_start"}]}] — saniye.
    Dönüş: {"active": {"<kanal>": [[başlangıç, bitiş], ...]}, "stats": {...}} — timeline saniyesi."""
    mc = cfg.get("mics", {})
    above = float(mc.get("above_noise_db", 10))
    dom = float(mc.get("dominance_db", 3))
    bridge = int(round(mc.get("bridge_ms", 250) / 1000 / HOP))
    min_len = int(round(mc.get("min_speech_ms", 120) / 1000 / HOP))
    n = int(duration / HOP) + 1
    levels, voiced = [], []
    for k, t in enumerate(tracks):
        progress(0.8 * k / len(tracks))
        env = _envelope(t["sources"], n, cfg, log)
        has = ~np.isnan(env)
        if has.sum() < 10:
            levels.append(np.full(n, -np.inf))
            voiced.append(np.zeros(n, bool))
            continue
        noise = np.percentile(env[has], 10)
        e = np.where(has, env, -np.inf)
        levels.append(e)
        voiced.append(e > noise + above)
    progress(0.85)
    # Her mikrofonun "kendi konuşma seviyesi": ham seviyede diğer tüm mikrofonlardan en az clear_db
    # yüksek olduğu (yani sahibinin konuştuğu açık olan) anlardaki medyan seviye. Sızıntı genelde
    # 15-30 dB kısıktır. Yüzdelik kullanılmaz: biri az konuşuyorsa onun mikrofonunun üst yüzdeliği
    # diğerinin sızıntısıdır; yinelemeli atama da sızıntı karelerini toplayıp kayabilir.
    L = np.vstack(levels)
    loud = np.vstack(voiced).any(axis=0)
    clear = float(mc.get("clear_db", 6))
    gain = np.zeros(len(tracks))
    for k in range(len(tracks)):
        others = np.delete(L, k, axis=0)
        with np.errstate(invalid="ignore"):  # klip olmayan yerler: -inf - -inf
            margin = L[k] - (others.max(axis=0) if len(others) else -np.inf)
        sel = loud & np.isfinite(L[k]) & (margin >= clear)
        fin = np.isfinite(L[k])
        gain[k] = float(np.median(L[k][sel])) if sel.sum() >= 50 else (
            float(np.percentile(L[k][fin], 95)) if fin.any() else 0.0)
    log("  Mikrofon konuşma seviyeleri: " + ", ".join(f"A{t['track']} {g:.1f} dB" for t, g in zip(tracks, gain)))
    norm = list(L - gain[:, None])
    best = np.max(L - gain[:, None], axis=0)
    res, stats = {}, {}
    for t, v, nm in zip(tracks, voiced, norm):
        mask = v & (nm >= best - dom)
        mask = _smooth(mask, bridge, min_len)
        runs = _runs(mask)
        res[str(t["track"])] = [[round(a * HOP, 3), round(b * HOP, 3)] for a, b in runs]
        stats[str(t["track"])] = round(float(mask.sum()) * HOP, 1)
        log(f"  A{t['track']}: {len(runs)} konuşma bölümü, toplam {stats[str(t['track'])] / 60:.1f} dk")
    progress(1.0)
    return {"active": res, "stats": stats}
