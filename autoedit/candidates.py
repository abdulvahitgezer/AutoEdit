"""Kesim adayları: sessizlik, dolgu sesi (ııı/eee), yazıya dökülmemiş ses, tekrarlar ve içerik blokları.

Her aday bir güven puanı (0-100) alır. Eşiğin üstündekiler "güvenli" sayılıp otomatik
onaylanır, altındakiler onay ekranında tek tek kontrol edilir. Sadece stdlib.

Ayarlar kare cinsindendir (timeline fps'ine göre):
  min_silence_frames  bundan kısa sessizliklere dokunulmaz
  head_guard_frames   bir sonraki kelimenin başından önce bırakılan pay (kelime başını yemesin)
  tail_guard_frames   bir önceki kelimenin sonundan sonra bırakılan pay (kelime sonunu yemesin)
  keep_pause_frames   "kısalt" modunda sessizlikten geriye kalan nefes payı
"""
import bisect
import difflib
import math
import re


def _real_words(words):
    return sorted((w for w in words if not w.get("filler")), key=lambda w: w["start"])


def _neighbors(real, starts, t0, t1):
    """t0-t1 aralığından önceki son kelimenin sonu, sonraki ilk kelimenin başı."""
    i = bisect.bisect_left(starts, t0)
    prev_end = max((w["end"] for w in real[max(0, i - 3):i] if w["end"] <= t0 + 0.05), default=None)
    j = bisect.bisect_left(starts, t1 - 0.05)
    next_start = real[j]["start"] if j < len(real) else None
    return prev_end, next_start


def _context(words, t0, t1, label, n=3):
    before = [w["word"].strip() for w in words if w["end"] <= t0 + 0.02][-n:]
    after = [w["word"].strip() for w in words if w["start"] >= t1 - 0.02][:n]
    return f"…{' '.join(before)} [{label}] {' '.join(after)}…"


def _norm(word):
    return re.sub(r"[^\w]", "", word.replace("I", "ı").replace("İ", "i").lower())


def _tokens(words):
    """Whisper'ın ayrı yazdığı ek parçalarını ("İsrail" + "'in") önceki kelimeye katar.
    Dönüş: [(normal_metin, ilk_kelime, son_kelime)]"""
    out = []
    for w in words:
        t = w["word"].strip()
        if out and t[:1] in "'’" and w["start"] - out[-1][2]["end"] < 0.15:
            out[-1] = (out[-1][0] + _norm(t), out[-1][1], w)
        elif _norm(t):
            out.append((_norm(t), w, w))
    return out


def _stretched(w):
    """Whisper tekrarın sesini bir kelimeye yedirdiyse o kelime harf sayısına göre anormal uzun olur."""
    return (w["end"] - w["start"]) > max(0.8, 0.26 * len(_norm(w["word"])))


