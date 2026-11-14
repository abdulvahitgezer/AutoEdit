"""Caesar.py panelini sahte Fusion UIManager ile çalıştırır: Çalıştır → onay ekranı → Uygula → Yaratıcı.

Çalıştırma:  python3 tests/test_panel_mock.py <çalışma_klasörü>
"""
import os
import runpy
import shutil
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "worker"), HERE]

import test_pipeline_mock as tpm  # noqa: E402
from autoedit import config, pipeline  # noqa: E402


class Attr(dict):
    """Text[0] = ... gibi indeksli özellikler için."""


class El:
    def __init__(self, kind, props=None, children=None):
        if not isinstance(props, (dict, type(None))):  # VGap(0, 1) gibi sayısal argümanlar
            props, children = None, None
        self.kind, self.children = kind, children if isinstance(children, list) else []
        props = props or {}
        self.ID = props.get("ID")
        self.Text = props.get("Text", "") if kind != "TreeItem" else Attr()
        self.Checked = props.get("Checked", False)
        self.Enabled = props.get("Enabled", True)
        self.PlainText, self.CurrentIndex, self.items = "", 0, []
        self.ColumnWidth, self.ColumnCount = Attr(), 0
        self.rows, self.cur, self.sel = [], None, []

    # ComboBox
    def AddItem(self, t): self.items.append(t)
    # TextEdit
    def MoveCursor(self, *_): pass
    # Tree
    def NewItem(self): return El("TreeItem")
    def SetHeaderItem(self, it): self.header = it
    def AddTopLevelItem(self, it): self.rows.append(it)
    def Clear(self): self.rows = []
    def CurrentItem(self): return self.cur
    def SelectedItems(self): return {i: r for i, r in enumerate(self.sel or ([self.cur] if self.cur else []))}
    # Timer
    def Start(self): pass
    def Stop(self): pass


class On:
    def __init__(self): object.__setattr__(self, "h", {})

    def __getattr__(self, name):
        h = self.h

        class Slot:
            def __setattr__(s, ev, fn): h[(name, ev)] = fn
        return Slot()


class Window:
    def __init__(self, props, root):
        self.props, self.On, self.visible = props, On(), False
        self.els = {}

        def walk(e):
            if e.ID:
                self.els[e.ID] = e
            for c in e.children:
                walk(c)
        walk(root)

    def GetItems(self): return self.els
    def Show(self): self.visible = True
    def Hide(self): self.visible = False
    def fire(self, id_, ev, arg=None): return self.On.h[(id_, ev)](arg or {})


class UI:
    def __getattr__(self, kind):
        def make(props=None, children=None):
            if isinstance(props, list):
                props, children = {}, props
            return El(kind, props, children)
        return make


