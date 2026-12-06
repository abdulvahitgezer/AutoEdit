"""Transkripsiyon (Whisper, kelime zamanlı) + sessizlik + ııı/eee tespiti."""
import platform
import re
import types

import numpy as np

from common import frame_db, load_mono, progress

# Whisper'ı dolgu seslerini de yazmaya teşvik eden başlangıç metni (kaydın diline göre)
PROMPTS = {"tr": "Iıı, eee, şimdi... hmm, bu videoda ıı size şunu anlatacağım. Eee yani, ımm, aslında konu şu.",
           "en": "Um, uh, so... hmm, in this video I'm, uh, going to tell you about this. Er, I mean, um, basically."}
LANG_NAMES = {"tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca", "es": "İspanyolca",
              "ar": "Arapça", "ru": "Rusça", "pt": "Portekizce", "it": "İtalyanca"}

FILLER_RE = re.compile(r"^(ı+|ee+h?|eh|h+[ıiu]?m+|mm+|aa+h?|ı+m+|ı+h+ı+|öh+|ee+m+|u+m+|u+h+|e+r+m+)$")


def _norm_word(w):
    w = w.replace("İ", "i").replace("I", "ı").lower()
    return re.sub(r"[^\wçğıöşü]", "", w)


def is_filler(word, cfg):
    n = _norm_word(word)
    if not n:
        return False
    sc = cfg["speech"]
    if n in {_norm_word(x) for x in sc["filler_words"]} or FILLER_RE.match(n):
        return True
    if sc.get("remove_soft_fillers") and n in {_norm_word(x) for x in sc["soft_filler_words"]}:
        return True
    return False


class _Bar:
    """mlx_whisper'ın tqdm çubuğunun yerine geçer: işlenen kare oranını report'a iletir."""

    def __init__(self, report, total=None, **_kw):
        self.report, self.total, self.n = report, total or 1, 0

    def update(self, n):
        self.n += n
        self.report(self.n / self.total)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _lang(sc):
    """Whisper'a verilecek dil (None = Whisper kaydın başından kendisi bulur)."""
    lang = (sc.get("language") or "auto").strip().lower()
    return None if lang == "auto" else lang


def _repo(sc):
    return {"large-v3": "mlx-community/whisper-large-v3-mlx",
            "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
            "medium": "mlx-community/whisper-medium-mlx",
            "small": "mlx-community/whisper-small-mlx"}.get(sc["whisper_model"], sc["whisper_model"])


def _mt():
    """mlx_whisper.transcribe modülü (paket aynı adlı fonksiyonu dışa verdiği için `import ... as` fonksiyonu getirir)."""
    import importlib
    return importlib.import_module("mlx_whisper.transcribe")


def _transcribe_mlx(path, sc, report=None):
    import mlx_whisper
    mt = _mt()
    if report:  # gerçek ilerleme: kütüphanenin kare sayacını yakala (modül içi tqdm'i değiştir)
        mt.tqdm = types.SimpleNamespace(tqdm=lambda **kw: _Bar(report, **kw))
    res = mlx_whisper.transcribe(path, path_or_hf_repo=_repo(sc), language=_lang(sc),
                                 word_timestamps=True, initial_prompt=PROMPTS.get(_lang(sc)),
                                 condition_on_previous_text=False, verbose=False if report else None)
    words, segs = [], []
    for s in res["segments"]:
        segs.append({"start": s["start"], "end": s["end"], "text": s["text"].strip()})
        for w in s.get("words", []):
            words.append({"word": w["word"], "start": w["start"], "end": w["end"],
                          "prob": w.get("probability", 1.0)})
    return words, segs


