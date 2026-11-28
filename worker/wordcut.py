"""Söz dolgusu: "yani, işte, hani, mesela, şey, dolayısıyla…" gibi kelimelerden hangilerinin kurgudan atılacağı.

Kullanıcının elle kurgularında bu kelimeler ne hep atılıyor ne hep tutuluyor ("işte"/"hani" %50-60, "yani" %30,
"mesela"/"dolayısıyla" %5-25) ve konum ya da duraklama kararı açıklamıyor: anlama bağlı ("mesela" bir örneği
başlatıyorsa kalır, boşluk dolduruyorsa gider; "böyle" "bu şekilde" ise kalır). Bu yüzden Claude'a transkript,
kelimeleri numaralı işaretlenmiş olarak verilir ve elle kurgulardan atılan / tutulan örnekler gösterilir.
Örnekler worker/word_examples.json'da (tests/eval_kelime.py --ornekler üretir).
"""
import json
import os
import re

from llm import ask_json

EXAMPLES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "word_examples.json")
MARKERS = {"yani", "işte", "hani", "mesela", "şey", "dolayısıyla", "aslında", "böyle", "şimdi", "zaten", "tabii",
           "açıkçası", "falan", "filan", "yine", "ya", "eee", "ee", "yanii", "şöyle", "bayağı", "resmen", "işde"}

PROMPT = """Bir Türkçe sohbet / anlatım videosunun transkripti aşağıda. Kaba kurgu yapan bir editörsün. Metinde
bazı söz dolgusu adayları ⟦N:kelime⟧ biçiminde numaralı işaretli. Görevin: editörün hangilerini kurgudan
KESECEĞİNİ seçmek. Kelime kesilince cümle yine akıcı ve anlamı aynı kalmalı.

Kullanıcının elle kurgularından çıkan eğilim:
- Kesilir: anlama bir şey katmayan, konuşmacının düşünürken boşluk doldurduğu kullanımlar ("işte", "hani",
  "yani", "şey", "böyle" cümle içinde boşluk dolduruyorsa; cümle başında konuya giriş için söylenen "şimdi",
  "yani", "işte"; art arda dolgular "yani işte", "hani böyle").
- Tutulur: anlam taşıyan kullanımlar — "yani" bir açıklama/sonuç bağlıyorsa ("yani demek istediğim…"),
  "mesela" bir örnek başlatıyorsa, "dolayısıyla" gerçek bir sonuç bağlıyorsa, "böyle"/"şöyle" "bu şekilde"
  anlamındaysa, "şey" bir nesnenin yerini tutuyorsa ("o şeyi aldı"), "zaten"/"aslında" vurgu ya da karşıtlık
  kuruyorsa, soru ve espri ritminin parçasıysa. Emin değilsen tutmayı seç: gereksiz kesim, eksik kesimden kötü.
- Aynı cümlede birkaç dolgu varsa genelde biri kalır, öbürleri gider.

Elle kurgulardan örnekler (⟦…⟧ incelenen kelime):
{examples}

SADECE kesilecek olanları şu biçimde geçerli bir JSON dizisi olarak döndür, başka metin yazma:
[{{"id": 12, "c": 85}}]
("c": 0-100, editörün bu kelimeyi keseceğinden ne kadar eminsin.)

TRANSKRİPT:
{transcript}
"""


def norm(w):
    return re.sub(r"[^\wçğıöşü]", "", w.strip().replace("İ", "i").replace("I", "ı").lower())


def load_examples():
    if os.path.exists(EXAMPLES_FILE):
        with open(EXAMPLES_FILE, encoding="utf-8") as f:
            return json.load(f)
    return []


def examples_text(examples):
    return "\n".join(f"{'KESİLDİ ' if e['cut'] else 'TUTULDU '} {e['text']}" for e in examples) or "(örnek yok)"


def tagged_lines(words, segments):
    """Segment başına satır; aday kelimeler ⟦id:kelime⟧. Dönüş: (satırlar, id → kelime indeksi)."""
    lines, ids, wi = [], {}, 0
    for s in segments:
        toks = []
        while wi < len(words) and words[wi]["start"] < s["end"] + 0.05:
            w = words[wi]
            if norm(w["word"]) in MARKERS:
                k = len(ids) + 1
                ids[k] = wi
                toks.append(f"⟦{k}:{w['word'].strip()}⟧")
            else:
                toks.append(w["word"].strip())
            wi += 1
        if toks:
            lines.append(" ".join(toks))
    return lines, ids


def _chunks(lines, max_chars):
    cur, n = [], 0
    for ln in lines:
        if cur and n + len(ln) > max_chars:
            yield cur
            cur, n = [], 0
        cur.append(ln)
        n += len(ln) + 1
    if cur:
        yield cur


def find(words, segments, cfg, log=print, examples=None):
    """Dönüş: [{"i": kelime indeksi (start'a göre sıralı listede), "word", "confidence"}]."""
    wc = cfg.get("word_cut", {})
    words = sorted(words, key=lambda w: w["start"])
    lines, ids = tagged_lines(words, segments)
    if not ids:
        return []
    ex = load_examples() if examples is None else examples
    ex = ex[:int(wc.get("max_examples", 60))]
    parts = [p for p in _chunks(lines, int(wc.get("chunk_chars", 40000))) if any("⟦" in ln for ln in p)]
    log(f"Söz dolgusu Claude ile seçiliyor: {len(ids)} aday kelime, {len(parts)} parça, {len(ex)} örnek")
    out = {}
    for n, part in enumerate(parts, 1):
        items = ask_json(PROMPT.format(examples=examples_text(ex), transcript="\n".join(part)), cfg,
                         max_tokens=int(wc.get("max_tokens", 8000)), section="word_cut")
        for it in items:
            try:
                k, c = int(it["id"]), float(it.get("c", 70))
            except (KeyError, ValueError, TypeError):
                continue
            if k in ids:
                out[k] = max(out.get(k, 0), c)
        log(f"  parça {n}/{len(parts)}: {len(out)} kesilecek kelime")
    return [{"i": ids[k], "word": words[ids[k]]["word"].strip(), "confidence": c} for k, c in sorted(out.items())]


def settings(cfg):
    wc = cfg.get("word_cut", {})
    return {"model": wc.get("model") or cfg["concepts"]["model"], "markers": sorted(MARKERS)}
