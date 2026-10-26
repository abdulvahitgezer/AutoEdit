"""Timeline'daki ses parçalarından analiz için tek kanallı bir karışım üretir.

Çok mikrofonlu çekimde tüm mikrofonlar toplanır: böylece "sessizlik" = hiç kimsenin
konuşmadığı an olur ve transkripte kamera arkasındaki soru soran kişi de girer.
"""
from collections import Counter

import numpy as np
from scipy.io import wavfile

from common import load_mono, progress

SR = 16000


def _gate(x, depth=0.1, above_db=8.0):
    """Mikrofonun kendi gürültü tabanına göre basit kapı: konuşmadığı anlarda kanalı kıs.
    Çok mikrofonda gürültüler toplanıp sessizliği "doldurmasın" diye (her mikrofon gürültüyü katlar)."""
    hop = int(0.02 * SR)
    n = len(x) // hop
    if n < 50:
        return x
    fr = x[:n * hop].reshape(n, hop)
    db = 20 * np.log10(np.sqrt((fr.astype(np.float64) ** 2).mean(1)) + 1e-9)
    noise = np.percentile(db, 10)
    g = np.where(db > noise + above_db, 1.0, depth)
    # 60 ms tutma + yumuşak geçiş: kelime başı/sonu kesilmesin
    g = np.maximum.reduce([np.roll(g, k) for k in range(-3, 4)])
    g = np.convolve(g, np.ones(3) / 3, mode="same")
    gain = np.repeat(g, hop)
    out = x.copy()
    out[:len(gain)] *= gain.astype(np.float32)
    return out


def mixdown(sources, out_path, total_dur, cfg, log=print):
    """sources: [{"path", "src_start", "dur", "dst_start", "gain"?}] — saniye cinsinden."""
    n = int(total_dur * SR) + 1
    out = np.zeros(n, np.float32)
    counts = Counter(s["path"] for s in sources)
    gate = len(counts) > 1  # birden fazla mikrofon/dosya -> kapı uygula
    full = {}
    for k, s in enumerate(sources):
        progress(k / len(sources))
        src, dst, dur = float(s["src_start"]), float(s["dst_start"]), float(s["dur"])
        if src < 0:  # kaynak daha başlamamış
            dst, dur, src = dst - src, dur + src, 0.0
        if dur <= 0:
            continue
        try:
            if counts[s["path"]] > 3:  # aynı dosyadan çok parça: bir kez yükle
                if s["path"] not in full:
                    full[s["path"]] = load_mono(s["path"], SR, cfg)
                x = full[s["path"]][int(src * SR):int((src + dur) * SR)]
            else:
                x = load_mono(s["path"], SR, cfg, start=src, duration=dur)
        except Exception as exc:
            log(f"  {s['path'].split('/')[-1]} okunamadı: {str(exc).splitlines()[-1][:100]}")
            continue
        if gate:
            x = _gate(x)
        i = int(round(dst * SR))
        x = x[:max(0, n - i)] * float(s.get("gain", 1.0))
        out[i:i + len(x)] += x
    peak = float(np.abs(out).max()) or 1.0
    out *= min(10.0, 0.89 / peak)
    wavfile.write(out_path, SR, (np.clip(out, -1, 1) * 32767).astype(np.int16))
    log(f"  Analiz karışımı: {len(sources)} parça, {len(counts)} kaynak"
        f"{' (kanal kapısı açık)' if gate else ''}, {total_dur / 60:.1f} dk")
    return {"path": out_path, "duration": total_dur}