def _repeat_cands(an, words, real, starts, cfg, fps):
    rc = cfg.get("repeats", {})
    if not rc.get("enabled", True):
        return []
    sc = cfg["speech"]
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    toks = _tokens(words)
    mids = [(t[1]["start"] + t[2]["end"]) / 2 for t in toks]
    out = []

    def toks_in(a, b):
        i, j = bisect.bisect_left(mids, a), bisect.bisect_left(mids, b)
        return [t[0] for t in toks[i:j]]

    # --- akustik: ses kendini kısa aralıkla tekrar ediyor ---
    for r in an.get("repeats", []):
        a, b = r["cut_start"], r["cut_end"]
        first, after = toks_in(a, b), toks_in(b, b + (b - a) + 0.3)
        same = 0
        while same < min(len(first), len(after)) and first[same] == after[same]:
            same += 1
        swallowed = [w["word"].strip() for w in real
                     if w["end"] > r["start"] and w["start"] < r["end"] and _stretched(w)]
        # Yeniden başlamada ilk söyleyiş ikincinin başının kopyasıdır (son kelimesi yarım kalabilir).
        # Ortak başlangıçtan sonra farklı kelimeler geliyorsa paralel cümledir ("X'in A'sı, X'in B'si").
        restart = same >= 2 and same >= len(first) - 1
        parallel = same >= 1 and not restart
        short = r["lag"] <= 2.5
        score = 50 + min(15.0, (r["similarity"] - 0.75) * 60)
        reasons = [f"ses {r['lag']:.1f} sn arayla kendini tekrar ediyor (benzerlik %{r['similarity'] * 100:.0f})"]
        if restart:
            score += 35
            reasons.append(f"cümleye yeniden başlanmış: '{' '.join(first[:same])}'")
        if swallowed:
            score += 25 if short else 20
            reasons.append(f"Whisper tekrarı '{swallowed[0]}' kelimesine yedirmiş")
        if parallel:
            score = min(score, 65) - 10
            reasons.append(f"'{' '.join(first[:same])}' ile başlayıp farklı devam ediyor — paralel cümle olabilir, kontrol edin")
        if not short and not restart:
            score = min(score, 65)
            reasons.append("uzun tekrar — kesmeden önce dinleyin")
        if not same and not swallowed:
            reasons.append("metinde iz yok — kasıtlı tekrar ya da benzer ses olabilir")
        out.append({"kind": "repeat", "start": r["start"], "end": r["end"], "cut_start": a, "cut_end": b,
                    "score": score, "reason": "; ".join(reasons),
                    "context": _context(words, a, b, "tekrar: " + (" ".join(first) or "?")[:60])})

    # --- metin: Whisper tekrarı yazmış ("bu bu", "dedim ki dedim ki") ---
    taken = [(c["cut_start"], c["cut_end"]) for c in out]
    for i in range(len(toks)):
        for n in (4, 3, 2, 1):
            if i + 2 * n > len(toks):
                continue
            a_t, b_t = toks[i:i + n], toks[i + n:i + 2 * n]
            if [t[0] for t in a_t] != [t[0] for t in b_t] or b_t[0][1]["start"] - a_t[-1][2]["end"] > 1.0:
                continue
            if n == 1 and (len(a_t[0][0]) < 2 or a_t[0][1].get("filler")):
                continue
            s0, s1 = a_t[0][1]["start"], b_t[0][1]["start"]
            if any(not (s1 <= x or s0 >= y) for x, y in taken):
                break
            prev_end, _ = _neighbors(real, starts, s0, s0)
            a = max(s0 - 0.02, prev_end + tail) if prev_end is not None else max(0.0, s0 - 0.02)
            b = s1 - head
            if b - a < 1.0 / fps:
                break
            said = " ".join(w["word"].strip() for w in words if s0 <= w["start"] < s1)
            out.append({"kind": "repeat", "start": s0, "end": b_t[-1][2]["end"], "cut_start": a, "cut_end": b,
                        "score": 65 if n >= 2 else 55,  # iki elle kurguda %52: onay ekranında
                        "reason": f"metinde arka arkaya tekrar ({n} kelime)" +
                                  ("" if n >= 2 else " — vurgu için olabilir, kontrol edin"),
                        "context": _context(words, a, b, "tekrar: " + said[:60])})
            taken.append((a, b))
            break
    return out


def _pause_cands(an, words, cfg, fps):
    """Enerji temelli kısa duraklamalar (kelime arası nefes, kısa susma). İki elle kaba kurguda duraklama
    sesin konuşma seviyesinin ~16 dB altına indiği yerden, bir sonraki sesin başlangıcına kadar kesiliyordu
    (bkz. worker/pauses.py)."""
    sc = cfg["speech"]
    if not sc.get("pause_cut", True) or sc.get("mode") == "mark":  # işaretle modunda binlerce marker olmasın
        return []
    tail, head = int(sc.get("pause_tail_frames", 0)), int(sc.get("pause_head_frames", 0))
    min_f = int(sc.get("pause_min_frames", 4))
    out = []
    for s, e in an.get("pauses", []):
        fa = math.ceil(s * fps - 1e-6) + tail
        fb = math.floor(e * fps + 1e-6) - head
        if fb - fa < min_f:
            continue
        a, b = fa / fps + 1e-4, fb / fps - 1e-4  # kare sınırına tam otursun (cut_frames içeri yuvarlar)
        out.append({"kind": "pause", "start": s, "end": e, "cut_start": a, "cut_end": b, "score": 90,
                    "reason": f"kısa duraklama {(e - s) * 1000:.0f} ms",
                    "context": _context(words, s, e, f"duraklama {e - s:.2f} sn")})
    return out


