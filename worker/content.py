"""Kaba kurguda atılacak içerik bloklarını bulur (Claude API).

Ses ve metin kuralları 5 sn'den uzun blokları bulamıyor: çekim arası konuşmalar (telefon, "sponsorluk
dosyasını at", "bir saat on üç dakika oldu toparlayalım"), "Dedim./Diyelim." ile işaretlenip baştan
söylenen uzun yeniden çekimler, kaydın başı/sonu ve editoryal kısaltmalar. Claude'a satır numaralı
transkript ve kullanıcının elle kurgularından örnekler verilir; atılacak satır aralıkları döner.
"""
import json
import os

from llm import ask_json, fmt_ts

PROMPT_VERSION = 1
EXAMPLES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "content_examples.json")

PROMPT = """Bir Türkçe video (podcast / sohbet / anlatım) çekiminin kesilmemiş, satır numaralı ve zaman damgalı
transkripti aşağıda. Kaba kurgu yapan bir editörsün. Görevin: yayında OLMAMASI gereken, {min_sec:.0f} saniyeden
uzun içerik bloklarını bulmak. Sessizlik, ııı ve tek kelimelik tekrarlar ayrıca kesiliyor; onlarla uğraşma.

Atılan blok türleri:
- "cekim_arasi": kayıt sürerken çekimin dışında konuşulanlar — telefon görüşmesi, teknik konuşma (ses, kamera,
  ışık), "sponsorluk dosyasını at", "şu cümlede bir kopya çekeyim", "hemen bir bakayım", "şunu sorayım mı?",
  süre / plan konuşması ("bir saat oldu, toparlayabiliriz"), kayıt başlamadan önceki ve bittikten sonraki sohbet.
- "yeniden_cekim": aynı cümle / paragraf birkaç kez söylenmiş; en son ve en düzgün söyleyiş kalır, öncekiler
  (yarım kalan, takılan, düzeltilen denemeler ve aradaki "Dedim.", "Diyelim.", "şöyle diyeyim", "tekrar
  deseneme" gibi işaretler) atılır.
- "editoryal": konudan sapan, çok uzayan, tekrarlayan ya da yayına uygun olmayan (özel, kaba, şaka arası)
  bölümler; editörün kısaltmak isteyeceği yerler.

Kurallar:
- Sadece emin olduğun ya da editörün büyük olasılıkla atacağı blokları seç; asıl anlatımı (konunun kendisi,
  sorular ve cevaplar) koru. Yeniden çekimde son söyleyişi asla seçme.
- Her blok ardışık satırlardan oluşur: "first" ilk atılacak satırın numarası, "last" son atılacak satırın
  numarası (dahil). Satır numaraları köşeli parantezin başındaki # sayısıdır.
- Blok en az {min_sec:.0f} saniye sürmeli (first satırın başlangıcından last satırın bitişine).
- "confidence": 0-100, editörün bu bloğu atacağından ne kadar eminsin.
- "reason": editöre gösterilecek kısa Türkçe gerekçe (en fazla 140 karakter).

Kullanıcının daha önce elle yaptığı kaba kurgulardan örnekler (">>" ile başlayan satırlar atılmış,
"  " ile başlayanlar bağlam için korunmuş satırlar):
{examples}

SADECE şu biçimde geçerli bir JSON dizisi döndür, başka metin yazma:
[{{"first": 12, "last": 18, "type": "cekim_arasi", "confidence": 85, "reason": "..."}}]

TRANSKRİPT ({part}):
{transcript}
"""


def numbered_lines(segments, lo=0, hi=None):
    hi = len(segments) if hi is None else hi
    return "\n".join(f"[#{i} {fmt_ts(segments[i]['start'])} {segments[i]['start']:.1f}-{segments[i]['end']:.1f}s] "
                     f"{segments[i]['text'].strip()}" for i in range(lo, hi))


