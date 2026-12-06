"""Resolve olmadan uçtan uca test: sahte Resolve API + gerçek worker (Whisper ve Claude hariç).

Üç çekim düzeni test edilir:
  1) 1 kamera + 2 mikrofon (önde konuşan + kamera arkasında soru soran)
  2) 3 kamera (2 konuşmacı + genel plan) + 2 mikrofon
  3) 4 kamera (3 konuşmacı + genel plan) + 3 mikrofon
Ayrıca: açık timeline'dan analiz ve onay ekranı geri çağrısı.

Çalıştırma:  python3 tests/test_pipeline_mock.py <çalışma_klasörü>
"""
import copy
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "worker"), HERE]

from autoedit import config, pipeline, util  # noqa: E402
from autoedit.resolve_ops import ResolveContext  # noqa: E402

FPS = 25.0
# Resolve 21 endFrame'i hariç sayar (19/20 dahil); AUTOEDIT_END_EXCLUSIVE=1 ile 21 davranışı denenir
END_EXCLUSIVE = os.environ.get("AUTOEDIT_END_EXCLUSIVE") == "1"
# kamera fps'i timeline'dan farklı olabilir (AUTOEDIT_CAM_FPS=24 → 24 fps kamera, 25 fps timeline).
# Resolve gibi: startFrame/endFrame klibin fps'iyle (ses kanalı dahil), süre aşağı yuvarlanır.
CAM_FPS = float(os.environ.get("AUTOEDIT_CAM_FPS") or FPS)
# Resolve gibi: proje fps'i sadece timeline yokken, timeline fps'i sadece tam sayıysa değişir.
# AUTOEDIT_LOCK_FPS=1 → hiçbiri değişmez (timeline'ı olan projede kesirli fps'li kamera gibi).
LOCK_FPS = os.environ.get("AUTOEDIT_LOCK_FPS") == "1"
# AUTOEDIT_PROJECT_HAS_TL=1 → proje fps'i değişmez (projede başka timeline varmış gibi), timeline'ınki değişebilir
PROJECT_HAS_TL = os.environ.get("AUTOEDIT_PROJECT_HAS_TL") == "1"
T0 = 90000  # 01:00:00:00 @25
RES = {"timelineResolutionWidth": "640", "timelineResolutionHeight": "360"}


# ------------------------------------------------------------ sahte Resolve
CAM_TC = 74788.0  # kameralar gerçek hayattaki gibi saat kodu taşır (20:46:28:00); ses kayıtları 0


class Item:
    def __init__(self, path, frames, project_fps=FPS):
        self.path, self.frames = path, frames
        is_cam = path.lower().endswith((".mp4", ".mov"))
        self.tc = CAM_TC if is_cam else 0.0
        self.fps = CAM_FPS if is_cam else project_fps  # Resolve gibi: ses dosyası alındığı andaki proje fps'iyle

    def GetClipProperty(self, k):
        h, rem = divmod(int(self.tc), 3600)
        tc = f"{h:02d}:{rem // 60:02d}:{rem % 60:02d}:00"
        return {"File Path": self.path, "FPS": str(self.fps), "Frames": str(self.frames), "Start TC": tc}.get(k)


class TItem:
    def __init__(self, info, ttype, tl_fps):
        self.mpi = info["mediaPoolItem"]
        self.ttype = ttype
        self.start = info["recordFrame"]
        self.src = info["startFrame"]
        span = info["endFrame"] - info["startFrame"] + (0 if END_EXCLUSIVE else 1)
        self.end = self.start + int(span * tl_fps / self.mpi.fps + 1e-9)
        self.enabled, self.cdl = True, None

    def GetMediaPoolItem(self): return self.mpi
    def GetName(self): return os.path.basename(self.mpi.path)
    def GetStart(self): return self.start
    def GetEnd(self): return self.end
    def GetDuration(self): return self.end - self.start
    # Resolve 20 gibi: kare değerleri dosya başına göre, GetSourceStartTime ise kaynağın saat koduna göre
    def GetSourceStartFrame(self): return self.src
    def GetSourceStartTime(self): return self.mpi.tc + self.src / self.mpi.fps
    def GetClipEnabled(self): return self.enabled
    def SetClipEnabled(self, v): self.enabled = bool(v); return True
    def SetCDL(self, d): self.cdl = d; return True


