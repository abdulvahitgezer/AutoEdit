"""Söz dolgusu seçimini (worker/wordcut.py) elle kurgularla öğretir ve sınar.

  python3 tests/eval_kelime.py --ornekler          worker/word_examples.json'u tüm elle kurgulardan üretir
  <venv>/bin/python tests/eval_kelime.py --claude ai_yuvarlak_masa_elle …
        Claude'a o setin transkriptini yalnızca DİĞER setlerin örnekleriyle sorar (çapraz doğrulama),
        sonucu tests/data/<ad>/kelime_kararlari.json'a yazar (eval_elle_kurgu.py da bunu kullanır)
  python3 tests/eval_kelime.py                     kayıtlı kararları elle kurguyla karşılaştırır

Bir kelime, süresinin %60'ı elle kurguda atılmışsa "atılmış" sayılır; 5 sn+ atılan bloklar (içerik kesimi)
içindeki kelimeler sayılmaz.
"""
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "worker")]
import wordcut  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")
FPS = 25.0
PER_WORD = 3       # kelime ve karar başına örnek
MIN_COUNT = 12     # bu kadar geçmeyen kelimeden örnek alınmaz
FILE = "kelime_kararlari.json"


def sets():
    return sorted(n for n in os.listdir(DATA) if os.path.exists(os.path.join(DATA, n, "elle_kesim.json")))


def decisions(name):
    """Aday kelimelerin elle kararı: [(kelime indeksi, kesildi mi)] ve sıralı kelime listesi."""
    d = os.path.join(DATA, name)
    an = json.load(open(os.path.join(d, "analiz.json"), encoding="utf-8"))
    hum = json.load(open(os.path.join(d, "elle_kesim.json")))
    tot = int(round(an["duration"] * FPS))
    cut, big = bytearray(tot), bytearray(tot)
    for a, b in hum["removed"]:
        for f in range(a, min(b, tot)):
            cut[f] = 1
            if b - a >= 125:
                big[f] = 1
    words = sorted(an["words"], key=lambda w: w["start"])
    out = []
    for i, w in enumerate(words):
        if wordcut.norm(w["word"]) not in wordcut.MARKERS:
            continue
        a = int(w["start"] * FPS)
        b = max(a + 1, int(round(w["end"] * FPS)))
        if b > tot or sum(big[a:b]) > (b - a) / 2:
            continue
        out.append((i, sum(cut[a:b]) >= 0.6 * (b - a)))
    return an, words, out


def context(words, i, n=7):
    left = " ".join(w["word"].strip() for w in words[max(0, i - n):i])
    right = " ".join(w["word"].strip() for w in words[i + 1:i + 1 + n])
    return f"…{left} ⟦{words[i]['word'].strip()}⟧ {right}…"


def make_examples(names):
    pool = defaultdict(lambda: {True: [], False: []})
    for n in names:
        _an, words, dec = decisions(n)
        for i, c in dec:
            pool[wordcut.norm(words[i]["word"])][c].append(context(words, i))
    ex = []
    for w, d in sorted(pool.items(), key=lambda kv: -(len(kv[1][True]) + len(kv[1][False]))):
        if len(d[True]) + len(d[False]) < MIN_COUNT:
            continue
        for c in (True, False):
            items = d[c]
            step = max(1, len(items) // PER_WORD)
            ex += [{"word": w, "cut": c, "text": t} for t in items[::step][:PER_WORD]]
    return ex


def ask(name, cfg):
    an, _words, _dec = decisions(name)
    others = [n for n in sets() if n != name]
    picks = wordcut.find(an["words"], an["segments"], cfg, print, examples=make_examples(others))
    res = {"word_cuts": picks, "examples_from": others, "settings": wordcut.settings(cfg)}
    with open(os.path.join(DATA, name, FILE), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(f"[{name}] {len(picks)} kelime seçildi → {FILE}")


def report(name):
    p = os.path.join(DATA, name, FILE)
    if not os.path.exists(p):
        print(f"[{name}] karar yok (--claude ile alın)")
        return None
    res = json.load(open(p, encoding="utf-8"))
    _an, words, dec = decisions(name)
    conf = {int(x["i"]): x["confidence"] for x in res["word_cuts"]}
    n_cut = sum(c for _, c in dec)
    print(f"[{name}] {len(dec)} aday kelime, elle {n_cut}'i atılmış (%{n_cut / max(1, len(dec)) * 100:.0f}); "
          f"örnekler: {', '.join(res.get('examples_from', []))}")
    rows = []
    for thr in (50, 70, 85):
        pick = {i for i, c in conf.items() if c >= thr}
        tp = sum(1 for i, c in dec if c and i in pick)
        fp = sum(1 for i, c in dec if not c and i in pick)
        prec, rec = tp / max(1, tp + fp), tp / max(1, n_cut)
        print(f"   güven ≥{thr}: {tp + fp:4d} seçim | %{prec * 100:.0f}'i elle de atılmış | elle atılanların %{rec * 100:.0f}'i yakalandı")
        rows.append((thr, prec, rec))
    by = defaultdict(lambda: [0, 0, 0])  # kelime: elle atılan, seçilen, ikisi
    for i, c in dec:
        w = wordcut.norm(words[i]["word"])
        s = conf.get(i, 0) >= 70
        by[w][0] += c
        by[w][1] += s
        by[w][2] += c and s
    top = sorted(by.items(), key=lambda kv: -kv[1][0])[:10]
    print("   kelime bazında (≥70): " + " · ".join(f"{w} elle {a}/seçim {s}/ortak {b}" for w, (a, s, b) in top))
    return rows


def main():
    if "--ornekler" in sys.argv:
        ex = make_examples(sets())
        with open(wordcut.EXAMPLES_FILE, "w", encoding="utf-8") as f:
            json.dump(ex, f, ensure_ascii=False, indent=1)
        print(f"{len(ex)} örnek → {wordcut.EXAMPLES_FILE}")
        return
    if "--claude" in sys.argv:
        from autoedit import config as cfgmod
        cfg = cfgmod.load(os.environ.get("AUTOEDIT_CONFIG"))
        for n in [a for a in sys.argv[1:] if not a.startswith("--")] or sets():
            ask(n, cfg)
    for n in sets():
        report(n)


if __name__ == "__main__":
    main()
