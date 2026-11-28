"""Görsel plan: kurgunun metninde görselle desteklenecek yerleri bulur (Claude).

Türler kullanıcının "liderler-lula" kurgusundaki gerçek işinden: kişi fotoğrafı (önemli bir kişinin adının
geçtiği ilk yer), haber ekran görüntüsü (bir haberden/olaydan bahsedilen yer), kavram kutusu (yabancı kelime /
kavram; "info - 3 satır" kutusuna sığan başlık + kısa açıklama), veri animasyonu (sayı / istatistik verilen
bölüm, başı ve sonu) ve yaratıcı görsel. Örnekler worker/visual_examples.json'da: lula'da gerçekten kullanılan
ve önerilip kullanılmayan yerler (tests/gorsel_ornekleri.py üretir).
"""
import csv
import io
import json
import os

from llm import ask_json, fmt_ts

EXAMPLES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "visual_examples.json")
TYPES = {  # tür: (marker rengi, etiket)
    "kisi": ("Green", "Kişi fotoğrafı"),
    "haber": ("Yellow", "Haber ekran görüntüsü"),
    "kavram": ("Purple", "Kavram kutusu"),
    "veri": ("Blue", "Veri animasyonu"),
    "yaratici": ("Pink", "Yaratıcı görsel"),
}
DENSITY = {"kisi": 2, "haber": 5, "kavram": 5, "veri": 5, "yaratici": 2}  # 10 dakikada (lula yayını)

PROMPT = """Bir Türkçe video kurgusunun zaman damgalı transkripti aşağıda. Hedef kitle: {audience}.
Görevin: bu kurguda ekrana görsel konacak yerleri planlamak. Kullanıcının kendi videolarında yaptığı iş şu:

- "kisi": önemli bir kişinin (siyasetçi, düşünür, yazar, tarihî figür) adının İLK geçtiği yer → o kişinin
  fotoğrafı. Aynı kişi için bir kez. Sunucuları ve konuğu işaretleme.
- "haber": bir habere, olaya, açıklamaya, karara, skandala değinilen yer → o habere dair ekran görüntüsü
  (haber sitesi manşeti). "gorsel" alanına aranacak manşeti/başlığı yaz.
- "kavram": yabancı kelime, terim, kurum, dönem adı ya da izleyicinin bilmeyebileceği kavram → ekranda
  "info" kutusu. "baslik" en fazla 30 karakter; "aciklama" kutuya sığacak şekilde en fazla 3 kısa satır
  (toplam en fazla 120 karakter), sade Türkçe.
- "veri": konuşmacının sayı, oran, istatistik, oy sonucu, büyüme rakamı verdiği bölüm → veri animasyonu.
  start_sec verinin söylenmeye başladığı satır, end_sec bittiği satırın sonu; birbirine bağlı rakamları tek
  bölümde topla. Yalnızca tarih veren cümleleri ("1989'da seçim oldu") veri sayma.
- "yaratici": anlatımı canlandıracak bir görsel (harita, arşiv fotoğrafı, illüstrasyon) gereken, ama
  yukarıdakilere girmeyen yer. Seyrek kullan: kullanıcı önerilen yaratıcı görsellerin ancak yarısını kullandı.

Yoğunluk: bu {minutes:.0f} dakikalık kurgu için yaklaşık {counts}. Kullanıcı önceki kurgusunda haber
önerilerinin neredeyse hepsini (32'de 31), kavramların üçte ikisini, kişi ve yaratıcı görsellerin yarısını kullandı:
herkesin bildiği şeyleri (ör. Brezilya, ABD, seçim) ve yalnızca bir kez geçiştirilen adları önerme.

Kullanıcının önceki kurgusundan örnekler (✓ kullanılan, ✗ önerildi ama kullanılmadı):
{examples}

Her öğe için:
- "tur": kisi | haber | kavram | veri | yaratici
- "start_sec": görselin başlayacağı satırın zaman damgası (saniye, sayı); kişi ve kavramda adın/kavramın
  geçtiği satır
- "end_sec": yalnız "veri" için verinin bittiği an (saniye); diğerlerinde null
- "baslik": kısa başlık (kişi adı, haber başlığı, kavram adı, veri konusu)
- "aciklama": kavramda kutu metni; veride söylenen rakamların özeti; diğerlerinde kısa açıklama
- "gorsel": ne gösterilecek / ne aranacak (ör. "Lula'nın 2002 seçim zaferi fotoğrafı", "Folha manşeti: ...")
- "oncelik": 1-3 (3 = mutlaka)

SADECE geçerli bir JSON dizisi döndür, başka metin yazma.

TRANSKRİPT:
{transcript}
"""


