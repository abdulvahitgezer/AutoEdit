"""Yaratıcı: transkriptteki bir cümle + kullanıcının komutu → Claude'un çizdiği görsel (PNG) ya da animasyon (MOV).

Claude SVG ve basit bir anahtar kare listesi döndürür; SVG resvg ile kare kare çizilir,
animasyon ffmpeg ile alfa kanallı ProRes 4444 .mov olarak kaydedilir (Resolve doğrudan açar).
"""
import json
import os
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET

from common import find_tool, progress, run
from llm import ask_json, fmt_ts

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
TRANSFORM_KEYS = ("x", "y", "scale", "rotate")

PROMPT = """Bir video kurgucusu için ekrana konacak bir {kind_text} tasarlıyorsun.
Video Türkçe; aşağıda transkriptin ilgili kısmı ve bu {kind_text}ın gösterileceği cümle var.

KURGUCUNUN KOMUTU: {command}

GÖSTERİLECEĞİ CÜMLE ({ts}): "{sentence}"

ÇEVRESİNDEKİ KONUŞMA:
{context}

Teknik kurallar:
- Tuval {w}×{h} piksel. Kök öğe: <svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">.
- Sadece saf SVG: dış dosya, <image>, <foreignObject>, script, CSS animasyonu ya da SMIL KULLANMA.
- Yazılar için font-family="Helvetica Neue, Arial, sans-serif"; Türkçe karakterler doğru yazılsın. Yazılar
  videoda okunacak kadar büyük olsun (en az {min_font}px) ve kısa tutulsun.
- Komut aksi demedikçe arka plan ŞEFFAF olsun (videonun üstüne bindirilecek): içeriği güvenli alanda
  (kenarlardan %8 içeride) tut, okunurluk için gerekirse yarı saydam bir kart/zemin kullan.
  Komut tam ekran bir görsel istiyorsa tuvali tamamen doldur.
{anim_rules}
SADECE şu yapıda geçerli bir JSON nesnesi döndür, başka hiçbir metin yazma:
{{
  "title": "dosya adı için 2-4 kelimelik kısa ad",
  "svg": "<svg ...>...</svg>"{anim_schema}
}}
"""

ANIM_RULES = """- Bu bir ANİMASYON: toplam süre {dur:.1f} sn, {fps:g} kare/sn. SVG'deki her şey son halinde (animasyon
  bittiğindeki görünüşüyle) çizilsin; hareket edecek öğeleri benzersiz id'li <g> gruplarına koy.
- "animations" listesindeki her öğe bir id'yi start→end saniyeleri arasında "from" değerlerinden "to"
  değerlerine götürür. start'tan önce "from", end'den sonra "to" geçerlidir.
  Kullanılabilen değerler: opacity (0-1), x ve y (piksel kaydırma), scale (1 = normal), rotate (derece),
  ayrıca sayısal herhangi bir SVG özniteliği (ör. çubuk büyütmek için "width", çizgi çizdirmek için
  stroke-dasharray verip "stroke-dashoffset"). "origin": [x, y] ölçek/dönme merkezi (varsayılan öğenin
  tasarımdaki merkezi tahminin). "ease": "linear" | "in" | "out" | "inout" | "back".
- Akıcı, sade, profesyonel bir hareket tasarla: girişler ~0.4-0.8 sn, öğeler sırayla gelsin, son
  {tail:.1f} sn içinde her şey yumuşakça kaybolsun (opacity → 0) ki kesmeye gerek kalmasın.
"""

ANIM_SCHEMA = """,
  "animations": [{{"id": "grup_id", "start": 0.0, "end": 0.6, "ease": "out",
                   "from": {{"opacity": 0, "y": 40}}, "to": {{"opacity": 1, "y": 0}}, "origin": [960, 540]}}]"""


def _prompt(req):
    w, h = req["width"], req["height"]
    anim = req["kind"] == "animation"
    seg = req["segment"]
    return PROMPT.format(
        kind_text="animasyon" if anim else "görsel", command=req["command"].strip() or "Cümleyi destekleyen sade bir görsel",
        ts=fmt_ts(seg["start"]), sentence=seg["text"].strip(), context=req.get("context") or "(yok)",
        w=w, h=h, min_font=max(28, h // 30),
        anim_rules=ANIM_RULES.format(dur=req["duration"], fps=req["fps"], tail=min(0.6, req["duration"] / 6)) if anim else "",
        anim_schema=ANIM_SCHEMA if anim else "")


def generate(req, cfg, log=print):
    """req: {segment, context, command, kind: image|animation, duration, width, height, fps, out_dir, basename}"""
    model = cfg.get("creative", {}).get("model") or cfg["concepts"]["model"]
    log(f"Claude ({model}) {'animasyon' if req['kind'] == 'animation' else 'görsel'} tasarlıyor...")
    progress(0.05)
    data = ask_json(_prompt(req), cfg, max_tokens=16000, want="object", model=model)
    svg = str(data.get("svg") or "")
    if "<svg" not in svg:
        raise RuntimeError("Claude SVG döndürmedi")
    progress(0.4)
    title = _slug(data.get("title") or "claude")
    base = os.path.join(req["out_dir"], f"{req['basename']}_{title}")
    os.makedirs(req["out_dir"], exist_ok=True)
    with open(base + ".svg", "w", encoding="utf-8") as f:
        f.write(svg)
    meta = {"command": req["command"], "sentence": req["segment"]["text"], "start_sec": req["segment"]["start"],
            "kind": req["kind"], "duration": req["duration"], "title": data.get("title"),
            "animations": data.get("animations") or []}
    if req["kind"] == "animation":
        out = base + ".mov"
        n = render_animation(svg, meta["animations"], req, out, cfg, log)
        log(f"  {n} kare çizildi → {os.path.basename(out)}")
    else:
        out = base + ".png"
        with open(out, "wb") as f:
            f.write(render_png(svg, req["width"], req["height"]))
        log(f"  Görsel kaydedildi → {os.path.basename(out)}")
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    progress(1.0)
    return {"file": out, "svg": base + ".svg", "title": data.get("title") or title}


def _slug(text):
    tr = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(text).translate(tr)).strip("_").lower()
    return s[:40] or "claude"


