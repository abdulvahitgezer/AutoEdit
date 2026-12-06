"""Caesar — DaVinci Resolve Studio paneli (eski adı AutoEdit).

Kurulum sonrası: Resolve > Workspace > Scripts > Utility > Caesar
Veri klasörleri eski adıyla kalır (projede _AutoEdit, ~/Library/Application Support/AutoEdit) ki
önceki projeler ve ayarlar bulunmaya devam etsin.
Panel, genel bakış sayfası ve her adım için ayrı bir sayfadan oluşur.
"""
import html
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback

APP_HOME = os.path.expanduser("~/Library/Application Support/AutoEdit/app")
if APP_HOME not in sys.path:
    sys.path.insert(0, APP_HOME)

from autoedit import candidates as cmod  # noqa: E402
from autoedit import chat as chatmod  # noqa: E402
from autoedit import classify  # noqa: E402
from autoedit import config as cfgmod  # noqa: E402
from autoedit import creative  # noqa: E402
from autoedit import layout as laymod  # noqa: E402
from autoedit import textcut  # noqa: E402
from autoedit.pipeline import FOLDER_ONLY, STEP_LABELS, STEP_ORDER, Pipeline  # noqa: E402
from autoedit.resolve_ops import ResolveContext, connect  # noqa: E402
from autoedit.util import Log, State, cancel_worker, find_project_root, has_analysis  # noqa: E402

SOURCES = [("folder", "Ham klasörden (klasörle → senkronla → montaj)"),
           ("timeline", "Açık timeline'dan (kendi montajım)")]
MODES = [("cut", "Kes — sessizlik ve ııı'ları sil"),
         ("shorten", "Kısalt — sessizlikleri kısa nefese indir, ııı'ları sil"),
         ("mark", "Sadece işaretle — hiçbir şey silme, marker koy")]
DISK = [("move", "Diskte taşı (geri alınabilir)"), ("copy", "Diskte kopyala"),
        ("none", "Diske dokunma, sadece Resolve bin'leri")]
MODELS = ["large-v3", "large-v3-turbo", "medium", "small"]
LANGS = [("tr", "Türkçe"), ("en", "İngilizce"), ("de", "Almanca"), ("fr", "Fransızca"), ("es", "İspanyolca"),
         ("ar", "Arapça"), ("ru", "Rusça"), ("auto", "Otomatik (Whisper kaydın başından bulsun)")]
CR_KINDS = [("image", "Görsel (PNG)"), ("animation", "Animasyon (MOV, şeffaf)")]
KIND = {"silence": "Sessizlik", "filler": "Dolgu (ııı)", "unknown": "Yazısız ses", "text": "Metin kesimi", "repeat": "Tekrar",
        "pause": "Kısa duraklama", "retake": "Yeniden çekim", "cue": "Onay / işaret kelimesi",
        "content": "İçerik bloğu", "word": "Söz dolgusu", "language": "Başka dil"}
# Roma teması: imparatorluk kırmızısı ve altın
GOLD, CRIMSON = "#e8b84a", "#a3202e"
LOGO = os.path.join(APP_HOME, "assets", "caesar_logo_64.png")
STATUS_STYLE = ("QLabel { border: 1px solid #6b5a33; border-radius: 4px; padding: 8px;"
                " background-color: #26282b; color: #e6e6e6; }")
RUN_STYLE = (f"QPushButton {{ background-color: {CRIMSON}; color: #fff6e0; font-weight: bold;"
             " border: 1px solid #5e0f18; border-radius: 4px; padding: 5px 12px; }"
             " QPushButton:hover { background-color: #bd2a39; }")
NAV_STYLE = "QPushButton { text-align: left; padding: 4px 10px; }"
NAV_SEL_STYLE = (f"QPushButton {{ text-align: left; padding: 4px 10px; border-left: 3px solid {GOLD};"
                 f" color: {GOLD}; font-weight: bold; }}")
HEADER = (f"<table cellspacing='0' cellpadding='0'><tr>"
          f"<td valign='middle'><img src='{LOGO}' width='48' height='48'></td>"
          f"<td valign='middle' style='padding-left:10px'>"
          f"<span style='font-family:Georgia, Times New Roman, serif; font-size:24px; letter-spacing:6px;"
          f" color:{GOLD}'><b>CAESAR</b></span><br>"
          f"<span style='color:#9a9a9a'>otomatik ön kurgu · DaVinci Resolve</span></td></tr></table>")

# Her adım sayfasının açıklaması
STEP_DESC = {
    "organize": "Proje klasöründeki ham dosyaları türüne göre ayırır (kamera, mikrofon, müzik, görsel, "
                "ek video, marka) ve Resolve'da numaralı bin'lere aktarır.",
    "sync": "Kamera seslerini mikrofon kayıtlarıyla dalga biçimi üzerinden eşleştirir ve her çekimi "
            "bir 'take' olarak gruplar.",
    "assemble": "Senkronlanan take'leri sırayla dizip montaj timeline'ını kurar. Çok kameralı çekimlerde "
                "genel plan V1'e, diğer açılar üst kanallara (kapalı) konur.",
    "analyze": "Timeline'ın konuşma kanallarını karıştırıp Whisper ile kelime kelime transkript çıkarır, "
               "sessizlikleri ve dolgu seslerini (ııı) ölçer. Kaydın dilini aşağıdan seçin; her konuşma bölümünün "
               "dili ayrıca tanınır ve başka dilde konuşulan yerler (ör. İngilizce çekimdeki Türkçe sohbet) kaba "
               "kurguda 'Başka dil' olarak kesilir. En uzun süren adımdır.",
    "roughcut": "Sessizlik, dolgu ve tekrar (yeniden başlanan cümle) adaylarını puanlar, onay ekranında kararınızı alır ve kesimleri "
                "uygulayarak yeni bir 'Kaba Kurgu' timeline'ı oluşturur. Claude API anahtarı varsa çekim arası konuşma ve "
                "uzun yeniden çekim gibi 5 sn+ içerik bloklarını da önerir (onay ekranında kontrol edilir).",
    "mics": "Kaba kurgunun (yoksa montajın) bir kopyasını oluşturur ve her mikrofon kanalını, o mikrofonun "
            "sahibinin konuştuğu yerlerden böler. Konuşma olmayan parçalar silinmez, kapatılır (disabled); böylece "
            "her an sadece konuşanın mikrofonu açık kalır. Diğer mikrofona sızan ses konuşma sayılmaz. "
            "Orijinal timeline'a dokunulmaz.",
    "concepts": "Claude kurgunun metnini okuyup görsel gereken yerleri işaretler: önemli bir kişinin adının ilk "
                "geçtiği yer (yeşil, fotoğraf), haber/olay (sarı, ekran görüntüsü), yabancı kavram (mor, info kutusu "
                "metniyle), sayı ve istatistik verilen bölüm (mavi, veri animasyonu, başı-sonu) ve yaratıcı görsel "
                "(pembe). Örnekleri liderler-lula kurgunuzdan: orada gerçekten kullandığınız ve kullanmadığınız "
                "öneriler. Liste Excel'de açılan gorsel_plan.csv'ye de yazılır. Claude hesabı ya da API anahtarı gerekir.",
    "publish": "Claude ile başlık, açıklama, bölüm zaman damgaları ve thumbnail adayları üretir. "
               "Claude API anahtarı gerekir.",
    "color": "Her klipten örnek kareler alıp yüz ve ten rengine göre pozlama / beyaz dengesi hesaplar ve "
             "CDL olarak ilk node'a uygular.",
}

# Adım sayfalarındaki ayarlar: (ID, tür, bölüm, anahtar, etiket, seçenekler)
FIELDS = {
    "organize": [("Disk", "combo", "organize", "disk_mode", "Klasörleme", DISK)],
    "sync": [("MinConf", "float", "sync", "min_confidence", "Min. eşleşme güveni", None)],
    "assemble": [],
    "analyze": [("Lang", "combo", "speech", "language", "Kaydın dili", LANGS),
                ("Model", "combo", "speech", "whisper_model", "Whisper modeli", [(m, m) for m in MODELS]),
                ("CutLang", "check", "speech", "cut_other_language",
                 "Başka dilde konuşulan yerleri kaba kurguda kes (ör. İngilizce çekimdeki Türkçe sohbet)", None)],
    "roughcut": [("Mode", "combo", "speech", "mode", "Tercih", MODES),
                 ("MinSil", "int", "speech", "min_silence_frames", "Min. sessizlik (kare)", None),
                 ("Head", "int", "speech", "head_guard_frames", "Baş koruma (kare)", None),
                 ("Tail", "int", "speech", "tail_guard_frames", "Son koruma (kare)", None),
                 ("Safe", "int", "speech", "safe_score", "Güvenli eşik (0-100)", None),
                 ("Review", "check", "speech", "review", "Kesmeden önce onay ekranını aç", None),
                 ("CutUnk", "check", "speech", "cut_untranscribed", "Yazısız sesleri de kes", None),
                 ("ContEn", "check", "content_cut", "enabled", "Claude ile içerik bloklarını öner", None)],
    "mics": [("MicPad", "int", "mics", "pad_frames", "Konuşma öncesi/sonrası pay (kare)", None),
             ("MicDom", "float", "mics", "dominance_db", "Üst üste konuşma toleransı (dB)", None),
             ("MicBridge", "int", "mics", "bridge_ms", "Konuşma içi duraklama (ms)", None)],
    "concepts": [("ConEn", "check", "concepts", "enabled", "Görsel planı çalıştır", None),
                 ("Audience", "text", "concepts", "audience", "Hedef kitle", None)],
    "publish": [("PubEn", "check", "publish", "enabled", "Yayın paketini çalıştır", None),
                ("Platform", "text", "publish", "platform", "Platform", None),
                ("Channel", "text", "publish", "channel", "Kanal / marka", None),
                ("Tone", "text", "publish", "tone", "Üslup", None),
                ("Brief", "text", "publish", "brief", "Ek bilgi", None)],
    "color": [("Frames", "int", "color", "frames_per_clip", "Klip başına örnek kare", None),
              ("MaxStops", "float", "color", "max_stops", "En fazla düzeltme (stop)", None)],
    "textcut": [("TxEnable", "check", "speech", "text_cut", "Metinden silinenleri kaba kurguda kes", None)],
    "chat": [("ChatWrite", "check", "chat", "allow_changes",
              "Claude değişiklik yapabilsin (komut çalıştırma, dosya yazma, Resolve)", None)],
}
CHAT_HINT = ("<b>Claude ile konuş</b> — bu projeye özel istediğiniz işi yazın. Claude proje klasörünü, analizi ve "
             "kayıtları okuyabilir; değişiklik izni verirseniz Resolve'da timeline kopyası açıp düzenleyebilir. "
             "Sohbet projeye kaydedilir ve panel yeniden açılınca devam eder.")