def _retake_cands(an, words, real, starts, cfg, fps):
    """Yeniden çekim: bir cümle birkaç dakika içinde (çoğunlukla düzeltilerek) yeniden söylendiyse öncekini
    aday yap. Elle kaba kurguda benzerliği ≥0,6 olan çiftlerin öncekinin %78'i atılmıştı (genel oran %30)."""
    rc = cfg.get("retakes", {})
    if not rc.get("enabled", True):
        return []
    sim_min, safe_sim = float(rc.get("similarity", 0.6)), float(rc.get("safe_similarity", 0.9))
    window, min_words = float(rc.get("window_sec", 300)), int(rc.get("min_words", 4))
    sc = cfg["speech"]
    head = sc["head_guard_frames"] / fps
    segs = an.get("segments") or []
    toks = [[_norm(t) for t in s["text"].split() if _norm(t)] for s in segs]
    out = []
    for i, s in enumerate(segs):
        if len(toks[i]) < min_words:
            continue
        best, bj = 0.0, None
        for j in range(i + 1, len(segs)):
            if segs[j]["start"] - s["end"] > window:
                break
            if len(toks[j]) < 3:
                continue
            sm = difflib.SequenceMatcher(None, toks[i], toks[j], autojunk=False)
            if sm.find_longest_match(0, len(toks[i]), 0, len(toks[j])).size < 3:
                continue
            cov = sum(bl.size for bl in sm.get_matching_blocks()) / len(toks[i])  # öncekinin ne kadarı sonrakinde var
            if cov > best:
                best, bj = cov, j
        if bj is None or best < sim_min:
            continue
        ws = [w for w in words if s["start"] - 0.05 <= w["start"] < s["end"]]
        if not ws:
            continue
        a = ws[0]["start"] - 0.02
        nxt = [w["start"] for w in words if w["start"] >= ws[-1]["end"] - 0.01]
        b = (nxt[0] - head) if nxt else min(an["duration"], ws[-1]["end"] + 0.1)
        b = min(b, segs[bj]["start"])
        if b - a < 2.0 / fps:
            continue
        gap = segs[bj]["start"] - s["start"]
        score = 75 if best >= safe_sim and gap >= float(rc.get("safe_min_gap_sec", 30)) else 60
        out.append({"kind": "retake", "start": a, "end": b, "cut_start": a, "cut_end": b, "score": score,
                    "reason": f"{segs[bj]['start'] - s['start']:.0f} sn sonra yeniden söylenmiş (benzerlik %{best * 100:.0f}): "
                              f"'{segs[bj]['text'][:60]}'",
                    "context": _context(words, a, b, "ilk söyleyiş: " + s["text"][:60])})
    return out


