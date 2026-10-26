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
