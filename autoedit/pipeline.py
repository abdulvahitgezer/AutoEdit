"""AutoEdit iş akışı. Adımlar _AutoEdit/state.json üzerinden bilgi paylaşır, ayrı ayrı çalıştırılabilir.

Kaynak "klasör" ise:   organize → sync → assemble (senkron montaj timeline'ı) → ...
Kaynak "timeline" ise: açık timeline doğrudan analiz edilir (ilk üç adım atlanır).

Sonrası her iki durumda aynı:
  analyze  — timeline'daki konuşma kanallarının karışımı → Whisper + sessizlik/ııı analizi
  roughcut — güven puanlı kesim adayları → (onay ekranı) → yeni kaba kurgu timeline'ı
  mics     — her mikrofonda sahibinin konuşmadığı yerler bölünüp kapatılır (timeline kopyasında)
  concepts — görsel plan: kişi / haber / kavram / veri / yaratıcı görsel yerleri → renkli marker + gorsel_plan.md/.csv
  publish  — başlık, açıklama, bölümler, etiket, hashtag, thumbnail adayları → yayin_paketi.md
  color    — pozlama / beyaz dengesi / cilt tonu CDL
"""
import json
import os
import time

from . import candidates as cmod
from . import classify, layout, micsplit, otiocut, report, sessions, textcut
from .timemap import TimeMap, build_captions, captions_to_srt
from .util import Cancelled, State, claude_available, reset_cancel, run_worker

STEP_ORDER = ["organize", "sync", "assemble", "analyze", "roughcut", "mics", "concepts", "publish", "color"]
FOLDER_ONLY = {"organize", "sync", "assemble"}
STEP_LABELS = {
    "organize": "1 · Klasörleme",
    "sync": "2 · Kamera-mikrofon senkronu",
    "assemble": "3 · Senkron montaj timeline'ı",
    "analyze": "4 · Transkript ve sessizlik analizi",
    "roughcut": "5 · Kaba kurgu (onaylı)",
    "mics": "6 · Konuşan mikrofon",
    "concepts": "7 · Görsel plan",
    "publish": "8 · Yayın paketi",
    "color": "9 · Renk düzeltme",
}
# Genel ilerleme yüzdesi için adımların yaklaşık göreli süresi (Whisper analizi en uzunu)
STEP_WEIGHTS = {"organize": 3, "sync": 12, "assemble": 5, "analyze": 45,
                "roughcut": 10, "mics": 8, "concepts": 10, "publish": 12, "color": 10}