def _cue_cands(words, real, starts, cfg, fps):
    """İşaret / onay kelimeleri: tek başına cümle olan "Aynen.", "Tamam." (karşı tarafın onayı) ve
    cümle başındaki "Dedim" (yeniden çekim işareti) — elle kaba kurguda hepsi atılmıştı."""
    sc = cfg["speech"]
    if not sc.get("cue_cut", True):
        return []
    back = {_norm(x) for x in sc.get("backchannel_words", ["aynen", "tamam", "evet", "hıhı"])}
    cue = {_norm(x) for x in sc.get("cue_words", ["dedim", "diyelim", "dedik", "deyip"])}
    # iki elle kurguda: tamam %86, dedim/dedik/deyip %100 → güvenli; aynen/evet/diyelim %51-73 → onay ekranında
    sure = {_norm(x) for x in sc.get("cue_safe_words", ["tamam", "dedim", "dedik", "deyip"])}
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    out, i = [], 0
    while i < len(words):
        w = words[i]
        sent_start = i == 0 or words[i - 1]["word"].strip()[-1:] in ".?!"
        n = _norm(w["word"])
        j = i
        if sent_start and n in back:  # "Aynen. Aynen evet." gibi yalnız onay cümlesi
            while j + 1 < len(words) and _norm(words[j + 1]["word"]) in back and words[j]["word"].strip()[-1:] not in ".?!":
                j += 1
            alone = words[j]["word"].strip()[-1:] in ".?!"
            kind_reason = "tek başına onay cümlesi" if alone else None
        elif sent_start and n in cue:
            kind_reason = "yeniden çekim işareti (cümle başında)"
        else:
            kind_reason = None
        if kind_reason:
            s0, s1 = w["start"], words[j]["end"]
            prev_end, _ = _neighbors(real, starts, s0, s0)
            a = max(s0 - 0.02, prev_end + tail) if prev_end is not None and prev_end < s0 else max(0.0, s0 - 0.02)
            b = (words[j + 1]["start"] - head) if j + 1 < len(words) else s1 + 0.05
            b = max(b, s1)
            said = " ".join(x["word"].strip() for x in words[i:j + 1])
            out.append({"kind": "cue", "start": s0, "end": s1, "cut_start": a, "cut_end": b,
                        "score": 85 if _norm(w["word"]) in sure else 60,
                        "reason": f"{kind_reason}: '{said}'", "context": _context(words, s0, s1, said)})
        i = j + 1
    return out


CONTENT_TYPES = {"cekim_arasi": "çekim arası konuşma", "yeniden_cekim": "yeniden çekim", "editoryal": "editoryal kısaltma"}


def _content_cands(an, words, real, starts, cfg, fps):
    """Claude'un bulduğu 5 sn+ içerik blokları (worker/content.py): çekim arası konuşma, uzun yeniden çekim,
    editoryal kısaltma. Varsayılan olarak hepsi onay ekranında kontrol edilir (content_cut.auto_cut)."""
    cc = cfg.get("content_cut", {})
    if not cc.get("enabled", True):
        return []
    sc = cfg["speech"]
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    min_sec = float(cc.get("min_sec", 5.0))
    dur = an["duration"]
    out = []
    for blk in an.get("content_blocks") or []:
        s0, s1 = float(blk["start"]), float(blk["end"])
        ws = [w for w in words if s0 - 0.05 <= w["start"] < s1]
        if ws:
            s0, s1 = ws[0]["start"], max(w["end"] for w in ws)
        prev_end, next_start = _neighbors(real, starts, s0, s1)
        a = 0.0 if s0 <= 0.5 else (max(s0 - 0.02, prev_end + tail) if prev_end is not None and prev_end < s0 else s0 - 0.02)
        b = dur if s1 >= dur - 0.5 else ((next_start - head) if next_start is not None and next_start > s1 else s1 + 0.05)
        b = max(b, s1) if b < dur else dur
        if b - a < min_sec - 0.5:
            continue
        kind = CONTENT_TYPES.get(blk.get("type"), blk.get("type") or "içerik")
        said = " ".join(w["word"].strip() for w in ws[:8])
        out.append({"kind": "content", "start": s0, "end": s1, "cut_start": max(0.0, a), "cut_end": b,
                    "score": float(blk.get("confidence", 50)),
                    "reason": f"{kind}, {b - a:.0f} sn: {blk.get('reason', '')}".rstrip(": "),
                    "context": _context(words, a, b, f"{b - a:.0f} sn: {said[:60]}…")})
    return out


