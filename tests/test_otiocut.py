"""OTIO ile kaba kurgu ve mikrofon bölme (autoedit/otiocut.py, micsplit.map_keeps).

Kaynak, Resolve 21'in dışa aktardığı biçimi taklit eder: kareler timeline fps'iyle, kaynak başı saat
koduna göre (30 fps kamera 25 fps timeline'da kesirli değer), kanal/klip açık-kapalı bilgisi ve ses
kanalı eşlemesi metadata'da.

Çalıştırma:  python3 tests/test_otiocut.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from autoedit import micsplit, otiocut  # noqa: E402

R = 25.0


def rt(v):
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": R, "value": float(v)}


def rng(s, d):
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(s), "duration": rt(d)}


def clip(name, src, dur, enabled=True, channels=None):
    return {"OTIO_SCHEMA": "Clip.2", "metadata": {"Resolve_OTIO": {"Channels": channels or []}}, "name": name,
            "source_range": rng(src, dur), "effects": [], "markers": [{"OTIO_SCHEMA": "Marker.2"}],
            "enabled": enabled, "active_media_reference_key": "DEFAULT_MEDIA",
            "media_references": {"DEFAULT_MEDIA": {"OTIO_SCHEMA": "ExternalReference.1", "name": name,
                                                   "target_url": f"/m/{name}", "available_range": rng(src, dur)}}}


def gap(d):
    return {"OTIO_SCHEMA": "Gap.1", "source_range": rng(0, d), "enabled": True, "effects": [], "markers": []}


def track(kind, name, children, enabled=True):
    return {"OTIO_SCHEMA": "Track.1", "kind": kind, "name": name, "enabled": enabled, "children": children,
            "metadata": {"Resolve_OTIO": {"Audio Type": "Mono"} if kind == "Audio" else {}},
            "effects": [], "markers": [], "source_range": None}


def source():
    return {"OTIO_SCHEMA": "Timeline.1", "name": "Montaj", "global_start_time": rt(90000), "metadata": {},
            "tracks": {"OTIO_SCHEMA": "Stack.1", "markers": [{"OTIO_SCHEMA": "Marker.2"}], "children": [
                # genel plan iki dosyada: 0-100, 106-300 (arada 6 karelik boşluk)
                track("Video", "Genel", [clip("dji1", 20000, 100), gap(6), clip("dji2", 500, 194)]),
                # 30 fps kamera, kapalı, 40. karede başlıyor; kaynak başı kesirli
                track("Video", "Yakın", [gap(40), clip("cam30", 884164.1666666666, 260, enabled=False)]),
                track("Audio", "Mik 1", [clip("mic1", 1787, 300, channels=[{"Source Channel ID": 0}])]),
                track("Audio", "Mik 2", [clip("mic2", 1787, 300)]),
            ]}}


def clips(tr):
    """[(timeline başı, bitiş, kaynak başı, ad, açık)] — boşluklar atlanır."""
    pos, out = 0.0, []
    for ch in tr["children"]:
        d = ch["source_range"]["duration"]["value"]
        if ch["OTIO_SCHEMA"].startswith("Clip"):
            out.append((pos, pos + d, ch["source_range"]["start_time"]["value"], ch["name"], ch["enabled"]))
        pos += d
    return out


def main():
    src = source()
    assert otiocut.unsupported(src) is None
    assert sorted(set(otiocut.edges(src))) == [0, 40, 100, 106, 300]

    keeps = [(10, 50), (90, 120), (250, 280)]
    res = otiocut.cut(src, keeps, "Kaba")
    out = res["otio"]
    json.dumps(out)  # dosyaya yazılabilir olmalı
    assert out["name"] == "Kaba" and out["global_start_time"]["value"] == 90000
    assert out["tracks"]["markers"] == []  # kaynak marker'ları kesimden sonra geçersiz
    v1, v2, a1, a2 = out["tracks"]["children"]
    # keep'ler arka arkaya: [0,40) [40,70) [70,100)
    assert clips(v1) == [(0, 40, 20010, "dji1", True), (40, 50, 20090, "dji1", True),
                         (56, 70, 500, "dji2", True), (70, 100, 644, "dji2", True)], clips(v1)
    c2 = clips(v2)
    assert [c[:2] for c in c2] == [(30, 40), (40, 70), (70, 100)] and all(not c[4] for c in c2), c2
    assert abs(c2[0][2] - 884164.1666666666) < 1e-9 and abs(c2[1][2] - (884164.1666666666 + 50)) < 1e-9
    assert clips(a1) == [(0, 40, 1797, "mic1", True), (40, 70, 1877, "mic1", True), (70, 100, 2037, "mic1", True)]
    # kanal adı, açık bilgisi, ses türü ve kanal eşlemesi korunur; klip marker'ları atılır
    assert a1["name"] == "Mik 1" and a1["metadata"]["Resolve_OTIO"]["Audio Type"] == "Mono"
    assert a1["children"][0]["metadata"]["Resolve_OTIO"]["Channels"] == [{"Source Channel ID": 0}]
    assert all(ch["markers"] == [] for ch in a1["children"])
    assert res["counts"] == [("Video", "Genel", 4), ("Video", "Yakın", 3), ("Audio", "Mik 1", 3),
                             ("Audio", "Mik 2", 3)], res["counts"]
    assert src["tracks"]["children"][2]["children"][0]["source_range"]["duration"]["value"] == 300  # kaynak bozulmaz

    # hız değişimi olan klip: dilimleme yanlış olur, eski yola düşülmeli
    bad = source()
    bad["tracks"]["children"][0]["children"][0]["effects"] = [{"OTIO_SCHEMA": "LinearTimeWarp.1"}]
    assert "hız" in otiocut.unsupported(bad)

    # konuşma aralıkları montajdan kurguya taşınır; kesimle birleşen aralıklar tek parça olur
    assert micsplit.map_keeps([(0, 15), (45, 95), (110, 130), (260, 400)], keeps) == [(0, 5), (35, 45), (60, 70), (80, 100)]

    # mikrofon bölme: yalnız verilen ses kanalı bölünür, konuşmasız parçalar kapanır
    mres = otiocut.split(out, {2: [(35, 65)]}, "Kaba - Mikrofon")
    m = mres["otio"]["tracks"]["children"]
    assert clips(m[2]) == clips(a1)  # Mik 1 dokunulmadı
    assert clips(m[3]) == [(0, 35, 1797, "mic2", False), (35, 40, 1832, "mic2", True),
                           (40, 65, 1877, "mic2", True), (65, 70, 1902, "mic2", False),
                           (70, 100, 2037, "mic2", False)], clips(m[3])
    assert mres["counts"][3] == ("Audio", "Mik 2", 5) and mres["counts"][0] == ("Video", "Genel", 4)
    assert clips(out["tracks"]["children"][3]) == clips(a2)  # girdi değişmez
    print("OTIO TESTİ BAŞARILI")


if __name__ == "__main__":
    main()
