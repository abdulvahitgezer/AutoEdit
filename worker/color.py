"""Otomatik renk düzeltme: pozlama, beyaz dengesi ve cilt tonu -> ASC CDL.

Varsayım: görüntü Rec.709 (ekran-hazır) ya da Resolve'da Color Management ile
Rec.709'a dönüştürülmüş. CDL ilk node'a uygulanır: out = (in * slope + offset) ^ power.

Adımlar (her klipten birkaç kare örneklenir):
  1. Yüz tespiti (OpenCV) + YCrCb cilt maskesi -> konuşmacının cilt pikselleri
  2. Beyaz dengesi: yüz dışındaki düşük doygunluklu (gri) piksellerin ortalaması nötre çekilir
  3. Cilt tonu: cilt ortalamasının vektörskoptaki açısı "skin line"a (~123°) döndürülür
     (2 ve 3 config["color"]["skin_weight"] ile harmanlanır)
  4. Seviyeler: siyah/beyaz noktalar hedefe, yüz parlaklığı power (gama) ile hedefe çekilir
  5. Doygunluk: cilt kromasını hedef aralığa getiren saturation değeri
"""
import math
import os
import tempfile

import cv2
import numpy as np

from common import find_tool, probe, run

KR, KB = 0.2126, 0.0722
KG = 1 - KR - KB


def _luma(rgb):
    return rgb[..., 0] * KR + rgb[..., 1] * KG + rgb[..., 2] * KB


def _cbcr(rgb):
    y = _luma(rgb)
    return (rgb[..., 2] - y) / 1.8556, (rgb[..., 0] - y) / 1.5748


def extract_frames(path, n, cfg, workdir):
    info = probe(path, cfg)
    dur = info["duration"] or 1.0
    ffmpeg = find_tool("ffmpeg", cfg)
    frames = []
    for i in range(n):
        t = dur * (0.05 + 0.9 * (i + 0.5) / n)
        out = os.path.join(workdir, f"f{i:03d}.png")
        run([ffmpeg, "-v", "error", "-nostdin", "-y", "-ss", f"{t:.3f}", "-i", path,
             "-frames:v", "1", "-vf", "scale=960:-2", out], check=False)
        if os.path.exists(out):
            img = cv2.imread(out, cv2.IMREAD_COLOR)
            if img is not None:
                frames.append(img)
    return frames


_cascade = None


def _skin_blob(bgr):
    """Haar sınıflandırıcı yoksa: kadrajın üst-orta kısmındaki en büyük cilt renkli bölge."""
    h, w = bgr.shape[:2]
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    m = cv2.inRange(ycrcb, (40, 138, 80), (240, 172, 122))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    n, _lab, stats, cent = cv2.connectedComponentsWithStats(m)
    best = None
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        cx, cy = cent[i]
        if area < 0.01 * h * w or cy > 0.7 * h or not (0.15 * w < cx < 0.85 * w):
            continue
        if not (0.5 < bh / max(bw, 1) < 2.2):
            continue
        if best is None or area > best[4]:
            best = (x, y, bw, bh, area)
    return [best[:4]] if best else []


