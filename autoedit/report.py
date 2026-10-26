"""Markdown raporları (yayın paketi). Sadece stdlib."""


def fmt_ts(sec):
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def publish_markdown(p, title, thumb_files=None):
    thumb_files = thumb_files or {}
    out = [f"# Yayın paketi — {title}", "", "## Başlık önerileri"]
    out += [f"{i}. {t}" for i, t in enumerate(p["titles"], 1)]
    out += ["", "## Açıklama (kopyala-yapıştır)", "", "```", p["description"]]
    if p["chapters"]:
        out += ["", "Bölümler:"] + [f"{fmt_ts(c['start_sec'])} {c['title']}" for c in p["chapters"]]
    if p["hashtags"]:
        out += ["", " ".join(p["hashtags"])]
    out += ["```", "", "## Etiketler", "", "```", ", ".join(p["tags"]), "```", "", "## Thumbnail fikirleri"]
    for i, th in enumerate(p["thumbnails"]):
        out.append(f"{i + 1}. **\"{th['text']}\"** — {th['idea']} (kare: {fmt_ts(th['frame_sec'])})")
        if thumb_files.get(i):
            out.append(f"   Aday kare: `{thumb_files[i]}`")
    return "\n".join(out) + "\n"
