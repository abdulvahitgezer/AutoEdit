"""Yayın paketi: başlık, açıklama, YouTube bölümleri, etiketler, hashtag'ler, thumbnail fikirleri."""
from llm import ask_json, fmt_ts, transcript_lines  # noqa: F401

PROMPT = """Aşağıda kurgusu bitmiş bir Türkçe videonun zaman damgalı transkripti var.
Video süresi: {duration}. Platform: {platform}. Kanal/marka: {channel}. Üslup: {tone}.
{brief}
Bu video için bir yayın paketi hazırla. SADECE şu yapıda geçerli bir JSON nesnesi döndür:

{{
  "titles": [5 başlık önerisi; en fazla 70 karakter, merak uyandıran ama tık tuzağı olmayan],
  "description": "2-4 paragraflık açıklama. İlk 2 satır arama sonuçlarında görünür, en önemli bilgi orada olsun. Bölüm listesini EKLEME, ayrıca istiyorum.",
  "chapters": [{{"start_sec": sayı, "title": "kısa bölüm adı"}}],
  "tags": [15-25 arama etiketi; Türkçe ağırlıklı, gerekirse İngilizce karşılıklar],
  "hashtags": [3-5 hashtag, # işaretiyle],
  "thumbnails": [
    {{"text": "thumbnail üzerindeki yazı, en fazla 4 kelime", "idea": "kompozisyon, ifade, renk önerisi", "frame_sec": transkriptteki uygun an (sayı)}}
  ]
}}

Kurallar: Bölümler transkriptteki gerçek konu geçişlerine göre olsun, ilk bölüm 0'da başlasın,
bölümler arası en az 30 sn olsun, 3-12 bölüm. 3 thumbnail fikri ver.

TRANSKRİPT:
{transcript}
"""


def make(segments, duration, cfg, log=print):
    pc = cfg.get("publish", {})
    brief = f"Ek bilgi: {pc['brief']}\n" if pc.get("brief") else ""
    log("Yayın paketi Claude ile hazırlanıyor...")
    data = ask_json(PROMPT.format(duration=fmt_ts(duration), platform=pc.get("platform", "YouTube"),
                                  channel=pc.get("channel", "belirtilmedi"), tone=pc.get("tone", "samimi, bilgilendirici"),
                                  brief=brief, transcript=transcript_lines(segments)),
                    cfg, max_tokens=5000, want="object")
    return clean(data, duration)


def clean(data, duration):
    chapters = []
    for c in sorted(data.get("chapters", []), key=lambda c: float(c.get("start_sec", 0))):
        try:
            t = max(0.0, min(float(c["start_sec"]), duration - 10))
        except (KeyError, TypeError, ValueError):
            continue
        if chapters and t - chapters[-1]["start_sec"] < 10:  # YouTube: bölüm en az 10 sn
            continue
        chapters.append({"start_sec": t, "title": str(c.get("title", "")).strip()})
    if chapters:
        chapters[0]["start_sec"] = 0.0
    if len(chapters) < 3:  # YouTube 3'ten az bölümü göstermez
        chapters = []
    tags, total = [], 0
    for t in data.get("tags", []):
        t = str(t).strip().lstrip("#")
        if t and total + len(t) + 1 <= 480:  # YouTube etiket sınırı 500 karakter
            tags.append(t)
            total += len(t) + 1
    hashtags = []
    for h in data.get("hashtags", [])[:5]:
        h = "#" + str(h).strip().lstrip("#").replace(" ", "")
        if len(h) > 1:
            hashtags.append(h)
    thumbs = []
    for th in data.get("thumbnails", [])[:5]:
        try:
            thumbs.append({"text": str(th.get("text", "")), "idea": str(th.get("idea", "")),
                           "frame_sec": max(0.0, min(float(th.get("frame_sec", 0)), duration))})
        except (TypeError, ValueError):
            continue
    return {"titles": [str(t) for t in data.get("titles", [])][:8],
            "description": str(data.get("description", "")).strip(),
            "chapters": chapters, "tags": tags, "hashtags": hashtags, "thumbnails": thumbs}

