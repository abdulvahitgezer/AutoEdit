"""Metin temelli kesim: transkript metninden silinen kelimeleri bulup kesim adayına çevirir.

Akış: build_text() transkripti her Whisper bölümü bir satır olacak şekilde düz metne çevirir.
Kullanıcı metinden kelime/cümle siler; deleted_indices() düzenlenmiş metni orijinal kelime
listesiyle hizalayıp silinen kelimeleri bulur. Noktalama, büyük/küçük harf ve satır başındaki
[dk:sn] etiketleri karşılaştırmada yok sayılır; küçük yazım düzeltmeleri silme sayılmaz.
Sadece stdlib.
"""
import bisect
import difflib
import json
import os
import re

from .report import fmt_ts

EDIT_FILE = os.path.join("transkript", "metin_kurgu.json")
_TS_RE = re.compile(r"^\[\d+(:\d+){1,2}\]$")
_PUNCT_RE = re.compile(r"[^\w]+", re.UNICODE)


def sorted_words(an):
    return sorted(an["words"], key=lambda w: w["start"])


def _norm(tok):
    tok = tok.replace("I", "ı").replace("İ", "i").lower()
    return _PUNCT_RE.sub("", tok)


def build_text(an):
    """Her bölüm bir satır: '[dk:sn] kelime kelime ...'. Her kelime metinde tek bir parça."""
    words = sorted_words(an)
    segs = an.get("segments") or []
    starts = [s["start"] for s in segs]
    lines, cur, cur_idx = [], [], None
    for w in words:
        idx = max(0, bisect.bisect_right(starts, w["start"] + 1e-6) - 1) if segs else 0
        if idx != cur_idx and cur:
            lines.append(cur)
            cur = []
        cur_idx = idx
        cur.append(w)
    if cur:
        lines.append(cur)
    out = []
    for ws in lines:
        toks = [w["word"].strip().replace(" ", "") for w in ws]
        out.append(f"[{fmt_ts(ws[0]['start'])}] " + " ".join(t for t in toks if t))
    return "\n".join(out)


def _tokens(text):
    return [t for t in text.split() if not _TS_RE.match(t)]


def deleted_indices(an, text):
    """Düzenlenmiş metinde artık bulunmayan kelimelerin sorted_words() içindeki sıraları."""
    words = sorted_words(an)
    orig = [_norm(w["word"].strip()) for w in words]
    edit = [_norm(t) for t in _tokens(text)]
    edit = [t for t in edit if t]
    keep_orig = [i for i, t in enumerate(orig) if t]  # noktalamadan ibaret kelimeler hizalamaya girmez
    a = [orig[i] for i in keep_orig]
    sm = difflib.SequenceMatcher(None, a, edit, autojunk=False)
    deleted = set()
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "delete":
            deleted.update(keep_orig[i1:i2])
        elif op == "replace":  # yazım düzeltmesi mi, silme mi? benzer bir karşılığı varsa tut
            for i in range(i1, i2):
                best = max((difflib.SequenceMatcher(None, a[i], edit[j]).ratio() for j in range(j1, j2)),
                           default=0.0)
                if best < 0.6:
                    deleted.add(keep_orig[i])
    # noktalamadan ibaret kelimeler: iki komşusu da silindiyse onu da sil
    for i, t in enumerate(orig):
        if not t and (i == 0 or i - 1 in deleted) and (i == len(orig) - 1 or i + 1 in deleted):
            deleted.add(i)
    return deleted


def candidates(an, text, cfg, fps):
    """Silinen kelime gruplarını kesim adayına çevirir (candidates.build ile aynı alanlar, id hariç).
    Silinen kısım ile ardından gelen duraklama kesilir; önceki kelimenin sonuna ve sonraki
    kelimenin başına koruma payı bırakılır."""
    words = sorted_words(an)
    deleted = sorted(deleted_indices(an, text))
    sc = cfg["speech"]
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    dur = an["duration"]
    runs = []
    for i in deleted:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    out = []
    for i, j in runs:
        prev = words[i - 1] if i > 0 else None
        nxt = words[j + 1] if j + 1 < len(words) else None
        a = max(words[i]["start"] - 0.02, prev["end"] + tail) if prev else 0.0
        b = nxt["start"] - head if nxt else dur
        b = max(b, min(words[j]["end"], nxt["start"] if nxt else dur))  # kelimenin kendisi mutlaka kesilsin
        if b - a < 1.0 / fps:
            continue
        said = " ".join(w["word"].strip() for w in words[i:j + 1])
        before = " ".join(w["word"].strip() for w in words[max(0, i - 3):i])
        after = " ".join(w["word"].strip() for w in words[j + 1:j + 4])
        out.append({"kind": "text", "start": words[i]["start"], "end": words[j]["end"],
                    "cut_start": a, "cut_end": b, "score": 100,
                    "reason": f"metinden silindi ({j - i + 1} kelime)",
                    "context": f"…{before} [{said[:80]}{'…' if len(said) > 80 else ''}] {after}…"})
    return out


def summary(an, text, cfg, fps):
    """(silinen kelime sayısı, kesilecek süre sn)"""
    n = len(deleted_indices(an, text))
    sec = sum(c["cut_end"] - c["cut_start"] for c in candidates(an, text, cfg, fps))
    return n, sec


def _fingerprint(an):
    return {"n_words": len(an["words"]), "duration": round(an["duration"], 3)}


def save(state_dir, an, text):
    path = os.path.join(state_dir, EDIT_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(dict(_fingerprint(an), text=text), f, ensure_ascii=False, indent=1)
    return path


def load(state_dir, an):
    """Kayıtlı düzenleme bu analize aitse metni, değilse / yoksa None döndürür."""
    path = os.path.join(state_dir, EDIT_FILE)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    fp = _fingerprint(an)
    if data.get("n_words") != fp["n_words"] or abs(data.get("duration", -1) - fp["duration"]) > 0.01:
        return None
    return data.get("text")
