"""Cümle sonu payını (candidates.pad_sentence_ends) elle kurgulardan öğrenir ve sınar.

Noktalamayla biten kelimeden sonraki kesimde elle kurgunun kenarı AutoEdit'in kenarından kaç kare geç
(sınıf: son harf ötümsüz / ötümlü / r / m-n-ünlü / diğer). Her set için sınıf medyanları yazdırılır ve
config'teki speech.sentence_end_pads o sette sınanır: sonların ±1 kare isabeti ve F1 önce/sonra.
Medyanlar kurgucuya göre değişiyor (ateş ölçer sıkı, fransa geniş keser); varsayılan yalnızca her sette
iyileştiren sınıfları içerir. Bir sınıf her sette ≥ +2 karelik kayma gösterirse varsayılana eklenmeye adaydır.

Çalıştırma:  <venv>/bin/python tests/eval_kenar.py
"""
import json
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from autoedit import candidates as cmod  # noqa: E402
from autoedit import config as cfgmod  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")
FPS = 25.0
NEAR = 6  # bu kadar karede elle kenar yoksa eşleşme sayılmaz


def load(name):
    d = os.path.join(DATA, name)
    an = json.load(open(os.path.join(d, "analiz.json"), encoding="utf-8"))
    man = [tuple(k) for k in json.load(open(os.path.join(d, "elle_kesim.json")))["kept"]]
    return an, man


def tails(keeps):
    return [b for i, (a, b) in enumerate(keeps) if i + 1 < len(keeps) and keeps[i + 1][0] > b]


def diffs(an, man, auto):
    """Sınıf → [elle son - AutoEdit son] (yalnız noktalamalı kelimede biten, eşleşen sonlar)."""
    words = sorted(an["words"], key=lambda w: w["start"])
    starts = [w["start"] for w in words]
    mt = np.array(sorted(tails(man)))
    out = defaultdict(list)
    for b in tails(auto):
        j = int(np.searchsorted(starts, b / FPS - 0.1)) - 1
        cls = cmod.end_class(words[j]["word"]) if j >= 0 and words[j]["end"] > b / FPS - 0.5 else None
        if not cls or not len(mt):
            continue
        k = int(np.argmin(abs(mt - b)))
        if abs(mt[k] - b) <= NEAR:
            out[cls].append(int(mt[k] - b))
    return out


def tail_acc(man, auto):
    mt = np.array(sorted(tails(man)))
    d = [int(mt[np.argmin(abs(mt - b))] - b) for b in tails(auto)]
    d = [x for x in d if abs(x) <= NEAR]
    return float(np.mean(np.abs(d) <= 1)), len(d)


def f1(an, man, auto):
    tot = int(round(an["duration"] * FPS))
    H, A = np.ones(tot, bool), np.ones(tot, bool)
    for a, b in man:
        H[a:b] = False
    for a, b in auto:
        A[a:b] = False
    big = np.zeros(tot, bool)
    for a, b in zip([0] + [k[1] for k in man], [k[0] for k in man] + [tot]):
        if b - a >= 125:
            big[a:b] = True
    rec = (A & H & ~big).sum() / max(1, (H & ~big).sum())
    prec = (A & H).sum() / max(1, A.sum())
    return 2 * prec * rec / max(1e-9, prec + rec)


def main():
    cfg = cfgmod.load(os.environ.get("AUTOEDIT_CONFIG"))
    pads = cfg["speech"].get("sentence_end_pads") or {}
    cfg["speech"]["sentence_end_pads"] = {}
    sets = sorted(n for n in os.listdir(DATA) if os.path.exists(os.path.join(DATA, n, "elle_kesim.json")))
    print(f"Sınanan paylar: {pads}")
    worse, shift = [], defaultdict(list)
    for n in sets:
        an, man = load(n)
        tot = int(round(an["duration"] * FPS))
        auto = cmod.keep_frames(cmod.cut_frames(cmod.build(an, cfg, FPS), FPS, tot), tot)
        dd = diffs(an, man, auto)
        for c, v in dd.items():
            shift[c].append(np.median(v))
        new, k = cmod.pad_sentence_ends(auto, an["words"], FPS, pads)
        (a0, m0), (a1, _) = tail_acc(man, auto), tail_acc(man, new)
        f0, f1_ = f1(an, man, auto), f1(an, man, new)
        print(f"[{n}] cümle sonu medyanları (elle - AutoEdit): "
              + ", ".join(f"{c} {np.median(v):+.1f}" for c, v in sorted(dd.items()))
              + f"\n   {k} son uzatıldı | sonlar ±1 kare %{a0 * 100:.1f} → %{a1 * 100:.1f} ({m0} eşleşen son) | "
              f"F1 {f0:.3f} → {f1_:.3f}")
        if a1 < a0 - 0.005 or f1_ < f0 - 0.005:
            worse.append(n)
    cand = {c: float(min(v)) for c, v in shift.items() if len(v) == len(sets) and min(v) >= 1.5}
    print(f"Her sette ≥ +1,5 kare kayan sınıflar (varsayılana aday): {cand}")
    assert not worse, f"cümle sonu payı şu setlerde kötüleştirdi: {worse}"
    print("KENAR DEĞERLENDİRMESİ BAŞARILI")


if __name__ == "__main__":
    main()
