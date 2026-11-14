"""Çekim düzeni: hangi kamera ve mikrofon hangi konuşmacının, hangi kamera genel plan.

Panelin "Çekim düzeni" sayfasında doldurulur, <proje>/_AutoEdit/state.json'a "layout" olarak yazılır;
2. adım (senkron) ve 3. adım (montaj) buna göre çalışır. Dosyalar tam yol yerine adlarıyla saklanır,
çünkü 1. adım (klasörleme) onları diskte taşıyabilir. Sadece stdlib.

    {"cameras": 4, "mics": 3,
     "speakers": [{"name": "omer", "video": "omer.mov", "audio": "omer.wav"}, ...],
     "wide": ["genis.MOV"]}

Montaj düzeni (konuşmacı sayısı N, genel plan kamerası varsa):
    V1 genel plan (açık) · V2..V(N+1) konuşmacı kameraları (kapalı)
    A1..AN konuşmacı mikrofonları · ardından genel plan ve konuşmacı kameralarının kendi sesleri (kapalı)
"""
import os
import re
import unicodedata

NONE = "(yok)"


def key(name):
    """Dosya adından eşleştirme anahtarı: uzantısız, küçük harf, Türkçe harfler sadeleşmiş, harf/rakam."""
    stem = os.path.splitext(os.path.basename(name))[0].replace("ı", "i").replace("İ", "i")
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", stem)


def auto(videos, audios, n_cams, n_mics):
    """Adı aynı olan video ve sesi aynı konuşmacıya koyarak düzen önerir. videos/audios: dosya adları.
    Konuşmacı satırı sayısı mikrofon sayısıdır; konuşmacıya düşmeyen kameralar genel plan sayılır."""
    videos, audios = sorted(videos, key=str.lower), sorted(audios, key=str.lower)
    by_key = {}
    for v in videos:
        by_key.setdefault(key(v), v)
    matched = [(a, by_key[key(a)]) for a in audios if key(a) in by_key]
    rest_a = [a for a in audios if a not in {m[0] for m in matched}]
    speakers = []
    for a, v in matched[:n_mics]:
        speakers.append({"name": os.path.splitext(a)[0], "video": v, "audio": a})
    for a in rest_a[:max(0, n_mics - len(speakers))]:
        speakers.append({"name": os.path.splitext(a)[0], "video": None, "audio": a})
    while len(speakers) < n_mics:
        speakers.append({"name": f"Konuşmacı {len(speakers) + 1}", "video": None, "audio": None})
    used = {s["video"] for s in speakers if s["video"]}
    wide = [v for v in videos if v not in used][:max(0, n_cams - len(used))]
    return {"cameras": n_cams, "mics": n_mics, "speakers": speakers, "wide": wide}


def problems(lay):
    """Kaydetmeden önce gösterilecek uyarılar (boşsa sorun yok)."""
    out = []
    names = [s["video"] for s in lay["speakers"] if s.get("video")] + list(lay.get("wide", []))
    if len(names) != len(set(names)):
        out.append("Aynı video birden fazla satırda seçilmiş")
    auds = [s["audio"] for s in lay["speakers"] if s.get("audio")]
    if len(auds) != len(set(auds)):
        out.append("Aynı ses dosyası birden fazla konuşmacıya seçilmiş")
    if not auds:
        out.append("Hiç mikrofon seçilmemiş")
    return out


def resolve(lay, paths):
    """Dosya adlarını verilen tam yollara çevirir. Dönüş: (düzen, bulunamayan adlar).
    Aynı adlı iki dosya varsa ilk bulunan alınır."""
    by_name = {}
    for p in paths:
        by_name.setdefault(os.path.basename(p), p)
    missing = []

    def get(name):
        if not name:
            return None
        if name not in by_name:
            missing.append(name)
            return None
        return by_name[name]
    speakers = [dict(s, video=get(s.get("video")), audio=get(s.get("audio"))) for s in lay["speakers"]]
    wide = [p for p in (get(n) for n in lay.get("wide", [])) if p]
    return {"speakers": speakers, "wide": wide}, missing


def tracks(res):
    """Çözülmüş düzenden kanal planı: {"video": {yol: kanal}, "mic": {...}, "cam_audio": {...},
    "names": {("video"|"audio", kanal): ad}, "n_video", "n_audio", "subtypes"}."""
    video, mic, cam_audio, names = {}, {}, {}, {}
    vt = 1
    if res["wide"]:
        for p in res["wide"]:
            video[p] = 1
        names[("video", 1)] = "Genel plan"
        vt = 2
    for s in res["speakers"]:
        if s["video"]:
            video[s["video"]] = vt
            names[("video", vt)] = s["name"]
            vt += 1
    at = 1
    for s in res["speakers"]:
        if s["audio"]:
            mic[s["audio"]] = at
            names[("audio", at)] = f"{s['name']} mic"
            at += 1
    n_mic = at - 1
    if res["wide"]:
        for p in res["wide"]:
            cam_audio[p] = at
        names[("audio", at)] = "Genel plan kamera sesi"
        at += 1
    for s in res["speakers"]:
        if s["video"]:
            cam_audio[s["video"]] = at
            names[("audio", at)] = f"{s['name']} kamera sesi"
            at += 1
    return {"video": video, "mic": mic, "cam_audio": cam_audio, "names": names,
            "n_video": vt - 1, "n_audio": at - 1, "subtypes": ["mono"] * n_mic + ["stereo"] * (at - 1 - n_mic)}