class Disp:
    def __init__(self):
        self.On, self.windows = On(), []

    def AddWindow(self, props, root):
        w = Window(props, root)
        self.windows.append(w)
        return w

    def RunLoop(self):
        main_win = self.windows[0]
        it = main_win.GetItems()
        it["Root"].Text = WORK
        main_win.fire("Run", "Clicked")
        tick = self.On.h.get(("Tick", "Timeout"))
        deadline = time.time() + 600
        approved = False
        names = iter(["  Test   Kurgu ", ""])  # 2. pencerede boş bırak: varsayılan ad kullanılmalı
        while time.time() < deadline:
            tick()
            nws = [w for w in self.windows if w.props.get("ID") == "NameWin" and w.visible]
            if nws:
                ni = nws[0].GetItems()
                print("AD SORUSU:", ni["TlName"].Text)
                NAMES_ASKED.append(ni["TlName"].Text)
                ni["TlName"].Text = next(names)
                nws[0].fire("NameOk", "Clicked")
            rws = [w for w in self.windows if w.props.get("ID") == "ReviewWin" and w.visible]
            if rws and not approved:
                rw = rws[0]
                ri = rw.GetItems()
                print("ONAY EKRANI:", ri["Summary"].Text)
                tree = ri["Cands"]
                assert tree.rows, "onay ekranında satır yok"
                tree.cur = tree.rows[0]
                rw.fire("Cands", "ItemDoubleClicked", {"item": tree.rows[0]})  # Resolve'da göster
                rw.fire("Approve", "Clicked")
                print("   1. satır kararı:", tree.rows[0].Text[1], "|", ri["Summary"].Text)
                rw.fire("OnlyReview", "Clicked")
                rw.fire("Apply", "Clicked")
                approved = True
            if "✔ Bitti" in it["LogBox"].PlainText:
                break
            time.sleep(0.2)
        tick()
        print(it["LogBox"].PlainText[-1500:])
        assert approved, "onay ekranı açılmadı"
        assert "✔ Bitti" in it["LogBox"].PlainText

        # Yaratıcı sayfası: transkripti yükle → cümle seç → komut → üret
        navs = sorted((k for k in it if k.startswith("Nav_")), key=lambda k: int(k[4:]))
        assert "Yaratıcı" in it[navs[-1]].Text, it[navs[-1]].Text
        main_win.fire(navs[-1], "Clicked")
        assert it["Pages"].CurrentIndex == len(navs) - 1
        # çoklu seçim panoya sırayla kopyalanmalı; metin görünümü tüm (süzülmüş) transkripti gösterir
        with open(SRT, "w", encoding="utf-8") as f:
            f.write("1\n00:00:01,000 --> 00:00:02,500\nbirinci cümle\n\n2\n00:00:03,000 --> 00:00:04,000\n"
                    "ikinci cümle\n\n3\n00:00:05,000 --> 00:00:06,000\nüçüncü cümle\n")
        main_win.fire("CrSrt", "Clicked")
        tree = it["CrTree"]
        assert len(tree.rows) == 3, len(tree.rows)
        tree.sel = [tree.rows[2], tree.rows[0]]
        main_win.fire("CrCopy", "Clicked")
        assert CLIPBOARD[-1] == "birinci cümle\nüçüncü cümle", CLIPBOARD
        it["CrAsText"].Checked = True
        main_win.fire("CrAsText", "Clicked")
        assert it["CrView"].CurrentIndex == 1 and it["CrText"].PlainText.count("\n") == len(tree.rows) - 1
        main_win.fire("CrCopy", "Clicked")
        assert CLIPBOARD[-1] == "birinci cümle\nikinci cümle\nüçüncü cümle", CLIPBOARD
        it["CrAsText"].Checked = False
        main_win.fire("CrAsText", "Clicked")
        tree.sel = []
        main_win.fire("CrLoad", "Clicked")
        tree = it["CrTree"]
        assert tree.rows, "transkript yüklenmedi: " + it["LogBox"].PlainText[-300:]
        it["CrFilter"].Text = tree.rows[0].Text[3].split()[0]
        main_win.fire("CrFilter", "TextChanged")
        assert tree.rows
        tree.cur = tree.rows[0]
        main_win.fire("CrTree", "ItemDoubleClicked", {"item": tree.rows[0]})
        it["CrPrompt"].PlainText = "cümleyi anlatan sade bir kart"
        it["CrKind"].CurrentIndex = 1
        it["CrDur"].Text = "2"
        main_win.fire("CrGo", "Clicked")
        deadline = time.time() + 300
        while time.time() < deadline and "Yaratıcı bitti" not in it["LogBox"].PlainText:
            tick()
            time.sleep(0.2)
        tick()
        print(it["Log_creative"].PlainText[-600:])
        print("DURUM:", it["CrStatus"].Text)
        assert "Yaratıcı bitti — 1 dosya" in it["LogBox"].PlainText
        assert "Yaratıcı bitti" in it["Log_creative"].PlainText
        assert os.listdir(os.path.join(WORK, "claude assetler"))

        # proje klasörü boşken açık projenin AutoEdit klasörü (medyanın üstündeki _AutoEdit) bulunur
        it["Root"].Text = ""
        main_win.fire("CrLoad", "Clicked")
        tick()
        assert it["Root"].Text == WORK, it["Root"].Text
        assert it["CrTree"].rows and "Proje klasörü açık projeden bulundu" in it["LogBox"].PlainText
        # analizi olmayan klasörde Yaratıcı sekmesi uyarı gösterir, üretim başlamaz
        empty = os.path.join(os.path.dirname(WORK), "bos_klasor")
        os.makedirs(empty, exist_ok=True)
        it["Root"].Text = empty
        main_win.fire("CrLoad", "Clicked")
        assert "⚠" in it["CrStatus"].Text and "Transkript yok" in it["CrStatus"].Text, it["CrStatus"].Text
        main_win.fire("CrGo", "Clicked")
        tick()
        assert "Transkript yüklenmedi — üretim başlamadı" in it["CrStatus"].Text, it["CrStatus"].Text
        print("UYARI:", it["CrStatus"].Text)

        # Genel bakıştaki Claude sohbeti: gönder → yanıt → oturum devamı → durdur → yeni sohbet
        def wait_chat(cond, secs=20):
            end = time.time() + secs
            while time.time() < end and not cond():
                tick()
                time.sleep(0.1)
            tick()
        it["Root"].Text = WORK
        main_win.fire(navs[0], "Clicked")
        assert "Henüz mesaj yok" in it["ChatView"].HTML, it["ChatView"].HTML
        it["ChatInput"].PlainText = "en büyük kesimler hangileri?"
        main_win.fire("ChatSend", "Clicked")
        wait_chat(lambda: "Yanıt" in it["ChatStatus"].Text)
        view = it["ChatView"].HTML
        assert "Tamam: en büyük kesimler" in view and "Read: _AutoEdit/state.json" in view, view
        assert view.count("Tamam: en büyük kesimler") == 1, "yanıt iki kez eklendi"
        assert it["ChatInput"].PlainText == "" and not it["ChatStop"].Enabled
        hist_path = os.path.join(WORK, "_AutoEdit", "claude_sohbet.json")
        with open(hist_path, encoding="utf-8") as f:
            assert '"sess-1"' in f.read()
        it["ChatWrite"].Checked = True
        it["ChatInput"].PlainText = "devam et"
        main_win.fire("ChatSend", "Clicked")
        wait_chat(lambda: "Tamam: devam et" in it["ChatView"].HTML)
        with open(FAKE_LOG, encoding="utf-8") as f:
            a = [__import__("json").loads(ln) for ln in f][-1]["args"]
        assert a[a.index("--resume") + 1] == "sess-1" and "Bash" in a[a.index("--tools") + 1], a
        it["ChatInput"].PlainText = "uzun bir iş yap"
        main_win.fire("ChatSend", "Clicked")
        wait_chat(lambda: it["ChatStop"].Enabled, 5)
        assert it["ChatStop"].Enabled
        main_win.fire("ChatStop", "Clicked")
        wait_chat(lambda: "Durduruldu" in it["ChatStatus"].Text, 10)
        assert "Durduruldu" in it["ChatStatus"].Text, it["ChatStatus"].Text
        main_win.fire("ChatNew", "Clicked")
        assert "Henüz mesaj yok" in it["ChatView"].HTML and not os.path.exists(hist_path)
        print("SOHBET:", it["ChatStatus"].Text)

        # Çekim düzeni sayfası: dosyalar taranır, kaydedilen düzen state.json'a yazılır
        main_win.fire("Nav_1", "Clicked")
        assert "video" in it["LyStatus"].Text, it["LyStatus"].Text
        it["LyCams"].CurrentIndex, it["LyMics"].CurrentIndex = 0, 1  # 1 kamera, 2 mikrofon
        main_win.fire("LyMatch", "Clicked")
        assert not it["LyName_1"].Hidden and it["LyName_2"].Hidden and not it["LyWide_0"].Hidden
        main_win.fire("LySave", "Clicked")
        assert "Kaydedildi" in it["LyStatus"].Text, it["LyStatus"].Text
        with open(os.path.join(WORK, "_AutoEdit", "state.json"), encoding="utf-8") as f:
            lay = __import__("json").load(f)["layout"]
        assert lay["wide"] == ["CAM1_C001.mp4"] and len(lay["speakers"]) == 2, lay
        assert all(sp["audio"] for sp in lay["speakers"]) and not any(sp["video"] for sp in lay["speakers"]), lay
        print("DÜZEN:", it["LyStatus"].Text)

    def ExitLoop(self): pass