class Folder:
    def __init__(self, name): self.name, self.subs, self.clips = name, [], []
    def GetName(self): return self.name
    def GetSubFolderList(self): return self.subs
    def GetClipList(self): return self.clips


class Timeline:
    def __init__(self, name, fps):
        self.name, self.markers, self.fps, self.custom = name, {}, fps, False
        self.tracks = {"video": [[]], "audio": [[]], "subtitle": []}
        self.subtypes = {1: "stereo"}
        self.tc = None
        self.track_names = {}

    def GetName(self): return self.name
    def GetSetting(self, k): return RES.get(k, str(self.fps))
    def GetStartFrame(self): return T0

    def SetSetting(self, k, v):
        if k == "useCustomSettings":
            self.custom = v == "1"
            return True
        if k == "timelineFrameRate" and self.custom and v.isdigit() and not LOCK_FPS and not any(
                self.tracks["video"] + self.tracks["audio"]):
            self.fps = float(v)
            return True
        return False

    def DuplicateTimeline(self, name=None):
        dup = copy.copy(self)
        dup.name = name or self.name + " (kopya)"
        dup.markers = dict(self.markers)
        dup.tracks = {k: [[copy.copy(it) for it in tr] if isinstance(tr, list) else tr for tr in v]
                      for k, v in self.tracks.items()}
        FakeResolve.last.p.timelines.append(dup)
        return dup

    def DeleteClips(self, items, ripple=False):
        for tracks in (self.tracks["video"], self.tracks["audio"]):
            for tr in tracks:
                tr[:] = [it for it in tr if it not in items]
        return True
    def GetTrackCount(self, t): return len(self.tracks.get(t, []))
    def GetIsTrackEnabled(self, t, i): return True
    def GetTrackSubType(self, t, i): return self.subtypes.get(i, "mono")
    def GetItemListInTrack(self, t, i): return list(self.tracks[t][i - 1])
    def GetTrackName(self, t, i): return self.track_names.get((t, i), f"{t[0].upper()}{i}")
    def SetTrackName(self, t, i, name): self.track_names[(t, i)] = name; return True
    def SetCurrentTimecode(self, tc): self.tc = tc; return True

    def AddTrack(self, t, sub=None):
        self.tracks.setdefault(t, []).append([])
        if t == "audio":
            self.subtypes[len(self.tracks["audio"])] = sub or "mono"
        return True

    def AddMarker(self, f, color, name, note, dur, data):
        if f in self.markers:
            return False
        self.markers[f] = (color, name, note, dur)
        return True


class MediaPool:
    def __init__(self, project):
        self.p, self.root, self.cur = project, Folder("Master"), None

    def GetRootFolder(self): return self.root
    def SetCurrentFolder(self, f): self.cur = f; return True
    def MoveClips(self, clips, folder): return True

    def DeleteClips(self, clips):
        def walk(f):
            yield f
            for sub in f.subs:
                yield from walk(sub)
        for f in walk(self.root):
            f.clips = [c for c in f.clips if c not in clips]
        return True

    def AddSubFolder(self, f, name):
        n = Folder(name)
        f.subs.append(n)
        return n

    def ImportMedia(self, paths):
        from common import probe
        out = []
        for p in paths:
            it = Item(p, 0, self.p.fps)
            if p.lower().endswith(".png"):  # Resolve durağan görseli istenen süreye uzatır
                it.frames = 10 ** 6
            elif os.path.getsize(p) > 0 and not p.endswith(".srt"):
                try:
                    it.frames = int(probe(p, CFG)["duration"] * it.fps)
                except Exception:
                    continue
            (self.cur or self.root).clips.append(it)
            out.append(it)
        return out

    def CreateEmptyTimeline(self, name):
        tl = Timeline(name, self.p.fps)
        self.p.timelines.append(tl)
        return tl

    def AppendToTimeline(self, infos):
        tl = self.p.current
        out = []
        for i in infos:
            if i["mediaPoolItem"].path.endswith(".srt"):
                tl.tracks["subtitle"].append([])
                out.append(True)
                continue
            if i["endFrame"] < i["startFrame"] or i["startFrame"] < 0:
                return []
            if i["endFrame"] >= i["mediaPoolItem"].frames + 2:  # kaynak dışına taşma
                raise AssertionError(f"kaynak sonunu aşan klip: {i['mediaPoolItem'].path} {i['endFrame']} > {i['mediaPoolItem'].frames}")
            ttype = "video" if i["mediaType"] == 1 else "audio"
            ti = TItem(i, ttype, tl.fps)
            tl.tracks[ttype][i["trackIndex"] - 1].append(ti)
            out.append(ti)
        return out


