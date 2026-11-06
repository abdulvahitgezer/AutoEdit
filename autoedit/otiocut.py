"""Kaba kurguyu OTIO dosyası olarak üretir.

AppendToTimeline ile her klip eklemesi timeline'daki klip sayısıyla orantılı sürer (ölçüm: 15.700 klip
6 dk; 48.700 klipte Resolve saatlerce çalışıp belleği tüketti). Bunun yerine kaynak timeline Resolve'dan
OTIO olarak dışa aktarılır, her kanaldaki klipler korunan aralıklara göre dilimlenir ve sonuç tek
seferde içe aktarılır. Klip adları, açık/kapalı durumları, kanal adları ve ses kanalı eşlemesi
Resolve'un kendi dosyasından geldiği için aynen korunur. Kareler timeline fps'iyle yazılıdır
(30 fps kamera 25 fps timeline'da kesirli kaynak karesiyle görünür), dönüşümü Resolve yapar.
"""
import copy


def _rt(value, rate):
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": float(value)}


def _range(start, dur, rate):
    return {"OTIO_SCHEMA": "TimeRange.1", "duration": _rt(dur, rate), "start_time": _rt(start, rate)}


def _gap(frames, rate):
    return {"OTIO_SCHEMA": "Gap.1", "metadata": {}, "name": "", "source_range": _range(0, frames, rate),
            "effects": [], "markers": [], "enabled": True}


def _items(track):
    """Kanaldaki klipleri timeline başına göre [başlangıç, bitiş) kareleriyle döndürür."""
    pos, out = 0.0, []
    for ch in track.get("children", []):
        schema = ch.get("OTIO_SCHEMA", "")
        if schema.startswith("Transition"):  # geçişler süre kaplamaz (in/out komşu kliplerden alınır)
            continue
        dur = float(ch["source_range"]["duration"]["value"])
        if schema.startswith("Clip"):
            out.append((pos, pos + dur, ch))
        pos += dur
    return out


def unsupported(otio):
    """Dilimlemenin doğru sonuç vermeyeceği durumları (hız değişimi vb.) açıklama olarak döndürür."""
    for tr in otio["tracks"]["children"]:
        for _, _, clip in _items(tr):
            for fx in clip.get("effects") or []:
                if "TimeEffect" in fx.get("OTIO_SCHEMA", "") or "TimeWarp" in fx.get("OTIO_SCHEMA", ""):
                    return f"'{tr.get('name')}' kanalındaki '{clip.get('name')}' klibinde hız değişimi var"
    return None


def edges(otio):
    """Kaynak timeline'daki klip sınırları (kare), kesim sınırlarını yapıştırmak için."""
    out = []
    for tr in otio["tracks"]["children"]:
        for a, b, _ in _items(tr):
            out += [round(a), round(b)]
    return out


def cut(otio, keeps, name):
    """keeps: timeline başına göre [(a, b)] korunan kare aralıkları (sıralı, çakışmasız).
    Dönen sözlük: yeni OTIO ve kanal başına parça sayısı."""
    rate = float(otio["global_start_time"]["rate"])
    out = copy.deepcopy({k: v for k, v in otio.items() if k != "tracks"})
    out["name"] = name
    stack = {k: copy.deepcopy(v) for k, v in otio["tracks"].items() if k != "children"}
    stack["markers"] = []  # kaynaktaki marker'ların yeri kesimden sonra geçersiz
    stack["children"] = []
    counts = []
    for tr in otio["tracks"]["children"]:
        items = _items(tr)
        new_tr = {k: copy.deepcopy(v) for k, v in tr.items() if k != "children"}
        new_tr["markers"] = []
        children, pos, rec, n, j = [], 0.0, 0, 0, 0
        for ka, kb in keeps:
            while j < len(items) and items[j][1] <= ka:
                j += 1
            k = j
            while k < len(items) and items[k][0] < kb:
                ia, ib, clip = items[k]
                a, b = max(ka, ia), min(kb, ib)
                if b > a:
                    at = rec + (a - ka)
                    if at > pos:
                        children.append(_gap(at - pos, rate))
                    piece = {kk: copy.deepcopy(vv) for kk, vv in clip.items() if kk not in ("markers",)}
                    piece["markers"] = []
                    src0 = float(clip["source_range"]["start_time"]["value"])
                    piece["source_range"] = _range(src0 + (a - ia), b - a, rate)
                    children.append(piece)
                    pos = at + (b - a)
                    n += 1
                k += 1
            rec += kb - ka
        new_tr["children"] = children
        stack["children"].append(new_tr)
        counts.append((tr.get("kind"), tr.get("name"), n))
    out["tracks"] = stack
    return {"otio": out, "counts": counts}


def split(otio, active, name):
    """Ses kanallarındaki klipleri konuşma aralıklarından böler (6. adım).
    active: {ses kanalı no (1'den): [(a, b)] timeline karesi}; konuşma olmayan parçalar kapatılır.
    Diğer kanallar ve timeline marker'ları olduğu gibi kalır."""
    from .micsplit import split as split_clip
    rate = float(otio["global_start_time"]["rate"])
    out = copy.deepcopy(otio)
    out["name"] = name
    counts, audio = [], 0
    for tr in out["tracks"]["children"]:
        kind = tr.get("kind")
        if kind == "Audio":
            audio += 1
        spans = active.get(audio) if kind == "Audio" else None
        if spans is None:
            counts.append((kind, tr.get("name"), len(_items(tr))))
            continue
        children, pos, n = [], 0.0, 0
        for ch in tr.get("children", []):
            schema = ch.get("OTIO_SCHEMA", "")
            if schema.startswith("Transition"):
                continue
            dur = float(ch["source_range"]["duration"]["value"])
            if not schema.startswith("Clip") or not ch.get("enabled", True):
                children.append(ch)
                n += schema.startswith("Clip")
                pos += dur
                continue
            src0 = float(ch["source_range"]["start_time"]["value"])
            for a, b, on in split_clip(pos, pos + dur, spans):
                piece = dict(ch, markers=[], enabled=bool(on),
                             source_range=_range(src0 + (a - pos), b - a, rate))
                children.append(piece)
                n += 1
            pos += dur
        tr["children"] = children
        counts.append((kind, tr.get("name"), n))
    return {"otio": out, "counts": counts}