def build(an, cfg, fps):
    sc = cfg["speech"]
    mode = sc.get("mode", "cut")
    f = 1.0 / fps
    min_sil = sc["min_silence_frames"] * f
    head, tail = sc["head_guard_frames"] * f, sc["tail_guard_frames"] * f
    keep_pause = sc["keep_pause_frames"] * f
    safe_thr = sc.get("safe_score", 70)
    dur = an["duration"]
    words = sorted(an["words"], key=lambda w: w["start"])
    real = _real_words(words)
    starts = [w["start"] for w in real]
    cands = []

    # --- sessizlikler ---
    for s, e, depth in an["silences"]:
        if e - s < min_sil:
            continue
        lead, trail = (0.0 if s <= 0.05 else None), (dur if e >= dur - 0.05 else None)
        if mode == "shorten":
            a = s + max(tail, keep_pause / 2)
            b = e - max(head, keep_pause / 2)
        else:
            a, b = s + tail, e - head
        a = 0.0 if lead is not None else a
        b = dur if trail is not None else b
        if b - a < f:
            continue
        # konuşmanın 22 dB+ altı net sessizlik; 10-15 dB altı kısık konuşma / cümle sonu olabilir
        score = 100 - max(0.0, 22 - depth) * 5
        reasons = []
        if depth < 22:
            reasons.append(f"konuşmanın sadece {depth:.0f} dB altında — kısık konuşma olabilir")
        if e - s > 8:
            score -= 10
            reasons.append("çok uzun, bilinçli bir duraklama olabilir")
        cands.append({"kind": "silence", "start": s, "end": e, "cut_start": a, "cut_end": b,
                      "score": score, "reason": "; ".join(reasons) or "temiz sessizlik",
                      "context": _context(words, s, e, f"sessizlik {e - s:.1f} sn")})

    # --- dolgu sesleri (ııı/eee) ---
    for w in words:
        if not w.get("filler"):
            continue
        s, e = w["start"], w["end"]
        prev_end, next_start = _neighbors(real, starts, s, e)
        gap_b = s - prev_end if prev_end is not None else 9.0
        gap_a = next_start - e if next_start is not None else 9.0
        prob = float(w.get("prob", 0.7) or 0.7)
        score = 55 + 40 * min(1.0, prob)
        reasons = []
        joined = gap_b < tail or gap_a < head
        if joined:
            score -= 45
            reasons.append("kelimeye yapışık — kesince kelime kırpılabilir")
        if e - s < 0.12:
            score -= 20
            reasons.append("çok kısa")
        if prob < 0.4:
            reasons.append(f"Whisper emin değil (%{prob * 100:.0f})")
        a = max(s - 0.02, prev_end + tail) if prev_end is not None else max(0.0, s - 0.02)
        b = min(e + 0.02, next_start - head) if next_start is not None else min(dur, e + 0.02)
        if joined:  # yapışıkta payları koruyamıyoruz: sadece dolgunun kendisi
            a = max(s, prev_end) if prev_end is not None else s
            b = min(e, next_start) if next_start is not None else e
        if b - a < f:
            continue
        cands.append({"kind": "filler", "start": s, "end": e, "cut_start": a, "cut_end": b,
                      "score": score, "reason": "; ".join(reasons) or f"net dolgu sesi (%{prob * 100:.0f})",
                      "context": _context(words, s, e, w["word"].strip())})

    # --- ses var ama yazı yok ---
    for s, e, level in an.get("untranscribed", []):
        prev_end, next_start = _neighbors(real, starts, s, e)
        a = max(s, prev_end + tail) if prev_end is not None else s
        b = min(e, next_start - head) if next_start is not None else e
        if b - a < 2 * f:
            continue
        cands.append({"kind": "unknown", "start": s, "end": e, "cut_start": a, "cut_end": b,
                      "score": 35, "reason": f"ses var ama Whisper yazmamış (+{level:.0f} dB): yutulmuş ııı, nefes ya da kelime",
                      "context": _context(words, s, e, "?")})

    cands += _repeat_cands(an, words, real, starts, cfg, fps)
    cands += _pause_cands(an, words, cfg, fps)
    cands += _retake_cands(an, words, real, starts, cfg, fps)
    cands += _cue_cands(words, real, starts, cfg, fps)
    cands += _content_cands(an, words, real, starts, cfg, fps)
    cands += word_cands(words, an.get("word_cuts") or [], cfg, fps, dur)
    cands += language_cands(an, words, cfg, fps)

    cands.sort(key=lambda c: c["start"])
    for i, c in enumerate(cands):
        c["id"] = i
        c["score"] = int(max(0, min(100, round(c["score"]))))
        thr = {"repeat": cfg.get("repeats", {}).get("safe_score", 70),
               "silence": sc.get("silence_safe_score", 40),
               "language": 90}.get(c["kind"], safe_thr)  # dil tanıma %80+ eminse otomatik
        c["safe"] = c["score"] >= thr
        if c["kind"] == "word":  # söz dolgusu: Claude çok eminse otomatik, değilse onay ekranında
            wc = cfg.get("word_cut", {})
            c["safe"] = bool(wc.get("auto_cut", False)) and c["score"] >= wc.get("safe_score", 70)
        if c["kind"] == "content":  # Claude'un önerisi: ayarda açılmadıkça otomatik kesilmez
            cc = cfg.get("content_cut", {})
            c["safe"] = bool(cc.get("auto_cut", False)) and c["score"] >= cc.get("safe_score", 90)
        if mode == "mark":
            c["approved"] = False
        elif c["kind"] == "unknown":
            c["approved"] = bool(sc.get("cut_untranscribed"))
        else:
            c["approved"] = c["safe"]
    return cands