# ------------------------------------------------------------ çizim
def render_png(svg, w, h):
    import resvg_py
    try:
        return bytes(resvg_py.svg_to_bytes(svg_string=svg, width=w, height=h))
    except Exception as exc:
        raise RuntimeError(f"SVG çizilemedi: {exc}") from None


EASE = {
    "linear": lambda p: p,
    "in": lambda p: p ** 3,
    "out": lambda p: 1 - (1 - p) ** 3,
    "inout": lambda p: 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2,
    "back": lambda p: 1 + 2.70158 * (p - 1) ** 3 + 1.70158 * (p - 1) ** 2,
}


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        m = re.match(r"\s*(-?[\d.]+)", str(v or ""))
        return float(m.group(1)) if m else default


def anim_values(anims, t):
    """t anındaki değerler: {id: {anahtar: değer}}. Aynı id'nin aynı değerini birden çok animasyon
    sürüyorsa başlamış olan en son animasyon geçerlidir (ör. giriş ve çıkıştaki opacity)."""
    out = {}
    for a in sorted(anims, key=lambda a: _num(a.get("start"))):
        s, e = _num(a.get("start")), _num(a.get("end"))
        p = 1.0 if e <= s else min(1.0, max(0.0, (t - s) / (e - s)))
        p = EASE.get(a.get("ease", "out"), EASE["out"])(p)
        vals = out.setdefault(a.get("id"), {})
        frm, to = a.get("from") or {}, a.get("to") or {}
        for k in set(frm) | set(to):
            if t < s and k in vals:  # henüz başlamamış animasyon öncekinin sonucunu ezmesin
                continue
            v0 = _num(frm.get(k, to.get(k)), 1.0 if k in ("opacity", "scale") else 0.0)
            v1 = _num(to.get(k, frm.get(k)), v0)
            vals[k] = v0 + (v1 - v0) * p
        if a.get("origin") and (t >= s or "_origin" not in vals):
            vals["_origin"] = a["origin"]
    return out


def _apply(el, vals, base, w, h):
    tf = base.get("transform", "")
    if any(k in vals for k in TRANSFORM_KEYS):
        ox, oy = (vals.get("_origin") or [w / 2, h / 2])[:2]
        s, r = vals.get("scale", 1.0), vals.get("rotate", 0.0)
        tf = (f"translate({vals.get('x', 0):.3f} {vals.get('y', 0):.3f}) translate({ox} {oy}) "
              f"rotate({r:.3f}) scale({s:.5f}) translate({-_num(ox)} {-_num(oy)}) {tf}").strip()
    if tf:
        el.set("transform", tf)
    if "opacity" in vals:
        op = max(0.0, min(1.0, vals["opacity"])) * _num(base.get("opacity", 1), 1.0)
        el.set("opacity", f"{op:.4f}")
    for k, v in vals.items():
        if k not in TRANSFORM_KEYS and k not in ("opacity", "_origin"):
            el.set(k, f"{max(0.0, v) if k in ('width', 'height', 'r') else v:.3f}")


def render_animation(svg, anims, req, out, cfg, log=print):
    w, h, fps, dur = req["width"], req["height"], float(req["fps"]), float(req["duration"])
    root = ET.fromstring(svg)
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    missing = sorted({str(a.get("id")) for a in anims} - set(by_id))
    if missing:
        log(f"  ⚠ SVG'de bulunamayan animasyon hedefleri atlandı: {', '.join(missing)}")
    anims = [a for a in anims if a.get("id") in by_id]
    base = {i: dict(el.attrib) for i, el in by_id.items()}
    n = max(1, round(dur * fps))
    tmp = tempfile.mkdtemp(prefix="autoedit_anim_")
    try:
        for f in range(n):
            vals = anim_values(anims, f / fps)
            for i, v in vals.items():
                el = by_id[i]
                el.attrib.clear()
                el.attrib.update(base[i])
                _apply(el, v, base[i], w, h)
            png = render_png(ET.tostring(root, encoding="unicode"), w, h)
            with open(os.path.join(tmp, f"f_{f:05d}.png"), "wb") as fh:
                fh.write(png)
            progress(0.4 + 0.5 * (f + 1) / n)
        ffmpeg = find_tool("ffmpeg", cfg)
        run([ffmpeg, "-v", "error", "-y", "-framerate", _rate(fps), "-i", os.path.join(tmp, "f_%05d.png"),
             "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-vendor", "apl0",
             "-r", _rate(fps), out])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return n


def _rate(fps):
    """29.97 gibi NTSC hızlarını ffmpeg'e kesir olarak ver."""
    for nominal in (24, 30, 60, 120):
        if abs(fps - nominal * 1000 / 1001) < 0.01:
            return f"{nominal * 1000}/1001"
    return f"{fps:g}"
