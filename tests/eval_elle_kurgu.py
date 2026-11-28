"""AutoEdit kaba kurgu adaylarını elle yapılmış kaba kurgularla kare kare karşılaştırır.

Her veri seti tests/data/<ad>/ altında:
  analiz.json      — kesilmemiş kaydın AutoEdit analizi (Whisper + duraklama + tekrar), 25 fps kare ekseni
  elle_kesim.json  — elle kurgunun korunan / atılan kare aralıkları (aynı eksen); "kaynak" alanı nereden alındığını yazar
  icerik_bloklari.json — (isteğe bağlı) Claude'un içerik bloğu önerileri; --claude ile üretilir
Şu anki setler: israil_secim_elle, ates_olcer_ideoloji_elle, fransa_protesto_elle, liderler_lula_elle. Yeni bir elle kurgu eklemek için aynı biçimde klasör açın.
Çalıştırma:  <venv>/bin/python tests/eval_elle_kurgu.py
             <venv>/bin/python tests/eval_elle_kurgu.py --claude      (API anahtarı gerekir) içerik bloklarını
                 çapraz doğrulamayla yeniden sorar: her proje için örnekler yalnızca DİĞER projelerin elle kurgusundan
             <venv>/bin/python tests/eval_elle_kurgu.py --ornekler    worker/content_examples.json'u (kurulumda
                 kullanılan örnekler) tüm elle kurgulardan yeniden üretir
"""
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from autoedit import candidates as cmod  # noqa: E402
from autoedit import config as cfgmod  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data")
FPS = 25.0
BIG_FRAMES = 125  # 5 sn+
# en düşük uyum (AutoEdit kesiminin elle de kesilen oranı, elle küçük/orta kesimlerin eşleşen oranı).
# fransa: elle kurgu kelimeye ~1 kare daha sıkı kesip her kesime 2 karelik ses geçişi koymuş; AutoEdit sert
# kestiği için kenarı sessizlikte bırakıyor, kenar farkı kesinliği %83'e düşürüyor (bkz. README, kenar payı)
# ai yuvarlak masa: elle kurgu söz dolgularını (hani, işte, yani…) ve yarım cümle başlangıçlarını yoğun kesmiş;
# küçük kesimlerin ancak %68'i eşleşiyor (söz dolgusu seçimiyle, eval_kelime.py)
MIN_UYUM = {"fransa_protesto_elle": (0.80, 0.8), "ai_yuvarlak_masa_elle": (0.90, 0.6)}
CONTENT_FILE = "icerik_bloklari.json"


def _load(name):
    d = os.path.join(DATA, name)
    an = json.load(open(os.path.join(d, "analiz.json"), encoding="utf-8"))
    hum = json.load(open(os.path.join(d, "elle_kesim.json")))
    return an, hum


def _toks(text):
    return [t for t in re.sub(r"[^\w\s]", " ", text.replace("I", "ı").replace("İ", "i").lower()).split() if t]


def content_examples(name, max_n=16):
    """Bir elle kurgunun 5 sn+ atılan bloklarından Claude'a verilecek örnekler (atılan satırlar + iki yanındaki
    korunan satırlar). Tür, atılan metnin sonraki 90 sn'de korunan metinde tekrar edilip edilmediğinden kestirilir."""
    an, hum = _load(name)
    segs = an["segments"]
    dur = an["duration"]
    rem = [(a / FPS, b / FPS) for a, b in hum["removed"]]

    def removed_frac(s):
        d = max(1e-3, s["end"] - s["start"])
        return sum(max(0.0, min(b, s["end"]) - max(a, s["start"])) for a, b in rem) / d

    kept = [removed_frac(s) < 0.5 for s in segs]
    out = []
    for a, b in hum["removed"]:
        if b - a < BIG_FRAMES:
            continue
        t0, t1 = a / FPS, b / FPS
        idx = [i for i, s in enumerate(segs) if s["end"] > t0 and s["start"] < t1 and
               (min(t1, s["end"]) - max(t0, s["start"])) >= 0.5 * max(1e-3, s["end"] - s["start"])]
        if not idx:
            continue
        removed = [segs[i]["text"].strip() for i in idx]
        before = [segs[i]["text"].strip()[:160] for i in range(idx[0] - 1, -1, -1) if kept[i]][:2][::-1]
        after = [segs[i]["text"].strip()[:160] for i in range(idx[-1] + 1, len(segs)) if kept[i]][:2]
        later = " ".join(segs[i]["text"] for i in range(idx[-1] + 1, len(segs))
                         if kept[i] and segs[i]["start"] - t1 < 90)
        rt, lt = _toks(" ".join(removed)), _toks(later)
        sm = difflib.SequenceMatcher(None, rt, lt, autojunk=False)
        cov = sum(m.size for m in sm.get_matching_blocks()) / max(1, len(rt))
        if t0 < 1.0 or t1 > dur - 1.0:
            typ, note = "cekim_arasi", "kaydın başı" if t0 < 1.0 else "kaydın sonu"
        elif cov >= 0.6 and len(rt) >= 5:
            typ, note = "yeniden_cekim", "hemen ardından yeniden söylenmiş"
        else:
            typ, note = "cekim_arasi ya da editoryal", ""
        out.append({"start": t0, "end": t1, "type": typ, "note": note, "before": before, "after": after,
                    "removed": removed, "source": name})
    # çeşitlilik: en uzun bloklar (çekim arası konuşmalar) + kalan süre aralığına eşit yayılmış kısalar
    out.sort(key=lambda e: e["end"] - e["start"], reverse=True)
    if len(out) > max_n:
        n_long = max_n // 3
        rest = out[n_long:]
        step = len(rest) / (max_n - n_long)
        out = out[:n_long] + [rest[int(k * step)] for k in range(max_n - n_long)]
    return sorted(out, key=lambda e: e["start"])


