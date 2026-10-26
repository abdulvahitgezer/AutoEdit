"""Zaman eşleme (kaynak timeline → kaba kurgu) ve altyazı üretimi. Zamanlar saniye cinsinden.
Sadece stdlib — hem Resolve tarafında hem worker'da kullanılır.
"""


class TimeMap:
    """Kaynak zamanını kurgulanmış timeline zamanına çevirir."""

    def __init__(self, keeps):
        self.keeps = list(keeps)
        self.starts = []
        acc = 0.0
        for a, b in self.keeps:
            self.starts.append(acc)
            acc += b - a
        self.total = acc

    def map(self, t):
        for (a, b), out in zip(self.keeps, self.starts):
            if a <= t <= b:
                return out + (t - a)
        return None

    def map_nearest(self, t):
        """Kesilmiş bir ana denk gelirse bir sonraki korunan parçanın başına eşler."""
        m = self.map(t)
        if m is not None:
            return m
        for (a, _b), out in zip(self.keeps, self.starts):
            if a >= t:
                return out
        return self.total


def _fmt_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_captions(words, tmap=None, max_chars=42, max_dur=5.0, skip=None):
    """Kelime listesinden altyazı blokları üretir. tmap verilirse kurgu zamanına çevirir."""
    skip = skip or set()
    caps, cur = [], []

    def flush():
        if cur:
            caps.append({"start": cur[0][0], "end": cur[-1][1],
                         "text": " ".join(w for _, _, w in cur)})
            cur.clear()

    for w in words:
        if w.get("filler") or w["word"].strip().lower() in skip:
            continue
        s, e = w["start"], w["end"]
        if tmap is not None:
            ms, me = tmap.map(s), tmap.map(e)
            if ms is None or me is None:
                continue
            s, e = ms, me
        text = w["word"].strip()
        if not text:
            continue
        line = " ".join(x for _, _, x in cur)
        if cur and (len(line) + len(text) + 1 > max_chars * 2 or e - cur[0][0] > max_dur
                    or s - cur[-1][1] > 0.7):
            flush()
        cur.append((s, e, text))
        if text[-1:] in ".?!":
            flush()
    flush()
    # bloklar arası çakışmayı önle
    for a, b in zip(caps, caps[1:]):
        if a["end"] > b["start"]:
            a["end"] = b["start"]
    return caps


def _wrap(text, max_chars):
    if len(text) <= max_chars:
        return text
    mid = len(text) // 2
    left, right = text.rfind(" ", 0, mid + 1), text.find(" ", mid)
    cut = left if left != -1 and (right == -1 or mid - left <= right - mid) else right
    if cut == -1:
        return text
    return text[:cut] + "\n" + text[cut + 1:]


def captions_to_srt(caps, max_chars=42):
    lines = []
    for i, c in enumerate(caps, 1):
        lines += [str(i), f"{_fmt_srt(c['start'])} --> {_fmt_srt(c['end'])}",
                  _wrap(c["text"], max_chars), ""]
    return "\n".join(lines)