def _transcribe_faster(path, sc, duration=None, report=None):
    from faster_whisper import WhisperModel
    model = WhisperModel(sc["whisper_model"], device="auto", compute_type="int8")
    it, _info = model.transcribe(path, language=_lang(sc), word_timestamps=True,
                                 initial_prompt=PROMPTS.get(_lang(sc)), condition_on_previous_text=False,
                                 vad_filter=False)
    words, segs = [], []
    for s in it:
        if report and duration:
            report(s.end / duration)
        segs.append({"start": s.start, "end": s.end, "text": s.text.strip()})
        for w in s.words or []:
            words.append({"word": w.word, "start": w.start, "end": w.end, "prob": w.probability})
    return words, segs


def transcribe(path, cfg, log=print, duration=None, report=None):
    """report: 0-1 ilerleme geri çağrısı (duration verilirse kullanılır)."""
    sc = cfg["speech"]
    engine = sc.get("engine", "auto")
    if engine == "auto":
        engine = "mlx" if (platform.system() == "Darwin" and platform.machine() == "arm64") else "faster"
    if engine == "mlx":
        try:
            log("Whisper (MLX, Apple Silicon) çalışıyor...")
            return _transcribe_mlx(path, sc, report)
        except ImportError:
            log("mlx-whisper yok, faster-whisper'a geçiliyor")
    log("Whisper (faster-whisper) çalışıyor...")
    return _transcribe_faster(path, sc, duration, report)


def _runs(mask, hop, min_len):
    """Boolean maskedeki ardışık True bölgelerini (başlangıç, bitiş) saniye olarak verir."""
    out, start = [], None
    for i, m in enumerate(np.append(mask, False)):
        if m and start is None:
            start = i
        elif not m and start is not None:
            if (i - start) * hop >= min_len:
                out.append((start * hop, i * hop))
            start = None
    return out


def _subtract(intervals, cuts, min_len):
    out = []
    for s, e in intervals:
        pieces = [(s, e)]
        for cs, ce in cuts:
            nxt = []
            for a, b in pieces:
                if ce <= a or cs >= b:
                    nxt.append((a, b))
                    continue
                if cs > a:
                    nxt.append((a, cs))
                if ce < b:
                    nxt.append((ce, b))
            pieces = nxt
        out += [(a, b) for a, b in pieces if b - a >= min_len]
    return out