CHAT_STYLE = {"user": "#7fb2ff", "claude": "#ffb454", "error": "#ff6b6b"}

# Soldaki sayfa listesi: genel bakış, adımlar ve analizden sonra metin kurgu sayfası
PAGE_KEYS = ["overview", "layout"] + STEP_ORDER
PAGE_KEYS.insert(PAGE_KEYS.index("analyze") + 1, "textcut")
TEXTCUT_LABEL = "✎ Metin kurgu"
LAYOUT_LABEL = "⚙ Çekim düzeni"
LAYOUT_DESC = ("Kaç kamera ve kaç mikrofonla çekildiğini seçin, sonra her konuşmacının kamerasını ve mikrofonunu "
               "eşleyin. Adı aynı olan video ve ses (ör. <i>omer.mov</i> ve <i>omer.wav</i>) kendiliğinden aynı "
               "konuşmacıya konur. Konuşmacıya ait olmayan kamera <b>genel plan</b>dır; kaydı birden fazla dosyaya "
               "bölünmüşse kamera sayısını dosya sayısı kadar artırıp her parçayı bir genel plan satırına seçin. "
               "Montaj: V1 genel plan, sonra konuşmacı kameraları (kapalı); önce mikrofonlar, ardından kamera "
               "sesleri (kapalı). Tabloda seçilmeyen ses dosyaları (ör. <i>Stereo Mix</i>) montaja alınmaz.")
LAYOUT_MAX_SPK, LAYOUT_MAX_WIDE = 8, 4
TEXTCUT_DESC = ("Whisper transkripti aşağıda düzenlenebilir metin olarak açılır; her satır bir konuşma bölümüdür "
                "ve başında videodaki zamanı yazar. Videodan çıkarmak istediğiniz kelime ya da cümleleri metinden "
                "silin ve kaydedin. Kaba kurgu adımı, silinen kelimeleri sessizlik / ııı kesimleriyle birleştirip "
                "tek bir timeline oluşturur. Noktalama ve büyük/küçük harf değişiklikleri ile küçük yazım "
                "düzeltmeleri kesim sayılmaz; yeni eklenen kelimeler yok sayılır.")
# En sonda: Claude ile görsel / animasyon üretme sayfası
PAGE_KEYS.append("creative")
CREATIVE_LABEL = "✨ Yaratıcı"
CREATIVE_DESC = ("Transkriptten cümle seçin, Claude'a ne istediğinizi yazın. Üretilen görsel ya da animasyon proje "
                 "klasöründeki <i>claude assetler</i> klasörüne kaydedilir ve timeline'da cümlenin başladığı yere, "
                 "<i>Claude</i> adlı bir video kanalına konur. API anahtarı yoksa Claude hesabınız kullanılır.")

# Adım durumları: (simge, açıklama)
STATE_TEXT = {
    "idle": ("○", "Henüz çalıştırılmadı"),
    "pending": ("◌", "Sırada bekliyor"),
    "running": ("▶", "Çalışıyor"),
    "waiting": ("⏸", "Sizi bekliyor — onay ekranı açık"),
    "done": ("✔", "Tamamlandı"),
    "error": ("✖", "Hata ile bitti"),
    "notrun": ("■", "Çalıştırılmadı (iş durdu)"),
    "stopped": ("■", "Durduruldu — yarıda kesildi"),
    "userskip": ("»", "Atlandı — sırada beklerken durdurdunuz"),
    "skipped": ("·", "Bu çalıştırmaya dahil değil"),
}


def _ts(sec, fps):
    m, s = divmod(sec, 60)
    return f"{int(m):02d}:{int(s):02d}.{int(round((s % 1) * fps)):02d}"


def _dur(sec):
    m, s = divmod(int(sec), 60)
    return f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"


def _bar(frac, width=20):
    filled = int(max(0.0, min(1.0, frac)) * width)
    return "█" * filled + "░" * (width - filled)


def status_html(info, elapsed):
    """Genel bakıştaki ilerleme kutusunun metni. info: Pipeline'ın _report/_finish sözlüğü."""
    pct = max(0.0, min(1.0, info["overall"])) * 100
    if info["done"]:
        icon = "⚠" if info["error"] else ("■" if info["overall"] < 1 else "✔")
        head = f"<b>{icon} {info['note']}</b>"
        tail = f"toplam süre {_dur(elapsed)}"
    else:
        label = info["label"].split(" · ", 1)[-1]  # adım numarası yerine sıra gösteriliyor
        head = (f"<b>Adım {info['index']}/{info['count']}: {label}</b>"
                f" — adım içinde ~%{info['step_frac'] * 100:.0f}")
        tail = f"geçen {_dur(elapsed)}"
        if info["waiting"]:
            tail += " · sizi bekliyor"
        elif info["overall"] >= 0.03:
            tail += f" · kalan ~{_dur(elapsed / info['overall'] * (1 - info['overall']))}"
    text = f"{head}<br><tt>{_bar(pct / 100)}</tt>&nbsp; <b>%{pct:.0f}</b> tahmini · {tail}"
    if info["note"] and not info["done"]:
        text += f"<br><i>{info['note']}</i>"
    return text


def step_html(st, now):
    """Adım sayfasındaki durum kutusunun metni. st: tek adımın durum sözlüğü."""
    icon, text = STATE_TEXT[st["status"]]
    out = f"<b>{icon} {text}</b>"
    if st["status"] in ("running", "waiting", "done", "error"):
        frac = 1.0 if st["status"] == "done" else st["frac"]
        out += f"<br><tt>{_bar(frac)}</tt>&nbsp; <b>%{frac * 100:.0f}</b>"
        if st["t0"]:
            out += f" · süre {_dur((st['t1'] or now) - st['t0'])}"
    if st["note"]:
        out += f"<br><i>{st['note']}</i>"
    return out


