"""Senkron sonuçlarından çekim "take"leri kurar. Sadece stdlib.

Desteklenen düzenler:
  • 1 kamera + 1-2 mikrofon (önde konuşan + kamera arkasında soru soran)
  • 3-4 kamera (her konuşmacıya bir + genel plan) + konuşmacı başına mikrofon
  • tek kamera ile art arda çekilmiş birden fazla klip + sürekli çalışan mikrofon

Her dosyaya ortak bir "referans saatte" konum verilir (pos): dosyanın 0. saniyesi
referans saatte pos anına denk gelir. Zamanda örtüşen kameralar aynı take'tir
(çok kameralı), örtüşmeyenler art arda gelen take'lerdir.
"""
import os


def _positions(videos, audios, pairs):
    """Güven sırasına göre maksimum yayılan ağaç: her bileşen için göreli konumlar."""
    comp = {p: p for p in videos + audios}
    pos = {p: 0.0 for p in videos + audios}
    members = {p: [p] for p in videos + audios}

    def find(x):
        while comp[x] != x:
            x = comp[x]
        return x

    for e in sorted((p for p in pairs if p["ok"]), key=lambda p: -p["confidence"]):
        v, a, off = e["video"], e["audio"], e["offset_sec"]
        if v not in comp or a not in comp:
            continue
        rv, ra = find(v), find(a)
        if rv == ra:
            continue
        # pos(v) = pos(a) - off  -> v'nin bileşenini kaydırarak a'nın bileşenine bağla
        shift = (pos[a] - off) - pos[v]
        for m in members[rv]:
            pos[m] += shift
        comp[rv] = ra
        members[ra] += members.pop(rv)
    groups = {}
    for p in videos + audios:
        groups.setdefault(find(p), []).append(p)
    return pos, list(groups.values())


def build_takes(videos, audios, pairs, durations, min_overlap=2.0):
    """Take listesi döndürür. Her take:
    {"cameras": [{"path", "pos", "dur"}], "mics": [...], "start", "end"}  (referans saniyesi)
    Take'ler kronolojik sıradadır; her take kendi içinde senkrondur.
    """
    pos, groups = _positions(videos, audios, pairs)
    takes, orphan_mics = [], []
    for g in groups:
        cams = sorted([p for p in g if p in videos], key=lambda p: pos[p])
        mics = [p for p in g if p in audios]
        if not cams:
            orphan_mics += mics
            continue
        # zamanda örtüşen kameraları aynı take'te topla
        clusters = []
        for c in cams:
            s, e = pos[c], pos[c] + durations.get(c, 0)
            if clusters and s < clusters[-1]["end"] - min_overlap:
                clusters[-1]["cams"].append(c)
                clusters[-1]["end"] = max(clusters[-1]["end"], e)
            else:
                clusters.append({"cams": [c], "start": s, "end": e})
        for cl in clusters:
            take_mics = [m for m in mics
                         if pos[m] < cl["end"] - min_overlap and pos[m] + durations.get(m, 0) > cl["start"] + min_overlap]
            takes.append({
                "cameras": [{"path": c, "pos": pos[c], "dur": durations.get(c, 0)} for c in cl["cams"]],
                "mics": [{"path": m, "pos": pos[m], "dur": durations.get(m, 0)} for m in sorted(take_mics)],
                "start": cl["start"], "end": cl["end"],
                "_group": id(g),
            })
    # Kronoloji: aynı saat grubundakiler pos'a göre; gruplar arası dosya adına göre
    takes.sort(key=lambda t: (min(os.path.basename(c["path"]) for c in t["cameras"]), t["start"]))
    by_group = {}
    for t in takes:
        by_group.setdefault(t["_group"], []).append(t)
    ordered = []
    for grp in sorted(by_group.values(), key=lambda ts: min(os.path.basename(c["path"]) for t in ts for c in t["cameras"])):
        ordered += sorted(grp, key=lambda t: t["start"])
    for t in ordered:
        t.pop("_group", None)
    return ordered, orphan_mics


def describe(take):
    n_c, n_m = len(take["cameras"]), len(take["mics"])
    return f"{n_c} kamera, {n_m} mikrofon, {(take['end'] - take['start']) / 60:.1f} dk"