class Pipeline:
    def __init__(self, rctx, cfg, root, log, reviewer=None, progress=None, namer=None):
        """reviewer: onay ekranı geri çağrısı — reviewer(info) -> güncellenmiş aday listesi ya da None (iptal).
        Verilmezse sadece güvenli adaylar otomatik onaylanır.
        progress: ilerleme geri çağrısı — progress(dict), bkz. _report.
        namer: kesimle yeni timeline oluşturulmadan önce adı sorar —
        namer({"step", "label", "default"}) -> ad ya da None (iptal). Verilmezse varsayılan ad kullanılır."""
        self.progress = progress
        self.namer = namer
        self._plan, self._cur, self._frac, self._span, self._note = [], 0, 0.0, (0.0, 1.0), ""
        log.progress = self._worker_progress
        self.r = rctx
        self.cfg = cfg
        self.root = os.path.abspath(os.path.expanduser(root))
        self.log = log
        self.reviewer = reviewer
        self.state = State(self.root)
        log.attach_file(self.state.file("autoedit.log"))
        self.bins = cfg["organize"]["bins"]
        self.name = os.path.basename(self.root.rstrip("/"))

    # ------------------------------------------------------------------
    def run(self, steps, source="folder", stop_flag=lambda: False, skip=lambda s: False):
        """stop_flag(): True ise sıradaki adımdan önce durur. skip(adım): True ise o adım atlanır."""
        reset_cancel()
        steps = [s for s in STEP_ORDER if s in steps]
        if source == "timeline":
            tl = self.r.project.GetCurrentTimeline()
            if not tl:
                raise RuntimeError("Açık timeline yok")
            if self.state.get("source_timeline") != tl.GetName():
                self.state.data.pop("analysis", None)
                self.state.data.pop("cut", None)
            self.state["source_timeline"] = tl.GetName()
            skipped = [s for s in steps if s in FOLDER_ONLY]
            steps = [s for s in steps if s not in FOLDER_ONLY]
            if skipped:
                self.log(f"Kaynak: açık timeline '{tl.GetName()}' (klasör adımları atlandı)")
        needs_an = {"roughcut", "concepts", "publish"} & set(steps)
        if needs_an and "analyze" not in steps and not self._analysis_valid():
            steps.insert(steps.index(min(needs_an, key=STEP_ORDER.index)), "analyze")
        t0 = time.time()
        failed, complete = [], True
        self._plan = steps
        for i, s in enumerate(steps):
            if stop_flag():
                self.log("Durduruldu.")
                self._cur, self._frac = i, 0.0
                self._finish("Durduruldu", complete=False)
                return
            if skip(s):
                self.log(f"━━ {STEP_LABELS[s]} — kullanıcı tarafından atlandı ━━")
                continue
            self._cur, self._frac, self._span, self._note = i, 0.0, (0.0, 1.0), ""
            self._report()
            self.log(f"━━ {STEP_LABELS[s]} ━━")
            try:
                getattr(self, "step_" + s)()
            except Cancelled:
                self.log(f"  ■ {STEP_LABELS[s]} yarıda durduruldu.")
                self._finish(f"Durduruldu — {STEP_LABELS[s]} yarıda kesildi", complete=False)
                return
            except Exception as exc:  # bir adım patlarsa diğerleri yine çalışsın
                failed.append(s)
                self.log(f"  ✖ {STEP_LABELS[s]} başarısız: {exc}")
                if s in ("assemble", "analyze"):  # sonrakiler buna bağlı
                    self.log("  Sonraki adımlar bu adıma bağlı olduğu için durduruldu.")
                    complete = False
                    break
        status = f"{len(failed)} adım hatalı: {', '.join(failed)}" if failed else "tüm adımlar tamam"
        self.log(f"✔ Bitti ({time.time() - t0:.0f} sn, {status}). Log: {self.state.file('autoedit.log')}")
        self._finish(f"Bitti — {status}", error=bool(failed), complete=complete)

    # ------------------------------------------------------------------ ilerleme
    def _report(self, frac=None, note=None, waiting=False):
        """Panele {index, count, step, label, step_frac, overall, note, waiting, done, error} gönderir.
        overall: seçili adımların STEP_WEIGHTS ağırlığıyla tahmini genel oran (0-1)."""
        if frac is not None:
            self._frac = max(self._frac, min(1.0, frac))  # geri gitmesin
        if note is not None:
            self._note = note
        if not self.progress or not self._plan or self._cur >= len(self._plan):
            return
        s = self._plan[self._cur]
        total = sum(STEP_WEIGHTS[x] for x in self._plan)
        done = sum(STEP_WEIGHTS[x] for x in self._plan[:self._cur])
        self._emit({"index": self._cur + 1, "count": len(self._plan), "step": s, "label": STEP_LABELS[s],
                    "step_frac": self._frac, "overall": (done + STEP_WEIGHTS[s] * self._frac) / total,
                    "note": self._note, "waiting": waiting, "done": False, "error": False})

    def _finish(self, note, error=False, complete=True):
        if not self.progress or not self._plan:
            return
        total = sum(STEP_WEIGHTS[x] for x in self._plan)
        reached = sum(STEP_WEIGHTS[x] for x in self._plan[:self._cur]) + STEP_WEIGHTS[self._plan[self._cur]] * self._frac
        self._emit({"index": len(self._plan) if complete else self._cur + 1, "count": len(self._plan),
                    "step": None, "label": "", "step_frac": 1.0, "overall": 1.0 if complete else reached / total,
                    "note": note, "waiting": False, "done": True, "error": error})

    def _emit(self, info):
        try:
            self.progress(info)
        except Exception:
            pass

    def _sub(self, a, b, note=None):
        """Adımın [a, b] aralığı bir worker'a ait: worker'ın 0-1 ilerlemesi bu aralığa yayılır."""
        self._span = (a, b)
        self._report(a, note)

    def _worker_progress(self, p):
        a, b = self._span
        self._report(a + (b - a) * p)

    def _cats(self):
        cats = self.state.get("categories")
        if not cats:
            cats = classify.scan(self.root, self.cfg["organize"]["keywords"], self.cfg["organize"].get("sponsors"))
            self.state["categories"] = cats
        return cats

    # ------------------------------------------------------------------ 1
    def step_organize(self):
        ocfg = self.cfg["organize"]
        scanned = classify.scan(self.root, ocfg["keywords"], ocfg.get("sponsors"))
        total = sum(len(v) for v in scanned.values())
        if not total:
            raise RuntimeError(f"Klasörde medya bulunamadı: {self.root}")
        for cat, paths in scanned.items():
            if paths:
                self.log(f"  {classify.bin_for(cat, self.bins)}: {len(paths)} dosya")
        self._report(0.2, "Dosyalar diskte düzenleniyor")
        placed = classify.organize_on_disk(self.root, scanned, ocfg["disk_mode"], self.log)
        self.state["categories"] = placed
        for k in ("takes", "analysis", "cut", "source_timeline"):
            self.state.data.pop(k, None)
        self.state.save()
        self._report(0.6, "Resolve bin'lerine aktarılıyor")
        for cat, paths in placed.items():
            if paths:
                self.r.import_to_bin(classify.bin_for(cat, self.bins), paths, self.log)
        self.log(f"  {total} dosya Resolve bin'lerine yerleştirildi")

    # ------------------------------------------------------------------ 2
    def _layout(self, paths):
        """Panelde kaydedilen çekim düzeni, dosya adları tam yollara çevrilmiş (yoksa None)."""
        lay = self.state.get("layout")
        if not lay:
            return None
        res, missing = layout.resolve(lay, paths)
        if missing:
            raise RuntimeError(f"Çekim düzenindeki dosyalar klasörde yok: {', '.join(missing)} — "
                               "Çekim düzeni sayfasını kontrol edip yeniden kaydedin")
        return res

    def step_sync(self):
        cats = self._cats()
        videos, audios = sorted(cats.get("raw_video", [])), sorted(cats.get("raw_audio", []))
        if not videos:
            raise RuntimeError("Ham video yok")
        lay = self._layout(videos + audios)
        if lay:
            vids = lay["wide"] + [sp["video"] for sp in lay["speakers"] if sp["video"]]
            auds = [sp["audio"] for sp in lay["speakers"] if sp["audio"]]
            self.log(f"  Çekim düzeni: {len(lay['speakers'])} konuşmacı, {len(lay['wide'])} genel plan dosyası")
            left = [os.path.basename(p) for p in videos + audios if p not in vids + auds]
            if left:
                self.log(f"  Düzende olmayan dosyalar senkrona ve montaja alınmadı: {', '.join(left)}")
            videos, audios = vids, auds
        if audios:
            self._sub(0.0, 0.7, f"{len(videos)} video × {len(audios)} ses eşleniyor")
            res = run_worker(self.cfg, "sync", {"videos": videos, "audios": audios}, self.log)
            pairs, durations = res["pairs"], res["durations"]
        else:
            self.log("  Harici mikrofon kaydı yok — kamera sesleri kullanılacak")
            pairs, durations = [], {}
        if any(v not in durations for v in videos):
            self._sub(0.7, 0.75, "Klip süreleri okunuyor")
            pr = run_worker(self.cfg, "probe", {"paths": [v for v in videos if v not in durations]}, self.log)
            for it in pr["items"]:
                durations[it["path"]] = it["duration"]
        takes, orphans = sessions.build_takes(videos, audios, pairs, durations)
        for m in orphans:
            self.log(f"  ⚠ {os.path.basename(m)} hiçbir kamerayla eşleşmedi — elle kontrol edin")

        multi = [c["path"] for t in takes if len(t["cameras"]) > 1 for c in t["cameras"]]
        if lay:  # genel plan ve kamera sırası düzenden: önce genel plan, sonra konuşmacılar tablodaki sırayla
            order = {p: i for i, p in enumerate(lay["wide"] + [sp["video"] for sp in lay["speakers"] if sp["video"]])}
            for t in takes:
                t["cameras"].sort(key=lambda c: order.get(c["path"], len(order)))
                for c in t["cameras"]:
                    c["wide"] = c["path"] in lay["wide"]
            if len(takes) > 1:
                self.log("  ⚠ Kameraların hepsi tek çekimde birleşmedi: senkronlanamayan kamera ayrı take olarak "
                         "arkaya eklenecek. Kamera sesini ve mikrofon eşleşmesini kontrol edin")
        elif multi:
            self.log("  Çok kameralı take var — genel plan kamerası aranıyor")
            self._sub(0.75, 1.0, "Genel plan kamerası aranıyor (yüz analizi)")
            st = run_worker(self.cfg, "faces", {"paths": multi}, self.log)["stats"]
            for t in takes:
                if len(t["cameras"]) > 1:
                    # genel plan: en çok yüz, eşitlikte en küçük yüz
                    t["cameras"].sort(key=lambda c: (-round(st.get(c["path"], {}).get("faces", 0)),
                                                     st.get(c["path"], {}).get("face_area", 1),
                                                     os.path.basename(c["path"])))
                    t["cameras"][0]["wide"] = True
        for i, t in enumerate(takes, 1):
            cams = ", ".join(os.path.basename(c["path"]) + (" (genel plan)" if c.get("wide") else "")
                             for c in t["cameras"])
            mics = ", ".join(f"{os.path.basename(m['path'])} {m['pos'] - t['start']:+.2f}s" for m in t["mics"]) or "kamera sesi"
            self.log(f"  Take {i}: {sessions.describe(t)} — kameralar: {cams} | mikrofonlar: {mics}")
        self.state["takes"] = takes

    def _takes(self):
        takes = self.state.get("takes")
        if not takes:
            self.step_sync()
            takes = self.state["takes"]
        return takes

    # ------------------------------------------------------------------ 3
    def _camera_fps(self, takes):
        """Ana kameranın fps'i: kamera klipleri arasında toplam süresi en uzun olan fps."""
        total = {}
        for t in takes:
            for cam in t["cameras"]:
                f = self.r.clip_fps(self.r.item_for(cam["path"]), 0.0)
                if f > 0:
                    total[f] = total.get(f, 0.0) + cam["dur"]
        return max(total, key=total.get) if total else None

    def _refresh_audio_fps(self, takes, fps):
        """Proje fps'i değişti: daha önce alınmış ses dosyaları eski fps'le sayılıyor, yeniden al.
        Proje fps'i sadece projede timeline yokken değiştiği için bu klipler henüz hiçbir yerde kullanılmıyor."""
        n = 0
        for path in sorted({m["path"] for t in takes for m in t["mics"]}):
            if abs(self.r.clip_fps(self.r.item_for(path), fps) - fps) > 0.01:
                if self.r.reimport(path) is None:
                    self.log(f"  ⚠ {os.path.basename(path)} yeniden alınamadı — sesinde kare dönüşümü yapılacak")
                n += 1
        if n:
            self.log(f"  {n} ses dosyası yeni fps'le medya havuzuna yeniden alındı")

    def step_assemble(self):
        takes = self._takes()
        cam_fps = self._camera_fps(takes)
        proj_fps = float(self.r.project.GetSetting("timelineFrameRate") or 0)
        # Proje fps'i değişmezse (projede timeline var) sadece timeline'ın fps'i değişebilir; havuzdaki ses
        # dosyaları ise proje fps'iyle sayılmaya devam eder. Timeline onlardan hızlı olursa ses parçaları tam
        # kareye oturmaz, bu yüzden harici mikrofon varken timeline proje fps'inin üstüne çıkarılmaz.
        has_mics = any(t["mics"] for t in takes)
        allow_custom = not (has_mics and cam_fps and cam_fps > proj_fps + 0.01)
        tl = self.r.new_timeline(f"Montaj - {self.name}", self.bins["timeline"], fps=cam_fps,
                                 allow_custom=allow_custom)
        fps = self.r.timeline_fps(tl)
        if cam_fps and abs(fps - cam_fps) > 0.01:
            why = ("timeline'ı olan projede proje fps'i değiştirilemiyor ve harici mikrofon kayıtları "
                   f"{proj_fps:g} fps'le alındı" if not allow_custom else
                   "Resolve API timeline'ı olan projede proje fps'ini değiştiremiyor, timeline'a da kesirli fps veremiyor")
            self.log(f"  ⚠ Kamera {cam_fps:g} fps ama timeline {fps:g} fps kaldı ({why}). Kurgu yine boşluksuz ve "
                     "senkron olur ama kare dönüşümü yapılır; en iyisi boş bir projeyi kamera fps'iyle açıp yeniden çalıştırmak")
        elif cam_fps and abs(proj_fps - cam_fps) > 0.01:
            self.log(f"  Timeline fps'i ana kameraya uyduruldu: {proj_fps:g} → {fps:g} fps")
            if abs(float(self.r.project.GetSetting("timelineFrameRate") or 0) - fps) < 0.01:
                self._refresh_audio_fps(takes, fps)
        lay = self._layout([c["path"] for t in takes for c in t["cameras"]] + [m["path"] for t in takes for m in t["mics"]])
        plan = layout.tracks(lay) if lay else None
        if plan:
            n_video, n_audio = plan["n_video"], plan["n_audio"]
            self.r.ensure_tracks(tl, n_video, plan["subtypes"])
        else:
            n_video = max(len(t["cameras"]) for t in takes)
            n_audio = max(1, max(len(t["mics"]) for t in takes))
            self.r.ensure_tracks(tl, n_video, ["mono"] * n_audio)
        wide = set(lay["wide"]) if lay else set()
        place, cursor, take_marks = [], 0, []
        for ti, t in enumerate(takes, 1):
            start, end = t["start"], t["end"]
            for k, cam in enumerate(t["cameras"]):
                mpi = self.r.item_for(cam["path"])
                cfps = self.r.clip_fps(mpi, fps)
                if abs(cfps - fps) > 0.01:
                    self.log(f"  ⚠ {os.path.basename(cam['path'])} {cfps:g} fps, timeline {fps:g} fps — "
                             "bu klipte kare dönüşümü yapılacak")
                rec = cursor + round((cam["pos"] - start) * fps)
                frames = round((min(cam["pos"] + cam["dur"], end) - cam["pos"]) * fps)
                try:
                    frames = min(frames, int(int(mpi.GetClipProperty("Frames")) * fps / cfps))
                except (TypeError, ValueError):
                    pass
                track = plan["video"].get(cam["path"], k + 1) if plan else k + 1
                on = (cam["path"] in wide) if wide else track == 1
                place.append({"mpi": mpi, "type": "video", "track": track, "rec": rec, "src_start": 0,
                              "frames": frames, "enabled": on, "unit_fps": cfps})
                ctype = mpi.GetClipProperty("Type")
                if plan and cam["path"] in plan["cam_audio"] and (ctype is None or "Audio" in str(ctype)):
                    place.append({"mpi": mpi, "type": "audio", "track": plan["cam_audio"][cam["path"]], "rec": rec,
                                  "src_start": 0, "frames": frames, "enabled": False, "unit_fps": cfps})
            mics = t["mics"]
            if not mics:  # harici mikrofon yoksa kamera sesi
                cam = t["cameras"][0]
                mics = [{"path": cam["path"], "pos": cam["pos"], "dur": cam["dur"]}]
            for j, m in enumerate(mics):
                a = max(m["pos"], start)
                b = min(m["pos"] + m["dur"], end)
                if b - a < 0.5:
                    continue
                mpi = self.r.item_for(m["path"])
                mfps = self.r.clip_fps(mpi, fps)
                place.append({"mpi": mpi, "type": "audio",
                              "track": plan["mic"].get(m["path"], j + 1) if plan else j + 1,
                              "rec": cursor + round((a - start) * fps),
                              "src_start": round((a - m["pos"]) * mfps), "frames": round((b - a) * fps),
                              "unit_fps": mfps})
            take_marks.append((cursor, ti, t))
            cursor += round((end - start) * fps)
        self._report(0.4, f"{len(place)} klip timeline'a yerleştiriliyor")
        added = self.r.place(tl, place, self.log)
        if plan:
            for (ttype, idx), nm in plan["names"].items():
                try:
                    tl.SetTrackName(ttype, idx, nm)
                except Exception:
                    pass
        if len(takes) > 1 or n_video > 1:
            for frame, ti, t in take_marks:
                self.r.add_marker(tl, frame, "Cyan", f"Take {ti}", sessions.describe(t))
        self.state["source_timeline"] = tl.GetName()
        self.state.data.pop("analysis", None)
        self.state.data.pop("cut", None)
        self.state.save()
        extra = (f" Kamera açıları V1-V{n_video}'de üst üste; V1 = genel plan, diğerleri kapalı. "
                 "Açı değiştirmek için ilgili klibi açın (D tuşu).") if n_video > 1 else ""
        if plan and plan["cam_audio"]:
            extra += " Kamera sesleri mikrofonlardan sonraki kanallarda, kapalı."
        self.log(f"  '{tl.GetName()}': {added} klip, {cursor / fps / 60:.1f} dk, "
                 f"{n_video} video / {n_audio} ses kanalı.{extra}")

    # ------------------------------------------------------------------ analiz
    def _source_tl(self):
        name = self.state.get("source_timeline")
        tl = self.r.find_timeline(name) if name else None
        if tl is None:
            tl = self.r.project.GetCurrentTimeline()
            if tl is None:
                raise RuntimeError("Analiz edilecek timeline yok — önce montaj adımını çalıştırın ya da bir timeline açın")
            self.state["source_timeline"] = tl.GetName()
        return tl

    def _analysis_valid(self):
        p = self.state.get("analysis")
        return bool(p and os.path.exists(p) and self.state.get("analysis_timeline") == self.state.get("source_timeline"))

    def _speech_tracks(self, items):
        want = self.cfg["speech"].get("analysis_tracks", "auto")
        audio = [i for i in items if i["type"] == "audio" and i.get("mpi") and i["enabled"] and i.get("track_on", True)]
        if isinstance(want, list):
            return [i for i in audio if i["track"] in want]
        music = set(self._cats().get("music", [])) if os.path.isdir(self.root) else set()
        kw = self.cfg["organize"]["keywords"]
        music_tracks = {i["track"] for i in audio
                        if i["path"] in music or classify.classify_file(os.path.basename(i["path"] or ""), kw) == "music"}
        if music_tracks:
            self.log(f"  Müzik kanalı analizden çıkarıldı: A{', A'.join(map(str, sorted(music_tracks)))}")
        return [i for i in audio if i["track"] not in music_tracks]

    def step_analyze(self):
        tl = self._source_tl()
        fps = self.r.timeline_fps(tl)
        items = self.r.read_timeline(tl)
        speech = self._speech_tracks(items)
        if not speech:
            raise RuntimeError("Timeline'da analiz edilecek ses klibi yok")
        tracks = sorted({i["track"] for i in speech})
        total = max(i["end"] for i in items if i.get("mpi")) / fps
        self.log(f"  '{tl.GetName()}': A{', A'.join(map(str, tracks))} kanalları analiz ediliyor ({total / 60:.1f} dk)")
        mix = self.state.file("analiz", "analiz_karisimi.wav")
        self._sub(0.0, 0.12, "Konuşma kanalları birleştiriliyor")
        run_worker(self.cfg, "mixdown", {
            "sources": [{"path": i["path"], "src_start": i["src_in"], "dur": (i["end"] - i["start"]) / fps,
                         "dst_start": i["start"] / fps} for i in speech],
            "out": mix, "duration": total}, self.log)
        self._sub(0.12, 0.98, f"Whisper transkript çıkarıyor ({total / 60:.1f} dk ses)")
        res = run_worker(self.cfg, "speech", {"path": mix}, self.log)
        res["duration"] = total
        jpath = self.state.file("analiz", "analiz.json")
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        with open(self.state.file("transkript", f"{self.name}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(f"[{report.fmt_ts(s['start'])}] {s['text']}" for s in res["segments"]))
        with open(self.state.file("transkript", f"{self.name}_montaj.srt"), "w", encoding="utf-8") as f:
            f.write(captions_to_srt(build_captions(res["words"])))
        self._sub(0.98, 1.0, "Tekrarlar aranıyor")
        self._ensure_repeats(res, jpath)
        self.state.data.update(analysis=jpath, analysis_timeline=tl.GetName(), analysis_fps=fps)
        self.state.data.pop("cut", None)
        self.state.save()
        self.log(f"  Transkript: {self.state.file('transkript')}")

    def _ensure_repeats(self, an, jpath=None):
        """Analizde akustik tekrar / kısa duraklama taraması yoksa analiz karışımı üzerinde çalıştırıp kaydeder
        (eski analizler için Whisper'ı yeniden çalıştırmaya gerek kalmaz)."""
        todo = []
        if "repeats" not in an and self.cfg.get("repeats", {}).get("enabled", True):
            todo.append("repeats")
        sc = self.cfg["speech"]
        want = {"rel_db": float(sc.get("pause_rel_db", 16)), "hole_ms": float(sc.get("pause_hole_ms", 0)),
                "min_ms": float(sc.get("pause_min_ms", 60))}
        if sc.get("pause_cut", True) and ("pauses" not in an or an.get("pauses_cfg") != want):
            todo.append("pauses")  # yok ya da başka ayarla hesaplanmış
        if not todo:
            return an
        mix = os.path.join(self.state.dir, "analiz", "analiz_karisimi.wav")
        if not os.path.exists(mix):
            self.log("  ⚠ Analiz ses karışımı bulunamadı — tekrar / duraklama taraması atlandı (4. adımı yeniden çalıştırın)")
            return an
        for cmd in todo:
            res = run_worker(self.cfg, cmd, {"path": mix}, self.log)
            an[cmd] = res[cmd]
            if cmd == "pauses":
                an["pauses_cfg"] = res.get("pauses_cfg")
        jpath = jpath or self.state.get("analysis")
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(an, f, ensure_ascii=False)
        return an

    def _ensure_content(self, an):
        """Claude'dan 5 sn+ içerik bloklarını (çekim arası konuşma, uzun yeniden çekim) alıp analizde saklar.
        Claude'a bağlanılamazsa ya da çağrı başarısız olursa adım sessizce atlanır, kaba kurgu diğer adaylarla sürer."""
        cc = self.cfg.get("content_cut", {})
        if not cc.get("enabled", True) or not an.get("segments"):
            return an
        want = {"model": cc.get("model") or self.cfg["concepts"]["model"], "min_sec": float(cc.get("min_sec", 5.0))}
        if "content_blocks" in an and an.get("content_cfg") == want:
            return an
        if not claude_available(self.cfg):
            self.log("  İçerik bloğu önerisi atlandı: Claude API anahtarı yok (anthropic_key dosyası / ANTHROPIC_API_KEY) "
                     "ve concepts.provider = \"anthropic\"")
            return an
        try:
            res = run_worker(self.cfg, "content", {"segments": an["segments"]}, self.log)
        except Cancelled:
            raise
        except Exception as exc:
            self.log(f"  ⚠ İçerik bloğu önerisi atlandı: {exc}")
            return an
        an["content_blocks"], an["content_cfg"] = res["content_blocks"], res.get("content_cfg", want)
        with open(self.state["analysis"], "w", encoding="utf-8") as f:
            json.dump(an, f, ensure_ascii=False)
        return an

    def _ensure_words(self, an):
        """Claude'dan söz dolgusu seçimini ("yani, işte, hani…" hangileri atılır) alıp analizde saklar.
        Claude'a bağlanılamazsa adım sessizce atlanır."""
        wc = self.cfg.get("word_cut", {})
        if not wc.get("enabled", True) or not an.get("words"):
            return an
        want = {"model": wc.get("model") or self.cfg["concepts"]["model"]}
        if "word_cuts" in an and (an.get("word_cut_cfg") or {}).get("model") == want["model"]:
            return an
        if not claude_available(self.cfg):
            self.log("  Söz dolgusu seçimi atlandı: Claude'a bağlanılamıyor")
            return an
        try:
            res = run_worker(self.cfg, "wordcut", {"words": an["words"], "segments": an["segments"]}, self.log)
        except Cancelled:
            raise
        except Exception as exc:
            self.log(f"  ⚠ Söz dolgusu seçimi atlandı: {exc}")
            return an
        an["word_cuts"], an["word_cut_cfg"] = res["word_cuts"], res.get("word_cut_cfg", want)
        with open(self.state["analysis"], "w", encoding="utf-8") as f:
            json.dump(an, f, ensure_ascii=False)
        return an

    def _analysis(self):
        with open(self.state["analysis"], encoding="utf-8") as f:
            return json.load(f)

    # ------------------------------------------------------------------ 5 kaba kurgu
    def step_roughcut(self):
        sc = self.cfg["speech"]
        an = self._analysis()
        tl = self._source_tl()
        fps = self.r.timeline_fps(tl)
        total_frames = round(an["duration"] * fps)
        self._sub(0.0, 0.05, "Tekrar ve duraklamalar aranıyor")
        an = self._ensure_repeats(an)
        self._sub(0.05, 0.12, "Claude içerik bloklarını arıyor")
        an = self._ensure_content(an)
        self._sub(0.12, 0.16, "Claude söz dolgularını seçiyor")
        an = self._ensure_words(an)
        self._report(0.16, "Kesim adayları puanlanıyor")
        cands = cmod.build(an, self.cfg, fps)
        cands = self._add_text_cuts(cands, an, fps)
        summ = cmod.summary(cands, fps, total_frames)
        self.log(f"  {summ['total']} aday: {summ['safe']} güvenli, {summ['review']} kontrol gerektiriyor")

        if sc["mode"] == "mark":
            colors = {"silence": "Blue", "filler": "Red", "unknown": "Yellow", "text": "Pink", "repeat": "Cyan",
                      "pause": "Sky", "retake": "Fuchsia", "cue": "Sand", "content": "Cocoa", "word": "Lavender", "language": "Rose"}
            for c in cands:
                self.r.add_marker(tl, round(c["start"] * fps), colors[c["kind"]],
                                  f"{'✓' if c['safe'] else '?'} {c['kind']} %{c['score']}", c["reason"],
                                  round((c["end"] - c["start"]) * fps))
            self._save_cands(cands)
            self.log(f"  'Sadece işaretle' modu: {len(cands)} marker eklendi, kesim yapılmadı")
            return

        if sc.get("review", True) and self.reviewer:
            self.log("  Onay ekranı açıldı — kontrol edip 'Uygula'ya basın")
            self._report(0.18, "Onay ekranında kararınız bekleniyor", waiting=True)
            reviewed = self.reviewer({"cands": cands, "fps": fps, "total_frames": total_frames,
                                      "jump": lambda frame: self.r.jump(tl, frame)})
            if reviewed is None:
                self._save_cands(cands)
                self.log("  Onay ekranında iptal edildi — timeline oluşturulmadı")
                return
            cands = reviewed
        self._save_cands(cands)
        name = self._ask_name("roughcut", f"Kaba Kurgu - {self.name} - {time.strftime('%d.%m %H.%M')}")
        if name is None:
            self.log("  Timeline adı sorusunda iptal edildi — timeline oluşturulmadı")
            return
        self._report(0.2, "Yeni kaba kurgu timeline'ı kuruluyor")
        self.apply_cut(cands, tl, fps, total_frames, name)

    def _add_text_cuts(self, cands, an, fps):
        """Metin kurgu sayfasında silinen kelimeleri kesim adaylarına ekler."""
        if not self.cfg["speech"].get("text_cut", True):
            return cands
        if not os.path.exists(os.path.join(self.state.dir, textcut.EDIT_FILE)):
            return cands
        text = textcut.load(self.state.dir, an)
        if text is None:
            self.log("  ⚠ Metin kurgu düzenlemesi eski bir analize ait — yok sayıldı, metni yeniden düzenleyin")
            return cands
        extra = textcut.candidates(an, text, self.cfg, fps)
        if not extra:
            return cands
        mark = self.cfg["speech"].get("mode") == "mark"
        for c in extra:
            c.update(safe=True, approved=not mark)
        cands = sorted(cands + extra, key=lambda c: c["start"])
        for i, c in enumerate(cands):
            c["id"] = i
        sec = sum(c["cut_end"] - c["cut_start"] for c in extra)
        self.log(f"  Metin kurgu: {len(extra)} silinen bölüm ({sec:.1f} sn) kesimlere eklendi")
        return cands

    def _ask_name(self, step, default):
        """Kesimle oluşturulacak yeni timeline'ın adını kullanıcıya sorar (namer yoksa varsayılan)."""
        if not self.namer:
            return default
        self._report(note="Yeni timeline'ın adı bekleniyor", waiting=True)
        name = self.namer({"step": step, "label": STEP_LABELS[step], "default": default})
        self._report(note="")
        if name is None:
            return None
        name = " ".join(str(name).split()) or default
        self.log(f"  Yeni timeline adı: '{name}'")
        return name

    def _save_cands(self, cands):
        with open(self.state.file("kesim_adaylari.json"), "w", encoding="utf-8") as f:
            json.dump(cands, f, ensure_ascii=False, indent=1)

    def _via_otio(self, src_tl, name, fps, make, stem):
        """Yeni timeline'ı OTIO üzerinden tek seferde kurar: kaynak dışa aktarılır, make(otio) ile
        dönüştürülür, içe aktarılıp doğrulanır. Olmazsa None döner (çağıran eski yola düşer).
        Dönüş: (timeline, klip sayısı)."""
        src_path = self.state.file(f"{stem}_kaynak.otio")
        if not self.r.export_otio(src_tl, src_path):
            self.log("  Timeline OTIO olarak dışa aktarılamadı — klipler tek tek eklenecek (uzun sürebilir)")
            return None
        with open(src_path, encoding="utf-8") as f:
            src = json.load(f)
        why = otiocut.unsupported(src)
        if why:
            self.log(f"  {why} — klipler tek tek eklenecek (uzun sürebilir)")
            return None
        res = make(src)
        n = sum(c for _, _, c in res["counts"])
        out_path = self.state.file(f"{stem}.otio")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res["otio"], f, ensure_ascii=False)
        self._report(0.4, f"{n} parçalık timeline içe aktarılıyor (büyük timeline'da birkaç dakika sürer)")
        t0 = time.time()
        tl = self.r.import_otio(out_path, name, self.bins["timeline"])
        if not tl:
            self.log("  OTIO içe aktarılamadı — klipler tek tek eklenecek (uzun sürebilir)")
            return None
        problem = self.r.check_import(tl, res["counts"], fps)
        if problem:
            self.log(f"  ⚠ OTIO içe aktarımı hatalı ({problem}) — silinip klipler tek tek eklenecek")
            self.r.project.SetCurrentTimeline(src_tl)
            self.r.delete_timeline(tl)
            return None
        self.log(f"  {n} parça OTIO ile tek seferde yerleştirildi ({time.time() - t0:.0f} sn)")
        return tl, n

    def _place_cut(self, items, keeps, fps, name):
        """Eski yol: klipleri AppendToTimeline ile tek tek yerleştirir (OTIO kullanılamazsa).
        Ekleme süresi timeline'daki klip sayısıyla büyür; on binlerce parçada saatler sürebilir."""
        new = self.r.new_timeline(name, self.bins["timeline"], fps=fps)  # kaynak timeline'la aynı fps
        if abs(self.r.timeline_fps(new) - fps) > 0.01:
            raise RuntimeError(f"Kaba kurgu timeline'ı kaynakla aynı fps'te ({fps:g}) kurulamadı — "
                               "proje fps'ini kaynak timeline'a eşitleyip tekrar deneyin")
        if new.GetName() != name:
            self.log(f"  '{name}' adında bir timeline zaten var — '{new.GetName()}' olarak oluşturuldu")
        n_video = max([i["track"] for i in items if i["type"] == "video"] or [1])
        subs = {}
        for i in items:
            if i["type"] == "audio":
                subs[i["track"]] = i.get("subtype")
        self.r.ensure_tracks(new, n_video, [subs.get(k) for k in range(1, max(subs or {1: 0}) + 1)])

        offsets, acc = [], 0
        for a, b in keeps:
            offsets.append(acc)
            acc += b - a
        place, skipped = [], 0
        for it in items:
            if it.get("mpi") is None:
                skipped += 1
                continue
            for (ka, kb), off in zip(keeps, offsets):
                a, b = max(ka, it["start"]), min(kb, it["end"])
                if b <= a:
                    continue
                src = it["src_in"] + (a - it["start"]) / fps
                place.append({"mpi": it["mpi"], "type": it["type"], "track": it["track"],
                              "rec": off + (a - ka), "src_start": round(src * it["unit_fps"]),
                              "frames": b - a, "enabled": it["enabled"], "unit_fps": it["unit_fps"]})
        self._report(0.4, f"{len(place)} parça yeni timeline'a yerleştiriliyor")
        added = self.r.place(new, place, self.log)
        if skipped:
            self.log(f"  ⚠ {skipped} başlık/efekt/Fusion klibi API ile kopyalanamadı — kurgudan sonra ekleyin")
        return new, added

    def apply_cut(self, cands, src_tl, fps, total_frames, name=None):
        cuts = cmod.cut_frames(cands, fps, total_frames)
        keeps = cmod.keep_frames(cuts, total_frames)
        keeps, n_pad = cmod.pad_sentence_ends(keeps, self._analysis()["words"], fps,
                                              self.cfg["speech"].get("sentence_end_pads") or {})
        if n_pad:
            self.log(f"  {n_pad} cümle sonunda kesim son harfe göre geciktirildi (speech.sentence_end_pads)")
        items = self.r.read_timeline(src_tl)
        snap = int(self.cfg["speech"].get("snap_edit_frames", 3))
        if snap > 0:  # kaynakta önceki kesimler varsa sınırları onlara yapıştır: tek karelik kırpıntı kalmasın
            edges = [e for i in items if i.get("mpi") for e in (i["start"], i["end"])]
            n_before = len(keeps)
            snapped = cmod.snap_keeps(keeps, edges, snap)
            moved = sum(1 for x, y in zip(keeps, snapped) if x != y) if len(snapped) == n_before else None
            keeps = snapped
            if moved or len(keeps) != n_before:
                self.log(f"  Kesim sınırları kaynaktaki mevcut kesim noktalarına yapıştırıldı "
                         f"(≤{snap} kare kırpıntılar kesildi)")
        name = name or f"Kaba Kurgu - {self.name} - {time.strftime('%d.%m %H.%M')}"
        built = self._via_otio(src_tl, name, fps, lambda src: otiocut.cut(src, keeps, name), "kaba_kurgu")
        if built:
            new, added = built
            if new.GetName() != name:
                self.log(f"  '{name}' adında bir timeline zaten var — '{new.GetName()}' olarak oluşturuldu")
        else:
            new, added = self._place_cut(items, keeps, fps, name)
        self._report(0.85, "Marker ve altyazılar ekleniyor")

        tmap = TimeMap([(a / fps, b / fps) for a, b in keeps])
        an = self._analysis()
        words = []
        for w in an["words"]:
            m0, m1 = tmap.map(w["start"]), tmap.map(w["end"])
            if m0 is not None and m1 is not None:
                words.append(dict(w, start=m0, end=m1))
        for c in cands:  # kesilmemiş şüpheli adaylar: yeni timeline'da sarı marker
            if not c["approved"] and not c["safe"]:
                t = tmap.map(c["start"])
                if t is not None:
                    self.r.add_marker(new, round(t * fps), "Yellow", f"Kontrol: {c['kind']} %{c['score']}",
                                      c["reason"], max(1, round((c["end"] - c["start"]) * fps)))
        srt_path = self.state.file("transkript", "kaba_kurgu_altyazi.srt")
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write(captions_to_srt(build_captions(words)))
        self.r.add_subtitles(new, srt_path, self.bins["subtitle"], self.log)
        self.state["cut"] = {"timeline": new.GetName(), "keeps": keeps, "fps": fps}
        acc = sum(b - a for a, b in keeps)
        removed = (total_frames - acc) / fps
        self.log(f"  '{new.GetName()}': {len(cuts)} kesim, {added} klip — {total_frames / fps / 60:.1f} dk → "
                 f"{acc / fps / 60:.1f} dk ({removed:.0f} sn kısaldı)")

    # ------------------------------------------------------------------ 6 konuşan mikrofon
    def step_mics(self):
        """Kaba kurgunun (yoksa montajın) kopyasında her mikrofon kanalını, sahibinin konuştuğu
        yerlerden böler; konuşma olmayan parçaları silmeden kapatır (disabled)."""
        mc = self.cfg.get("mics", {})
        cut = self.state.get("cut")
        prev = self.state.get("mics") or {}
        base = None
        if cut and prev.get("timeline") == cut["timeline"]:  # adım tekrar çalışıyor: işlenmemiş kaba kurgudan başla
            base = self.r.find_timeline(prev.get("base"))
            if base is not None:
                cut = dict(cut, timeline=base.GetName())
        if base is None and cut:
            base = self.r.find_timeline(cut["timeline"])
        if base is None:
            base = self._source_tl()
            self.log(f"  Kaba kurgu yok — montaj timeline'ı '{base.GetName()}' kullanılıyor")
        fps = self.r.timeline_fps(base)
        name = self._ask_name("mics", f"{base.GetName()} - Mikrofon")
        if name is None:
            self.log("  Timeline adı sorusunda iptal edildi — timeline oluşturulmadı")
            return
        # Konuşma tespiti: kaba kurgu varsa montajın uzun mikrofon klipleri üzerinde yapılıp kurgu zamanına
        # taşınır (kurgudaki binlerce parçayı tek tek okumak yerine).
        keeps = cut["keeps"] if cut and base.GetName() == cut["timeline"] and cut.get("keeps") else None
        det_tl = self._source_tl() if keeps else base
        det_items = self.r.read_timeline(det_tl)
        speech = self._speech_tracks(det_items)
        if not speech:
            raise RuntimeError("Timeline'da mikrofon (konuşma) kanalı bulunamadı")
        tracks = sorted({i["track"] for i in speech})
        det_frames = max(i["end"] for i in det_items if i.get("mpi"))
        self.log(f"  Mikrofon kanalları: A{', A'.join(map(str, tracks))}")
        self._sub(0.05, 0.6, "Her mikrofonda kimin konuştuğu tespit ediliyor")
        res = run_worker(self.cfg, "mics", {
            "tracks": [{"track": t, "sources": [
                {"path": i["path"], "src_start": i["src_in"], "dur": (i["end"] - i["start"]) / fps,
                 "dst_start": i["start"] / fps} for i in speech if i["track"] == t]} for t in tracks],
            "duration": det_frames / fps}, self.log)
        pad = int(mc.get("pad_frames", 5))
        active = {}
        for t in tracks:
            active[t] = micsplit.pad_frames(res["active"].get(str(t), []), fps, pad, det_frames)
            if keeps:
                active[t] = micsplit.map_keeps(active[t], keeps)

        self._report(0.65, "Ses klipleri konuşma yerlerinden bölünüyor")
        made = {}

        def make(src):
            made.update(otiocut.split(src, active, name))
            return made
        built = self._via_otio(base, name, fps, make, "mikrofon")
        if built:
            tl = built[0]
            n_on = n_off = 0
            audio = 0
            for tr in made["otio"]["tracks"]["children"]:
                if tr.get("kind") != "Audio":
                    continue
                audio += 1
                if audio in active:
                    for ch in tr["children"]:
                        if ch.get("OTIO_SCHEMA", "").startswith("Clip"):
                            n_on += bool(ch.get("enabled", True))
                            n_off += not ch.get("enabled", True)
            n_pieces = n_on + n_off
            if cut and base.GetName() == cut["timeline"]:
                self._readd_subtitles(base, tl)
        else:
            tl, n_pieces, n_off = self._split_mics_append(base, name, tracks, active)
        if tl.GetName() != name:
            self.log(f"  '{name}' adında bir timeline zaten var — '{tl.GetName()}' olarak oluşturuldu")
        self.log(f"  '{base.GetName()}' → '{tl.GetName()}' (orijinale dokunulmadı)")
        for t in tracks:
            self.log(f"  A{t}: konuşma {res['stats'].get(str(t), 0) / 60:.1f} dk")
        self.log(f"  {n_pieces} ses parçası: {n_pieces - n_off} açık (konuşma), {n_off} kapalı — pay {pad} kare")
        self.state["mics"] = {"timeline": tl.GetName(), "base": base.GetName(), "pad_frames": pad}
        if cut and base.GetName() == cut["timeline"]:  # sonraki adımlar (kavram, renk) yeni timeline'da çalışsın
            self.state["cut"] = dict(cut, timeline=tl.GetName())

    def _readd_subtitles(self, base, tl):
        """OTIO altyazı kanalını taşımazsa kaba kurgunun altyazısını yeni timeline'a yeniden ekler."""
        try:
            missing = (base.GetTrackCount("subtitle") or 0) > (tl.GetTrackCount("subtitle") or 0)
        except Exception:
            return
        srt = self.state.file("transkript", "kaba_kurgu_altyazi.srt")
        if missing and os.path.exists(srt):
            self.r.add_subtitles(tl, srt, self.bins["subtitle"], self.log)

    def _split_mics_append(self, base, name, tracks, active):
        """Eski yol: timeline'ı kopyalayıp mikrofon kliplerini silip parçaları tek tek ekler."""
        tl = self.r.duplicate_timeline(base, name, self.bins["timeline"])
        items = self.r.read_timeline(tl)
        speech = [i for i in self._speech_tracks(items) if i["track"] in active]
        fps = self.r.timeline_fps(tl)
        delete, place, n_off = [], [], 0
        for it in speech:
            pieces = micsplit.split(it["start"], it["end"], active[it["track"]])
            if len(pieces) == 1 and pieces[0][2]:
                continue  # baştan sona konuşma: dokunma
            delete.append(it["item"])
            for a, b, on in pieces:
                place.append({"mpi": it["mpi"], "type": "audio", "track": it["track"], "rec": a,
                              "src_start": round((it["src_in"] + (a - it["start"]) / fps) * it["unit_fps"]),
                              "frames": b - a, "enabled": on, "unit_fps": it["unit_fps"]})
                n_off += not on
        if delete:
            if not tl.DeleteClips(delete, False):
                raise RuntimeError("Ses klipleri bölünemedi (DeleteClips başarısız)")
            added = self.r.place(tl, place, self.log)
            if added < len(place):
                self.log(f"  ⚠ {len(place) - added} ses parçası yerleştirilemedi — '{tl.GetName()}' timeline'ını kontrol edin")
        return tl, len(place), n_off

    # ------------------------------------------------------------------ kurgu zamanına eşleme
    def _target(self):
        """(timeline, kaynak→hedef zaman fonksiyonu, süre) — kaba kurgu varsa o, yoksa kaynak."""
        an = self._analysis()
        cut = self.state.get("cut")
        if cut:
            tl = self.r.find_timeline(cut["timeline"])
            if tl:
                fps = cut["fps"]
                tmap = TimeMap([(a / fps, b / fps) for a, b in cut["keeps"]])
                return tl, tmap.map_nearest, tmap.total
        return self._source_tl(), (lambda t: t), an["duration"]

    def _target_segments(self):
        an = self._analysis()
        tl, fn, dur = self._target()
        segs, last = [], -1
        for s in an["segments"]:
            t = fn(s["start"])
            if t == last:  # tamamen kesilmiş bölüm: bir sonrakiyle aynı ana düşer
                continue
            segs.append({"start": t, "end": fn(s["end"]) or t, "text": s["text"]})
            last = t
        return tl, segs, dur

    # ------------------------------------------------------------------ 7 görsel plan
    VISUAL_MARKS = {"kisi": ("Green", "Kişi"), "haber": ("Yellow", "Haber"), "kavram": ("Purple", "Kavram"),
                    "veri": ("Blue", "Veri"), "yaratici": ("Pink", "Yaratıcı")}

    def step_concepts(self):
        """Görsel plan (eski adı kavram tespiti): Claude kurgunun metninde kişi fotoğrafı, haber ekran görüntüsü,
        kavram kutusu, veri animasyonu ve yaratıcı görsel yerlerini bulur; renkli marker + liste (md, csv)."""
        if not self.cfg["concepts"].get("enabled", True):
            self.log("  Görsel plan ayarlarda kapalı")
            return
        tl, segs, _dur = self._target_segments()
        self._sub(0.05, 0.9, "Claude görsel yerlerini arıyor")
        res = run_worker(self.cfg, "visuals", {"segments": segs, "title": self.name}, self.log)
        md = self.state.file("gorsel_plan.md")
        with open(md, "w", encoding="utf-8") as f:
            f.write(res["markdown"])
        with open(self.state.file("gorsel_plan.csv"), "w", encoding="utf-8") as f:
            f.write(res["csv"])
        with open(self.state.file("gorsel_plan.json"), "w", encoding="utf-8") as f:
            json.dump(res["items"], f, ensure_ascii=False, indent=2)
        fps = self.r.timeline_fps(tl)
        for c in res["items"]:
            color, label = self.VISUAL_MARKS[c["tur"]]
            dur = (c["end_sec"] - c["start_sec"]) if c.get("end_sec") else 4.0
            note = "\n".join(x for x in (c["aciklama"], f"Görsel: {c['gorsel']}" if c["gorsel"] else "") if x)
            self.r.add_marker(tl, round(c["start_sec"] * fps), color, f"{label}: {c['baslik']}", note,
                              max(1, round(dur * fps)))
        self.log(f"  {len(res['items'])} görsel yeri → '{tl.GetName()}' üzerinde renkli marker "
                 f"(yeşil kişi, sarı haber, mor kavram, mavi veri, pembe yaratıcı) + {md} ve gorsel_plan.csv (Excel)")

    # ------------------------------------------------------------------ 8 yayın paketi
    def step_publish(self):
        if not self.cfg.get("publish", {}).get("enabled", True):
            self.log("  Yayın paketi ayarlarda kapalı")
            return
        tl, segs, dur = self._target_segments()
        self._sub(0.05, 0.7, "Claude yayın paketini hazırlıyor")
        pack = run_worker(self.cfg, "publish", {"segments": segs, "duration": dur}, self.log)["pack"]
        fps = self.r.timeline_fps(tl)
        for ch in pack["chapters"]:
            self.r.add_marker(tl, round(ch["start_sec"] * fps), "Green", f"Bölüm: {ch['title']}", "", 1)

        # thumbnail adayları: o anda timeline'da görünen kameranın karesi
        items = [i for i in self.r.read_timeline(tl) if i["type"] == "video" and i.get("mpi") and i["enabled"]]
        jobs, idx = [], []
        out_dir = os.path.join(self.state.dir, "yayin")
        for n, th in enumerate(pack["thumbnails"]):
            f = round(th["frame_sec"] * fps)
            vis = sorted((i for i in items if i["start"] <= f < i["end"]), key=lambda i: -i["track"])
            if not vis:
                continue
            it = vis[0]
            jobs.append({"path": it["path"], "t": it["src_in"] + (f - it["start"]) / fps,
                         "out": self.state.file("yayin", f"thumbnail_aday_{n + 1}.jpg")})
            idx.append(n)
        files = {}
        if jobs:
            self._sub(0.7, 0.95, "Thumbnail kareleri alınıyor")
            got = run_worker(self.cfg, "stills", {"jobs": jobs}, self.log)["files"]
            files = {n: p for n, p in zip(idx, got) if p}
        md = os.path.join(out_dir, "yayin_paketi.md")
        os.makedirs(out_dir, exist_ok=True)
        with open(md, "w", encoding="utf-8") as f:
            f.write(report.publish_markdown(pack, self.name, files))
        with open(os.path.join(out_dir, "yayin_paketi.json"), "w", encoding="utf-8") as f:
            json.dump(pack, f, ensure_ascii=False, indent=2)
        self.log(f"  {len(pack['titles'])} başlık, {len(pack['chapters'])} bölüm (yeşil marker), "
                 f"{len(pack['tags'])} etiket, {len(files)} thumbnail karesi → {md}")

    # ------------------------------------------------------------------ 9 renk
    def step_color(self):
        tl = self.r.project.GetCurrentTimeline()
        if not tl:
            raise RuntimeError("Açık timeline yok")
        cats = self.state.get("categories") or {}
        allowed = set(cats.get("raw_video", [])) | set(cats.get("broll", []))
        items, paths = [], set()
        for it in self.r.video_items(tl):
            mpi = it.GetMediaPoolItem()
            p = mpi.GetClipProperty("File Path") if mpi else None
            if p and (not allowed or p in allowed):
                items.append((it, p))
                paths.add(p)
        if not items:
            self.log("  Timeline'da düzeltilecek video klibi yok")
            return
        self.log(f"  {len(paths)} kaynak, {len(items)} klip analiz ediliyor ({tl.GetName()})")
        self._sub(0.05, 0.9, f"{len(paths)} kaynak için renk analizi")
        res = run_worker(self.cfg, "color", {"paths": sorted(paths)}, self.log)
        node = int(self.cfg["color"]["node_index"])
        ok = sum(1 for it, p in items if res["clips"].get(p) and self.r.apply_cdl(it, res["clips"][p], node))
        with open(self.state.file("renk_cdl.json"), "w", encoding="utf-8") as f:
            json.dump(res["clips"], f, ensure_ascii=False, indent=2)
        self.log(f"  {ok}/{len(items)} klibe CDL uygulandı (node {node}). Renk sayfasında ince ayar yapabilirsiniz.")
