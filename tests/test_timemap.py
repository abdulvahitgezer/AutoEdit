import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from autoedit import candidates as cm  # noqa: E402
from autoedit import classify  # noqa: E402
from autoedit.classify import classify_file  # noqa: E402
from autoedit.config import load  # noqa: E402
from autoedit.sessions import build_takes  # noqa: E402
from autoedit.timemap import TimeMap, build_captions, captions_to_srt  # noqa: E402

CFG = load()
FPS = 25.0


def _an():
    w = lambda t, s, e, **k: dict(word=t, start=s, end=e, prob=0.9, **k)  # noqa: E731
    words = [w(" bir", 1.0, 1.3), w(" iki", 1.35, 1.7), w(" ııı", 2.5, 3.0, filler=True), w(" üç", 3.4, 3.8),
             w(" dört", 7.2, 7.6), w(" eee", 7.62, 7.9, filler=True), w(" beş", 7.91, 8.3), w(" altı", 8.5, 9.0)]
    return {"duration": 10.0, "words": words,
            "silences": [[0.0, 1.0, 30], [1.7, 2.5, 28], [3.8, 7.2, 12], [9.0, 10.0, 30], [8.3, 8.5, 30]],
            "untranscribed": [[5.0, 5.6, 9]]}


def test_candidates():
    cfg = dict(CFG, speech=dict(CFG["speech"], mode="cut"))
    cs = cm.build(_an(), cfg, FPS)
    kinds = {(c["kind"], round(c["start"], 1)): c for c in cs}
    assert ("silence", 8.3) not in kinds                       # 0.2 sn < 9 kare -> dokunma
    assert kinds[("filler", 2.5)]["safe"]                      # temiz ııı
    assert not kinds[("filler", 7.6)]["safe"]                  # yapışık eee -> kontrol
    # konuşmanın sadece 12 dB altı (puan 50): elle kurgularda bu tür sessizlikler de atılıyordu -> varsayılan eşik 40'la güvenli
    assert kinds[("silence", 3.8)]["safe"]
    strict = dict(cfg, speech=dict(cfg["speech"], silence_safe_score=70))
    assert not {(c["kind"], round(c["start"], 1)): c for c in cm.build(_an(), strict, FPS)}[("silence", 3.8)]["safe"]
    assert kinds[("unknown", 5.0)]["approved"] is False        # yazısız ses varsayılan olarak tutulur
    s = kinds[("silence", 1.7)]
    assert abs(s["cut_start"] - (1.7 + 2 / FPS)) < 1e-9 and abs(s["cut_end"] - (2.5 - 3 / FPS)) < 1e-9  # son 2 / baş 3 kare
    cuts = cm.cut_frames(cs, FPS, 250)
    keeps = cm.keep_frames(cuts, 250)
    assert keeps[0][0] == 25 - 3                               # baştaki sessizlik: ilk kelimeden 3 kare önce
    assert all(b > a for a, b in keeps)
    sh = cm.build(_an(), dict(cfg, speech=dict(cfg["speech"], mode="shorten")), FPS)
    assert sum(c["cut_end"] - c["cut_start"] for c in sh) < sum(c["cut_end"] - c["cut_start"] for c in cs)
    mk = cm.build(_an(), dict(cfg, speech=dict(cfg["speech"], mode="mark")), FPS)
    assert not any(c["approved"] for c in mk)


def test_language_cands():
    """İngilizce kayıtta Türkçe konuşulan bölümler 'Başka dil' olarak kesilir; emin değilse onaya kalır."""
    an = _an()
    an["segments"] = [{"start": 1.0, "end": 1.7, "text": "a", "lang": "en", "lang_p": 0.97},
                      {"start": 2.5, "end": 3.8, "text": "b", "lang": "tr", "lang_p": 0.93},
                      {"start": 7.2, "end": 7.9, "text": "c", "lang": "tr", "lang_p": 0.7},
                      {"start": 7.91, "end": 9.0, "text": "d", "lang": "en", "lang_p": 0.95}]
    cfg = dict(CFG, speech=dict(CFG["speech"], mode="cut", language="en", cut_other_language=True))
    lang = [c for c in cm.build(an, cfg, FPS) if c["kind"] == "language"]
    assert len(lang) == 1, lang  # 2. ve 3. bölüm arasında İngilizce yok: tek aday, güveni süreyle ağırlıklı
    c = lang[0]
    # önceki İngilizce kelimeden son payla başlar; sonraki kelime bitişik olduğu için Türkçenin bittiği yerde biter
    assert abs(c["cut_start"] - (1.7 + 2 / FPS)) < 1e-9 and abs(c["cut_end"] - 7.9) < 1e-9, c
    assert c["score"] == 95 and c["safe"] and "Türkçe" in c["reason"]  # (1,3·0,93 + 0,7·0,7) / 2 = 0,85
    an["segments"][1]["lang_p"] = 0.6  # ağırlıklı ortalama %80'in altı: onaya kalır
    c = [c for c in cm.build(an, cfg, FPS) if c["kind"] == "language"]
    assert not c or not c[0]["safe"], c
    an["segments"][1]["lang_p"] = 0.93
    an["segments"][2]["lang_p"] = 0.9
    c = [c for c in cm.build(an, cfg, FPS) if c["kind"] == "language"][0]
    assert c["safe"] and c["approved"]
    for off in (dict(language="auto"), dict(cut_other_language=False), dict(language="tr")):
        cfg2 = dict(cfg, speech=dict(cfg["speech"], **off))
        kinds = {x["kind"] for x in cm.build(an, cfg2, FPS)}
        assert "language" not in kinds or off == dict(language="tr"), off
    tr = [x for x in cm.build(an, dict(cfg, speech=dict(cfg["speech"], language="tr")), FPS) if x["kind"] == "language"]
    assert len(tr) == 2 and all("İngilizce" in x["reason"] for x in tr)  # Türkçe kayıtta İngilizce bölümler


