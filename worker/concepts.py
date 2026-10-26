"""Transkriptte izleyiciye açıklanması faydalı olacak kavramları bulur (Claude API)."""
from llm import ask_json, fmt_ts, transcript_lines

PROMPT = """Aşağıda zaman damgalı bir Türkçe video transkripti var. Hedef kitle: {audience}.

Görevin: Videoda geçen ve bu kitle için ekranda kısa bir açıklama (bilgi kartı, alt yazı notu,
grafik) eklenmesi faydalı olacak kavramları, terimleri, kısaltmaları, kişi/kurum adlarını ve
teknik ifadeleri bul. En fazla {max_n} tane seç; en faydalılarını öne al. Herkesin bildiği
gündelik kelimeleri seçme.

Her biri için:
- "term": kavramın transkriptte geçtiği hali
- "start_sec": kavramın İLK geçtiği satırın zaman damgası (saniye, sayı)
- "explanation": ekrana konabilecek 1-2 cümlelik, sade Türkçe açıklama (en fazla 200 karakter)
- "visual": ekranda nasıl gösterilebileceğine dair kısa öneri (ör. "ikon + kısa tanım kartı")
- "importance": 1-3 (3 = mutlaka açıklanmalı)

SADECE geçerli bir JSON dizisi döndür, başka hiçbir metin yazma.

TRANSKRİPT:
{transcript}
"""


def find(segments, cfg, log=print):
    ccfg = cfg["concepts"]
    log(f"Kavramlar Claude ({ccfg['model']}) ile çıkarılıyor...")
    items = ask_json(PROMPT.format(audience=ccfg.get("audience", "genel izleyici"),
                                   max_n=ccfg.get("max_concepts", 15),
                                   transcript=transcript_lines(segments)), cfg)
    clean = []
    for it in items:
        try:
            clean.append({"term": str(it["term"]), "start_sec": float(it["start_sec"]),
                          "explanation": str(it.get("explanation", "")),
                          "visual": str(it.get("visual", "")),
                          "importance": int(it.get("importance", 2))})
        except (KeyError, ValueError, TypeError):
            continue
    clean.sort(key=lambda x: x["start_sec"])
    log(f"{len(clean)} kavram bulundu")
    return clean


def to_markdown(concepts, title):
    out = [f"# Açıklanabilecek kavramlar — {title}", ""]
    for c in concepts:
        out.append(f"## {c['term']}  ({fmt_ts(c['start_sec'])}) {'★' * c['importance']}")
        out.append(c["explanation"])
        if c["visual"]:
            out.append(f"*Görsel öneri:* {c['visual']}")
        out.append("")
    return "\n".join(out)