def examples_text(examples, max_chars=900):
    out = []
    for n, ex in enumerate(examples, 1):
        head = f"Örnek {n} — {ex['type']}, {ex['end'] - ex['start']:.0f} sn atıldı" + (f" ({ex['note']})" if ex.get("note") else "")
        lines = [head]
        for t in ex.get("before", []):
            lines.append("   " + t)
        body = ex["removed"]
        if sum(len(t) for t in body) > max_chars:  # uzun blokların başı ve sonu yeter
            keep_h, keep_t, acc = [], [], 0
            for t in body:
                if acc > max_chars * 0.6:
                    break
                keep_h.append(t)
                acc += len(t)
            acc = 0
            for t in reversed(body[len(keep_h):]):
                if acc > max_chars * 0.3:
                    break
                keep_t.insert(0, t)
                acc += len(t)
            body = keep_h + [f"... ({len(ex['removed']) - len(keep_h) - len(keep_t)} satır daha) ..."] + keep_t
        lines += [">> " + t for t in body]
        for t in ex.get("after", []):
            lines.append("   " + t)
        out.append("\n".join(lines))
    return "\n\n".join(out) if out else "(örnek yok)"


def load_examples():
    if os.path.exists(EXAMPLES_FILE):
        with open(EXAMPLES_FILE, encoding="utf-8") as f:
            return json.load(f)
    return []


def _chunks(segments, max_chars, overlap=8):
    """Uzun transkripti satır sınırından parçalar; parçalar birkaç satır örtüşür (blok kenarda bölünmesin)."""
    out, lo = [], 0
    while lo < len(segments):
        hi, acc = lo, 0
        while hi < len(segments) and (acc < max_chars or hi == lo):
            acc += len(segments[hi]["text"]) + 30
            hi += 1
        out.append((lo, hi))
        if hi >= len(segments):
            break
        lo = max(lo + 1, hi - overlap)
    return out


def _merge(blocks):
    blocks.sort(key=lambda b: (b["first"], -b["last"]))
    out = []
    for b in blocks:
        if out and b["first"] <= out[-1]["last"]:  # örtüşen parçalardan gelen aynı blok
            p = out[-1]
            if b["last"] > p["last"]:
                p["last"], p["end"] = b["last"], b["end"]
            p["confidence"] = max(p["confidence"], b["confidence"])
            continue
        out.append(b)
    return out


def find(segments, cfg, log=print, examples=None):
    cc = cfg.get("content_cut", {})
    min_sec = float(cc.get("min_sec", 5.0))
    if examples is None:
        examples = load_examples()
    examples = examples[:int(cc.get("max_examples", 30))]
    ex_txt = examples_text(examples)
    parts = _chunks(segments, int(cc.get("chunk_chars", 200000)))
    model = cc.get("model") or cfg["concepts"]["model"]
    log(f"İçerik blokları Claude ({model}) ile aranıyor: {len(segments)} satır, {len(parts)} parça, {len(examples)} örnek")
    raw = []
    for k, (lo, hi) in enumerate(parts, 1):
        part = f"satır {lo}-{hi - 1}" + (f", parça {k}/{len(parts)}" if len(parts) > 1 else "")
        items = ask_json(PROMPT.format(min_sec=min_sec, examples=ex_txt, part=part,
                                       transcript=numbered_lines(segments, lo, hi)),
                         cfg, max_tokens=int(cc.get("max_tokens", 8000)), section="content_cut")
        for it in items:
            try:
                a, b = int(it["first"]), int(it["last"])
            except (KeyError, ValueError, TypeError):
                continue
            a, b = max(lo, min(a, b)), min(hi - 1, max(a, b))
            if a >= len(segments) or b < a:
                continue
            try:
                conf = float(it.get("confidence", 50))
            except (ValueError, TypeError):
                conf = 50.0
            raw.append({"first": a, "last": b, "start": segments[a]["start"], "end": segments[b]["end"],
                        "type": str(it.get("type", "editoryal")), "confidence": max(0.0, min(100.0, conf)),
                        "reason": str(it.get("reason", ""))[:200]})
    blocks = [b for b in _merge(raw) if b["end"] - b["start"] >= min_sec - 0.5]
    log(f"{len(blocks)} içerik bloğu bulundu ({sum(b['end'] - b['start'] for b in blocks) / 60:.1f} dk)")
    return blocks



def settings(cfg):
    """Sonucun hangi ayarlarla üretildiği; pipeline analizde saklar, ayar değişince yeniden sorar."""
    cc = cfg.get("content_cut", {})
    return {"model": cc.get("model") or cfg["concepts"]["model"], "min_sec": float(cc.get("min_sec", 5.0))}
