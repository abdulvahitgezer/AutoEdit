# Caesar (eski adı AutoEdit) — çalışma notları

Bu dosya, 16–27 Ekim 2026 arasındaki AutoEdit oturumlarının birleştirilmiş özetidir. Kullanıcı Türkçe konuşur; yanıtlar Türkçe olmalı.

## Ne bu proje
DaVinci Resolve Studio 21 için Python eklentisi (panel + arka plan worker'ı). Ham çekimden klasörleme, senkron, montaj, Whisper analizi ve kaba kurgu yapar. Ayrıntılı kullanım README.md'de.

## Ad değişikliği (6 Kas)
- Uygulamanın adı **Caesar** oldu; panel dosyası `Caesar.py`, Resolve menüsünde Utility › Caesar. Logo 8 bit pugio: `assets/make_logo.py` → `assets/caesar_logo_{32,64,128,256}.png`.
- Bilerek eski adla kalanlar (değiştirmek mevcut projeleri/ayarları koparır): proje içindeki `_AutoEdit` klasörü, `~/Library/Application Support/AutoEdit`, `~/Movies/AutoEdit`, Python paketi `autoedit`, git deposu adı.

## Konumlar
| Ne | Yol |
|---|---|
| Kaynak (asıl kopya, git) | `~/Desktop/AutoEdit` — dal `main`, uzak depo `github.com/abdulvahitgezer/AutoEdit` (gizli) |
| Kurulu kopya (panelin çalıştırdığı kod) | `~/Library/Application Support/AutoEdit/app` |
| Resolve panel dosyası | `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/Caesar.py` |
| Python ortamı | `~/Library/Application Support/AutoEdit/venv` |
| Kullanıcı ayarları | `~/Library/Application Support/AutoEdit/config.json` |
| Claude API anahtarı (henüz yok) | `~/Library/Application Support/AutoEdit/anthropic_key` |
| Eski yedek | `~/Downloads/AutoEdit-yedek-2026-10-26` |

- Kaynak 27 Ekim'de `~/Downloads/AutoEdit`'ten taşındı; o yol artık yok.
- İş akışı: önce kaynakta değiştir → testleri çalıştır → kurulu kopyaya ve panel dosyasına kopyala → kullanıcıya "paneli kapatıp yeniden açın" de.
- Kurulu kopyaya yazmadan önce kaynakla farkına bak: başka oturumlar daha önce üzerine yazıp değişiklik kaybettirdi (24 Ekim'deki klasör şablonu 26 Ekim'de ezilmişti).
- `pekin_kronolojik_liste.csv` eklentiyle ilgisiz (Pekin projesi için çekim sırası listesi); commit'lenmez.

## Ortam notları
- Resolve, Python betiklerini çalıştırmak için python.org'dan kurulan Python 3.12'yi ister; Homebrew Python yetmedi.
- Mac: M4, 16 GB RAM, disk sık sık %95 dolu. Whisper (mlx-whisper, `large-v3-turbo`) 100 dk ses için 10–20 dk sürer, ~10 GB bellek tutar.
- Claude bağlantısı: API anahtarı yoksa Claude masaüstü uygulamasındaki `claude` aracı kullanılır (hesapla `/login` yapıldı, 26 Ekim'de çalıştığı doğrulandı).
- `gh` Homebrew ile kuruldu, `abdulvahitgezer` hesabıyla giriş yapılı.

## Adımlar (panel sırası)
1 Klasörleme · 2 Senkron · 3 Montaj · 4 Analiz (Whisper) · 5 Kaba kurgu · 6 Konuşan mikrofon · 7 Görsel plan (iç adı hâlâ `concepts`) · 8 Yayın paketi · 9 Renk düzeltme. Ayrıca numarasız "✎ Metin kurgu" (4'ün altında) ve "✨ Yaratıcı" sayfaları.

## Eklenen özellikler (kronolojik)
- **Sayfalı panel** (16 Eki): her adım için ayrı sayfa, durum/süre/kayıt.
- **Metin kurgu** (17 Eki): transkriptten silinen kelimeler kesim olur; `_AutoEdit/transkript/metin_kurgu.json`. Analiz yeniden çalışırsa eski düzenleme kullanılmaz.
- **Durdur düğmesi** (17 Eki): çalışan worker'ı alt işlemleriyle öldürür; sıradaki adımı atlar. Resolve'un kendi işlemleri yarıda kesilemez.
- **6 · Konuşan mikrofon** (18 Eki): kaba kurgunun kopyasında, her mikrofon yalnız sahibi konuşurken açık (±5 kare pay), diğer parçalar disabled.
- **Timeline adı sorma** (18 Eki): 5 ve 6. adımlar yeni timeline adını sorar.
- **Akustik tekrar tespiti** (18 Eki): Whisper'ın yazmadığı tekrarları sesin öz-benzerliğiyle bulur ("Tekrar" adayı).
- **Elle kurguya göre ayar** (23 Eki): kısa duraklama (enerji temelli), yeniden çekim, onay/işaret kelimesi ("Tamam.", baştaki "Dedim") adayları.
- **İçerik bloğu** (23 Eki): Claude 5 sn+ çekim arası/yeniden çekim/editoryal blokları önerir; `worker/content.py`, örnekler `worker/content_examples.json`. Otomatik kesilmez, onay ekranında karar verilir. Gerçek API ile ölçülmedi (vekil ölçüm: önerilen sürenin %95–98'i elle de atılmış).
- **Yaratıcı sayfası** (26 Eki, öbür bilgisayardan birleştirildi): transkriptten cümle seç → Claude PNG ya da şeffaf MOV üretir → `claude assetler` klasörü ve "Claude" kanalı. Çoklu seçim kopyalama ve "Metin olarak göster" eklendi.
- **Montajda fps uydurma** (24 Eki): ana kameranın fps'i bulunur; boş projede proje fps'i, aksi halde montaj timeline fps'i ayarlanır.
- **Klasör şablonu** (26 Eki): `MediaFiles/01_footages`, `02_audio`, `03_media/01_images|02_video|03_music|04_sound_effect|05_other`. Sponsorlar `05_other/<sponsor>`, isimlik/logo/ayraç `05_other`; footage'a girmezler (`autoedit/classify.py`, `organize.sponsors`).
- **Claude ile konuş** (28 Eki): Genel bakış sayfasında proje özelinde sohbet; `autoedit/chat.py`, `claude` CLI proje klasöründe `--resume` ile çalışır, geçmiş `_AutoEdit/claude_sohbet.json`. "Değişiklik yapabilsin" kapalıyken yalnız Read/Glob/Grep; açıkken Bash/Edit/Write (Resolve'a dışarıdan bağlanma dahil). Gerçek Resolve içinde henüz denenmedi.
- **Çekim düzeni** (14 Kas): panelde "⚙ Çekim düzeni" sayfası; kamera/mikrofon sayısı + Konuşmacı 1..N satırlarında video ve ses seçimi, adı aynı dosyalar (`omer.mov`↔`omer.wav`) kendiliğinden eşlenir, konuşmacıya ait olmayan kamera genel plan. `state.json` → `layout` (dosya adlarıyla; `autoedit/layout.py`). Klasör kaynağında düzen yoksa panel açılışta ve klasör seçilince bu sayfayı açıp sorar. Senkron yalnız düzendeki dosyaları kullanır (ör. `Stereo Mix.wav` dışarıda), montaj V1 genel plan / V2.. konuşmacılar (kapalı) / A1..AN mikrofonlar / ardından kamera sesleri (kapalı) ve kanal adları. Gerçek Resolve'da panel görünümü denenmedi.
- **liderler-lula'dan eğitim** (28 Kas): son kurgu (`03-03 - Görsel İşaretler`) dördüncü elle kurgu seti oldu (`tests/data/liderler_lula_elle`; F1 0,802). İçerik bloğu örnekleri dört setten 6'şar (24, `max_examples` 24). Cümle sonu payı: noktalamalı kelime ötümsüz/ötümlü harfle bitiyorsa kesim 2 kare geç (`speech.sentence_end_pads`, `candidates.pad_sentence_ends`; dört sette de sonları elle kurguya yaklaştırıyor, r/ünlü payları kurgucuya göre değiştiği için kapalı — `tests/eval_kenar.py`). Sese göre kenar ölçümü (lula sohbetindeki `kesim_ince`/`kiyas` betikleri) denendi: ölçüm 2–3 kare saçılıyor, AutoEdit'in kenarlarından kötü; kısa kesimi geri getirme kuralı da AutoEdit kesimlerinde %20–37 doğru — ikisi de alınmadı. 7. adım "Görsel plan" oldu (`worker/visuals.py`): kişi/haber/kavram/veri/yaratıcı → renkli marker + `gorsel_plan.csv`; örnekler `tests/data/liderler_lula_elle/gorseller.json`'dan (yayındaki 151 görsel, önerilip kullanılan 98 / kullanılmayan 48; haber 31/32, kavram %62, kişi %54, yaratıcı %56 kullanılmış).
- **AI yuvarlak masa'dan eğitim, söz dolgusu** (28 Kas): "ai-yuvarlak-masa-7-kasim" projesinin `AI Yusuf Efe - Bölüm 01-07 Birleşik` kurgusu beşinci elle kurgu seti (`tests/data/ai_yuvarlak_masa_elle`, mikrofon kliplerinden; montaj karesi = wav karesi − 1787). F1 0,642 → söz dolgusuyla 0,663; küçük kesimlerin çoğu kelime düzeyinde. Elle kurgularda "işte/hani" %50–60, "yani" %30, "mesela/dolayısıyla" %5–25 atılıyor; konum, duraklama, virgül kararı açıklamıyor (anlama bağlı). Kaba kurguya Claude ile söz dolgusu seçimi eklendi (`worker/wordcut.py`, aday türü `word` / "Söz dolgusu", `word_cut` ayarı, örnekler `worker/word_examples.json` ← `tests/eval_kelime.py --ornekler`). Çapraz doğrulama (AI'ı diğer setlerin örnekleriyle): ≥70 güvende seçimlerin %51'i elle de atılmış, atılanların %45'i yakalanıyor; lula'da isabet daha düşük (≥50'de %34). Yani Claude kelimeyi bulup kesiyor ama hangisinin kalacağını kurgucu kadar ayırt edemiyor; kullanıcı isteğiyle hepsi onay ekranında (`auto_cut` false); ≥70 otomatik yapılırsa F1 0,663. Kararlar `tests/data/<set>/kelime_kararlari.json` (yalnız ai ve lula için alındı). İçerik bloğu örnekleri beş setten 6'şar (30). AI'ın info kutusu metinlerini okumaya çalışırken (Fusion comp'ları, ~40 klip) Resolve kapandı; görsel örneklere AI eklenmedi.
- **Dil seçeneği ve başka dil kesimi** (5 Ara): panelde 4. adımda "Kaydın dili" (`speech.language`: tr/en/de/fr/es/ar/ru/auto) ve "Başka dilde konuşulan yerleri kes" (`speech.cut_other_language`). Analizde her Whisper bölümünün dili `mlx_whisper` model.detect_language ile ayrıca tanınır (`speech.detect_languages`, segment `lang`/`lang_p`; kısa bölüm komşularına uyar). Kaba kurguda başka dildeki ardışık bölümler `language` adayı ("Başka dil"): süreyle ağırlıklı tanıma ≥0,8 ise otomatik kesilir (india: 6,7 dk Türkçe tanındı, 52 adayın 46ı otomatik kesildi, 10,1 dk; 6 kısa belirsiz parça onayda). Whisper başlangıç metni dile göre (`PROMPTS`), İngilizce dolgular (um/uh/erm) da dolgu sayılır. Bu sırada `import mlx_whisper.transcribe as mt`'nin modül değil fonksiyon getirdiği görüldü (paket aynı adlı fonksiyonu dışa veriyor): ilerleme çubuğu bağlantısı hiç çalışmıyormuş; `speech._mt()` importlib ile modülü alıyor. Not: content/word_cut istemleri Türkçe kayıt varsayar.
- **Proje klasörünü otomatik bulma** (26 Eki): alan boşken açık projenin `_AutoEdit/state.json`'u aranır; Yaratıcı sekmesi transkript yoksa turuncu uyarı gösterir.

## Çözülen hatalar (tekrar çıkarsa)
- **Klipler arasında 1 kare boşluk** (16 Eki): Resolve 21 bitiş karesini dahil etmiyor. `resolve_ops.place` ilk parçayı ölçüp uyarlıyor.
- **Fransa'da 2–7 karelik boşluk ve ses kayması** (24 Eki): kamera 25 fps, timeline 24 fps. Kaynak kareleri artık ses dahil klibin kendi fps'iyle hesaplanıyor, uzunluk yukarı yuvarlanıyor. Eski fransa timeline'larında ses dakikalarca kaymış; düzeltilmiş olanı "Kaba Kurgu metinden - düzeltildi".
- **"İlerleme durdu"** (23 Eki): genelde takılma değil. Ya Whisper yavaş ilerliyor ya da onay ekranı Resolve'un arkasında bekliyor. Önce `autoedit.log`'a bak.
- **Kaba kurgu saatlerce sürüp Resolve'u kilitledi** (29 Eki, "ai yuvarlak masa": 167 dk, 4 kamera + 7 ses kanalı, 4.587 parça × 11 kanal ≈ 48.700 klip): yerleştirme 4+ saat sürdü, Resolve belleği 95 GB'a çıktı, 22:07'de bağlantı koptu (`'NoneType' object is not callable`). 5. ve 6. adım artık OTIO ile tek seferde kuruluyor (`autoedit/otiocut.py`; aynı iş ~1–8 dk, 30 fps kamerada eski yoldaki 1 karelik kaymalar da yok). OTIO olmazsa ya da doğrulama tutmazsa eski yola düşer. 6. adım konuşmayı montajın uzun mikrofon klipleri üzerinde bulup kurgu zamanına taşıyor.
- **Kameralar senkronlanmayıp art arda dizildi** (14 Kas, "rusya yuvarlak masa"): Blackmagic Pocket 6K'nın tek parça 334–500 GB ProRes kayıtlarında ffmpeg ses kanalının dizinini kuramıyor (370 milyon PCM örneği), ses boş geliyor → kamera hiçbir mikrofonla eşleşmiyor, ayrı take olup V1'e arkaya diziliyor. `worker/movpcm.py` sesi stsc+co64 tablolarından doğrudan okuyor (`common.load_mono` ffmpeg boş dönünce devreye girer; 2 saatlik kayıt ~20 sn). Senkron güveni 5–11.
- **Yaratıcı üretmiyor** (26 Eki): `claude` girişi yoktu ya da panel transkriptsiz boş klasöre bakıyordu.

## Resolve API sınırları
- Geçiş/fade eklenemez (elle kurgu her kesime 2 karelik ses geçişi koyuyor). Olası yol: OTIO'ya Transition ekleyip `ImportTimelineFromFile` (içe aktarma artık kullanılıyor, geçiş denenmedi).
- `AppendToTimeline` her klipte timeline'daki klip sayısıyla orantılı yavaşlar (15.700 klip 6 dk; büyüdükçe karesel) ve Resolve belleği geri vermez. Büyük timeline'lar OTIO ile kurulur: `Timeline.Export(..., EXPORT_OTIO)` kareleri timeline fps'iyle ve kaynak saat koduna göre yazar; `ImportTimelineFromFile` için `importSourceClips: False` + medya içeren her klasör `sourceClipsFolders`'ta tek tek verilmeli (alt klasöre inmez; verilmezse klipler bağlantısız, `importSourceClips: True` ise havuza kopya ekler).
- Timeline fps'i yalnız tam sayı kabul eder; kesirli fps yalnız timeline'sız projede proje fps'i olarak ayarlanabilir.
- WAV'lar havuza alındıkları andaki proje fps'iyle sayılır.
- Resolve'un ücretsiz sürümü panel betiklerini çalıştırmaz.

## Değerlendirme (elle kurgu setleri)
- Setler `tests/data/`: `israil_secim_elle`, `ates_olcer_ideoloji_elle`, `fransa_protesto_elle` (her birinde `analiz.json` + `elle_kesim.json`).
- Çalıştırma: `"$HOME/Library/Application Support/AutoEdit/venv/bin/python" tests/eval_elle_kurgu.py` (`--claude` içerik bloğunu gerçek API ile dener; anahtar gerekir).
- Güncel ortalama F1: 0,759 (israil 0,781, ateş ölçer 0,788, fransa 0,758, liderler-lula 0,802, ai yuvarlak masa 0,663). Fransa'nın "elle de kesilmiş" eşiği %80, diğerleri %85.
- Kenar payı denemesi: `pause_tail_frames 1 / pause_head_frames -1` F1'i 0,788'e çıkarıyor ama tık riskini %5,9 → %15,1 yapıyor; ses geçişi olmadan güvenli değil. Varsayılan 0/0 kaldı.
- Diğer testler: `test_timemap`, `test_repeats`, `test_pipeline_mock` (sahte Resolve; `AUTOEDIT_CAM_FPS`, `AUTOEDIT_PROJECT_HAS_TL`, `AUTOEDIT_LOCK_FPS`), `test_panel_mock`, `test_content`, `test_creative`, `test_otiocut` (OTIO dilimleme/mikrofon bölme; OTIO yolu sahte Resolve'da yok, gerçek Resolve'da denendi). `test_pipeline_mock`'un s4 senaryosu çekim düzenini, `test_panel_mock` düzen sayfasını sınar.
- Testler `~/Library/Application Support/AutoEdit/config.json`'u da okur; kullanıcı kenar payı ayarlarını değiştirince (`head_guard_frames`/`tail_guard_frames`) `test_timemap`, `test_content` ve `test_pipeline_mock` düşer. Temiz ayarla çalıştırmak için: `HOME=<boş klasör> .../venv/bin/python tests/...`.

## Açık işler / bekleyenler
- Claude API anahtarı yok; içerik bloğu hesap üzerinden (`claude`) çalışıyor ama gerçek doğruluğu ölçülmedi.
- Ses geçişi ekleme ve kenar payı değişikliği kullanıcı tarafından "şimdilik gerek yok" denerek bırakıldı.
- Sıra değiştirme (sponsoru araya taşıma, kapanışı sona alma) AutoEdit'te yok.
- 2–5 sn'lik yarım cümle/kısa tekrar kesimleri zayıf yakalanıyor.
- Gerçek Resolve'da doğrulanmayanlar: boş projede kesirli proje fps'i ve WAV yeniden alma; Yaratıcı sayfasında çoklu seçim kopyalama.
- Medya havuzunda `kaba_kurgu_altyazi.srt` aynı adla yeniden kullanılıyor (eski sürüm kalıyor); düzeltilmedi.
- "orta sınıf" projesi (`/Volumes/T7 Zeren/orta-sinif`) analiz edildi ama elle kurgu seti olarak eklenmedi; drp'deki medya yolları `T7 Shield`'i gösteriyor.