class Project:
    def __init__(self):
        self.timelines, self.current, self.fps = [], None, FPS
        self.mp = MediaPool(self)

    def GetMediaPool(self): return self.mp
    def GetTimelineCount(self): return len(self.timelines)
    def GetTimelineByIndex(self, i): return self.timelines[i - 1]
    def SetCurrentTimeline(self, tl): self.current = tl; return True
    def GetCurrentTimeline(self): return self.current
    def GetSetting(self, k): return RES.get(k, str(self.fps))

    def SetSetting(self, k, v):
        if k == "timelineFrameRate" and not self.timelines and not LOCK_FPS and not PROJECT_HAS_TL:
            self.fps = float(v)
            return True
        return False


class FakeResolve:
    last = None

    def __init__(self):
        FakeResolve.last = self
        self.p = Project()
        pm = type("PM", (), {"GetCurrentProject": lambda s: self.p})()
        self.GetProjectManager = lambda: pm

    def OpenPage(self, name): return True


# ------------------------------------------------------------ sahte Whisper / Claude
real_run_worker = util.run_worker


def fake_run_worker(cfg, cmd, payload, log):
    if cmd == "speech":
        import speech
        en = speech.energy_analysis(payload["path"], cfg)
        words = []
        for a, b in en["voiced_runs"]:
            t = a + 0.02
            while t + 0.3 <= b:
                # her kelime farklı: aynı kelime art arda gelirse tekrar adayı sayılır
                words.append({"word": f" kelime{len(words)}", "start": t, "end": t + 0.28, "prob": 0.9})
                t += 0.33
        # temiz bir ııı (iki yanında boşluk) ve kelimeye yapışık bir eee
        words = [w for w in words if not (14.0 <= w["start"] < 15.2)]
        words += [{"word": " ııı", "start": 14.25, "end": 14.85, "prob": 0.8},
                  {"word": " kelime", "start": 14.0, "end": 14.10, "prob": 0.9},
                  {"word": " kelime", "start": 15.0, "end": 15.2, "prob": 0.9}]
        words = [w for w in words if not (27.0 <= w["start"] < 27.6)]
        words += [{"word": " eee", "start": 27.0, "end": 27.35, "prob": 0.6},
                  {"word": " kelime", "start": 27.36, "end": 27.6, "prob": 0.9}]
        words.sort(key=lambda w: w["start"])
        speech.transcribe = lambda p, c, l, **kw: (words, [{"start": 0.0, "end": en["duration"], "text": "test cümlesi"}])
        speech.detect_languages = lambda p, segs, c, l=print: [s.update(lang="tr", lang_p=0.99) for s in segs]  # model yüklenmesin
        res = speech.analyze(payload["path"], cfg, log)
        res["ok"] = True
        return res
    if cmd == "concepts":
        return {"ok": True, "concepts": [{"term": "LUFS", "start_sec": 3.0, "explanation": "Ses yüksekliği",
                                          "visual": "kart", "importance": 3}], "markdown": "# test"}
    if cmd == "visuals":  # Claude yerine: her türden bir görsel yeri (biçimlendirme gerçek modülden)
        sys.path.insert(0, os.path.join(ROOT, "worker"))
        import visuals
        items = [{"tur": t, "start_sec": 2.0 + 3 * i, "end_sec": 9.0 if t == "veri" else None, "baslik": f"{t} başlık",
                  "aciklama": "kısa açıklama", "gorsel": "aranacak görsel", "oncelik": 2, "cumle": "cümle"}
                 for i, t in enumerate(visuals.TYPES)]
        return {"ok": True, "items": items, "markdown": visuals.to_markdown(items, "test"), "csv": visuals.to_csv(items)}
    if cmd == "wordcut":  # Claude yerine: 3. kelime söz dolgusu (çok emin) ve 6. kelime (onayda)
        return {"ok": True, "word_cuts": [{"i": 2, "word": "x", "confidence": 95}, {"i": 5, "word": "y", "confidence": 60}],
                "word_cut_cfg": {"model": cfg["concepts"]["model"]}}
    if cmd == "content":  # Claude yerine: 2-9 sn arası bir çekim arası konuşma bloğu
        return {"ok": True, "content_blocks": [{"first": 0, "last": 0, "start": 2.0, "end": 9.0, "type": "cekim_arasi",
                                                "confidence": 95, "reason": "test bloğu"}],
                "content_cfg": {"model": cfg["concepts"]["model"], "min_sec": 5.0}}
    if cmd == "publish":
        sys.path.insert(0, os.path.join(ROOT, "worker"))
        from publish import clean
        raw = {"titles": ["Başlık 1", "Başlık 2"], "description": "Açıklama",
               "chapters": [{"start_sec": 2, "title": "Giriş"}, {"start_sec": 12, "title": "Konu"},
                            {"start_sec": 14, "title": "çok yakın"}, {"start_sec": 25, "title": "Son"}],
               "tags": ["etiket"] * 5, "hashtags": ["podcast", "#test"],
               "thumbnails": [{"text": "BU ÖNEMLİ", "idea": "yakın plan", "frame_sec": 5}]}
        return {"ok": True, "pack": clean(raw, payload["duration"])}
    return real_run_worker(cfg, cmd, payload, log)


