"""Mikrofon adımı için kare hesapları: konuşma aralıklarına pay ekleme ve klipleri bölme.
Sadece stdlib."""


def pad_frames(intervals, fps, pad, total_frames, join_gap=2):
    """Saniye aralıklarını kareye çevirir, iki yana pad kare ekler, join_gap kareden yakınları birleştirir."""
    out = []
    for a, b in sorted(intervals):
        fa = max(0, int(a * fps) - pad)
        fb = min(total_frames, int(round(b * fps + 0.5)) + pad)
        if fb <= fa:
            continue
        if out and fa <= out[-1][1] + join_gap:
            out[-1][1] = max(out[-1][1], fb)
        else:
            out.append([fa, fb])
    return [tuple(r) for r in out]


def split(start, end, active, min_piece=2):
    """[start, end) klibini konuşma aralıklarına göre parçalar: [(a, b, konuşma_var)].
    min_piece kareden kısa parçalar komşusuna katılır (ince kırpıntı kalmasın)."""
    pieces, cur = [], start
    for a, b in active:
        if b <= start or a >= end:
            continue
        a, b = max(a, start), min(b, end)
        if a > cur:
            pieces.append([cur, a, False])
        pieces.append([max(a, cur), b, True])
        cur = b
    if cur < end:
        pieces.append([cur, end, False])
    merged = []
    for p in pieces:
        if merged and (p[1] - p[0] < min_piece or merged[-1][2] == p[2]):
            merged[-1][1] = p[1]
        elif merged and merged[-1][1] - merged[-1][0] < min_piece:
            merged[-1][1], merged[-1][2] = p[1], p[2]
        else:
            merged.append(p)
    return [tuple(p) for p in merged]


def map_keeps(active, keeps):
    """Kaynak timeline karesindeki konuşma aralıklarını kaba kurgu karesine taşır.
    keeps: kaba kurguda korunan kaynak aralıkları (sıralı). Kesimle birleşen aralıklar tek parça olur."""
    out, off, i = [], 0, 0
    for ka, kb in keeps:
        while i < len(active) and active[i][1] <= ka:
            i += 1
        j = i
        while j < len(active) and active[j][0] < kb:
            a, b = max(active[j][0], ka), min(active[j][1], kb)
            if b > a:
                a, b = off + a - ka, off + b - ka
                if out and a <= out[-1][1]:
                    out[-1][1] = max(out[-1][1], b)
                else:
                    out.append([a, b])
            j += 1
        off += kb - ka
    return [tuple(r) for r in out]