def _sets():
    return sorted(n for n in os.listdir(DATA) if os.path.exists(os.path.join(DATA, n, "elle_kesim.json")))


def make_examples(path=os.path.join(ROOT, "worker", "content_examples.json"), per_set=6):
    ex = [e for n in _sets() for e in content_examples(n, per_set)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ex, f, ensure_ascii=False, indent=1)
    print(f"{len(ex)} örnek → {path}")


def ask_claude(cfg):
    """Her proje için Claude'a sadece diğer projelerin örnekleriyle sorar (çapraz doğrulama), sonucu saklar."""
    from autoedit.util import _read_key_file, has_api_key
    if not has_api_key(cfg):
        raise SystemExit("Claude API anahtarı yok: ~/Library/Application Support/AutoEdit/anthropic_key dosyasına "
                         "anahtarı yazın (ya da ANTHROPIC_API_KEY ayarlayın) ve --claude'u yeniden çalıştırın. "
                         "Mevcut icerik_bloklari.json dosyalarına dokunulmadı.")
    sets = _sets()
    for name in sets:
        examples = [e for o in sets if o != name for e in content_examples(o)]
        an, _ = _load(name)
        with tempfile.TemporaryDirectory() as tmp:
            inp, outp = os.path.join(tmp, "in.json"), os.path.join(tmp, "out.json")
            json.dump({"cfg": cfg, "segments": an["segments"], "examples": examples}, open(inp, "w", encoding="utf-8"),
                      ensure_ascii=False)
            env = dict(os.environ)
            key_env = cfg["concepts"].get("api_key_env", "ANTHROPIC_API_KEY")
            if not env.get(key_env):
                env[key_env] = _read_key_file() or ""
            subprocess.run([cfg["worker_python"], os.path.join(ROOT, "worker", "worker.py"), "content", inp, outp],
                           env=env, check=False)
            res = json.load(open(outp, encoding="utf-8"))
        if not res.get("ok"):
            raise SystemExit(f"[{name}] Claude çağrısı başarısız: {res.get('error')}")
        res["examples_from"] = [o for o in sets if o != name]
        res["kaynak"] = f"Claude API, {res.get('content_cfg', {}).get('model', '?')}"
        with open(os.path.join(DATA, name, CONTENT_FILE), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print(f"[{name}] {len(res['content_blocks'])} blok → {CONTENT_FILE}")


def content_report(name, an, hum, cands, H, BIG, tot):
    """5 sn+ elle blokların kaçı içerik bloğu önerisiyle yakalandı, önerilen sürenin yüzde kaçı elle de atılmış."""
    cc = [c for c in cands if c["kind"] == "content"]
    if not cc:
        return None
    big = [(a, b) for a, b in hum["removed"] if b - a >= BIG_FRAMES]
    print(f"   İçerik bloğu ({len(cc)} öneri; {an.get('_content_src', '?')}; örnekler yalnızca: "
          f"{', '.join(an.get('_examples_from', ['?']))}):")
    rows = []
    for thr in (0, 50, 70, 85):
        P = np.zeros(tot, bool)
        for c in cc:
            if c["score"] >= thr:
                P[max(0, int(np.ceil(c["cut_start"] * FPS))):min(tot, int(np.floor(c["cut_end"] * FPS)))] = True
        if not P.any():
            continue
        caught = sum(1 for a, b in big if P[a:b].mean() >= 0.5)
        touched = sum(1 for a, b in big if P[a:b].any())
        prec = (P & H).sum() / P.sum()
        cov = (P & BIG).sum() / max(1, BIG.sum())
        n = sum(1 for c in cc if c["score"] >= thr)
        print(f"     güven ≥{thr:>2}: {n:>3} öneri {P.sum() / FPS / 60:5.1f} dk | 5 sn+ elle blokların {caught}/{len(big)}'i "
              f"yakalandı (≥%50 örtüşme; {touched}'ine dokunuyor), süresinin %{cov * 100:.0f}'i | "
              f"önerilen sürenin %{prec * 100:.0f}'i elle de atılmış")
        rows.append((thr, caught, len(big), prec, cov))
    return rows


def evaluate(name, cfg):
    an, hum = _load(name)
    cp = os.path.join(DATA, name, CONTENT_FILE)
    if os.path.exists(cp):  # Claude'un önceden alınmış (çapraz doğrulamalı) önerileri
        res = json.load(open(cp, encoding="utf-8"))
        an["content_blocks"], an["_examples_from"] = res["content_blocks"], res.get("examples_from", [])
        an["_content_src"] = res.get("kaynak", "Claude API (--claude)")
    wp = os.path.join(DATA, name, "kelime_kararlari.json")
    if os.path.exists(wp):  # söz dolgusu seçimi (eval_kelime.py --claude, çapraz doğrulamalı)
        an["word_cuts"] = json.load(open(wp, encoding="utf-8"))["word_cuts"]
    tot = int(round(an["duration"] * FPS))
    H = np.zeros(tot, bool)
    BIG = np.zeros(tot, bool)
    for a, b in hum["removed"]:
        H[a:b] = True
        if b - a >= BIG_FRAMES:  # 5 sn+ içerik kesimleri: ses/metin kurallarıyla bulunamaz, ayrı raporlanır
            BIG[a:b] = True
    cands = cmod.build(an, cfg, FPS)
    keeps = cmod.keep_frames(cmod.cut_frames(cands, FPS, tot), tot)
    keeps, _ = cmod.pad_sentence_ends(keeps, an["words"], FPS, cfg["speech"].get("sentence_end_pads") or {})
    A = np.ones(tot, bool)
    for a, b in keeps:
        A[a:b] = False
    small = ~BIG
    rec = (A & H & small).sum() / max(1, (H & small).sum())
    prec = (A & H).sum() / max(1, A.sum())
    n_small = sum(1 for a, b in hum["removed"] if b - a < 125)
    hits = sum(1 for a, b in hum["removed"] if b - a < 125 and A[a:b].mean() >= 0.5)
    f1 = 2 * prec * rec / max(1e-9, prec + rec)
    print(f"[{name}] elle {H.sum() / FPS / 60:.1f} dk atmış ({(H & BIG).sum() / FPS / 60:.1f} dk'sı 5 sn+ içerik bloğu)")
    print(f"   AutoEdit {A.sum() / FPS / 60:.1f} dk kesiyor | elle küçük/orta kesimlerin {hits}/{n_small}'i eşleşti | "
          f"AutoEdit kesiminin %{prec * 100:.1f}'i elle de kesilmiş | F1 {f1:.3f}")
    st = defaultdict(lambda: [0, 0])
    for c in cands:
        a, b = int(np.ceil(c["cut_start"] * FPS)), int(np.floor(c["cut_end"] * FPS))
        if b > a:
            k = (c["kind"], "otomatik" if c.get("approved") else "onayda")
            st[k][0] += 1
            st[k][1] += H[a:b].mean() >= 0.5
    print("   " + " · ".join(f"{k[0]} {k[1]} {n} (%{ok / n * 100:.0f})" for k, (n, ok) in sorted(st.items())))
    if content_report(name, an, hum, cands, H, BIG, tot) is None:
        print("   İçerik bloğu: öneri yok (Claude sonucu alınmamış — API anahtarıyla --claude çalıştırın)")
    return prec, hits / max(1, n_small), f1


def main():
    cfg = cfgmod.load(os.environ.get("AUTOEDIT_CONFIG"))
    if "--ornekler" in sys.argv:
        make_examples()
        return
    if "--claude" in sys.argv:
        ask_claude(cfg)
    sets = _sets()
    res = {n: evaluate(n, cfg) for n in sets}
    print(f"Ortalama F1 {np.mean([r[2] for r in res.values()]):.3f} ({len(sets)} elle kurgu)")
    low = [n for n, (p, h, _) in res.items() if p < MIN_UYUM.get(n, (0.85, 0.8))[0] or h < MIN_UYUM.get(n, (0.85, 0.8))[1]]
    assert not low, f"elle kurgularla uyum düştü: {', '.join(low)}"
    print("ELLE KURGU KARŞILAŞTIRMASI BAŞARILI")


if __name__ == "__main__":
    main()
