"""Yaratıcı sekmesi: transkriptten seçilen cümle + kurgucunun komutu → Claude'un ürettiği görsel/animasyon.

Dosya <proje klasörü>/claude assetler/ içine kaydedilir, Resolve'a alınır ve timeline'da
cümlenin başladığı kareye, "Claude" adlı bir video kanalına konur. Sadece stdlib.
"""
import os
import re
import time

from . import util
from .pipeline import Pipeline
from .report import fmt_ts


def load_transcript(rctx, cfg, root, log):
    """Analiz adımının transkripti: (timeline adı, cümleler). Kaba kurgu varsa zamanlar kurguya eşlenir."""
    pl = Pipeline(rctx, cfg, root, log)
    p = pl.state.get("analysis")
    if not p or not os.path.exists(p):
        raise RuntimeError("Bu proje klasöründe transkript yok — önce Kurgu sekmesinde '4 · Transkript ve "
                           "sessizlik analizi' adımını çalıştırın ya da bir SRT dosyası seçin.")
    tl, segs, _dur = pl._target_segments()
    return tl.GetName(), [s for s in segs if s["text"].strip()]


def parse_srt(path):
    """SRT → cümleler (zamanlar timeline başına göre saniye)."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        blocks = re.split(r"\n\s*\n", f.read().replace("\r\n", "\n").strip())
    ts = r"(\d+):(\d+):(\d+)[,.](\d+)"
    segs = []
    for b in blocks:
        m = re.search(ts + r"\s*-->\s*" + ts, b)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        text = " ".join(ln.strip() for ln in b[m.end():].strip().splitlines())
        if text:
            segs.append({"start": start, "end": end, "text": text})
    if not segs:
        raise RuntimeError(f"SRT dosyasında altyazı bulunamadı: {path}")
    return segs


def _resolution(rctx, tl):
    vals = []
    for key in ("timelineResolutionWidth", "timelineResolutionHeight"):
        v = None
        for src in (tl, rctx.project):
            try:
                v = int(float(src.GetSetting(key)))
                break
            except (TypeError, ValueError, AttributeError):
                continue
        vals.append(v)
    w, h = vals
    return (w, h) if w and h else (1920, 1080)


def _context(segs, idx, n=4):
    lo, hi = max(0, idx - n), min(len(segs), idx + n + 1)
    return "\n".join(f"{'>> ' if i == idx else '   '}[{fmt_ts(s['start'])}] {s['text'].strip()}"
                     for i, s in enumerate(segs[lo:hi], lo))


def generate(rctx, cfg, root, tl_name, segs, idx, command, kind, seconds, place, log):
    """segs[idx] cümlesi için üretir. kind: image | animation. seconds: None = cümle süresi.
    Dönüş: {"file", "svg", "title", "track"}."""
    ccfg = cfg.get("creative", {})
    tl = rctx.find_timeline(tl_name) if tl_name else None
    tl = tl or rctx.project.GetCurrentTimeline()
    if tl is None:
        raise RuntimeError("Açık timeline yok")
    seg = segs[idx]
    fps = rctx.timeline_fps(tl)
    w, h = _resolution(rctx, tl)
    if not seconds:
        seconds = max(float(ccfg.get("default_seconds", 4)), min(seg["end"] - seg["start"], 15.0))
    out_dir = os.path.join(root, ccfg.get("folder", "claude assetler"))
    base = f"{fmt_ts(seg['start']).replace(':', '-')}_{time.strftime('%H%M%S')}"
    log(f"  [{fmt_ts(seg['start'])}] \"{seg['text'].strip()[:80]}\"")
    res = util.run_worker(cfg, "creative", {
        "segment": seg, "context": _context(segs, idx), "command": command, "kind": kind,
        "duration": float(seconds), "width": w, "height": h, "fps": fps,
        "out_dir": out_dir, "basename": base}, log)
    res["track"] = None
    if place:
        bin_path = cfg["organize"]["bins"].get("claude", "07_Claude")
        res["track"] = rctx.place_overlay(tl, res["file"], round(seg["start"] * fps), round(seconds * fps),
                                          bin_path, ccfg.get("track_name", "Claude"), log)
        log(f"  '{tl.GetName()}' V{res['track']} kanalına {fmt_ts(seg['start'])} anına yerleştirildi "
            f"({seconds:.1f} sn)")
    return res