CFG = None


def run_scenario(work, n_cams, n_spk, offscreen=False, review=False, with_layout=False):
    global CFG
    import make_scenarios
    if os.path.exists(work):
        shutil.rmtree(work)
    truth, turns = make_scenarios.make(work, n_cams, n_spk, offscreen)
    lay = None
    if with_layout:  # panelin Çekim düzeni sayfası: adlar eşleşmiyor, elle seçilmiş gibi
        assert n_cams == n_spk + 1
        lay = {"cameras": n_cams, "mics": n_spk, "wide": ["GENEL_PLAN.mp4"],
               "speakers": [{"name": f"Kişi {k + 1}", "video": f"CAM{k + 1}_C001.mp4",
                             "audio": f"mic_konusmaci{k + 1}.wav"} for k in range(n_spk)]}
        open(os.path.join(work, "ses_fazlasi.wav"), "wb").write(open(os.path.join(work, "mic_konusmaci1.wav"), "rb").read())
        util.State(work)["layout"] = lay
    CFG = config.load()
    CFG["worker_python"] = sys.executable
    CFG["ffmpeg"], CFG["ffprobe"] = shutil.which("ffmpeg"), shutil.which("ffprobe")
    pipeline.run_worker = fake_run_worker

    reviewed = {}

    def reviewer(info):  # onay ekranı taklidi: şüphelilerden 'filler' olanları onayla
        reviewed["n"] = len(info["cands"])
        info["jump"](round(info["cands"][0]["start"] * info["fps"]))
        for c in info["cands"]:
            if not c["safe"] and c["kind"] == "filler":
                c["approved"] = True
        return info["cands"]

    fr = FakeResolve()
    log = util.Log(lambda s: print(s))
    pl = pipeline.Pipeline(ResolveContext(fr), CFG, work, log, reviewer=reviewer if review else None)
    real_available = pipeline.claude_available
    # onaylı senaryoda içerik bloğu yolu da denensin (sahte Claude yanıtıyla); diğerlerinde Claude'a bağlanılamıyor
    pipeline.claude_available = lambda cfg: review
    try:
        pl.run(pipeline.STEP_ORDER)
    finally:
        pipeline.claude_available = real_available
    st = json.load(open(os.path.join(work, "_AutoEdit", "state.json")))

    # --- take/senkron doğrulaması ---
    takes = st["takes"]
    assert len(takes) == 1, f"tek take beklendi, {len(takes)}"
    t = takes[0]
    assert len(t["cameras"]) == n_cams and len(t["mics"]) == n_spk, t
    pos = {os.path.basename(x["path"]): x["pos"] for x in t["cameras"] + t["mics"]}
    ref = next(iter(truth))
    for name, true_start in truth.items():
        err = (pos[name] - pos[ref]) - (true_start - truth[ref])
        assert abs(err) < 0.01, f"{name} senkron hatası {err * 1000:.0f} ms"

    tls = {tl.name.split(" - ")[0]: tl for tl in fr.p.timelines if not tl.name.endswith("Mikrofon")}
    mont, cut = tls["Montaj"], tls["Kaba Kurgu"]
    TL = mont.fps  # montaj adımı timeline'ı ana kameranın fps'ine uydurur (API izin veriyorsa)
    if LOCK_FPS:
        want = FPS
    elif PROJECT_HAS_TL:  # sadece timeline fps'i: tam sayı olmalı ve mikrofon kayıtlarından hızlı olmamalı
        want = CAM_FPS if CAM_FPS.is_integer() and CAM_FPS <= FPS else FPS
    else:  # mock projesi boş başlar: proje fps'i (kesirli dahil) değişebilir
        want = CAM_FPS
    assert TL == want and cut.fps == TL, f"montaj {TL:g} fps, kurgu {cut.fps:g} fps; beklenen {want:g}"
    mic_tl = next(tl for tl in fr.p.timelines if tl.name.endswith("Mikrofon"))
    assert mont.GetTrackCount("video") == n_cams and mont.GetTrackCount("audio") >= n_spk
    v_en = [mont.tracks["video"][i][0].enabled for i in range(n_cams)]
    assert v_en[0] and not any(v_en[1:]), v_en
    if lay:  # V1 genel plan, V2.. konuşmacılar; A1.. mikrofonlar, sonra kamera sesleri (kapalı)
        vnames = [os.path.basename(mont.tracks["video"][i][0].mpi.path) for i in range(n_cams)]
        assert vnames == ["GENEL_PLAN.mp4"] + [f"CAM{k + 1}_C001.mp4" for k in range(n_spk)], vnames
        assert mont.GetTrackCount("audio") == n_spk + n_cams, mont.GetTrackCount("audio")
        anames = [os.path.basename(mont.tracks["audio"][i][0].mpi.path) for i in range(n_spk + n_cams)]
        assert anames == [f"mic_konusmaci{k + 1}.wav" for k in range(n_spk)] + vnames, anames
        assert all(it.enabled for i in range(n_spk) for it in mont.tracks["audio"][i])
        assert not any(it.enabled for i in range(n_spk, n_spk + n_cams) for it in mont.tracks["audio"][i])
        assert mont.GetTrackName("video", 2) == "Kişi 1" and mont.GetTrackName("audio", n_spk + 1) == "Genel plan kamera sesi"
        assert all("ses_fazlasi" not in os.path.basename(it.mpi.path) for tr in mont.tracks["audio"] for it in tr)
        print("   ✓ çekim düzeni: V1 genel plan, konuşmacı kameraları, mikrofonlar ve kapalı kamera sesleri")

    # --- kaba kurguda parçalar arasında boşluk kalmamalı ---
    for ttype in ("video", "audio"):
        for tr in cut.tracks[ttype]:
            items_ = sorted(tr, key=lambda t: t.start)
            gaps = [b.start - a.end for a, b in zip(items_, items_[1:]) if b.start != a.end]
            assert not gaps, f"kaba kurguda {ttype} boşluk/çakışma: {gaps[:5]}"

    # --- kesim sonrası her kanal hâlâ senkron mu? ---
    def src_ref_time(ti):  # klibin kaynak giriş noktasının referans saatteki karşılığı
        return pos[os.path.basename(ti.mpi.path)] + ti.src / ti.mpi.fps

    by_rec = {}
    for ttype in ("video", "audio"):
        for track in cut.tracks[ttype]:
            for ti in track:
                by_rec.setdefault(ti.start, []).append(src_ref_time(ti))
    # farklı fps'li kamerada iki kare ızgarası arasındaki yuvarlama payı da eklenir (birikmez)
    other = [f for f in {CAM_FPS} | {it.mpi.fps for tr in cut.tracks["audio"] for it in tr} if f != TL]
    tol = 1.0 / TL + (1.0 / min(other) if other else 0.0) + 1e-6
    for rec, refs in by_rec.items():
        assert max(refs) - min(refs) <= tol, f"kayıt {rec}: kanallar arası kayma {max(refs) - min(refs):.3f}s"

    # --- konuşan mikrofon: her mikrofonda sadece sahibinin konuştuğu yerler açık mı? ---
    assert st["mics"]["timeline"] == mic_tl.name and st["cut"]["timeline"] == mic_tl.name
    pad = CFG["mics"]["pad_frames"] / TL
    owner = {f"mic_konusmaci{k + 1}.wav": k for k in range(n_spk)}
    owner["mic_kamera_arkasi.wav"] = 1

    clock = pos[ref] - truth[ref]  # take konumu → senaryonun referans saati farkı

    def in_turns(k, a, b, tol):  # [a, b) (take saati) aralığının k konuşmacısının sırasına düşen kısmı
        a, b = a - clock, b - clock
        return sum(max(0.0, min(b, e + tol) - max(a, s - tol)) for s, e, kk in turns if kk == k)

    n_off = 0
    for ti_idx, tr in enumerate(mic_tl.tracks["audio"], 1):
        items_ = sorted(tr, key=lambda t: t.start)
        assert all(b.start == a.end for a, b in zip(items_, items_[1:])), f"A{ti_idx}: mikrofon timeline'ında boşluk"
        names = {os.path.basename(t.mpi.path) for t in items_}
        if not names <= set(owner):
            continue  # müzik vb.
        k = owner[next(iter(names))]
        orig = sorted(cut.tracks["audio"][ti_idx - 1], key=lambda t: t.start)
        assert items_[0].start == orig[0].start and items_[-1].end == orig[-1].end, "mikrofon kanalının süresi değişti"
        on_t = on_in = all_in = 0.0
        for p in items_:
            c = next(o for o in orig if o.start <= p.start < o.end)
            assert abs(src_ref_time(p) - (src_ref_time(c) + (p.start - c.start) / TL)) < 1.01 / TL, "parça kaydı"
            a = src_ref_time(p)
            b = a + (p.end - p.start) / TL
            all_in += in_turns(k, a, b, 0.0)
            if os.environ.get("AUTOEDIT_DEBUG"):
                print(f"      A{ti_idx} {'AÇIK ' if p.enabled else 'kapalı'} kayıt {p.start - T0:4d}-{p.end - T0:4d}  ref {a:6.2f}-{b:6.2f}  kendi={in_turns(k, a, b, 0.0):.2f}s")
            if p.enabled:  # 5 karelik pay kesimle yan yana gelen diğer konuşmacıya taşabilir: çekirdeği ölç
                ca, cb = a + pad, b - pad
                if cb > ca:
                    on_t += cb - ca
                    on_in += in_turns(k, ca, cb, 0.3)
            else:
                n_off += 1
        prec, rec = on_in / max(on_t, 1e-6), 0.0
        if all_in:
            rec = sum(in_turns(k, src_ref_time(p), src_ref_time(p) + (p.end - p.start) / TL, 0.0)
                      for p in items_ if p.enabled) / all_in
        print(f"   mikrofon A{ti_idx} (konuşmacı {k + 1}): açık parçaların %{prec * 100:.0f}'i kendi konuşması, "
              f"konuşmasının %{rec * 100:.0f}'i açık")
        assert prec >= 0.85 and rec >= 0.9, (ti_idx, prec, rec)
    assert n_off > 0, "hiç kapalı ses parçası yok"

    # --- görsel plan: türüne göre renkli marker ve Excel listesi ---
    colors = {m[0] for m in mic_tl.markers.values()}
    assert os.path.exists(os.path.join(work, "_AutoEdit", "gorsel_plan.csv")), "görsel plan listesi yazılmadı"
    assert {"Green", "Yellow", "Purple", "Blue", "Pink"} <= colors, f"görsel plan marker'ları eksik: {colors}"
    cands = json.load(open(os.path.join(work, "_AutoEdit", "kesim_adaylari.json")))
    joined = [c for c in cands if c["kind"] == "filler" and not c["safe"]]
    clean_f = [c for c in cands if c["kind"] == "filler" and c["safe"]]
    assert joined and clean_f, "yapışık ve temiz dolgu ayrımı yapılmadı"
    content = [c for c in cands if c["kind"] == "content"]
    words_ = [c for c in cands if c["kind"] == "word"]
    if review:  # söz dolgusu: varsayılan olarak hepsi onay ekranında, otomatik kesilmez
        assert len(words_) == 2 and not any(c["safe"] for c in words_), words_
    if review:
        assert len(content) == 1 and not content[0]["safe"] and not content[0]["approved"], \
            f"içerik bloğu onay ekranında kontrol gerektirmeli: {content}"
    else:
        assert not content, "Claude'a bağlanılamıyorken içerik bloğu adayı çıkmamalı"
    v_items = sum(len(tr) for tr in cut.tracks["video"])
    dur = max(ti.end for tr in cut.tracks["video"] for ti in tr) - T0
    mdur = max(ti.end for tr in mont.tracks["video"] for ti in tr) - T0
    pack = os.path.exists(os.path.join(work, "_AutoEdit", "yayin", "yayin_paketi.md"))
    thumbs = [f for f in os.listdir(os.path.join(work, "_AutoEdit", "yayin")) if f.endswith(".jpg")]
    print(f"\n✓ {n_cams} kamera / {n_spk} mikrofon: montaj {mdur / TL:.1f}s → kurgu {dur / TL:.1f}s, "
          f"{v_items} video klibi, {len(cands)} aday ({len(joined)} yapışık dolgu şüpheli), "
          f"yayın paketi={pack}, thumbnail={len(thumbs)}, onay ekranı={reviewed.get('n', '-')}")
    assert mdur / TL - dur / TL > 4, "yeterince kesim yapılmadı"
    if review:
        assert all(c["approved"] for c in joined), "onay ekranı kararları uygulanmadı"
        assert mont.tc is not None, "Resolve'da göster çalışmadı"
    return fr, work


def test_open_timeline(fr, work):
    """Madde 2: kullanıcının kendi timeline'ını kaynak olarak kullan."""
    global CFG
    tl = next(t for t in fr.p.timelines if t.name.startswith("Kaba Kurgu"))
    fr.p.current = tl
    log = util.Log(lambda s: print(s))
    before = len(fr.p.timelines)
    pipeline.Pipeline(ResolveContext(fr), CFG, work, log).run(["analyze", "roughcut"], source="timeline")
    assert len(fr.p.timelines) == before + 1
    print("✓ açık timeline'dan analiz + kesim")


if __name__ == "__main__":
    base = sys.argv[1]
    run_scenario(os.path.join(base, "s1"), 1, 2, offscreen=True, review=True)
    run_scenario(os.path.join(base, "s2"), 3, 2)
    fr, work = run_scenario(os.path.join(base, "s3"), 4, 3)
    run_scenario(os.path.join(base, "s4"), 4, 3, with_layout=True)
    test_open_timeline(fr, work)
    print("\nTÜM SENARYOLAR BAŞARILI")