def _read_state(root):
    try:
        with open(os.path.join(root, "_AutoEdit", "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def step_outputs(step, root, cfg):
    """(satırlar, açılacak yol) — adım sayfasının 'Çıktılar' bölümü için."""
    if not root:
        return ["Proje klasörü seçilmedi."], None
    d = os.path.join(root, "_AutoEdit")
    name = os.path.basename(root.rstrip("/"))
    state = _read_state(root)
    lines = []

    def f(rel, label):
        p = os.path.join(d, rel)
        lines.append(f"{'✔' if os.path.exists(p) else '–'} {label} <tt>_AutoEdit/{rel}</tt>")

    if step == "organize":
        cats = state.get("categories") or {}
        bins = cfg["organize"]["bins"]
        for cat, paths in cats.items():
            if paths:
                name = bins.get("sponsor", "03_media/05_other") + "/" + cat[8:] if cat.startswith("sponsor/") else bins.get(cat, cat)
                lines.append(f"✔ {name}: {len(paths)} dosya")
        target = root
    elif step == "sync":
        takes = state.get("takes")
        if takes:
            lines.append(f"✔ {len(takes)} take senkronlandı")
        target = d
    elif step == "assemble":
        if state.get("source_timeline"):
            lines.append(f"✔ Montaj timeline'ı: <b>{state['source_timeline']}</b>")
        target = d
    elif step == "analyze":
        f(os.path.join("analiz", "analiz.json"), "Analiz verisi")
        f(os.path.join("transkript", f"{name}.txt"), "Transkript")
        f(os.path.join("transkript", f"{name}_montaj.srt"), "Montaj altyazısı")
        target = os.path.join(d, "transkript")
    elif step == "roughcut":
        cut = state.get("cut") or {}
        if cut.get("timeline"):
            lines.append(f"✔ Kaba kurgu timeline'ı: <b>{cut['timeline']}</b>")
        f("kesim_adaylari.json", "Kesim adayları")
        f(os.path.join("transkript", "kaba_kurgu_altyazi.srt"), "Kaba kurgu altyazısı")
        target = os.path.join(d, "transkript")
    elif step == "mics":
        mics = state.get("mics") or {}
        if mics.get("timeline"):
            lines.append(f"✔ Mikrofon timeline'ı: <b>{mics['timeline']}</b> (kaynak: {mics.get('base', '')})")
        target = d
    elif step == "concepts":
        f("gorsel_plan.md", "Görsel plan")
        f("gorsel_plan.csv", "Görsel plan (Excel)")
        target = os.path.join(d, "gorsel_plan.md")
    elif step == "publish":
        pub = os.path.join(d, "yayin")
        n = len(os.listdir(pub)) if os.path.isdir(pub) else 0
        lines.append(f"{'✔' if n else '–'} Yayın paketi <tt>_AutoEdit/yayin/</tt> ({n} dosya)")
        target = pub
    else:  # color
        f("renk_cdl.json", "Renk düzeltme değerleri")
        target = os.path.join(d, "renk_cdl.json")
    if not lines:
        lines.append("Henüz çıktı yok.")
    if not os.path.exists(target):
        target = d if os.path.isdir(d) else None
    return lines, target


def main():
    try:
        res = resolve  # noqa: F821  (Resolve panelden çalıştırınca global olarak verir)
    except NameError:
        res = None
    res = connect(res)
    ui = fusion.UIManager  # noqa: F821
    disp = bmd.UIDispatcher(ui)  # noqa: F821
    cfg = cfgmod.load()

    def labeled(label, widget):
        return ui.HGroup({"Weight": 0}, [ui.Label({"Text": label, "Weight": 0.3}), widget])

    def field_widget(id_, kind, sec, key, label):
        val = cfg.get(sec, {}).get(key)
        if kind == "combo":
            return labeled(label + ":", ui.ComboBox({"ID": id_, "Weight": 0.7}))
        if kind == "check":
            return ui.CheckBox({"ID": id_, "Text": label, "Checked": bool(val), "Weight": 0})
        return labeled(label + ":", ui.LineEdit({"ID": id_, "Text": "" if val is None else str(val),
                                                 "Weight": 0.7}))

    # ------------------------------------------------------------ sayfalar
    step_boxes = [ui.CheckBox({"ID": "s_" + s, "Text": STEP_LABELS[s], "Checked": True}) for s in STEP_ORDER]
    overview = ui.VGroup({"Spacing": 6}, [
        ui.Label({"Text": "<span style='font-size:15px'><b>Genel bakış</b></span>", "Weight": 0}),
        ui.Label({"Text": "Tam çalıştırmaya dahil edilecek adımları seçin. Her adımın ayrıntısı, ayarları ve "
                          "kaydı soldaki kendi sayfasında.", "Weight": 0, "WordWrap": True}),
        ui.HGroup({"Weight": 0}, [ui.VGroup(step_boxes[:5]), ui.VGroup(step_boxes[5:])]),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "Run", "Text": "▶  Seçili adımları çalıştır", "StyleSheet": RUN_STYLE}),
            ui.Button({"ID": "Stop", "Text": "Durdur"}),
            ui.Button({"ID": "OpenOut", "Text": "Çıktı klasörü"}),
            ui.Button({"ID": "Settings", "Text": "Tüm ayarlar…"}),
        ]),
        ui.Label({"ID": "Status", "Weight": 0, "WordWrap": True, "StyleSheet": STATUS_STYLE,
                  "Text": "<b>Durum:</b> hazır — çalışan adım yok."}),
        ui.Label({"Text": "<b>Tüm kayıt</b>", "Weight": 0}),
        ui.TextEdit({"ID": "LogBox", "ReadOnly": True, "Weight": 0.45}),
        ui.Label({"Text": CHAT_HINT, "Weight": 0, "WordWrap": True}),
        ui.TextEdit({"ID": "ChatView", "ReadOnly": True, "Weight": 1}),
        ui.TextEdit({"ID": "ChatInput", "Weight": 0.25, "AcceptRichText": False,
                     "PlaceholderText": "ör. Kaba kurgudaki en uzun 10 kesimi listele · 'Mikrofon' timeline'ının bir "
                                        "kopyasında sponsor bölümünü sona taşı · Bu projede neden boşluk kaldı?"}),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "ChatSend", "Text": "➤  Gönder", "Weight": 0}),
            ui.Button({"ID": "ChatStop", "Text": "■  Durdur", "Enabled": False, "Weight": 0}),
            ui.Button({"ID": "ChatNew", "Text": "Yeni sohbet", "Weight": 0}),
            field_widget(*FIELDS["chat"][0][:5]),
        ]),
        ui.Label({"ID": "ChatStatus", "Weight": 0, "WordWrap": True, "Text": ""}),
    ])
    pages = {"overview": overview}
    for s in STEP_ORDER:
        body = [
            ui.Label({"Text": f"<span style='font-size:15px'><b>{STEP_LABELS[s]}</b></span>", "Weight": 0}),
            ui.Label({"Text": STEP_DESC[s], "Weight": 0, "WordWrap": True}),
            ui.Label({"ID": "St_" + s, "Weight": 0, "WordWrap": True, "StyleSheet": STATUS_STYLE,
                      "Text": step_html({"status": "idle", "frac": 0, "t0": None, "t1": None, "note": ""}, 0)}),
        ]
        if s in FOLDER_ONLY:
            body.append(ui.Label({"Text": "<i>Sadece 'Ham klasörden' kaynağıyla çalışır.</i>", "Weight": 0}))
        if FIELDS[s]:
            body.append(ui.Label({"Text": "<b>Ayarlar</b>", "Weight": 0}))
            body += [field_widget(*fl[:5]) for fl in FIELDS[s]]
        body += [
            ui.HGroup({"Weight": 0}, [
                ui.Button({"ID": "RunOne_" + s, "Text": "▶  Sadece bu adımı çalıştır"}),
                ui.Button({"ID": "RunFrom_" + s, "Text": "▶▶  Buradan sona kadar"}),
                ui.Button({"ID": "Stop_" + s, "Text": "■  Durdur", "Enabled": False}),
                ui.Button({"ID": "Out_" + s, "Text": "Çıktıları aç"}),
            ]),
            ui.Label({"Text": "<b>Çıktılar</b>", "Weight": 0}),
            ui.Label({"ID": "Outs_" + s, "Text": "", "Weight": 0, "WordWrap": True}),
            ui.Label({"Text": "<b>Bu adımın kaydı</b>", "Weight": 0}),
            ui.TextEdit({"ID": "Log_" + s, "ReadOnly": True, "Weight": 1}),
        ]
        pages[s] = ui.VGroup({"Spacing": 6}, body)
    ly_rows = []
    for i in range(LAYOUT_MAX_SPK):
        ly_rows.append(ui.HGroup({"Weight": 0}, [
            ui.Label({"ID": f"LySpk_{i}", "Text": f"Konuşmacı {i + 1}", "Weight": 0, "MinimumSize": [100, 0]}),
            ui.LineEdit({"ID": f"LyName_{i}", "PlaceholderText": "ad", "Weight": 0.2}),
            ui.ComboBox({"ID": f"LyVid_{i}", "Weight": 0.4}),
            ui.ComboBox({"ID": f"LyAud_{i}", "Weight": 0.4}),
        ]))
    for i in range(LAYOUT_MAX_WIDE):
        ly_rows.append(ui.HGroup({"Weight": 0}, [
            ui.Label({"ID": f"LyWideL_{i}", "Text": "Genel plan" + (f" ({i + 1}. parça)" if i else ""),
                      "Weight": 0, "MinimumSize": [100, 0]}),
            ui.ComboBox({"ID": f"LyWide_{i}", "Weight": 0.6}),
            ui.Label({"ID": f"LyWideN_{i}", "Text": "", "Weight": 0.4}),
        ]))
    pages["layout"] = ui.VGroup({"Spacing": 6}, [
        ui.Label({"Text": f"<span style='font-size:15px'><b>{LAYOUT_LABEL}</b></span>", "Weight": 0}),
        ui.Label({"Text": LAYOUT_DESC, "Weight": 0, "WordWrap": True}),
        ui.HGroup({"Weight": 0}, [
            ui.Label({"Text": "Kamera sayısı:", "Weight": 0}),
            ui.ComboBox({"ID": "LyCams", "Weight": 0.15}),
            ui.Label({"Text": "Mikrofon sayısı:", "Weight": 0}),
            ui.ComboBox({"ID": "LyMics", "Weight": 0.15}),
            ui.Button({"ID": "LyMatch", "Text": "Dosyaları tara ve adlara göre eşle", "Weight": 0}),
        ]),
        ui.HGroup({"Weight": 0}, [
            ui.Label({"Text": "", "Weight": 0, "MinimumSize": [100, 0]}),
            ui.Label({"Text": "<b>Ad</b>", "Weight": 0.2}),
            ui.Label({"Text": "<b>Video (kamera)</b>", "Weight": 0.4}),
            ui.Label({"Text": "<b>Ses (mikrofon)</b>", "Weight": 0.4}),
        ]),
    ] + ly_rows + [
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "LySave", "Text": "Kaydet", "Weight": 0, "StyleSheet": RUN_STYLE}),
            ui.Button({"ID": "LyClear", "Text": "Düzeni kaldır (otomatik senkron)", "Weight": 0}),
        ]),
        ui.Label({"ID": "LyStatus", "Weight": 0, "WordWrap": True, "StyleSheet": STATUS_STYLE,
                  "Text": "Proje klasörü seçilince dosyalar burada listelenir."}),
        ui.VGap(0, 1),
    ])
    pages["textcut"] = ui.VGroup({"Spacing": 6}, [
        ui.Label({"Text": f"<span style='font-size:15px'><b>{TEXTCUT_LABEL}</b></span>", "Weight": 0}),
        ui.Label({"Text": TEXTCUT_DESC, "Weight": 0, "WordWrap": True}),
        field_widget(*FIELDS["textcut"][0][:5]),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "TxLoad", "Text": "Transkripti yükle"}),
            ui.Button({"ID": "TxSave", "Text": "Kaydet ve hesapla"}),
            ui.Button({"ID": "TxReset", "Text": "Orijinal metne dön"}),
            ui.Button({"ID": "TxRun", "Text": "▶  Kaydet ve kaba kurguyu çalıştır"}),
        ]),
        ui.Label({"ID": "TxSum", "Weight": 0, "WordWrap": True, "StyleSheet": STATUS_STYLE,
                  "Text": "Transkript yüklenmedi. Önce 4. adım (analiz) tamamlanmış olmalı."}),
        ui.TextEdit({"ID": "TxText", "Weight": 1, "AcceptRichText": False}),
    ])
    pages["creative"] = ui.VGroup({"Spacing": 6}, [
        ui.Label({"Text": f"<span style='font-size:15px'><b>{CREATIVE_LABEL}</b></span>", "Weight": 0}),
        ui.Label({"Text": CREATIVE_DESC, "Weight": 0, "WordWrap": True}),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "CrLoad", "Text": "Transkripti yükle", "Weight": 0}),
            ui.Button({"ID": "CrSrt", "Text": "SRT seç…", "Weight": 0}),
            ui.LineEdit({"ID": "CrFilter", "PlaceholderText": "Cümlelerde ara…", "Events": {"TextChanged": True}}),
        ]),
        ui.Label({"ID": "CrInfo", "Weight": 0, "Text": "Transkript yüklenmedi."}),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "CrCopy", "Text": "Seçilenleri kopyala", "Weight": 0}),
            ui.CheckBox({"ID": "CrAsText", "Text": "Metin olarak göster (fareyle istediğiniz kısmı seçip ⌘C)",
                         "Checked": False}),
        ]),
        ui.Stack({"ID": "CrView", "Weight": 1}, [
            ui.Tree({"ID": "CrTree", "SortingEnabled": False, "SelectionMode": "ExtendedSelection",
                     "Events": {"ItemDoubleClicked": True, "ItemClicked": True}}),
            ui.TextEdit({"ID": "CrText", "ReadOnly": True, "AcceptRichText": False}),
        ]),
        ui.Label({"Text": "<b>Komut</b> — Claude ne üretsin? (stil, renk, içerik)", "Weight": 0}),
        ui.TextEdit({"ID": "CrPrompt", "Weight": 0.3,
                     "PlaceholderText": "ör. Bu cümledeki 3 maddeyi sırayla beliren ikonlu bir liste olarak göster; "
                                        "lacivert-turuncu, sade, alt üçte birlik alanda."}),
        ui.HGroup({"Weight": 0}, [
            ui.Label({"Text": "Tür:", "Weight": 0}),
            ui.ComboBox({"ID": "CrKind", "Weight": 0.5}),
            ui.Label({"Text": "Süre (sn):", "Weight": 0}),
            ui.LineEdit({"ID": "CrDur", "PlaceholderText": "cümle süresi", "Weight": 0.15}),
            ui.CheckBox({"ID": "CrPlace", "Text": "Timeline'a yerleştir", "Checked": True, "Weight": 0}),
        ]),
        ui.HGroup({"Weight": 0}, [
            ui.Button({"ID": "CrGo", "Text": "✨  Claude ile üret"}),
            ui.Button({"ID": "CrStop", "Text": "■  Durdur"}),
            ui.Button({"ID": "CrJump", "Text": "◀ Resolve'da göster"}),
            ui.Button({"ID": "CrOpen", "Text": "claude assetler klasörü"}),
        ]),
        ui.Label({"ID": "CrStatus", "Weight": 0, "WordWrap": True, "StyleSheet": STATUS_STYLE,
                  "Text": "<b>Durum:</b> hazır."}),
        ui.TextEdit({"ID": "Log_creative", "ReadOnly": True, "Weight": 0.4}),
    ])

    nav_names = [{"overview": "Genel bakış", "layout": LAYOUT_LABEL, "textcut": TEXTCUT_LABEL,
                  "creative": CREATIVE_LABEL}.get(k) or STEP_LABELS[k]
                 for k in PAGE_KEYS]
    nav = [ui.Button({"ID": f"Nav_{i}", "Text": n, "Weight": 0, "MinimumSize": [220, 30], "StyleSheet": NAV_STYLE})
           for i, n in enumerate(nav_names)]
    win = disp.AddWindow(
        {"ID": "CaesarWin", "WindowTitle": "Caesar — otomatik ön kurgu", "Geometry": [100, 80, 1080, 900]},
        ui.VGroup({"Spacing": 6}, [
            ui.Label({"ID": "Header", "Text": HEADER, "Weight": 0}),
            ui.HGroup({"Weight": 0}, [ui.Label({"Text": "Kaynak:", "Weight": 0.15}),
                                      ui.ComboBox({"ID": "Source", "Weight": 0.85})]),
            ui.Label({"Text": "<b>Proje klasörü</b> — ham dosyalar burada; çıktılar <i>_AutoEdit</i> klasörüne yazılır",
                      "Weight": 0}),
            ui.HGroup({"Weight": 0}, [
                ui.LineEdit({"ID": "Root", "PlaceholderText": "/Volumes/.../Cekim_2026_10_15"}),
                ui.Button({"ID": "Browse", "Text": "Seç…", "Weight": 0}),
            ]),
            ui.HGroup({"Weight": 1}, [
                ui.VGroup({"Weight": 0, "Spacing": 4}, nav + [ui.VGap(0, 1)]),
                ui.Stack({"ID": "Pages", "Weight": 1}, [pages[k] for k in PAGE_KEYS]),
            ]),
        ]))
    items = win.GetItems()

    def fill_combo(id_, opts, cur):
        for _k, label in opts:
            items[id_].AddItem(label)
        keys = [k for k, _ in opts]
        items[id_].CurrentIndex = keys.index(cur) if cur in keys else 0

    fill_combo("Source", SOURCES, cfg.get("source", "folder"))
    for fields in FIELDS.values():
        for id_, kind, sec, key, _label, opts in fields:
            if kind == "combo":
                fill_combo(id_, opts, cfg[sec][key])
    fill_combo("CrKind", CR_KINDS, "image")
    for n in range(1, 13):
        items["LyCams"].AddItem(str(n))
    for n in range(1, LAYOUT_MAX_SPK + 1):
        items["LyMics"].AddItem(str(n))

    q = queue.Queue()
    lines = []
    step_lines = {s: [] for s in STEP_ORDER + ["creative"]}
    worker = {"thread": None, "stop": False, "skip": set()}
    review = {"request": None, "event": threading.Event(), "result": None, "win": None}
    naming = {"request": None, "event": threading.Event(), "result": None, "win": None}
    status = {"info": None, "t0": 0.0, "shown": None}
    steps_st = {s: {"status": "idle", "frac": 0.0, "t0": None, "t1": None, "note": ""} for s in STEP_ORDER}
    cur = {"step": None, "page": 0, "ticks": 0}
    nav_style = {}  # sol menüde son uygulanan stil (seçili sayfa altınla vurgulanır)
    cr = {"tl": None, "segs": [], "rows": {}, "active": False}
    ly = {"root": None, "videos": [], "audios": [], "busy": False}
    ch = {"root": None, "hist": {"session_id": None, "messages": []}, "chat": None, "thread": None,
          "q": queue.Queue(), "t0": 0.0}

    def close_step(s, final):
        st = steps_st[s]
        if st["status"] in ("running", "waiting"):
            st["status"] = final
            if final == "done":
                st["frac"] = 1.0
        if st["status"] in ("done", "error") and not st["t1"]:
            st["t1"] = time.time()

    def on_progress(info):  # iş parçacığından çağrılır; arayüzü tick günceller
        status["info"] = info
        if not info["done"]:
            s = info["step"]
            if cur["step"] and cur["step"] != s:
                close_step(cur["step"], "done")
            st = steps_st[s]
            if st["status"] != "error":
                st["status"] = "waiting" if info["waiting"] else "running"
            st["t0"] = st["t0"] or time.time()
            st["frac"], st["note"] = info["step_frac"], info["note"]
            cur["step"] = s
        else:
            if cur["step"]:
                if "yarıda" in info["note"]:
                    final = "stopped"
                elif info["error"] and info["note"].startswith("Hata"):
                    final = "error"
                else:
                    final = "done"
                close_step(cur["step"], final)
            for st in steps_st.values():
                if st["status"] == "pending":
                    st["status"] = "notrun"
            cur["step"] = None

    def render_status():
        info = status["info"]
        now = time.time()
        if info is not None and not (info["done"] and status["shown"] is info):
            if info["done"]:
                status["end"] = status.get("end") or now
            text = status_html(info, (status.get("end") or now) - status["t0"])
            if text != items["Status"].Text:
                items["Status"].Text = text
            if cr["active"] or info.get("step") == "creative":
                items["CrStatus"].Text = text
            status["shown"] = info
        for i, s in enumerate(PAGE_KEYS):
            sel = "▸ " if cur["page"] == i else ""
            style = NAV_SEL_STYLE if sel else NAV_STYLE
            if nav_style.get(i) != style:
                items[f"Nav_{i}"].StyleSheet = nav_style[i] = style
            if s not in steps_st:  # genel bakış / metin kurgu
                label = sel + nav_names[i]
                if items[f"Nav_{i}"].Text != label:
                    items[f"Nav_{i}"].Text = label
                continue
            st = steps_st[s]
            icon = STATE_TEXT[st["status"]][0]
            label = f"{sel}{icon}  {STEP_LABELS[s]}"
            if st["status"] in ("running", "waiting"):
                label += f"  %{st['frac'] * 100:.0f}"
            if items[f"Nav_{i}"].Text != label:
                items[f"Nav_{i}"].Text = label
            text = step_html(st, now)
            if items["St_" + s].Text != text:
                items["St_" + s].Text = text
            can_stop = running() and st["status"] in ("running", "waiting", "pending")
            if items["Stop_" + s].Enabled != can_stop:
                items["Stop_" + s].Enabled = can_stop

    def refresh_outputs(s):
        if s not in STEP_ORDER:
            return
        root = items["Root"].Text.strip()
        out, _target = step_outputs(s, os.path.expanduser(root) if root else "", cfg)
        text = "<br>".join(out)
        if items["Outs_" + s].Text != text:
            items["Outs_" + s].Text = text

    def sink(line):
        print(line)
        s = cur["step"] or ("creative" if cr["active"] else None)
        if s in steps_st and "başarısız:" in line:
            steps_st[s]["status"] = "error"
        q.put((s, line))

    def show_page(i):
        cur["page"] = i
        items["Pages"].CurrentIndex = i
        refresh_outputs(PAGE_KEYS[i])
        if PAGE_KEYS[i] == "textcut" and tx["an"] is None and items["Root"].Text.strip():
            tx_load(quiet=True)
        if PAGE_KEYS[i] == "creative" and not cr["segs"] and not cr["active"]:
            on_cr_load(None)  # transkript varsa hemen gelsin, yoksa uyarı durum kutusunda görünsün
        if PAGE_KEYS[i] == "overview" and items["Root"].Text.strip():
            ch_load(os.path.expanduser(items["Root"].Text.strip()))
        if PAGE_KEYS[i] == "layout":
            ly_load(os.path.expanduser(items["Root"].Text.strip()))
        render_status()

    # ------------------------------------------------------------ çekim düzeni
    def ly_files(root):
        """Proje klasöründeki ham video ve ses dosyalarının adları (klasörlemeden sonra state'teki yerleri)."""
        cats = State(root).get("categories") if os.path.isdir(os.path.join(root, "_AutoEdit")) else None
        if not cats:
            try:
                cats = classify.scan(root, cfg["organize"]["keywords"], cfg["organize"].get("sponsors"))
            except Exception:
                cats = {}
        vids = sorted({os.path.basename(p) for p in cats.get("raw_video", [])}, key=str.lower)
        auds = sorted({os.path.basename(p) for p in cats.get("raw_audio", [])}, key=str.lower)
        return vids, auds

    def ly_combo(id_, opts, val):
        w = items[id_]
        w.Clear()
        for o in [laymod.NONE] + opts:
            w.AddItem(o)
        w.CurrentIndex = (opts.index(val) + 1) if val in opts else 0

    def ly_show(lay):
        n_mics = lay["mics"]
        n_wide = max(0, lay["cameras"] - sum(1 for sp in lay["speakers"] if sp.get("video")))
        ly["busy"] = True
        ly["shown"] = (lay["cameras"], n_mics)  # sayı kutularının olayı geç gelirse düzeni yeniden kurmasın
        items["LyCams"].CurrentIndex = max(0, lay["cameras"] - 1)
        items["LyMics"].CurrentIndex = max(0, n_mics - 1)
        for i in range(LAYOUT_MAX_SPK):
            sp = lay["speakers"][i] if i < len(lay["speakers"]) else {"name": "", "video": None, "audio": None}
            hide = i >= n_mics
            for pre in ("LySpk_", "LyName_", "LyVid_", "LyAud_"):
                items[pre + str(i)].Hidden = hide
            items[f"LyName_{i}"].Text = sp.get("name") or ""
            ly_combo(f"LyVid_{i}", ly["videos"], sp.get("video"))
            ly_combo(f"LyAud_{i}", ly["audios"], sp.get("audio"))
        wide = lay.get("wide", [])
        for i in range(LAYOUT_MAX_WIDE):
            hide = i >= max(n_wide, len(wide))
            for pre in ("LyWideL_", "LyWide_", "LyWideN_"):
                items[pre + str(i)].Hidden = hide
            ly_combo(f"LyWide_{i}", ly["videos"], wide[i] if i < len(wide) else None)
        ly["busy"] = False

    def ly_collect():
        def pick(id_, opts):
            k = items[id_].CurrentIndex
            return opts[k - 1] if 0 < k <= len(opts) else None
        n_cams, n_mics = items["LyCams"].CurrentIndex + 1, items["LyMics"].CurrentIndex + 1
        speakers = []
        for i in range(n_mics):
            v, a = pick(f"LyVid_{i}", ly["videos"]), pick(f"LyAud_{i}", ly["audios"])
            name = items[f"LyName_{i}"].Text.strip() or (os.path.splitext(a or v or "")[0]) or f"Konuşmacı {i + 1}"
            speakers.append({"name": name, "video": v, "audio": a})
        wide = [w for w in (pick(f"LyWide_{i}", ly["videos"]) for i in range(LAYOUT_MAX_WIDE)
                            if not items[f"LyWide_{i}"].Hidden) if w]
        return {"cameras": n_cams, "mics": n_mics, "speakers": speakers, "wide": wide}

    def ly_status(text, warn=False):
        items["LyStatus"].Text = f"<span style='color:#ffb454'><b>⚠ {text}</b></span>" if warn else text

    def ly_load(root, prompt=False):
        """Projenin düzenini (yoksa adlara göre önerisini) sayfaya yükler."""
        ly["root"] = root
        if not root or not os.path.isdir(root):
            ly_status("Proje klasörü yok. Üstteki alandan ham dosyaların bulunduğu klasörü seçin.", warn=True)
            return False
        ly["videos"], ly["audios"] = ly_files(root)
        saved = State(root).get("layout")
        if saved:
            ly_show(saved)
            ly_status(f"Kayıtlı düzen: {len(saved['speakers'])} konuşmacı, "
                      f"{len(saved.get('wide', []))} genel plan dosyası. Değiştirip Kaydet'e basabilirsiniz.")
            return True
        n_v, n_a = len(ly["videos"]), len(ly["audios"])
        ly_show(laymod.auto(ly["videos"], ly["audios"], max(1, n_v), max(1, min(n_a, LAYOUT_MAX_SPK))))
        ly_status(("Bu proje için çekim düzeni yok. " if prompt else "") +
                  f"Klasörde {n_v} video ve {n_a} ses dosyası var. Kamera ve mikrofon sayısını seçin, "
                  "eşleşmeleri kontrol edip Kaydet'e basın.", warn=prompt)
        return False

    def on_ly_counts(ev):
        if ly["busy"] or not ly["root"]:
            return
        n_cams, n_mics = items["LyCams"].CurrentIndex + 1, items["LyMics"].CurrentIndex + 1
        if ev is not None and ly.get("shown") == (n_cams, n_mics):
            return
        ly_show(laymod.auto(ly["videos"], ly["audios"], n_cams, n_mics))

    def on_ly_match(ev):
        root = os.path.expanduser(items["Root"].Text.strip())
        ly_load(root)
        if ly["root"]:
            on_ly_counts(None)
            ly_status("Dosyalar tarandı, adı aynı olan video ve sesler eşlendi. Kontrol edip Kaydet'e basın.")

    def on_ly_save(ev):
        root = os.path.expanduser(items["Root"].Text.strip())
        if not root or not os.path.isdir(root):
            return ly_status("Proje klasörü yok.", warn=True)
        lay = ly_collect()
        bad = laymod.problems(lay)
        if bad:
            return ly_status("; ".join(bad), warn=True)
        st = State(root)
        st.data.pop("takes", None)  # senkron yeni düzene göre yeniden kurulsun
        st["layout"] = lay
        plan = laymod.tracks(laymod.resolve(lay, [os.path.join(root, n) for n in
                                                  ly["videos"] + ly["audios"]])[0])
        ly_status(f"Kaydedildi. Montaj: {plan['n_video']} video, {plan['n_audio']} ses kanalı. "
                  "2. adım (senkron) ve 3. adım (montaj) bu düzene göre çalışacak.")
        sink(f"Çekim düzeni kaydedildi: {len(lay['speakers'])} konuşmacı, {len(lay['wide'])} genel plan dosyası")

    def on_ly_clear(ev):
        root = os.path.expanduser(items["Root"].Text.strip())
        if root and os.path.isdir(os.path.join(root, "_AutoEdit")):
            st = State(root)
            if st.data.pop("layout", None) is not None:
                st.data.pop("takes", None)
                st.save()
        ly_load(root)
        ly_status("Düzen kaldırıldı: senkron kameraları ve mikrofonları kendisi eşleştirecek.")

    def ly_prompt(root):
        """Proje açılınca: klasör kaynağında düzen yoksa çekim düzeni sayfasını açıp sor."""
        if not root or SOURCES[items["Source"].CurrentIndex][0] != "folder":
            return
        if os.path.isdir(root) and not State(root).get("layout"):
            show_page(PAGE_KEYS.index("layout"))
            ly_load(root, prompt=True)

    # ------------------------------------------------------------ onay ekranı
    def open_review(info):
        cands, fps, total = info["cands"], info["fps"], info["total_frames"]
        rw = disp.AddWindow(
            {"ID": "ReviewWin", "WindowTitle": "Caesar — kesim onayı", "Geometry": [160, 140, 980, 640]},
            ui.VGroup({"Spacing": 6}, [
                ui.Label({"ID": "Summary", "Weight": 0, "Text": ""}),
                ui.HGroup({"Weight": 0}, [
                    ui.CheckBox({"ID": "OnlyReview", "Text": "Sadece kontrol gerektirenleri göster", "Checked": True}),
                    ui.Label({"Text": "Çift tık = Resolve'da göster", "Weight": 0}),
                ]),
                ui.Tree({"ID": "Cands", "SortingEnabled": False,
                         "Events": {"ItemDoubleClicked": True, "ItemClicked": True}}),
                ui.HGroup({"Weight": 0}, [
                    ui.Button({"ID": "Show", "Text": "◀ Resolve'da göster"}),
                    ui.Button({"ID": "Approve", "Text": "✔ Kes"}),
                    ui.Button({"ID": "Reject", "Text": "— Tut"}),
                    ui.Button({"ID": "AllSafe", "Text": "Güvenlileri kes, şüphelileri tut"}),
                ]),
                ui.HGroup({"Weight": 0}, [
                    ui.Button({"ID": "Apply", "Text": "Uygula — yeni timeline oluştur"}),
                    ui.Button({"ID": "Cancel", "Text": "İptal"}),
                ]),
            ]))
        ri = rw.GetItems()
        tree = ri["Cands"]
        hdr = tree.NewItem()
        for i, h in enumerate(["#", "Karar", "Tür", "Zaman", "Süre", "Puan", "Neden · bağlam"]):
            hdr.Text[i] = h
        tree.SetHeaderItem(hdr)
        tree.ColumnCount = 7
        for i, w in enumerate([40, 70, 95, 80, 55, 50, 520]):
            tree.ColumnWidth[i] = w
        rows = {}

        def decision(c):
            return "✔ kes" if c["approved"] else "— tut"

        def refresh_summary():
            s = cmod.summary(cands, fps, total)
            ri["Summary"].Text = (f"<b>{s['total']}</b> aday · {s['safe']} güvenli · <b>{s['review']}</b> kontrol gerektiriyor"
                                  f" — onaylı {s['approved']}: <b>{s['pieces']}</b> parça atılacak, "
                                  f"<b>{s['removed_sec']:.0f} sn</b> kısalma ({s['before_sec'] / 60:.1f} → {s['after_sec'] / 60:.1f} dk)")

        def populate():
            tree.Clear()
            rows.clear()
            only = ri["OnlyReview"].Checked
            for c in cands:
                if only and c["safe"]:
                    continue
                it = tree.NewItem()
                vals = [str(c["id"]), decision(c), KIND[c["kind"]], _ts(c["start"], fps),
                        f"{c['end'] - c['start']:.2f}", f"%{c['score']}", f"{c['reason']}  ·  {c['context']}"]
                for i, v in enumerate(vals):
                    it.Text[i] = v
                tree.AddTopLevelItem(it)
                rows[c["id"]] = it
            refresh_summary()

        def selected():
            out = []
            try:
                for it in (tree.SelectedItems() or {}).values():
                    out.append(int(it.Text[0]))
            except Exception:
                pass
            if not out:
                cur_it = tree.CurrentItem()
                if cur_it:
                    out.append(int(cur_it.Text[0]))
            return out

        def set_dec(val):
            for cid in selected():
                cands[cid]["approved"] = val
                if cid in rows:
                    rows[cid].Text[1] = decision(cands[cid])
            refresh_summary()

        def show(ev=None):
            ids = selected()
            if ev and ev.get("item"):
                ids = [int(ev["item"].Text[0])]
            if ids:
                c = cands[ids[0]]
                info["jump"](max(0, round((c["start"] - 0.5) * fps)))  # yarım saniye önceden başla

        def finish(result):
            review["result"] = result
            rw.Hide()
            review["win"] = None
            review["event"].set()

        def all_safe(ev):
            for c in cands:
                c["approved"] = c["safe"] and c["kind"] != "unknown"
            populate()

        rw.On.Cands.ItemDoubleClicked = show
        rw.On.Show.Clicked = show
        rw.On.Approve.Clicked = lambda ev: set_dec(True)
        rw.On.Reject.Clicked = lambda ev: set_dec(False)
        rw.On.AllSafe.Clicked = all_safe
        rw.On.OnlyReview.Clicked = lambda ev: populate()
        rw.On.Apply.Clicked = lambda ev: finish(cands)
        rw.On.Cancel.Clicked = lambda ev: finish(None)
        rw.On.ReviewWin.Close = lambda ev: finish(None)
        populate()
        rw.Show()
        review["win"] = rw

    def reviewer(info):
        """İş parçacığından çağrılır: isteği arayüze bırakıp kullanıcıyı bekler."""
        review["event"].clear()
        review["result"] = None
        review["request"] = info
        review["event"].wait()
        return review["result"]

    # ------------------------------------------------------------ yeni timeline adı
    def open_namer(info):
        nw = disp.AddWindow(
            {"ID": "NameWin", "WindowTitle": "Caesar — yeni timeline adı", "Geometry": [220, 220, 560, 170]},
            ui.VGroup({"Spacing": 8}, [
                ui.Label({"Text": f"<b>{info['label']}</b> kesim yapıp yeni bir timeline oluşturacak.<br>"
                                  "Yeni timeline'ın adını yazın:", "Weight": 0, "WordWrap": True}),
                ui.LineEdit({"ID": "TlName", "Text": info["default"], "Weight": 0,
                             "Events": {"ReturnPressed": True}}),
                ui.Label({"ID": "NameHint", "Text": "<i>Aynı adda bir timeline varsa sonuna (2), (3)… eklenir.</i>",
                          "Weight": 0}),
                ui.HGroup({"Weight": 0}, [
                    ui.Button({"ID": "NameOk", "Text": "Oluştur"}),
                    ui.Button({"ID": "NameDefault", "Text": "Varsayılan adı kullan"}),
                    ui.Button({"ID": "NameCancel", "Text": "İptal — timeline oluşturma"}),
                ]),
            ]))
        ni = nw.GetItems()

        def finish(result):
            naming["result"] = result
            nw.Hide()
            naming["win"] = None
            naming["event"].set()

        nw.On.NameOk.Clicked = lambda ev: finish(ni["TlName"].Text.strip() or info["default"])
        nw.On.TlName.ReturnPressed = lambda ev: finish(ni["TlName"].Text.strip() or info["default"])
        nw.On.NameDefault.Clicked = lambda ev: finish(info["default"])
        nw.On.NameCancel.Clicked = lambda ev: finish(None)
        nw.On.NameWin.Close = lambda ev: finish(None)
        nw.Show()
        naming["win"] = nw

    def namer(info):
        """İş parçacığından çağrılır: adı arayüzden sorup bekler."""
        naming["event"].clear()
        naming["result"] = None
        naming["request"] = info
        naming["event"].wait()
        return naming["result"]

    # ------------------------------------------------------------ zamanlayıcı
    def tick(*_):
        try:
            _tick()
        except Exception:  # Resolve olay hatalarını göstermiyor: dosyaya yaz
            with open(os.path.join(cfgmod.APP_DIR, "panel_hata.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("[%H:%M:%S] ") + traceback.format_exc() + "\n")

    def set_log(id_, buf):
        items[id_].PlainText = "\n".join(buf[-400:])
        try:
            items[id_].MoveCursor(11)  # QTextCursor.End
        except Exception:
            pass

    def _tick():
        changed = set()
        while True:
            try:
                s, line = q.get_nowait()
            except queue.Empty:
                break
            lines.append(line)
            changed.add(None)
            if s:
                step_lines[s].append(line)
                changed.add(s)
        if None in changed:
            set_log("LogBox", lines)
        for s in changed - {None}:
            set_log("Log_" + s, step_lines[s])
        render_status()
        ch_tick()
        cur["ticks"] += 1
        if cur["ticks"] % 10 == 0:  # açık sayfanın çıktılarını ~3 sn'de bir yenile
            refresh_outputs(PAGE_KEYS[cur["page"]])
        if naming["request"] is not None:
            info, naming["request"] = naming["request"], None
            try:
                open_namer(info)
            except Exception as exc:
                sink(f"Ad penceresi açılamadı ({exc}) — varsayılan ad kullanılacak")
                naming["result"] = info["default"]
                naming["event"].set()
        if review["request"] is not None:
            info, review["request"] = review["request"], None
            try:
                open_review(info)
            except Exception as exc:
                sink(f"Onay ekranı açılamadı ({exc}) — sadece güvenli adaylar kesilecek")
                for c in info["cands"]:
                    c["approved"] = c["safe"] and c["kind"] != "unknown"
                review["result"] = info["cands"]
                review["event"].set()

    timer = None
    try:
        timer = ui.Timer({"ID": "Tick", "Interval": 300})
        # Resolve zamanlayıcı olayını ID'siz "disp.On.Timeout" ile iletir (Resolve 20'de ölçüldü);
        # "disp.On.Tick.Timeout" hata vermeden kabul edilir ama hiç tetiklenmez.
        disp.On.Timeout = tick
        try:
            disp.On.Tick.Timeout = tick  # başka sürümler / test ortamı için
        except Exception:
            pass
        timer.Start()
    except Exception:
        timer = None

    # ------------------------------------------------------------ metin kurgu
    tx = {"an": None, "orig": "", "fps": 25.0, "dir": ""}

    def tx_summary(head):
        n, sec = textcut.summary(tx["an"], items["TxText"].PlainText, collect_cfg(), tx["fps"])
        items["TxSum"].Text = (f"{head}<br><b>{n}</b> kelime silinecek · yaklaşık <b>{sec:.1f} sn</b> kesilecek"
                               f" · transkript {len(tx['an']['words'])} kelime")

    def tx_load(quiet=False):
        root = items["Root"].Text.strip()
        if not root:
            items["TxSum"].Text = "Önce proje klasörünü seçin."
            return False
        root = os.path.expanduser(root)
        state = _read_state(root)
        path = state.get("analysis")
        if not path or not os.path.exists(path):
            items["TxSum"].Text = "Bu projede transkript yok — önce 4. adımı (analiz) çalıştırın."
            return False
        with open(path, encoding="utf-8") as f:
            an = json.load(f)
        tx.update(an=an, orig=textcut.build_text(an), fps=float(state.get("analysis_fps") or 25.0),
                  dir=os.path.join(root, "_AutoEdit"))
        saved = textcut.load(tx["dir"], an)
        items["TxText"].PlainText = tx["orig"] if saved is None else saved
        tx_summary("Kayıtlı düzenleme yüklendi." if saved is not None else
                   f"Transkript yüklendi ('{state.get('analysis_timeline', '')}').")
        return True

    def tx_save():
        if tx["an"] is None and not tx_load():
            return False
        path = textcut.save(tx["dir"], tx["an"], items["TxText"].PlainText)
        tx_summary(f"✔ Kaydedildi — <tt>{os.path.relpath(path, os.path.dirname(tx['dir']))}</tt>")
        return True

    def tx_reset(ev):
        if tx["an"] is None and not tx_load():
            return
        items["TxText"].PlainText = tx["orig"]
        tx_summary("Orijinal metin geri getirildi — kaydedene kadar kayıtlı düzenleme değişmez.")

    def tx_run(ev):
        if tx_save():
            start(["roughcut"])

    # ------------------------------------------------------------ olaylar
    def on_browse(ev):
        path = fusion.RequestDir()  # noqa: F821
        if path:
            items["Root"].Text = str(path)
            refresh_outputs(PAGE_KEYS[cur["page"]])
            tx["an"] = None  # başka proje: transkript yeniden yüklenmeli
            ch_load(os.path.expanduser(str(path)))  # o projenin sohbeti
            ly_prompt(os.path.expanduser(str(path)))

    def collect_cfg():
        c = cfgmod.load()
        c["source"] = SOURCES[items["Source"].CurrentIndex][0]
        for fields in FIELDS.values():
            for id_, kind, sec, key, _label, opts in fields:
                w = items[id_]
                if kind == "combo":
                    c[sec][key] = opts[w.CurrentIndex][0]
                elif kind == "check":
                    c[sec][key] = bool(w.Checked)
                elif kind == "text":
                    c[sec][key] = w.Text.strip()
                else:
                    try:
                        v = float(w.Text.replace(",", "."))
                        c[sec][key] = int(round(v)) if kind == "int" else v
                    except ValueError:
                        pass
        return c

    auto_root = {"path": None}  # panelin kendisinin doldurduğu varsayılan klasör

    def guess_root():
        """Açık projenin Caesar çalışma klasörü (medyanın üst klasörlerinde ya da ~/Movies/AutoEdit altında state.json)."""
        try:
            rctx = ResolveContext(res)
            tl = rctx.project.GetCurrentTimeline()
            return find_project_root(rctx.media_paths(), rctx.timeline_names(), tl.GetName() if tl else None,
                                     [os.path.expanduser("~/Movies/AutoEdit")])
        except Exception as exc:
            sink(f"Proje klasörü aranamadı: {exc}")
            return None

    def resolve_root(c):
        root = items["Root"].Text.strip()
        # alan boşsa ya da panelin kendi açtığı analizsiz varsayılan klasörse açık projenin klasörünü ara
        if root and not (root == auto_root["path"] and not has_analysis(root)):
            return os.path.expanduser(root)
        found = guess_root()
        if found and found[0] != root:
            items["Root"].Text = found[0]
            auto_root["path"] = None
            sink(f"Proje klasörü açık projeden bulundu: {found[0]}"
                 + ("" if found[1] else " (henüz analiz yok)"))
            return found[0]
        if root:
            return os.path.expanduser(root)
        if c["source"] == "timeline":  # klasör verilmediyse çıktılar için varsayılan klasör
            tl = ResolveContext(res).project.GetCurrentTimeline()
            name = tl.GetName() if tl else "timeline"
            safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in name)
            path = os.path.expanduser(f"~/Movies/AutoEdit/{safe}")
            os.makedirs(path, exist_ok=True)
            items["Root"].Text = auto_root["path"] = path
            return path
        return ""

    def job(root, steps, c):
        log = Log(sink)
        try:
            ctx = ResolveContext(res)
            rv = reviewer if (timer is not None and c["speech"].get("review", True)) else None
            nm = namer if timer is not None else None
            Pipeline(ctx, c, root, log, reviewer=rv, progress=on_progress, namer=nm).run(
                steps, source=c["source"], stop_flag=lambda: worker["stop"], skip=lambda s: s in worker["skip"])
        except Exception as exc:
            log(f"✖ HATA: {exc}")
            last = status["info"] or {"overall": 0.0}
            on_progress({"index": 0, "count": 0, "step": None, "label": "", "step_frac": 0.0,
                         "overall": last["overall"], "note": f"Hata: {exc}", "waiting": False,
                         "done": True, "error": True})
            for ln in traceback.format_exc().splitlines()[-6:]:
                log("   " + ln)

    def start(steps):
        nonlocal cfg
        if worker["thread"] and worker["thread"].is_alive():
            sink("Zaten çalışıyor…")
            tick()
            return
        c = collect_cfg()
        root = resolve_root(c)
        if not root or not os.path.isdir(root):
            sink("Önce geçerli bir proje klasörü seçin.")
            tick()
            return
        if c["source"] == "timeline":
            dropped = [s for s in steps if s in FOLDER_ONLY]
            steps = [s for s in steps if s not in FOLDER_ONLY]
            if dropped:
                sink("Kaynak 'Açık timeline' olduğu için atlandı: " + ", ".join(STEP_LABELS[s] for s in dropped))
        if not steps:
            sink("Çalıştırılacak adım yok.")
            tick()
            return
        if "analyze" in steps:
            tx["an"] = None  # yeni analizden sonra transkript yeniden yüklenecek
        elif "roughcut" in steps and tx["an"] is not None and tx["dir"] == os.path.join(root, "_AutoEdit"):
            textcut.save(tx["dir"], tx["an"], items["TxText"].PlainText)  # açık düzenlemeyi kaydet
        cfgmod.save_user(_merge_user(c))
        cfg = c
        worker["stop"] = False
        worker["skip"] = set()
        status.update(info=None, t0=time.time(), end=None, shown=None)
        cur["step"] = None
        for s in steps:  # bu çalıştırmada olmayan adımlar önceki sonuçlarını korur
            steps_st[s].update(status="pending", frac=0.0, t0=None, t1=None, note="")
            step_lines[s].clear()
            set_log("Log_" + s, [])
        items["Status"].Text = "<b>Başlatılıyor…</b>"
        render_status()
        if timer is None:  # zamanlayıcı yoksa senkron çalıştır (onay ekranı olmadan)
            job(root, steps, c)
            tick()
            return
        worker["thread"] = threading.Thread(target=job, args=(root, steps, c), daemon=True)
        worker["thread"].start()

    def on_run(ev):
        start([s for s in STEP_ORDER if items["s_" + s].Checked])

    def on_run_one(s):
        start([s])

    def on_run_from(s):
        i = STEP_ORDER.index(s)
        start([s] + [x for x in STEP_ORDER[i + 1:] if items["s_" + x].Checked])

    def running():
        return bool(worker["thread"] and worker["thread"].is_alive())

    def stop_all():
        """Çalışan adımı hemen keser (worker süreci sonlandırılır) ve sonraki adımları iptal eder."""
        worker["stop"] = True
        cancel_worker()
        for box in (review, naming):  # onay / ad penceresi açıksa: timeline oluşturmadan kapat
            if box["win"] is not None:
                try:
                    box["win"].Hide()
                except Exception:
                    pass
            box["win"], box["result"], box["request"] = None, None, None
            box["event"].set()
        note = "Durduruluyor — Resolve işlemi sürüyorsa o bitince duracak"
        if status["info"] and not status["info"]["done"]:
            status["info"] = dict(status["info"], note=note)

    def on_stop(ev):
        if not running():
            sink("Çalışan bir iş yok.")
            tick()
            return
        sink("Durdurma istendi — çalışan adım kesiliyor, sonraki adımlar çalıştırılmayacak.")
        stop_all()
        tick()

    def on_step_stop(s):
        st = steps_st[s]
        if not running():
            sink("Çalışan bir iş yok.")
        elif st["status"] in ("running", "waiting"):
            sink(f"{STEP_LABELS[s]} durduruluyor — sonraki adımlar da çalıştırılmayacak.")
            stop_all()
        elif st["status"] == "pending":
            worker["skip"].add(s)
            st["status"] = "userskip"
            sink(f"{STEP_LABELS[s]} sıradan çıkarıldı — diğer adımlar devam edecek.")
        else:
            sink(f"{STEP_LABELS[s]} şu an çalışmıyor ya da sırada değil.")
        tick()

    def open_path(p):
        if p and os.path.isdir(p):
            subprocess.Popen(["open", p])
        elif p and os.path.exists(p):
            subprocess.Popen(["open", "-R", p])  # dosyayı Finder'da göster

    def on_open_out(ev):
        root = items["Root"].Text.strip()
        open_path(os.path.join(os.path.expanduser(root), "_AutoEdit") if root else "")

    def on_step_out(s):
        root = items["Root"].Text.strip()
        _out, target = step_outputs(s, os.path.expanduser(root) if root else "", cfg)
        if target:
            open_path(target)
        else:
            sink("Bu adımın henüz çıktısı yok.")
            tick()

    def on_settings(ev):
        if not os.path.exists(cfgmod.USER_CONFIG):
            cfgmod.save_user(cfgmod.load())
        subprocess.Popen(["open", "-t", cfgmod.USER_CONFIG])

    def on_close(ev):
        if ch["chat"] is not None:
            ch["chat"].stop()
        if worker["thread"] and worker["thread"].is_alive():
            worker["stop"] = True
            review["event"].set()
            naming["event"].set()
        if timer is not None:
            try:
                timer.Stop()
            except Exception:
                pass
        disp.ExitLoop()

    # ------------------------------------------------------------ yaratıcı
    def cr_setup_tree():
        tree = items["CrTree"]
        hdr = tree.NewItem()
        for i, h in enumerate(["#", "Zaman", "Süre", "Cümle"]):
            hdr.Text[i] = h
        tree.SetHeaderItem(hdr)
        tree.ColumnCount = 4
        for i, w in enumerate([45, 70, 45, 520]):
            tree.ColumnWidth[i] = w

    def cr_populate():
        tree = items["CrTree"]
        tree.Clear()
        cr["rows"] = {}
        needle = items["CrFilter"].Text.strip().lower()
        for i, sg in enumerate(cr["segs"]):
            if needle and needle not in sg["text"].lower():
                continue
            it = tree.NewItem()
            for col, v in enumerate([str(i + 1), creative.fmt_ts(sg["start"]),
                                     f"{sg['end'] - sg['start']:.1f}", sg["text"].strip()]):
                it.Text[col] = v
            tree.AddTopLevelItem(it)
            cr["rows"][i] = it
        items["CrText"].PlainText = "\n".join(cr_line(i) for i in cr["rows"])

    def cr_line(i):
        return f"[{creative.fmt_ts(cr['segs'][i]['start'])}] {cr['segs'][i]['text'].strip()}"

    def on_cr_copy(ev):
        """Ağaçta seçili cümleleri (Shift/⌘ ile çoklu seçim) sırayla panoya kopyalar; metin görünümünde tümünü."""
        ids = list(cr["rows"]) if items["CrAsText"].Checked else cr_selected()
        if not ids:
            sink("Yaratıcı: kopyalanacak cümle yok — önce transkripti yükleyip cümle seçin.")
            return tick()
        text = "\n".join(cr["segs"][i]["text"].strip() for i in ids)
        subprocess.run(["pbcopy"], input=text, text=True, encoding="utf-8")
        sink(f"Yaratıcı: {len(ids)} cümle panoya kopyalandı")
        tick()

    def on_cr_as_text(ev):
        items["CrView"].CurrentIndex = 1 if items["CrAsText"].Checked else 0

    def cr_selected():
        tree, out = items["CrTree"], []
        try:
            for it in (tree.SelectedItems() or {}).values():
                out.append(int(it.Text[0]) - 1)
        except Exception:
            pass
        if not out:
            it = tree.CurrentItem()
            if it:
                out.append(int(it.Text[0]) - 1)
        return sorted(set(out))

    def cr_loaded(tl_name, segs, source):
        cr.update(tl=tl_name, segs=segs)
        cr_populate()
        items["CrInfo"].Text = (f"<b>{len(segs)}</b> cümle · timeline: <b>{tl_name or 'açık timeline'}</b> · {source}"
                                " — çift tık: Resolve'da o ana git; birden çok cümle seçebilirsiniz")

    def cr_warn(text):
        """Yaratıcı sekmesinin durum kutusunda görünür uyarı (günlükte kaybolmasın)."""
        items["CrStatus"].Text = f"<span style='color:#ffb454'><b>⚠ {text}</b></span>"
        sink("Yaratıcı: " + text)
        tick()

    def on_cr_load(ev):
        c = collect_cfg()
        root = resolve_root(c)
        if not root or not os.path.isdir(root):
            return cr_warn("Proje klasörü yok. Üstteki proje klasörü alanından Caesar'ın çalıştığı klasörü seçin.")
        try:
            tl_name, segs = creative.load_transcript(ResolveContext(res), c, root, Log(sink))
        except Exception as exc:
            cr.update(tl=None, segs=[])  # başka klasörün eski cümleleriyle üretilmesin
            cr_populate()
            items["CrInfo"].Text = "Transkript yüklenmedi."
            return cr_warn(f"Transkript yok ({root}). {exc}")
        cr_loaded(tl_name, segs, "analiz transkripti")
        items["CrStatus"].Text = f"<b>Durum:</b> {len(segs)} cümle yüklendi — cümle seçip komut yazın."
        sink(f"Yaratıcı: {len(segs)} cümle yüklendi ({tl_name})")
        tick()

    def on_cr_srt(ev):
        try:
            path = fusion.RequestFile()  # noqa: F821
        except Exception:
            path = None
        if not path:
            return
        try:
            segs = creative.parse_srt(str(path))
            tl = ResolveContext(res).project.GetCurrentTimeline()
        except Exception as exc:
            sink(f"Yaratıcı: {exc}")
            return tick()
        cr_loaded(tl.GetName() if tl else None, segs, os.path.basename(str(path)))
        tick()

    def on_cr_jump(ev=None):
        ids = cr_selected()
        if ev and ev.get("item"):
            ids = [int(ev["item"].Text[0]) - 1]
        if not ids:
            return
        rctx = ResolveContext(res)
        tl = (rctx.find_timeline(cr["tl"]) if cr["tl"] else None) or rctx.project.GetCurrentTimeline()
        if tl:
            rctx.jump(tl, max(0, round(cr["segs"][ids[0]]["start"] * rctx.timeline_fps(tl))))

    def cr_job(root, c, ids, command, kind, seconds, place):
        log = Log(sink)
        n = len(ids)

        def report(k, frac, note, done=False, error=False):  # adım listesine değil, sadece durum kutusuna
            status["info"] = {"index": k + 1, "count": n, "step": "creative", "label": "Yaratıcı · Claude ile üretim",
                              "step_frac": frac, "overall": (k + frac) / n, "note": note, "waiting": False,
                              "done": done, "error": error}
        made, failed = [], 0
        try:
            for k, i in enumerate(ids):
                if worker["stop"]:
                    log("Durduruldu.")
                    break
                report(k, 0.0, f"Cümle {i + 1}: Claude tasarlıyor")
                log.progress = lambda p, k=k, i=i: report(
                    k, p, f"Cümle {i + 1}: " + ("Claude tasarlıyor" if p < 0.4 else "kareler çiziliyor"))
                try:
                    r = creative.generate(ResolveContext(res), c, root, cr["tl"], cr["segs"], i, command, kind,
                                          seconds, place, log)
                    made.append(r["file"])
                except Exception as exc:
                    failed += 1
                    log(f"  ✖ Cümle {i + 1} üretilemedi: {exc}")
            note = f"Yaratıcı bitti — {len(made)} dosya" + (f", {failed} hata" if failed else "")
            log(f"✔ {note}. Klasör: {os.path.join(root, c.get('creative', {}).get('folder', 'claude assetler'))}")
            report(max(0, n - 1), 1.0, note, done=True, error=bool(failed))
        finally:
            cr["active"] = False

    def on_cr_go(ev):
        if running():
            sink("Zaten çalışıyor…")
            return tick()
        ids = cr_selected()
        if not cr["segs"]:
            return cr_warn("Transkript yüklenmedi — üretim başlamadı. Önce 'Transkripti yükle' (analizi olan proje "
                           "klasörüyle) ya da 'SRT seç…' ile cümleleri getirin.")
        if not ids:
            return cr_warn("Cümle seçilmedi — listeden bir ya da daha fazla cümle seçin.")
        command = (items["CrPrompt"].PlainText or "").strip()
        if not command:
            return cr_warn("Komut boş — Claude'un ne üreteceğini yazın.")
        seconds = None
        if items["CrDur"].Text.strip():
            try:
                seconds = max(0.5, float(items["CrDur"].Text.replace(",", ".")))
            except ValueError:
                sink("Yaratıcı: süre sayı olmalı (saniye).")
                return tick()
        c = collect_cfg()
        root = resolve_root(c)
        if not root or not os.path.isdir(root):
            return cr_warn("Proje klasörü yok. Üstteki proje klasörü alanından Caesar'ın çalıştığı klasörü seçin.")
        kind = CR_KINDS[items["CrKind"].CurrentIndex][0]
        args = (root, c, ids, command, kind, seconds, bool(items["CrPlace"].Checked))
        worker["stop"] = False
        cr["active"] = True
        step_lines["creative"].clear()
        status.update(info=None, t0=time.time(), end=None, shown=None)
        items["CrStatus"].Text = items["Status"].Text = "<b>Yaratıcı başlatılıyor…</b>"
        if timer is None:
            cr_job(*args)
            return tick()
        worker["thread"] = threading.Thread(target=cr_job, args=args, daemon=True)
        worker["thread"].start()

    def on_cr_open(ev):
        root = items["Root"].Text.strip()
        out = os.path.join(os.path.expanduser(root), cfg.get("creative", {}).get("folder", "claude assetler")) \
            if root else ""
        if out and os.path.isdir(out):
            open_path(out)
        else:
            sink("Yaratıcı: henüz üretilmiş bir dosya yok.")
            tick()

    # ------------------------------------------------------------ Claude sohbeti
    def ch_active():
        return bool(ch["thread"] and ch["thread"].is_alive()) or (timer is None and ch["chat"] is not None)

    def ch_render():
        parts = []
        for m in ch["hist"]["messages"]:
            body = html.escape(m.get("text", "")).replace("\n", "<br>")
            role = m.get("role")
            if role in ("user", "claude"):
                who = "Siz" if role == "user" else "Claude"
                parts.append(f"<p><b style='color:{CHAT_STYLE[role]}'>{who}</b> "
                             f"<span style='color:#777'>{html.escape(m.get('t', ''))}</span><br>{body}</p>")
            elif role == "error":
                parts.append(f"<p style='color:{CHAT_STYLE['error']}'><b>✖</b> {body}</p>")
            else:  # tool / info: Claude'un ne yaptığı
                parts.append(f"<div style='color:#8a8a8a'>· {body}</div>")
        if not parts:
            parts.append("<p style='color:#8a8a8a'><i>Henüz mesaj yok. Bu projeyle ilgili bir istek yazıp Gönder'e "
                         "basın.</i></p>")
        items["ChatView"].HTML = "".join(parts)
        try:
            items["ChatView"].MoveCursor(11)  # QTextCursor.End
        except Exception:
            pass

    def ch_load(root):
        """Proje değiştiyse o projenin kayıtlı sohbetini getir."""
        if root == ch["root"] or ch_active():
            return
        ch.update(root=root, hist=chatmod.load_history(root) if os.path.isdir(root) else
                  {"session_id": None, "messages": []})
        ch_render()

    def ch_add(role, text):
        ch["hist"]["messages"].append({"role": role, "text": text, "t": time.strftime("%d.%m %H:%M")})

    def ch_tick():
        changed = False
        while True:
            try:
                kind, val = ch["q"].get_nowait()
            except queue.Empty:
                break
            changed = True
            if kind == "done":
                ch["hist"]["session_id"] = val.get("session_id")
                text = (val.get("text") or "").strip()
                last = next((m["text"] for m in reversed(ch["hist"]["messages"]) if m["role"] != "tool"), None)
                if val.get("error"):
                    ch_add("error", text or "Claude yanıt vermedi.")
                elif text and text != last:
                    ch_add("claude", text)
                ch["chat"] = None
                try:
                    chatmod.save_history(ch["root"], ch["hist"])
                except OSError as exc:
                    sink(f"Sohbet kaydedilemedi: {exc}")
                items["ChatStatus"].Text = ("Durduruldu." if text == "Durduruldu." else
                                            f"Yanıt {time.time() - ch['t0']:.0f} sn'de geldi.")
            else:
                ch_add({"text": "claude"}.get(kind, kind), val)
        if changed:
            ch_render()
        busy = ch_active()
        if items["ChatStop"].Enabled != busy:
            items["ChatStop"].Enabled = busy
        if busy:
            items["ChatStatus"].Text = (f"<b>Claude çalışıyor…</b> {time.time() - ch['t0']:.0f} sn — "
                                        "Durdur ile kesebilirsiniz.")

    def ch_job(obj, message, sid, sysp, allow):
        try:
            r = obj.run(message, sid, sysp, allow)
        except Exception as exc:
            r = {"text": f"Sohbet hatası: {exc}", "session_id": sid, "error": True}
        ch["q"].put(("done", r))

    def on_chat_send(ev):
        if ch_active():
            items["ChatStatus"].Text = "Claude hâlâ önceki mesajı yanıtlıyor — bitmesini bekleyin ya da Durdur'a basın."
            return
        message = (items["ChatInput"].PlainText or "").strip()
        if not message:
            items["ChatStatus"].Text = "Önce bir mesaj yazın."
            return
        c = collect_cfg()
        root = resolve_root(c)
        if not root or not os.path.isdir(root):
            items["ChatStatus"].Text = ("<span style='color:#ffb454'><b>⚠ Proje klasörü yok.</b> Üstteki alandan "
                                        "projenin klasörünü seçin; sohbet o projeye kaydedilir.</span>")
            return
        ch_load(root)
        cfgmod.save_user(_merge_user(c))
        try:
            rctx = ResolveContext(res)
        except Exception:
            rctx = None
        allow = bool(c["chat"].get("allow_changes"))
        sysp = chatmod.system_prompt(root, chatmod.project_context(rctx, root, _read_state(root)), allow, running())
        ch_add("user", message)
        if not allow:
            ch_add("info", "Salt okuma: Claude dosyaları okuyabilir ama değişiklik yapamaz.")
        items["ChatInput"].PlainText = ""
        chatmod.save_history(root, ch["hist"])
        ch_render()
        ch["t0"] = time.time()
        ch["chat"] = chatmod.Chat(c, root, lambda kind, text: ch["q"].put((kind, text)))
        args = (ch["chat"], message, ch["hist"]["session_id"], sysp, allow)
        if timer is None:
            ch_job(*args)
            return ch_tick()
        ch["thread"] = threading.Thread(target=ch_job, args=args, daemon=True)
        ch["thread"].start()
        ch_tick()

    def on_chat_stop(ev):
        if ch["chat"] is not None:
            ch["chat"].stop()
            items["ChatStatus"].Text = "Durduruluyor…"

    def on_chat_new(ev):
        if ch_active():
            items["ChatStatus"].Text = "Claude çalışırken yeni sohbet başlatılamaz — önce Durdur'a basın."
            return
        root = ch["root"] or os.path.expanduser(items["Root"].Text.strip())
        if root and os.path.isdir(root):
            chatmod.reset_history(root)
        ch.update(root=root, hist={"session_id": None, "messages": []})
        ch_render()
        items["ChatStatus"].Text = "Yeni sohbet — önceki sohbet _AutoEdit klasöründe .eski.json olarak saklandı."

    win.On.ChatSend.Clicked = on_chat_send
    win.On.ChatStop.Clicked = on_chat_stop
    win.On.ChatNew.Clicked = on_chat_new
    win.On.Browse.Clicked = on_browse
    win.On.LyCams.CurrentIndexChanged = on_ly_counts
    win.On.LyMics.CurrentIndexChanged = on_ly_counts
    win.On.LyMatch.Clicked = on_ly_match
    win.On.LySave.Clicked = on_ly_save
    win.On.LyClear.Clicked = on_ly_clear
    win.On.Run.Clicked = on_run
    win.On.Stop.Clicked = on_stop
    win.On.OpenOut.Clicked = on_open_out
    win.On.Settings.Clicked = on_settings
    win.On.CaesarWin.Close = on_close
    win.On.TxLoad.Clicked = lambda ev: tx_load()
    win.On.TxSave.Clicked = lambda ev: tx_save()
    win.On.TxReset.Clicked = tx_reset
    win.On.TxRun.Clicked = tx_run
    win.On.CrLoad.Clicked = on_cr_load
    win.On.CrSrt.Clicked = on_cr_srt
    win.On.CrFilter.TextChanged = lambda ev: cr_populate()
    win.On.CrCopy.Clicked = on_cr_copy
    win.On.CrAsText.Clicked = on_cr_as_text
    win.On.CrTree.ItemDoubleClicked = on_cr_jump
    win.On.CrJump.Clicked = on_cr_jump
    win.On.CrGo.Clicked = on_cr_go
    win.On.CrStop.Clicked = on_stop
    win.On.CrOpen.Clicked = on_cr_open
    cr_setup_tree()
    for i in range(len(nav_names)):
        getattr(win.On, f"Nav_{i}").Clicked = lambda ev, i=i: show_page(i)
    for s in STEP_ORDER:
        getattr(win.On, "RunOne_" + s).Clicked = lambda ev, s=s: on_run_one(s)
        getattr(win.On, "RunFrom_" + s).Clicked = lambda ev, s=s: on_run_from(s)
        getattr(win.On, "Out_" + s).Clicked = lambda ev, s=s: on_step_out(s)
        getattr(win.On, "Stop_" + s).Clicked = lambda ev, s=s: on_step_stop(s)
    win.Show()
    ch_render()
    show_page(0)
    if not items["Root"].Text.strip() and SOURCES[items["Source"].CurrentIndex][0] == "folder":
        found = guess_root()  # açık projenin klasörü: düzen sorusu için
        if found:
            items["Root"].Text = found[0]
    ly_prompt(os.path.expanduser(items["Root"].Text.strip()))
    sink("Caesar hazır. Kaynağı seçin; tüm adımları Genel bakış'tan, tek bir adımı kendi sayfasından çalıştırın.")
    tick()
    disp.RunLoop()
    win.Hide()


def _merge_user(c):
    """Kullanıcının config.json'unu panelden gelen değerlerle güncelle."""
    user = {}
    if os.path.exists(cfgmod.USER_CONFIG):
        with open(cfgmod.USER_CONFIG, encoding="utf-8") as f:
            user = json.load(f)
    user["source"] = c["source"]
    for fields in FIELDS.values():
        for _id, _kind, sec, key, _label, _opts in fields:
            user.setdefault(sec, {})[key] = c[sec][key]
    user.pop("audio", None)  # eski ses temizleme adımının ayarı
    return user


main()