LANG_NAMES = {"tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca", "es": "İspanyolca",
              "ar": "Arapça", "ru": "Rusça", "pt": "Portekizce", "it": "İtalyanca"}


def language_cands(an, words, cfg, fps):
    """Kaydın dili dışında konuşulan bölümler (analizdeki segment "lang" alanı, speech.detect_language).
    Ardışık başka dildeki bölümler tek aday olur; kesim önceki kelimenin sonundan (son pay) sonraki
    kelimenin başına (baş pay) kadar. Güven, bölümlerin süreyle ağırlıklı tanıma olasılığı: uzun bir sohbetteki
    tek bir belirsiz kısa bölüm bütün sohbeti onaya düşürmesin. %80+ ise güvenli (otomatik kesilir)."""
    sc = cfg["speech"]
    target = (sc.get("language") or "auto").lower()
    if target == "auto" or not sc.get("cut_other_language", True):
        return []
    segs = an.get("segments") or []
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    min_p = float(sc.get("other_language_min_prob", 0.6))
    groups = []
    for s in segs:
        other = s.get("lang") not in (None, target) and s.get("lang_p", 0) >= min_p
        d = max(0.05, s["end"] - s["start"])
        if other and groups and groups[-1]["open"]:
            g = groups[-1]
            g["end"], g["n"], g["w"], g["pw"] = s["end"], g["n"] + 1, g["w"] + d, g["pw"] + d * s["lang_p"]
            g["langs"].add(s["lang"])
        elif other:
            groups.append({"start": s["start"], "end": s["end"], "n": 1, "w": d, "pw": d * s["lang_p"],
                           "langs": {s["lang"]}, "open": True})
        elif groups:
            groups[-1]["open"] = False
    starts = [w["start"] for w in words]
    dur = an["duration"]
    out = []
    for g in groups:
        g["p"] = g["pw"] / g["w"]
        i = bisect.bisect_left(starts, g["start"] - 0.05)            # bölümün ilk kelimesi
        j = bisect.bisect_right(starts, g["end"] - 0.05)             # bölümden sonraki ilk kelime
        prev, nxt = (words[i - 1] if i > 0 else None), (words[j] if j < len(words) else None)
        a = min(g["start"], prev["end"] + tail) if prev else 0.0          # aradaki duraklama da gitsin
        b = max(nxt["start"] - head, min(g["end"], nxt["start"])) if nxt else dur
        if b - a < 1.0 / fps:
            continue
        names = ", ".join(LANG_NAMES.get(x, x) for x in sorted(g["langs"]))
        out.append({"kind": "language", "start": g["start"], "end": g["end"], "cut_start": a, "cut_end": b,
                    "score": 95 if g["p"] >= 0.8 else 75,
                    "reason": f"{names} konuşma, kaydın dili {LANG_NAMES.get(target, target)} "
                              f"({g['n']} bölüm, dil tanıma %{g['p'] * 100:.0f})",
                    "context": _context(words, g["start"], g["end"], f"{names} konuşma {g['end'] - g['start']:.0f} sn")})
    return out


