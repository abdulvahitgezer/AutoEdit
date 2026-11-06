"""DaVinci Resolve Scripting API işlemleri (Resolve Studio 19/20).

Bu modül Resolve'un kendi Python'unda çalışır; sadece stdlib + Resolve API kullanır.
"""
import math
import os


def connect(resolve=None):
    """Resolve nesnesini döndürür. Panelden çalışırken global 'resolve' zaten verilir."""
    if resolve is not None:
        return resolve
    try:
        import DaVinciResolveScript as dvr  # noqa: N813
    except ImportError:
        import sys
        sys.path.append("/Library/Application Support/Blackmagic Design/DaVinci Resolve/"
                        "Developer/Scripting/Modules")
        import DaVinciResolveScript as dvr  # noqa: N813
    r = dvr.scriptapp("Resolve")
    if r is None:
        raise RuntimeError("Resolve'a bağlanılamadı. Resolve açık mı? Tercihler > Sistem > Genel > "
                           "'External scripting using' = Local olmalı.")
    return r


class ResolveContext:
    def __init__(self, resolve):
        self.resolve = resolve
        self.pm = resolve.GetProjectManager()
        self.project = self.pm.GetCurrentProject()
        if not self.project:
            raise RuntimeError("Açık bir Resolve projesi yok.")
        self.mp = self.project.GetMediaPool()
        self.root = self.mp.GetRootFolder()

    # ---------- Bin (klasör) işlemleri ----------
    def ensure_bin(self, path):
        folder = self.root
        for name in [p for p in path.split("/") if p]:
            match = None
            for sub in folder.GetSubFolderList() or []:
                if sub.GetName() == name:
                    match = sub
                    break
            if match is None:
                match = self.mp.AddSubFolder(folder, name)
                if match is None:
                    raise RuntimeError(f"Bin oluşturulamadı: {path}")
            folder = match
        return folder

    def _walk(self, folder=None):
        folder = folder or self.root
        for clip in folder.GetClipList() or []:
            yield clip, folder
        for sub in folder.GetSubFolderList() or []:
            yield from self._walk(sub)

    def clip_index(self):
        """Dosya yolu -> MediaPoolItem."""
        idx = {}
        for clip, _f in self._walk():
            p = clip.GetClipProperty("File Path")
            if p:
                idx[os.path.normpath(p)] = clip
        return idx

    def media_paths(self, limit=300):
        """Açık timeline'daki (yoksa medya havuzundaki) klip dosyalarının yolları — proje klasörünü bulmak için."""
        out = []
        tl = self.project.GetCurrentTimeline()
        if tl:
            for ttype in ("video", "audio"):
                for ti in range(1, tl.GetTrackCount(ttype) + 1):
                    for it in (tl.GetItemListInTrack(ttype, ti) or [])[:40]:  # kaba kurguda binlerce parça olur
                        mpi = it.GetMediaPoolItem()
                        p = mpi.GetClipProperty("File Path") if mpi else None
                        if p and p not in out:
                            out.append(p)
                            if len(out) >= limit:
                                return out
                    if len(out) >= 20:  # birkaç kanal yeter; binlerce parçayı gezmeyelim
                        return out
        if len(out) < 5:
            for clip, _f in self._walk():
                p = clip.GetClipProperty("File Path")
                if p and p not in out:
                    out.append(p)
                    if len(out) >= limit:
                        break
        return out

    def timeline_names(self):
        return [self.project.GetTimelineByIndex(i + 1).GetName() for i in range(self.project.GetTimelineCount())]

    def import_to_bin(self, bin_path, paths, log):
        """Dosyaları bin'e alır. Zaten havuzdaysa yeniden almaz, bin'e taşır."""
        if not paths:
            return {}
        folder = self.ensure_bin(bin_path)
        idx = self.clip_index()
        out, missing, to_move = {}, [], []
        for p in paths:
            item = idx.get(os.path.normpath(p))
            if item:
                out[p] = item
                to_move.append(item)
            else:
                missing.append(p)
        if to_move:
            self.mp.MoveClips(to_move, folder)
        if missing:
            self.mp.SetCurrentFolder(folder)
            items = self.mp.ImportMedia(missing) or []
            for it in items:
                fp = it.GetClipProperty("File Path")
                for p in missing:
                    if fp and os.path.normpath(fp) == os.path.normpath(p):
                        out[p] = it
            if len(items) < len(missing):
                log(f"  Uyarı: {len(missing) - len(items)} dosya Resolve'a alınamadı ({bin_path})")
        self.mp.SetCurrentFolder(self.root)
        return out

    def reimport(self, path):
        """Klibi havuzdan silip aynı bin'e yeniden alır. Ses dosyasının kare birimi (FPS) alındığı andaki
        proje fps'i olur ve sonradan değiştirilemez; proje fps'i değişince ses dosyaları böyle yenilenir.
        Sadece hiçbir timeline'da kullanılmayan klipler için."""
        for clip, folder in self._walk():
            p = clip.GetClipProperty("File Path")
            if p and os.path.normpath(p) == os.path.normpath(path):
                if not self.mp.DeleteClips([clip]):
                    return None
                self.mp.SetCurrentFolder(folder)
                items = self.mp.ImportMedia([path]) or []
                self.mp.SetCurrentFolder(self.root)
                return items[0] if items else None
        return None

    def item_for(self, path):
        item = self.clip_index().get(os.path.normpath(path))
        if item is None:
            items = self.mp.ImportMedia([path]) or []
            item = items[0] if items else None
        if item is None:
            raise RuntimeError(f"Medya havuzunda bulunamadı: {path}")
        return item

    # ---------- Senkron ----------
    def auto_sync(self, video_item, audio_item, log):
        """Resolve'un kendi dalga formu senkronunu da uygular (medya havuzunda bağlı klip).
        API sürüme göre değişebildiği için hata olursa sessizce atlanır."""
        r = self.resolve
        try:
            settings = {r.AUDIO_SYNC_MODE: r.AUDIO_SYNC_WAVEFORM,
                        r.AUDIO_SYNC_RETAIN_EMBEDDED_AUDIO: True,
                        r.AUDIO_SYNC_RETAIN_VIDEO_METADATA: False}
            ok = self.mp.AutoSyncAudio([video_item, audio_item], settings)
            log(f"  Resolve AutoSyncAudio: {'tamam' if ok else 'başarısız'}")
        except Exception as exc:
            log(f"  Resolve AutoSyncAudio kullanılamadı ({exc}); kendi ofsetimiz kullanılacak")

    # ---------- Timeline ----------
    FPS_VALUES = ("23.976", "24", "25", "29.97", "30", "47.952", "48", "50", "59.94", "60", "119.88", "120")

    @classmethod
    def fps_setting(cls, fps):
        """fps değerinin Resolve ayarındaki yazımı (25.0 → "25", 29.97002997 → "29.97")."""
        return min(cls.FPS_VALUES, key=lambda v: abs(float(v) - fps))

    def new_timeline(self, name, bin_path=None, fps=None, allow_custom=True):
        """fps verilirse timeline o fps'te kurulmaya çalışılır. Resolve proje fps'ini sadece projede
        timeline yokken değiştirir; timeline'ın kendi fps'i ise API'de sadece tam sayı (24/25/30...) olabilir.
        allow_custom=False: proje fps'i değişmezse timeline'ın kendi fps'ine dokunma."""
        if fps and abs(float(self.project.GetSetting("timelineFrameRate") or 0) - fps) > 0.01:
            self.project.SetSetting("timelineFrameRate", self.fps_setting(fps))
        if bin_path:
            self.mp.SetCurrentFolder(self.ensure_bin(bin_path))
        existing = {self.project.GetTimelineByIndex(i + 1).GetName()
                    for i in range(self.project.GetTimelineCount())}
        base, n = name, 2
        while name in existing:
            name = f"{base} ({n})"
            n += 1
        tl = self.mp.CreateEmptyTimeline(name)
        self.mp.SetCurrentFolder(self.root)
        if not tl:
            raise RuntimeError("Timeline oluşturulamadı")
        if fps and allow_custom and abs(self.timeline_fps(tl) - fps) > 0.01:
            tl.SetSetting("useCustomSettings", "1")
            if not tl.SetSetting("timelineFrameRate", self.fps_setting(fps)):
                tl.SetSetting("useCustomSettings", "0")
        self.project.SetCurrentTimeline(tl)
        return tl

    def unique_timeline_name(self, name):
        existing = {self.project.GetTimelineByIndex(i + 1).GetName()
                    for i in range(self.project.GetTimelineCount())}
        base, n = name, 2
        while name in existing:
            name = f"{base} ({n})"
            n += 1
        return name

    def export_otio(self, tl, path):
        """Timeline'ı OTIO dosyası olarak yazar; API desteklemiyorsa False."""
        kind = getattr(self.resolve, "EXPORT_OTIO", None)
        if kind is None or not hasattr(tl, "Export"):
            return False
        try:
            return bool(tl.Export(path, kind, getattr(self.resolve, "EXPORT_NONE", 0)))
        except Exception:
            return False

    def import_otio(self, path, name, bin_path=None):
        """OTIO dosyasından timeline kurar. Klipler havuzdaki mevcut medyaya bağlanır (kopya eklenmez):
        sourceClipsFolders alt klasörlere inmediği için medya içeren her klasör tek tek verilir."""
        if not hasattr(self.mp, "ImportTimelineFromFile"):
            return None
        folders = []

        def walk(f):
            if any(c.GetClipProperty("Type") != "Timeline" for c in f.GetClipList() or []):
                folders.append(f)
            for s in f.GetSubFolderList() or []:
                walk(s)
        walk(self.root)
        if bin_path:
            self.mp.SetCurrentFolder(self.ensure_bin(bin_path))
        try:
            tl = self.mp.ImportTimelineFromFile(path, {"timelineName": self.unique_timeline_name(name),
                                                       "importSourceClips": False,
                                                       "sourceClipsFolders": folders})
        except Exception:
            tl = None
        self.mp.SetCurrentFolder(self.root)
        if tl:
            self.project.SetCurrentTimeline(tl)
        return tl

    def check_import(self, tl, counts, fps):
        """İçe aktarılan timeline'ı doğrular; sorun varsa açıklama döndürür. counts: [(tür, ad, parça)]
        kaynaktaki kanal sırasıyla. Her kanalın klip sayısı ve baş/orta/son klibin medya bağlantısı bakılır."""
        if abs(self.timeline_fps(tl) - fps) > 0.01:
            return f"timeline {self.timeline_fps(tl):g} fps açıldı (beklenen {fps:g})"
        idx = {"video": 0, "audio": 0}
        for kind, name, n in counts:
            ttype = str(kind).lower()
            if ttype not in idx:
                continue
            idx[ttype] += 1
            items = tl.GetItemListInTrack(ttype, idx[ttype]) or []
            if len(items) != n:
                return f"'{name}' kanalında {len(items)} klip var (beklenen {n})"
            for it in {id(i): i for i in (items[:1] + items[len(items) // 2:][:1] + items[-1:])}.values():
                if it.GetMediaPoolItem() is None:
                    return f"'{name}' kanalındaki klipler medya havuzundaki dosyaya bağlanamadı"
        return None

    def delete_timeline(self, tl):
        try:
            return bool(self.mp.DeleteTimelines([tl]))
        except Exception:
            return False

    def duplicate_timeline(self, tl, name, bin_path=None):
        """Timeline'ın tam kopyasını (klipler, marker'lar, altyazılar) oluşturup açar."""
        existing = {self.project.GetTimelineByIndex(i + 1).GetName()
                    for i in range(self.project.GetTimelineCount())}
        base, n = name, 2
        while name in existing:
            name = f"{base} ({n})"
            n += 1
        if bin_path:
            self.mp.SetCurrentFolder(self.ensure_bin(bin_path))
        self.project.SetCurrentTimeline(tl)
        dup = tl.DuplicateTimeline(name) if hasattr(tl, "DuplicateTimeline") else None
        self.mp.SetCurrentFolder(self.root)
        if not dup:
            raise RuntimeError("Timeline kopyalanamadı (Resolve API DuplicateTimeline başarısız)")
        self.project.SetCurrentTimeline(dup)
        return dup

    def timeline_fps(self, tl=None):
        tl = tl or self.project.GetCurrentTimeline()
        return float(tl.GetSetting("timelineFrameRate") or self.project.GetSetting("timelineFrameRate"))

    def append(self, clip_infos):
        res = self.mp.AppendToTimeline(clip_infos)
        return res or []

    @staticmethod
    def add_marker(tl, frame, color, name, note="", duration=1):
        """frame: timeline başlangıcına göre kare (0 = ilk kare)."""
        for _ in range(50):  # aynı karede marker varsa bir kare kaydır
            if tl.AddMarker(int(frame), color, name[:60], note, max(1, int(duration)), ""):
                return True
            frame += 1
        return False

    def add_subtitles(self, tl, srt_path, bin_path, log):
        items = self.import_to_bin(bin_path, [srt_path], log)
        item = items.get(srt_path)
        if not item:
            log("  SRT içe alınamadı")
            return False
        try:
            if tl.GetTrackCount("subtitle") < 1:
                tl.AddTrack("subtitle")
            ok = self.mp.AppendToTimeline([{"mediaPoolItem": item, "startFrame": 0,
                                           "trackIndex": 1, "recordFrame": tl.GetStartFrame()}])
            if ok:
                log("  Altyazı timeline'a eklendi")
                return True
        except Exception:
            pass
        log(f"  Altyazı '{bin_path}' bin'ine alındı — timeline'a sürükleyip bırakın")
        return False

    # ---------- Timeline okuma / yeniden kurma ----------
    def find_timeline(self, name):
        for i in range(self.project.GetTimelineCount()):
            tl = self.project.GetTimelineByIndex(i + 1)
            if tl.GetName() == name:
                return tl
        return None

    @staticmethod
    def _tc_seconds(mpi, unit_fps):
        """Medya klibinin başlangıç saat kodu (Start TC) saniye olarak."""
        try:
            h, m, s, f = (int(x) for x in str(mpi.GetClipProperty("Start TC")).replace(";", ":").split(":"))
            return h * 3600 + m * 60 + s + f / unit_fps
        except (TypeError, ValueError):
            return 0.0

    @classmethod
    def _src_in_seconds(cls, item, unit_fps, tl_fps):
        """Timeline klibinin kaynak dosyadaki giriş noktası (dosya başına göre saniye).
        GetSourceStartFrame kaynak karesi, GetLeftOffset timeline karesi verir (ikisi de dosya başına göre).
        GetSourceStartTime ise kaynağın saat koduna göredir (kamera 20:46:28 ile başlıyorsa 74788 sn döner),
        bu yüzden sadece son çare olarak ve saat kodu düşülerek kullanılır."""
        for getter, scale in (("GetSourceStartFrame", 1.0 / unit_fps), ("GetLeftOffset", 1.0 / tl_fps)):
            fn = getattr(item, getter, None)
            if fn is None:
                continue
            try:
                v = fn()
            except Exception:
                continue
            if v is not None and v != "":
                return float(v) * scale
        fn = getattr(item, "GetSourceStartTime", None)
        if fn is not None:
            try:
                v = fn()
                if v is not None and v != "":
                    return max(0.0, float(v) - cls._tc_seconds(item.GetMediaPoolItem(), unit_fps))
            except Exception:
                pass
        return 0.0

    def read_timeline(self, tl):
        """Timeline'daki tüm medya kliplerini düz bir listeye çevirir (kareler timeline başına göre)."""
        fps = self.timeline_fps(tl)
        t0 = tl.GetStartFrame()
        out = []
        for ttype in ("video", "audio"):
            for ti in range(1, tl.GetTrackCount(ttype) + 1):
                try:
                    track_on = tl.GetIsTrackEnabled(ttype, ti)
                except Exception:
                    track_on = True
                sub = None
                if ttype == "audio":
                    try:
                        sub = tl.GetTrackSubType("audio", ti)
                    except Exception:
                        sub = None
                for it in tl.GetItemListInTrack(ttype, ti) or []:
                    mpi = it.GetMediaPoolItem()
                    if mpi is None:  # başlık, generator, Fusion klibi: API ile kopyalanamaz
                        out.append({"type": ttype, "track": ti, "mpi": None, "name": it.GetName(),
                                    "start": it.GetStart() - t0, "end": it.GetEnd() - t0})
                        continue
                    unit = self.clip_fps(mpi, fps)  # ses klibinin kaynak karesi de klibin fps'iyle sayılır
                    try:
                        enabled = bool(it.GetClipEnabled())
                    except Exception:
                        enabled = True
                    out.append({"type": ttype, "track": ti, "track_on": track_on, "subtype": sub,
                                "mpi": mpi, "item": it, "path": mpi.GetClipProperty("File Path"),
                                "name": it.GetName(), "start": it.GetStart() - t0, "end": it.GetEnd() - t0,
                                "src_in": self._src_in_seconds(it, unit, fps), "unit_fps": unit,
                                "enabled": enabled})
        return out

    @staticmethod
    def clip_fps(mpi, default):
        """Klibin kaynak kare birimi. Resolve startFrame/endFrame'i (ses kanalı dahil) bu birimde okur."""
        try:
            v = float(mpi.GetClipProperty("FPS") or 0)
        except (TypeError, ValueError):
            v = 0.0
        return v if v > 0 else default

    def ensure_tracks(self, tl, n_video, audio_subtypes):
        while tl.GetTrackCount("video") < n_video:
            tl.AddTrack("video")
        for i, sub in enumerate(audio_subtypes, 1):
            if tl.GetTrackCount("audio") < i:
                try:
                    tl.AddTrack("audio", sub or "mono")
                except Exception:
                    tl.AddTrack("audio")

    def place(self, tl, placements, log):
        """placements: [{"mpi","type","track","rec","src_start","frames","enabled","unit_fps"}]
        rec = timeline başına göre kare; frames = timeline karesi; src_start = kaynakta kaynak biriminde
        (unit_fps, verilmezse timeline fps'i) kare."""
        t0 = tl.GetStartFrame()
        fps = self.timeline_fps(tl)
        infos, flags, lengths = [], [], []
        for p in placements:
            if p["frames"] <= 0:
                continue
            # Klip fps'i timeline'dan farklıysa (25 fps kamera, 24 fps timeline) N timeline karesi
            # N·unit/fps kaynak karesi eder. Resolve süreyi aşağı yuvarladığı için yukarı yuvarla.
            # Kaynak timeline'dan yavaşsa (24 fps'te alınmış WAV, 30 fps timeline) tam süre her zaman
            # mümkün değil; taşan klip sonrakini ileri ittiği için (kayma birikir) kısa kalan seçilir.
            unit = float(p.get("unit_fps") or fps)
            n = int(p["frames"])
            n_src = math.ceil(n * unit / fps - 1e-6) if unit >= fps else math.floor((n + 1) * unit / fps - 1e-6)
            n_src = max(1, n_src)
            infos.append({"mediaPoolItem": p["mpi"], "startFrame": int(p["src_start"]),
                          "endFrame": int(p["src_start"]) + n_src - 1,
                          "mediaType": 1 if p["type"] == "video" else 2,
                          "trackIndex": int(p["track"]), "recordFrame": t0 + int(p["rec"])})
            flags.append(p.get("enabled", True))
            lengths.append(int(p["frames"]))
        if not infos:
            return 0
        # endFrame bazı Resolve sürümlerinde dahil (19/20), bazılarında hariç (21) sayılıyor.
        # Hariç sayılırsa her parça 1 kaynak karesi kısa kalır ve kesimler arasında boşluk oluşur.
        # İlk parçayı tek başına ekleyip süresini ölçerek sürümün davranışını tespit et.
        probe = self.append(infos[:1])
        short = lengths[0] - int(probe[0].GetDuration()) if probe else 0
        if probe:
            tl.DeleteClips(probe, False)
        if short > 0:
            for info in infos:
                info["endFrame"] += 1
            log("  Resolve endFrame'i hariç sayıyor — parçalar 1 kaynak karesi uzatılarak yerleştiriliyor")
            if short > 1:
                log(f"  ⚠ Deneme parçası {short} kare kısa çıktı — kesimler arasında boşluk kalabilir")
        added = 0
        for i in range(0, len(infos), 150):  # büyük listeleri parça parça ekle
            chunk = infos[i:i + 150]
            res = self.append(chunk) or []
            if not res:
                log(f"  ⚠ {len(chunk)} klip eklenemedi (kanal formatı / fps uyumsuzluğu olabilir)")
                continue
            added += len(res)
            if len(res) == len(chunk):
                for item, en in zip(res, flags[i:i + 150]):
                    if not en:
                        try:
                            item.SetClipEnabled(False)
                        except Exception:
                            pass
        return added

    def overlay_track(self, tl, rec, end, name):
        """Adı `name` ile başlayan ve [rec, end) aralığı boş olan video kanalı; yoksa en üste yenisini açar."""
        t0 = tl.GetStartFrame()
        n = tl.GetTrackCount("video")
        for ti in range(1, n + 1):
            try:
                tname = tl.GetTrackName("video", ti) or ""
            except Exception:
                continue
            if not tname.startswith(name):
                continue
            busy = any(it.GetStart() - t0 < end and it.GetEnd() - t0 > rec
                       for it in tl.GetItemListInTrack("video", ti) or [])
            if not busy:
                return ti
        label = f"{name} {n + 1}" if self._has_track(tl, name) else name
        tl.AddTrack("video")
        n = tl.GetTrackCount("video")
        try:
            tl.SetTrackName("video", n, label)
        except Exception:
            pass
        return n

    @staticmethod
    def _has_track(tl, name):
        for ti in range(1, tl.GetTrackCount("video") + 1):
            try:
                if (tl.GetTrackName("video", ti) or "").startswith(name):
                    return True
            except Exception:
                return False
        return False

    def place_overlay(self, tl, path, rec, frames, bin_path, track_name, log):
        """Görsel/animasyon dosyasını içe alır ve timeline'da `rec` karesine (timeline başına göre) koyar."""
        item = self.import_to_bin(bin_path, [path], log).get(path)
        if item is None:
            raise RuntimeError(f"Resolve dosyayı içe alamadı: {os.path.basename(path)}")
        try:  # animasyonun kendi süresini aşma; durağan görselde 'Frames' 1 ya da boş olabilir
            src_frames = int(item.GetClipProperty("Frames") or 0)
        except (TypeError, ValueError):
            src_frames = 0
        if src_frames > 1 and not path.lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff")):
            frames = min(frames, src_frames)
        track = self.overlay_track(tl, rec, rec + frames, track_name)
        self.project.SetCurrentTimeline(tl)
        info = {"mediaPoolItem": item, "startFrame": 0, "endFrame": int(frames) - 1, "mediaType": 1,
                "trackIndex": int(track), "recordFrame": tl.GetStartFrame() + int(rec)}
        res = self.append([info])
        if not res:  # bazı sürümler durağan görselde endFrame'i kabul etmiyor
            info.pop("endFrame")
            res = self.append([info])
        if not res:
            raise RuntimeError("Klip timeline'a eklenemedi")
        return track

    @staticmethod
    def frames_to_tc(frame, fps):
        nf = int(round(fps))
        f = int(frame)
        h, rem = divmod(f, nf * 3600)
        m, rem = divmod(rem, nf * 60)
        s, fr = divmod(rem, nf)
        return f"{h:02d}:{m:02d}:{s:02d}:{fr:02d}"

    def jump(self, tl, frame_rel):
        """Oynatma kafasını timeline'da verilen kareye götürür."""
        try:
            self.project.SetCurrentTimeline(tl)
            self.resolve.OpenPage("edit")
        except Exception:
            pass
        fps = self.timeline_fps(tl)
        return tl.SetCurrentTimecode(self.frames_to_tc(tl.GetStartFrame() + frame_rel, fps))

    # ---------- Renk ----------
    def video_items(self, tl):
        out = []
        for t in range(1, tl.GetTrackCount("video") + 1):
            out += tl.GetItemListInTrack("video", t) or []
        return out

    @staticmethod
    def apply_cdl(item, cdl, node_index=1):
        fmt = lambda v: " ".join(f"{x:.4f}" for x in v)  # noqa: E731
        return item.SetCDL({"NodeIndex": str(node_index), "Slope": fmt(cdl["slope"]),
                            "Offset": fmt(cdl["offset"]), "Power": fmt(cdl["power"]),
                            "Saturation": f"{cdl['saturation']:.4f}"})