def energy_analysis(path, cfg):
    sc = cfg["speech"]
    sr = 16000
    x = load_mono(path, sr, cfg)
    db, hop = frame_db(x, sr)
    noise = float(np.percentile(db, 10))
    speech = float(np.percentile(db, 90))
    thr = max(sc["silence_threshold_db"], noise + 6.0)
    thr = min(thr, speech - 15.0)
    silent = db < thr
    # kısa sessiz delikleri (patlamalı ünsüzler) yut: medyan filtre
    k = 5
    padded = np.pad(silent.astype(np.int8), k // 2, mode="edge")
    silent = np.array([padded[i:i + k].sum() > k // 2 for i in range(len(silent))])
    return {"duration": len(x) / sr, "threshold_db": thr, "noise_db": noise, "speech_db": speech,
            "silent_runs": _runs(silent, hop, 0.2), "voiced_runs": _runs(~silent, hop, 0.1),
            "db": db, "hop": hop}


def _region_db(en, a, b, q):
    i, j = int(a / en["hop"]), max(int(a / en["hop"]) + 1, int(b / en["hop"]))
    seg = en["db"][i:j]
    return float(np.percentile(seg, q)) if len(seg) else -120.0


def detect_languages(path, segs, cfg, log=print):
    """Her Whisper bölümünün dilini ayrıca tanır (Whisper dili kaydın tamamı için sabitler; aradaki başka dilde
    konuşmayı da o dile çevirerek yazar). seg["lang"] = en olası dil, seg["lang_p"] = olasılığı. Kısa bölümler
    (< 1,5 sn) güvenilmez: komşu bölümler aynı dildeyse onların dilini alır. Yalnız mlx-whisper."""
    try:
        import mlx.core as mx
        from mlx_whisper.audio import N_FRAMES, log_mel_spectrogram, pad_or_trim
        mt = _mt()
    except ImportError:
        log("  Dil tanıma atlandı (mlx-whisper yok)")
        return
    sc = cfg["speech"]
    model = mt.ModelHolder.get_model(_repo(sc), mx.float16)
    sr = 16000
    x = load_mono(path, sr, cfg)
    mels = []
    for s in segs:
        a, b = s["start"], s["end"]
        if b - a < 2.0:  # çok kısa bölümü ortasından 2 sn'ye aç
            c = (a + b) / 2
            a, b = max(0.0, c - 1.0), c + 1.0
        seg = x[int(a * sr):int(min(b, a + 30) * sr)]
        mel = log_mel_spectrogram(seg.astype(np.float32), n_mels=model.dims.n_mels)
        mels.append(pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16))
    for i in range(0, len(mels), 16):
        _tok, probs = model.detect_language(mx.stack(mels[i:i + 16]))
        for s, p in zip(segs[i:i + 16], probs):
            lang = max(p, key=p.get)
            s["lang"], s["lang_p"] = lang, round(float(p[lang]), 3)
    for i, s in enumerate(segs):
        if s["end"] - s["start"] < 1.5 and 0 < i < len(segs) - 1 and segs[i - 1].get("lang") == segs[i + 1].get("lang"):
            s["lang"] = segs[i - 1]["lang"]
    counts = {}
    for s in segs:
        counts[s.get("lang")] = counts.get(s.get("lang"), 0) + s["end"] - s["start"]
    log("  Dil tanıma: " + ", ".join(f"{LANG_NAMES.get(k, k)} {v / 60:.1f} dk" for k, v in
                                     sorted(counts.items(), key=lambda kv: -kv[1]) if k))


def analyze(path, cfg, log=print):
    log("Enerji analizi (sessizlik)...")
    progress(0.0)
    en = energy_analysis(path, cfg)
    progress(0.08)
    words, segs = transcribe(path, cfg, log, duration=en["duration"], report=lambda f: progress(0.08 + 0.9 * f))
    if cfg["speech"].get("detect_language", True) and segs:
        detect_languages(path, segs, cfg, log)
    progress(0.98)

    fillers = []
    for w in words:
        w["filler"] = is_filler(w["word"], cfg)
        if w["filler"]:
            fillers.append({"start": w["start"], "end": w["end"], "word": w["word"].strip()})

    real_words = [(w["start"], w["end"]) for w in words if not w["filler"]]
    # Whisper kelimesine denk gelen yerler sessizlik sayılmaz
    silences = _subtract(en["silent_runs"], real_words, 0.2)
        # derinlik = bölgenin (95. yüzdelik) konuşma seviyesinin kaç dB altında kaldığı
    silences = [[a, b, round(en["speech_db"] - _region_db(en, a, b, 95), 1)] for a, b in silences]

    # Ses var ama Whisper bir şey yazmamış: muhtemel yutulmuş ııı/nefes
    # Whisper kelime sınırları ses sınırlarından biraz içeride olur: kelimeleri 80 ms genişlet
    padded = [(w["start"] - 0.08, w["end"] + 0.08) for w in words]
    untranscribed = _subtract(en["voiced_runs"], padded, 0.35)
    untranscribed = [[a, b, round(_region_db(en, a, b, 50) - en["threshold_db"], 1)]
                     for a, b in untranscribed if b - a <= 1.5]

    text = " ".join(s["text"] for s in segs)
    log(f"{len(words)} kelime, {len(fillers)} dolgu sesi, {len(silences)} sessizlik, "
        f"{len(untranscribed)} yazıya dökülmemiş ses bulundu")
    from pauses import detect_file as detect_pauses
    pz = detect_pauses(path, cfg, log)
    return {"duration": en["duration"], "words": words, "segments": segs, "text": text,
            "pauses": pz["pauses"], "pauses_cfg": pz["pauses_cfg"],
            "fillers": fillers, "silences": silences, "untranscribed": untranscribed,
            "levels": {k: en[k] for k in ("threshold_db", "noise_db", "speech_db")}}