def _faces(bgr):
    global _cascade
    if not hasattr(cv2, "CascadeClassifier"):  # OpenCV 5+: Haar yok -> cilt bölgesi tahmini
        return _skin_blob(bgr)
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades,
                                                      "haarcascade_frontalface_default.xml"))
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h = gray.shape[0]
    return _cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6,
                                     minSize=(max(40, h // 12), max(40, h // 12)))


def _skin_mask(bgr, faces):
    """En büyük yüzün iç bölgesindeki cilt pikselleri."""
    mask = np.zeros(bgr.shape[:2], bool)
    if len(faces) == 0:
        return mask, mask
    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    face_area = np.zeros_like(mask)
    face_area[y:y + h, x:x + w] = True
    inner = np.zeros_like(mask)
    inner[y + int(.25 * h):y + int(.85 * h), x + int(.2 * w):x + int(.8 * w)] = True
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    cr, cb = ycrcb[..., 1], ycrcb[..., 2]
    skin = (cr >= 133) & (cr <= 178) & (cb >= 75) & (cb <= 130)
    # yüz çevresindeki geniş alan (saç, kulak) gri piksel analizinden de çıkarılsın
    big = np.zeros_like(mask)
    big[max(0, y - h // 2):y + int(1.6 * h), max(0, x - w // 3):x + w + w // 3] = True
    return inner & skin, big


def analyze_clip(path, cfg, log=print):
    cc = cfg["color"]
    with tempfile.TemporaryDirectory() as tmp:
        frames = extract_frames(path, int(cc["frames_per_clip"]), cfg, tmp)
    if not frames:
        raise RuntimeError(f"Kare alınamadı: {path}")

    all_y, gray_px, mid_px, skin_px = [], [], [], []
    rng = np.random.default_rng(0)
    for bgr in frames:
        rgb = bgr[..., ::-1].astype(np.float32) / 255.0
        y = _luma(rgb)
        all_y.append(y.ravel())
        skin, exclude = _skin_mask(bgr, _faces(bgr))
        if skin.sum() > 200:
            skin_px.append(rgb[skin])
        sat = rgb.max(-1) - rgb.min(-1)
        mid = (y > 0.15) & (y < 0.85) & ~exclude
        g = mid & (sat < 0.2)
        if g.sum() > 0.01 * g.size:
            gray_px.append(rgb[g])
        m = rgb[mid]
        if len(m):
            mid_px.append(m[rng.choice(len(m), min(len(m), 20000), replace=False)])

    all_y = np.concatenate(all_y)
    black, white = float(np.percentile(all_y, 0.5)), float(np.percentile(all_y, 99.5))
    has_face = len(skin_px) >= max(1, len(frames) // 4)
    skin_med = np.median(np.concatenate(skin_px), axis=0) if has_face else None

    # --- 2. Beyaz dengesi: nötr pikseller, yoksa yarım ağırlıklı gri dünya ---
    if gray_px:
        m, wb_strength = np.concatenate(gray_px).mean(0), 1.0
    elif mid_px:
        m, wb_strength = np.concatenate(mid_px).mean(0), 0.5
    else:
        m, wb_strength = np.ones(3), 0.0
    wb = (m.mean() / np.maximum(m, 1e-4)) ** wb_strength
    wb = np.clip(wb, 0.85, 1.2)
    wb /= wb @ np.array([KR, KG, KB])

    # --- 4. Seviyeler (kontrastı bozmayan muhafazakâr yaklaşım) ---
    max_s = 2.0 ** cc["max_stops"]
    tb, tw = cc["target_black"], cc["target_white"]
    s = tw / white if 0.05 < white < 0.97 * tw else 1.0  # sadece düşük pozlamayı kaldır
    if skin_med is not None:  # yüz kadrajın en parlak yeriyse onu patlatma
        face_in = float(_luma(skin_med * wb))
        s = min(s, max(1.0, cc["target_face_luma"] * 1.15 / max(face_in, 1e-3)))
    s = float(np.clip(s, 1 / max_s, max_s))
    o = float(np.clip(tb - s * black, -0.05, 0.05)) if s * black < 0.12 else 0.0

    gains = wb.copy()
    power = 1.0
    sat = 1.0
    skin_info = None
    if skin_med is not None:
        tgt = cc["skin_hue_deg"]
        w = float(cc["skin_weight"]) if gray_px else 0.7
        cb0, cr0 = _cbcr(_cdl(skin_med, s * gains, o, 1.0))
        hue_before = math.degrees(math.atan2(cr0, cb0))
        for _ in range(3):  # cilt açısını hedefe doğru (ağırlıkla) döndür
            out = _cdl(skin_med, s * gains, o, power)
            ys = float(_luma(out))
            cb, cr = _cbcr(out)
            chroma, hue = math.hypot(cb, cr), math.degrees(math.atan2(cr, cb))
            diff = (tgt - hue + 180) % 360 - 180
            ang = math.radians(hue + w * diff)
            r_t, b_t = ys + 1.5748 * chroma * math.sin(ang), ys + 1.8556 * chroma * math.cos(ang)
            g_t = (ys - KR * r_t - KB * b_t) / KG
            corr = np.array([r_t, g_t, b_t]) / np.maximum(out, 1e-4)
            gains = np.clip(gains * corr ** (1 / power), wb * 0.85, wb * 1.18)
            gains /= gains @ np.array([KR, KG, KB])
            # yüz parlaklığı -> power (orta tonlar)
            f = float(_luma(_cdl(skin_med, s * gains, o, 1.0)))
            if 0.05 < f < 0.95:
                power = float(np.clip(math.log(cc["target_face_luma"]) / math.log(f), 0.75, 1.3))
        out = _cdl(skin_med, s * gains, o, power)
        cb, cr = _cbcr(out)
        chroma = math.hypot(cb, cr)
        lo, hi = cc["skin_chroma_min"], cc["skin_chroma_max"]
        if chroma > 1e-3 and not (lo <= chroma <= hi):
            sat = float(np.clip((lo if chroma < lo else hi) / chroma, 0.85, 1.2))
        skin_info = {"hue_before": round(hue_before, 1), "hue_after": round(math.degrees(math.atan2(cr, cb)), 1),
                     "chroma_after": round(chroma, 4), "luma_after": round(float(_luma(out)), 3)}

    slope = [round(float(s * g), 4) for g in gains]
    result = {"slope": slope, "offset": [round(o, 4)] * 3, "power": [round(power, 4)] * 3,
              "saturation": round(sat, 4),
              "diagnostics": {"frames": len(frames), "face_found": bool(has_face),
                              "black": round(black, 4), "white": round(white, 4),
                              "wb": wb.round(4).tolist(), "skin": skin_info}}
    hue_txt = f" cilt açısı {skin_info['hue_before']}°→{skin_info['hue_after']}°" if skin_info else ""
    log(f"  {os.path.basename(path)}: yüz={'var' if has_face else 'yok'} slope={slope} "
        f"offset={o:.3f} power={power:.3f} sat={sat:.2f}{hue_txt}")
    return result


def _cdl(rgb, slope, offset, power):
    return np.clip(rgb * slope + offset, 0, 1) ** power


def face_stats(path, cfg, n=5):
    """Genel plan tespiti için: karede ortalama yüz sayısı ve en büyük yüzün kadraja oranı."""
    with tempfile.TemporaryDirectory() as tmp:
        frames = extract_frames(path, n, cfg, tmp)
    counts, areas = [], []
    for bgr in frames:
        faces = _faces(bgr)
        counts.append(len(faces))
        h, w = bgr.shape[:2]
        areas.append(max((f[2] * f[3] for f in faces), default=0) / float(h * w))
    return {"faces": float(np.mean(counts)) if counts else 0.0,
            "face_area": float(np.mean(areas)) if areas else 0.0}


def extract_still(path, t, out, cfg, width=1920):
    ffmpeg = find_tool("ffmpeg", cfg)
    run([ffmpeg, "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", path,
         "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", "2", out])
    return out