def test_sessions():
    # 1 kamera + 2 mikrofon; mic2 sadece mic1 üzerinden değil kamerayla da eşleşiyor
    pairs = [{"video": "cam.mp4", "audio": "m1.wav", "offset_sec": -2.0, "confidence": 3, "ok": True},
             {"video": "cam.mp4", "audio": "m2.wav", "offset_sec": -0.5, "confidence": 2, "ok": True}]
    takes, orphans = build_takes(["cam.mp4"], ["m1.wav", "m2.wav"], pairs, {"cam.mp4": 60, "m1.wav": 70, "m2.wav": 65})
    t = takes[0]
    pos = {x["path"]: x["pos"] for x in t["cameras"] + t["mics"]}
    assert len(takes) == 1 and not orphans and len(t["mics"]) == 2
    assert abs((pos["m1.wav"] - pos["cam.mp4"]) - (-2.0)) < 1e-9   # m1'in t'si videoda t-2'ye denk: m1 2 sn önce başlamış
    # tek kamera, art arda iki klip + tek uzun mikrofon -> iki ayrı take
    pairs = [{"video": "c1.mp4", "audio": "m.wav", "offset_sec": -10, "confidence": 3, "ok": True},
             {"video": "c2.mp4", "audio": "m.wav", "offset_sec": -100, "confidence": 3, "ok": True}]
    takes, _ = build_takes(["c1.mp4", "c2.mp4"], ["m.wav"], pairs, {"c1.mp4": 60, "c2.mp4": 60, "m.wav": 200})
    assert len(takes) == 2 and [c["path"] for t in takes for c in t["cameras"]] == ["c1.mp4", "c2.mp4"]


def test_timemap_and_srt():
    tm = TimeMap([(1.0, 5.0), (7.0, 10.0)])
    assert tm.map(2.0) == 1.0 and tm.map(8.0) == 5.0 and tm.map(6.0) is None
    assert tm.map_nearest(6.0) == 4.0
    words = [{"word": " Merhaba", "start": 1.2, "end": 1.6}, {"word": " ııı", "start": 1.7, "end": 2.0, "filler": True},
             {"word": " dünya.", "start": 7.1, "end": 7.5}]
    srt = captions_to_srt(build_captions(words, tm))
    assert "ııı" not in srt and "Merhaba" in srt and "00:00:04,100" in srt, srt


def test_snap_keeps():
    from autoedit.candidates import snap_keeps
    edges = [0, 1781, 2052, 3000]
    # 1782'de biten parça: eski kesim noktası 1781'den sonra 1 kare kırpıntı → 1781'e çekilir
    assert snap_keeps([(1631, 1782), (1793, 2055)], edges) == [(1631, 1781), (1793, 2052)]
    # başta kırpıntı: 1779'da başlayıp kesim noktası 1781'i 2 kare geçen parça → 1781'den başlar
    assert snap_keeps([(1779, 1900)], edges) == [(1781, 1900)]
    # kesim noktasından uzak sınırlara dokunulmaz; tamamen kırpıntıdan ibaret parça atılır
    assert snap_keeps([(1700, 1770), (2050, 2053)], edges) == [(1700, 1770)]
    assert snap_keeps([(1700, 1784)], edges, snap=0) == [(1700, 1784)]


