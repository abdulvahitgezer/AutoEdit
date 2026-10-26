"""Dosyaları türüne göre sınıflandırır ve diskte klasörler. Sadece stdlib."""
import json
import os
import re
import shutil
import time
import unicodedata

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".mts", ".m2ts", ".m4v", ".avi", ".mkv", ".braw", ".r3d", ".crm", ".insv"}
AUDIO_EXT = {".wav", ".aif", ".aiff", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".bwf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".psd", ".webp", ".heic", ".exr", ".dpx", ".svg", ".gif"}
TEMPLATE_EXT = {".drfx", ".setting", ".comp", ".mogrt"}

# Diskteki yerleşim kullanıcının Resolve proje şablonuyla aynı (<proje>.dra/MediaFiles/...): kamera 01_footages,
# mikrofon 02_audio, ek medya 03_media altında. Sponsor dosyaları, isimlik (kj), logo, ayraç gibi grafikler
# 03_media/05_other'a gider (sponsorlar kendi adlarıyla alt klasöre); footage'a ve senkron montaja girmez.
OTHER_DIR = "MediaFiles/03_media/05_other"
CATEGORY_DIRS = {
    "raw_video": "MediaFiles/01_footages",
    "raw_audio": "MediaFiles/02_audio",
    "image": "MediaFiles/03_media/01_images",
    "broll": "MediaFiles/03_media/02_video",
    "music": "MediaFiles/03_media/03_music",
    "sound_effect": "MediaFiles/03_media/04_sound_effect",
    "logo": OTHER_DIR,
    "lower_third": OTHER_DIR,
    "brand_other": OTHER_DIR,
    "sponsor": OTHER_DIR,
}
SPONSOR = "sponsor/"  # kategori adı: "sponsor/<sponsor adı>" → 05_other/<sponsor adı>
OTHER_FOLDERS = {"05_other", "other", "diger", "diğer", "grafik", "grafikler", "graphics"}

SKIP_DIRS = {"_AutoEdit", "claude assetler", ".git", "__MACOSX"}


def _norm(text):
    """Türkçe karakterleri de yakalayacak şekilde küçük harf + aksan temizliği."""
    text = text.replace("İ", "i").replace("I", "ı").lower()
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in folded if not unicodedata.combining(c)).replace("ı", "i")
    return text + " " + folded


def _has(text, words):
    """Kısa kelimeler (≤3 harf, ör. 'ek', 'l3') sadece tam kelime olarak eşleşir;
    uzunlar ayırıcılar yok sayılarak alt dize olarak aranır ('b-roll' ~ 'broll')."""
    tokens = set(re.split(r"[^0-9a-zçğıöşü]+", text))
    compact = re.sub(r"[^0-9a-zçğıöşü]+", "", text)
    for w in words:
        w = w.lower()
        wc = re.sub(r"[^0-9a-zçğıöşü]+", "", w)
        if w in tokens or wc in tokens:
            return True
        if len(wc) >= 4 and wc in compact:
            return True
    return False


def _folder_key(name):
    return _norm(name).split(" ")[0]


def _sponsor(rel, kw, sponsors):
    """Sponsor dosyasıysa sponsorun adı (alt klasör adı), değilse None.
    1) diskte zaten 05_other/<ad>/ ya da sponsor/<ad>/ altında duruyorsa o klasörün adı,
    2) ayarlardaki sponsor listesinden (organize.sponsors: {ad: [anahtar kelimeler]}) eşleşen,
    3) adında ya da klasöründe 'sponsor' geçiyorsa genel 'sponsor' klasörü."""
    parts = [p for p in re.split(r"[\\/]+", rel) if p][:-1]
    keys = [_folder_key(p) for p in parts]
    generic = kw.get("logo", []) + kw.get("lower_third", []) + kw.get("brand", [])
    for i, k in enumerate(keys[:-1]):
        sub = parts[i + 1]
        if (k in OTHER_FOLDERS or _has(_norm(parts[i]), kw.get("sponsor", []))) and \
                _folder_key(sub) not in OTHER_FOLDERS and not _has(_norm(sub), generic):
            return sub
    text = _norm(os.path.basename(rel)) + " " + _norm(" ".join(parts[-1:]))
    for name, words in (sponsors or {}).items():
        if _has(text, words):
            return name
    if keys and _has(_norm(parts[-1]), kw.get("sponsor", [])):
        return parts[-1] if keys[-1] not in OTHER_FOLDERS else "sponsor"
    if _has(_norm(os.path.basename(rel)), kw.get("sponsor", [])):
        return "sponsor"
    return None