def word_spans(words, idx, cfg, fps, dur):
    """Silinecek kelime indekslerini (start'a göre sıralı listede) ardışık gruplara ayırıp kesim aralığına
    çevirir: kelime(ler) ve ardındaki duraklama kesilir, önceki kelimenin sonuna ve sonrakinin başına koruma
    payı kalır. Dönüş: [(i, j, kesim başı sn, kesim sonu sn)]. Metin kurgu ve söz dolgusu ortak kullanır."""
    sc = cfg["speech"]
    head, tail = sc["head_guard_frames"] / fps, sc["tail_guard_frames"] / fps
    runs = []
    for i in sorted(set(idx)):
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
        if b - a >= 1.0 / fps:
            out.append((i, j, a, b))
    return out


def word_cands(words, picks, cfg, fps, dur):
    """Claude'un seçtiği söz dolgularını (analizdeki "word_cuts": [{"i", "word", "confidence"}]) kesim adayına
    çevirir. Yan yana seçilenler tek aday olur, güveni en düşüğünkü."""
    if not picks or not cfg.get("word_cut", {}).get("enabled", True):
        return []
    conf = {int(p["i"]): float(p.get("confidence", 70)) for p in picks if 0 <= int(p["i"]) < len(words)}
    out = []
    for i, j, a, b in word_spans(words, conf, cfg, fps, dur):
        said = " ".join(w["word"].strip() for w in words[i:j + 1])
        before = " ".join(w["word"].strip() for w in words[max(0, i - 4):i])
        after = " ".join(w["word"].strip() for w in words[j + 1:j + 5])
        out.append({"kind": "word", "start": words[i]["start"], "end": words[j]["end"], "cut_start": a, "cut_end": b,
                    "score": min(conf[k] for k in range(i, j + 1)),
                    "reason": f"söz dolgusu: \"{said}\" (Claude, elle kurgu örnekleriyle)",
                    "context": f"…{before} [{said}] {after}…"})
    return out


def cut_frames(cands, fps, total_frames):
    """Onaylı adayları kare ızgarasına oturtup birleştirir: [(başlangıç, bitiş)] kare."""
    regions = []
    for c in cands:
        if not c.get("approved"):
            continue
        a = max(0, math.ceil(c["cut_start"] * fps - 1e-6))   # pay korunsun: içeri yuvarla
        b = min(total_frames, math.floor(c["cut_end"] * fps + 1e-6))
        if b > a:
            regions.append([a, b])
    regions.sort()
    merged = []
    for a, b in regions:
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [tuple(r) for r in merged]


def keep_frames(cuts, total_frames, min_keep=3):
    keeps, cur = [], 0
    for a, b in cuts:
        if a > cur:
            keeps.append((cur, a))
        cur = max(cur, b)
    if cur < total_frames:
        keeps.append((cur, total_frames))
    return [(a, b) for a, b in keeps if b - a >= min_keep]


