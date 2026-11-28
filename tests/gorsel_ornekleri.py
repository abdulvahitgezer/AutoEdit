"""worker/visual_examples.json'u (görsel plan adımının örnekleri) elle kurgulardaki görsellerden üretir.

Kaynak: tests/data/<ad>/gorseller.json — yayındaki görseller ("kullanilan"), önerilip yeri kullanılanlar
("kullanilan_oneriler") ve kullanılmayanlar ("kullanilmayan"). Kavram ve veri örnekleri kullanıcının ekrana
koyduğu gerçek metinlerden; kişi, haber ve yaratıcı örnekleri öneri metinlerinden alınır.

Çalıştırma:  python3 tests/gorsel_ornekleri.py
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "tests", "data")
OUT = os.path.join(ROOT, "worker", "visual_examples.json")
PER = {  # tür: (kullanılan, kullanılmayan) örnek sayısı
    "kisi": (4, 3), "haber": (5, 2), "kavram": (6, 4), "veri": (5, 0), "yaratici": (3, 4)}


def spread(items, n):
    """Kayıt boyunca eşit aralıklı n öğe."""
    if n <= 0 or not items:
        return []
    if len(items) <= n:
        return items
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def from_suggestion(m, used):
    title = re.sub(r"^(Kişi|Haber|Kavram|Yaratıcı):\s*", "", m["oneri"])
    return {"tur": m["tur"], "kullanildi": used, "baslik": title, "aciklama": m["not"][:200], "cumle": m["cumle"]}


def main():
    ex = []
    for name in sorted(os.listdir(DATA)):
        p = os.path.join(DATA, name, "gorseller.json")
        if not os.path.exists(p):
            continue
        g = json.load(open(p, encoding="utf-8"))
        used = {t: [] for t in PER}
        for e in g["kullanilan"]:
            if e["tur"] == "kavram" and e.get("baslik"):
                used["kavram"].append({"tur": "kavram", "kullanildi": True, "baslik": e["baslik"],
                                       "aciklama": e["aciklama"], "cumle": e["cumle"]})
            elif e["tur"] == "veri":
                used["veri"].append({"tur": "veri", "kullanildi": True, "baslik": e["ne"],
                                     "aciklama": f"{e['sure_sn']:.0f} sn veri animasyonu", "cumle": e["cumle"]})
        for m in g.get("kullanilan_oneriler", []):
            if m["tur"] in ("kisi", "haber", "yaratici"):
                used[m["tur"]].append(from_suggestion(m, True))
        unused = {t: [from_suggestion(m, False) for m in g["kullanilmayan"] if m["tur"] == t] for t in PER}
        for t, (n_ok, n_no) in PER.items():
            ex += spread(used[t], n_ok) + spread(unused[t], n_no)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(ex, f, ensure_ascii=False, indent=1)
    print(f"{len(ex)} örnek → {OUT}")


if __name__ == "__main__":
    main()