def classify_file(path, keywords, root=None, sponsors=None):
    """Bir dosyanın kategorisini döndürür (None = ilgisiz dosya). Sponsorlar "sponsor/<ad>" döner."""
    ext = os.path.splitext(path)[1].lower()
    rel = os.path.relpath(path, root) if root else path
    text = _norm(rel)
    kw = keywords
    if ext not in VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | TEMPLATE_EXT:
        return None
    name = _sponsor(rel, kw, sponsors)
    if name:
        return SPONSOR + name
    dirs = [_folder_key(p) for p in re.split(r"[\\/]+", rel)[:-1]]
    in_other = any(d in OTHER_FOLDERS for d in dirs)
    in_media = any(d in ("03_media", "02_video") for d in dirs)  # şablonun ek medya klasörü: footage değil

    if ext in TEMPLATE_EXT:
        return "lower_third" if _has(text, kw["lower_third"]) else "brand_other"
    if ext in IMAGE_EXT:
        if _has(text, kw["logo"]):
            return "logo"
        if _has(text, kw["lower_third"]):
            return "lower_third"
        if _has(text, kw["brand"]) or in_other:
            return "brand_other"
        return "image"
    if ext in AUDIO_EXT:
        if _has(text, kw.get("sound_effect", [])):
            return "sound_effect"
        if _has(text, kw["music"]):
            return "music"
        # mp3/m4a/aac genelde müzik, wav/aif genelde kayıt
        if ext in {".mp3", ".m4a", ".aac", ".ogg"}:
            return "music"
        return "raw_audio"
    if ext in VIDEO_EXT:
        if _has(text, kw["lower_third"]):
            return "lower_third"
        if _has(text, kw["logo"]) or _has(text, kw["brand"]) or in_other:
            return "brand_other"
        if _has(text, kw["broll"]) or in_media:
            return "broll"
        return "raw_video"
    return None


def dir_for(cat):
    """Kategorinin diskteki klasörü (root'a göre)."""
    if cat.startswith(SPONSOR):
        return os.path.join(CATEGORY_DIRS["sponsor"], cat[len(SPONSOR):])
    return CATEGORY_DIRS[cat]


def bin_for(cat, bins):
    """Kategorinin Resolve bin'i (organize.bins); sponsorlar sponsor bin'inin altında kendi adlarıyla."""
    if cat.startswith(SPONSOR):
        return bins.get("sponsor", "03_media/05_other") + "/" + cat[len(SPONSOR):]
    return bins.get(cat, cat)


def scan(root, keywords, sponsors=None):
    """root altındaki tüm medyayı {kategori: [yollar]} olarak döndürür."""
    result = {k: [] for k in CATEGORY_DIRS if k != "sponsor"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            cat = classify_file(full, keywords, root, sponsors)
            if cat:
                result.setdefault(cat, []).append(full)
    return result


def _unique_dest(dest):
    if not os.path.exists(dest):
        return dest
    base, ext = os.path.splitext(dest)
    i = 2
    while os.path.exists(f"{base}_{i}{ext}"):
        i += 1
    return f"{base}_{i}{ext}"


def organize_on_disk(root, scanned, mode, log=print):
    """Dosyaları root altındaki kategori klasörlerine taşır/kopyalar.

    Geri alma için root/_AutoEdit/organize_manifest_<zaman>.json yazar.
    Yeni yolları {kategori: [yollar]} olarak döndürür.
    """
    if mode == "none":
        return scanned
    manifest = []
    out = {k: [] for k in scanned}
    for cat, paths in scanned.items():
        target_dir = os.path.join(root, dir_for(cat))
        for src in paths:
            if os.path.dirname(os.path.abspath(src)) == os.path.abspath(target_dir):
                out[cat].append(src)  # zaten doğru yerde
                continue
            os.makedirs(target_dir, exist_ok=True)
            dest = _unique_dest(os.path.join(target_dir, os.path.basename(src)))
            if mode == "copy":
                shutil.copy2(src, dest)
            else:
                shutil.move(src, dest)
            manifest.append({"from": src, "to": dest, "mode": mode})
            out[cat].append(dest)
    if manifest:
        work = os.path.join(root, "_AutoEdit")
        os.makedirs(work, exist_ok=True)
        mpath = os.path.join(work, time.strftime("organize_manifest_%Y%m%d_%H%M%S.json"))
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        log(f"{len(manifest)} dosya {mode} edildi. Geri alma listesi: {mpath}")
    return out


def undo_organize(manifest_path, log=print):
    """Bir taşıma işlemini geri alır (kopyalamada kopyaları siler)."""
    with open(manifest_path, encoding="utf-8") as f:
        items = json.load(f)
    for it in reversed(items):
        if not os.path.exists(it["to"]):
            continue
        if it["mode"] == "move":
            os.makedirs(os.path.dirname(it["from"]), exist_ok=True)
            shutil.move(it["to"], it["from"])
        else:
            os.remove(it["to"])
    log(f"{len(items)} işlem geri alındı.")