# Cümle sonu payı: elle kurgularda noktalamayla biten kelimeden sonraki kesim, kelimenin son harfine göre
# AutoEdit'ten birkaç kare geç başlıyor (liderler-lula: ötümsüz/ötümlü +2, r ve m-n-ünlü +1).
# Sınıf → kare config'te speech.sentence_end_pads; tests/eval_kenar.py elle kurgulardan öğrenir.
_ONES = ["sıfır", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]


def last_letter(word):
    w = re.sub(r"[^\w]", "", word.strip().replace("İ", "i").replace("I", "ı").lower())
    if not w:
        return ""
    if w[-1].isdigit():  # sayı okunuşunun son harfi
        d = re.search(r"\d+$", w).group()
        if d.endswith("000"):
            return "n"
        if d.endswith("00"):
            return "z"
        if d[-1] != "0":
            return _ONES[int(d[-1])][-1]
        return _TENS[int(d[-2])][-1] if len(d) >= 2 else "r"
    return w[-1]


def end_class(word):
    """Kelimenin sonundaki kesim sınıfı; noktalamayla bitmiyorsa None."""
    if not re.search(r"[.!?…]['\"”’)]*$", word.strip()):
        return None
    c = last_letter(word)
    if c == "r":
        return "r"
    if c in "pçtkşsfh":
        return "ötümsüz"
    if c in "bcdgzvj":
        return "ötümlü"
    return "m-n-ünlü" if c in "mnaeıi" else "diğer"


def pad_sentence_ends(keeps, words, fps, pads):
    """Noktalamayla biten kelimede biten korunan parçanın sonunu sınıf payı kadar uzatır (sonraki parçaya
    taşmadan). keeps: [(a, b)] kare. Dönüş: (yeni keeps, uzatılan sayısı)."""
    if not pads or not keeps:
        return keeps, 0
    starts = [w["start"] for w in words]
    out, n = [], 0
    for i, (a, b) in enumerate(keeps):
        nxt = keeps[i + 1][0] if i + 1 < len(keeps) else None
        if nxt is not None and nxt > b:
            j = bisect.bisect_left(starts, b / fps - 0.1) - 1  # kenardan önce başlayan son kelime
            cls = end_class(words[j]["word"]) if j >= 0 and words[j]["end"] > b / fps - 0.5 else None
            pad = int(pads.get(cls, 0)) if cls else 0
            if pad > 0:
                b = min(b + pad, nxt)
                n += 1
        if out and a <= out[-1][1]:  # uzatma kesimi kapattı: birleştir
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out, n


def snap_keeps(keeps, edges, snap=3, min_keep=3):
    """Korunan parçaların sınırlarını kaynak timeline'daki mevcut kesim noktalarına yapıştırır.
    Kaynak daha önce kesilmiş bir timeline ise yeni kesim, eski kesim noktasının 1-2 kare yanında
    başlayıp bitebilir ve komşu klipten tek karelik bir kırpıntı kalır. Sınır bir kesim noktasına
    snap kare ya da daha yakınsa o noktaya taşınır (kırpıntı kesilir)."""
    edges = sorted(set(edges))
    out = []
    for a, b in keeps:
        i = bisect.bisect_right(edges, a)  # a'dan sonraki ilk kesim noktası
        if i < len(edges) and edges[i] - a <= snap and edges[i] < b:
            a = edges[i]
        j = bisect.bisect_left(edges, b) - 1  # b'den önceki son kesim noktası
        if j >= 0 and b - edges[j] <= snap and edges[j] > a:
            b = edges[j]
        if b - a >= min_keep:
            out.append((a, b))
    return out


def summary(cands, fps, total_frames):
    cuts = cut_frames(cands, fps, total_frames)
    removed = sum(b - a for a, b in cuts)
    return {"pieces": len(cuts), "removed_sec": removed / fps,
            "before_sec": total_frames / fps, "after_sec": (total_frames - removed) / fps,
            "approved": sum(1 for c in cands if c.get("approved")),
            "safe": sum(1 for c in cands if c["safe"]), "review": sum(1 for c in cands if not c["safe"]),
            "total": len(cands)}