def load_examples():
    if os.path.exists(EXAMPLES_FILE):
        with open(EXAMPLES_FILE, encoding="utf-8") as f:
            return json.load(f)
    return []


def examples_text(examples):
    out = []
    for e in examples:
        mark = "✓" if e["kullanildi"] else "✗"
        body = e["baslik"] + (f" — {e['aciklama']}" if e.get("aciklama") else "")
        out.append(f"{mark} [{e['tur']}] «{e['cumle'][:160]}» → {body[:220]}")
    return "\n".join(out) or "(örnek yok)"


def _lines(segments):
    return "\n".join(f"[{s['start']:.1f}s | {fmt_ts(s['start'])}] {s['text']}" for s in segments)


def find(segments, cfg, log=print, examples=None):
    vc = cfg.get("visuals", {})
    ccfg = cfg["concepts"]
    minutes = max(1.0, (segments[-1]["end"] - segments[0]["start"]) / 60) if segments else 1.0
    dens = dict(DENSITY, **vc.get("per_10min", {}))
    counts = ", ".join(f"{max(1, round(n * minutes / 10))} {TYPES[t][1].lower()}" for t, n in dens.items() if n)
    ex = load_examples() if examples is None else examples
    log(f"Görsel plan Claude ({vc.get('model') or ccfg['model']}) ile çıkarılıyor: {len(segments)} satır, {len(ex)} örnek")
    items = ask_json(PROMPT.format(audience=ccfg.get("audience", "genel izleyici"), minutes=minutes, counts=counts,
                                   examples=examples_text(ex), transcript=_lines(segments)),
                     cfg, max_tokens=int(vc.get("max_tokens", 16000)), section="visuals")
    clean = []
    for it in items:
        try:
            t = str(it["tur"]).strip().lower().replace("ı", "i")
            if t not in TYPES:
                continue
            s = float(it["start_sec"])
            e = it.get("end_sec")
            e = float(e) if e not in (None, "") and t == "veri" else None
            clean.append({"tur": t, "start_sec": s, "end_sec": e if e and e > s else None,
                          "baslik": str(it.get("baslik", "")).strip(), "aciklama": str(it.get("aciklama", "")).strip(),
                          "gorsel": str(it.get("gorsel", "")).strip(), "oncelik": int(it.get("oncelik", 2))})
        except (KeyError, ValueError, TypeError):
            continue
    clean.sort(key=lambda x: x["start_sec"])
    for c in clean:  # söylendiği cümle (listede bağlam için)
        seg = next((s for s in segments if s["end"] >= c["start_sec"] - 0.05), segments[-1] if segments else None)
        c["cumle"] = seg["text"].strip() if seg else ""
    by = {t: sum(1 for c in clean if c["tur"] == t) for t in TYPES}
    log("Görsel plan: " + ", ".join(f"{n} {TYPES[t][1].lower()}" for t, n in by.items() if n))
    return clean


def to_markdown(items, title):
    out = [f"# Görsel plan — {title}", ""]
    for c in items:
        rng = fmt_ts(c["start_sec"]) + (f"–{fmt_ts(c['end_sec'])}" if c.get("end_sec") else "")
        out.append(f"## {rng}  {TYPES[c['tur']][1]}: {c['baslik']}  {'★' * c['oncelik']}")
        if c["aciklama"]:
            out.append(c["aciklama"])
        if c["gorsel"]:
            out.append(f"*Görsel:* {c['gorsel']}")
        out.append(f"> {c['cumle']}")
        out.append("")
    return "\n".join(out)


def to_csv(items):
    """Excel'de açılır (Türkçe Excel için ; ayraç, UTF-8 BOM)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["No", "Başlangıç", "Bitiş", "Tür", "Başlık", "Açıklama / kutu metni", "Görsel / aranacak",
                "Öncelik", "Konuşmadaki cümle", "Durum"])
    for i, c in enumerate(items, 1):
        w.writerow([i, fmt_ts(c["start_sec"]), fmt_ts(c["end_sec"]) if c.get("end_sec") else "", TYPES[c["tur"]][1],
                    c["baslik"], c["aciklama"], c["gorsel"], c["oncelik"], c["cumle"], ""])
    return "﻿" + buf.getvalue()