def test_classify():
    kw = CFG["organize"]["keywords"]
    cases = {"cekim_01.mov": "raw_video", "ekran.png": "image", "Ek_detay.mp4": "broll", "LOGO.png": "logo",
             "İsimlik_Ahmet.mov": "lower_third", "seslendirme.wav": "raw_audio", "Müzik_lofi.wav": "music",
             "B-Roll/sokak.mp4": "broll", "outro.mov": "brand_other", "notlar.txt": None,
             "mic_kamera_arkasi.wav": "raw_audio", "GENEL_PLAN.mp4": "raw_video"}
    for name, want in cases.items():
        got = classify_file(name, kw)
        assert got == want, (name, got, want)
    # kullanıcının şablonu (ateş ölçer orta sınıf, fransa): sponsor / isimlik / grafikler footage'a girmez
    sp = CFG["organize"]["sponsors"]
    cases = {"A003_11181142_C009.mov": "raw_video", "omer.wav": "raw_audio", "stereo.wav": "raw_audio",
             "MediaFiles/03_media/05_other/fluxus/Fluxus-49W.mp4": "sponsor/fluxus",
             "fluxus-49W-1920x192-.mp4": "sponsor/fluxus", "gf_sunar.mp4": "sponsor/getir-finans",
             "default.dra/MediaFiles/03_media/05_other/gf_sundu.mp4": "sponsor/getir-finans",
             "sponsorlar/tombank/kart.png": "sponsor/tombank", "05_other/kj/vahit.mov": "lower_third",
             "omer-gemalmaz_yasar-altundag_kj.mov": "lower_third", "ezgi-emel_kj_instagram.mov": "lower_third",
             "a101-altbant.mp4": "lower_third", "49W-youtube-kanalı-altbant-V1.mp4": "lower_third",
             "seperator.mov": "brand_other", "bg_2.mp4": "brand_other", "background.mp4": "brand_other",
             "daire.mp4": "brand_other", "isaretleyici.mp4": "brand_other", "49w_logo.png": "logo",
             "05_other/yeni_grafik.mp4": "brand_other", "MediaFiles/03_media/02_video/student6.MOV": "broll",
             "Whoosh_01.wav": "sound_effect", "intro.mp3": "music"}
    for name, want in cases.items():
        got = classify_file(name, kw, sponsors=sp)
        assert got == want, (name, got, want)
    assert classify.dir_for("sponsor/fluxus") == "MediaFiles/03_media/05_other/fluxus"
    assert classify.bin_for("sponsor/fluxus", CFG["organize"]["bins"]) == "03_media/05_other/fluxus"
    assert classify.bin_for("lower_third", CFG["organize"]["bins"]) == "03_media/05_other"


def test_find_project_root():
    """Proje klasörü boşken panel açık projenin AutoEdit klasörünü bulur."""
    import json
    import tempfile
    from autoedit.util import find_project_root, has_analysis
    with tempfile.TemporaryDirectory() as tmp:
        def proj(path, **state):
            os.makedirs(os.path.join(path, "_AutoEdit"), exist_ok=True)
            if state.get("analysis") == "var":
                state["analysis"] = os.path.join(path, "_AutoEdit", "analiz.json")
                open(state["analysis"], "w").write("{}")
            json.dump(state, open(os.path.join(path, "_AutoEdit", "state.json"), "w"))
        fr = os.path.join(tmp, "fransa")
        proj(fr, analysis="var", analysis_timeline="Kaba Kurgu - Mikrofon", source_timeline="Kaba Kurgu - Mikrofon")
        media = [os.path.join(fr, "MediaFiles", "01_footages", "C032.mov")]
        movies = os.path.join(tmp, "Movies")
        proj(os.path.join(movies, "Kaba Kurgu metinden"))  # panelin açtığı boş klasör (analiz yok)
        proj(os.path.join(movies, "israil"), analysis="var", analysis_timeline="israil kaba")  # başka proje
        tls = ["Montaj", "Kaba Kurgu - Mikrofon", "Kaba Kurgu metinden"]
        assert find_project_root(media, tls, "Kaba Kurgu metinden", [movies]) == (fr, True)
        # medya bilinmese de timeline'ı bu projede olan klasör bulunur; boş ve başka projenin klasörü seçilmez
        mic = os.path.join(movies, "Kaba Kurgu - Mikrofon")
        proj(mic, analysis="var", analysis_timeline="Kaba Kurgu - Mikrofon")
        assert find_project_root([], tls, "Kaba Kurgu metinden", [movies]) == (mic, True)
        assert find_project_root([], ["Montaj"], None, [movies]) is None
        assert has_analysis(fr) and not has_analysis(os.path.join(movies, "Kaba Kurgu metinden"))


if __name__ == "__main__":
    test_candidates()
    test_language_cands()
    test_sessions()
    test_timemap_and_srt()
    test_classify()
    test_find_project_root()
    test_snap_keeps()
    print("aday/oturum/timemap/sınıflandırma testleri tamam")