WORK = SRT = None
CLIPBOARD = []
NAMES_ASKED = []

if __name__ == "__main__":
    import make_scenarios
    WORK = os.path.join(sys.argv[1], "panel")
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    make_scenarios.make(WORK, 1, 2, True)
    tpm.CFG = config.load()
    tpm.CFG["worker_python"] = sys.executable
    tpm.CFG["ffmpeg"], tpm.CFG["ffprobe"] = shutil.which("ffmpeg"), shutil.which("ffprobe")
    pipeline.run_worker = tpm.fake_run_worker
    import test_creative
    from autoedit import util
    test_creative.wcreative.ask_json = test_creative.fake_ask_json
    util.run_worker = test_creative.run_worker
    orig_load = config.load
    import subprocess
    real_run = subprocess.run

    def fake_run(args, *a, **kw):  # kullanıcının panosuna dokunma
        if args == ["pbcopy"]:
            CLIPBOARD.append(kw.get("input"))
            return subprocess.CompletedProcess(args, 0)
        return real_run(args, *a, **kw)
    subprocess.run = fake_run

    def load(path=None):  # panel kendi config'ini yükler: test yollarını enjekte et
        c = orig_load(path)
        c["worker_python"], c["ffmpeg"], c["ffprobe"] = tpm.CFG["worker_python"], tpm.CFG["ffmpeg"], tpm.CFG["ffprobe"]
        c["speech"]["review"] = True
        c["source"] = "folder"  # kullanıcının config.json'undaki kaynak seçimi testi etkilemesin
        c["claude_cli"] = os.path.join(HERE, "fake_claude.py")  # sohbet sahte claude komutuyla
        c["chat"]["allow_changes"] = False
        return c
    config.load = load
    config.save_user = lambda c: None
    FAKE_LOG = os.path.join(WORK, "fake_claude.log")
    os.environ["FAKE_CLAUDE_LOG"] = FAKE_LOG
    fr = tpm.FakeResolve()
    ui, disp = UI(), Disp()
    SRT = os.path.join(WORK, "deneme.srt")
    g = {"resolve": fr, "fusion": type("F", (), {"UIManager": ui, "RequestDir": lambda s: WORK,
                                                 "RequestFile": lambda s: SRT})(),
         "bmd": type("B", (), {"UIDispatcher": staticmethod(lambda u: disp)})()}
    runpy.run_path(os.path.join(ROOT, "Caesar.py"), init_globals=g, run_name="__main__")
    tls = [t.name for t in fr.p.timelines]
    print("Timeline'lar:", tls)
    assert len(NAMES_ASKED) == 2, NAMES_ASKED  # kaba kurgu + konuşan mikrofon
    assert "Test Kurgu" in tls, "kullanıcının verdiği ad kullanılmadı"
    assert NAMES_ASKED[1] == "Test Kurgu - Mikrofon" and "Test Kurgu - Mikrofon" in tls, "varsayılan ad kullanılmadı"
    print("PANEL TESTİ BAŞARILI")
