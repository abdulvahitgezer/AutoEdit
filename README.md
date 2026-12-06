<img src="assets/caesar_logo_128.png" width="96" align="right" alt="Caesar logosu: 8 bit pugio">

# Caesar — DaVinci Resolve Studio için otomatik ön kurgu

> Eski adı AutoEdit. Veri klasörleri uyumluluk için eski adla kalır: projede `_AutoEdit`, ayarlar ve kurulum `~/Library/Application Support/AutoEdit`. Logo: sol üstten sağ alta inen 8 bit bir *pugio* (Roma hançeri); `python3 assets/make_logo.py` yeniden üretir.

Caesar ham çekim klasörünüzü ya da Resolve'da açık olan kendi montajınızı alır. Kameraları ve
mikrofonları senkronlar ve Whisper ile transkript çıkarır. Sessizlik ve "ııı"
kısımlarını güven puanıyla işaretler, siz onayladıktan sonra yeni bir kaba kurgu timeline'ı kurar.
Görsel planı (kişi fotoğrafı, haber, kavram kutusu, veri animasyonu yerleri) ve yayın paketini (başlık, açıklama, bölümler, etiketler, thumbnail)
hazırlar, ayrıca renk düzeltmesi yapar.

**Gereksinimler:** macOS (Apple Silicon önerilir), DaVinci Resolve **Studio** 19 ya da üstü (Resolve 21 ile kullanılıyor), Homebrew.

---

## Kurulum

```bash
cd AutoEdit
./install.sh
```

Betik şunları yapar:
- ffmpeg'i kurar.
- Uygulamayı ve ayrı bir Python ortamını (Whisper, OpenCV, Claude SDK) `~/Library/Application Support/AutoEdit/` altına kurar.
- Claude API anahtarınızı sorar (isteğe bağlı).
- Paneli Resolve'un script menüsüne ekler.

Kurulumdan sonra Resolve'u yeniden başlatın. Panel **Workspace › Scripts › Utility › Caesar** altında açılır.
Resolve'un harici betikleri çalıştırabilmesi için *Preferences › System › General › External scripting using* ayarı
**Local** olmalı.

> API anahtarını sonradan eklemek isterseniz `~/Library/Application Support/AutoEdit/anthropic_key`
> dosyasına yazın. Anahtar yoksa Claude hesabınız kullanılır (aşağıda *Claude bağlantısı*); ikisi de yoksa
> Claude'lu adımlar atlanır, diğer adımlar çalışır.

## Desteklenen çekim düzenleri

| Senaryo | Kamera | Mikrofon | Caesar ne yapar |
|---|---|---|---|
| 1 | 1 | 2 (önde konuşan + kamera arkasında soru soran) | İki mikrofon da kameraya senkronlanır ve A1 ile A2'ye konur. Analiz iki sesi birlikte dinler, böylece soru soranın konuşması sessizlik sanılmaz. |
| 2 | 3 (2 konuşmacı + genel plan) | 2 | Kameralar V1–V3'e üst üste konur. **V1 genel plan olur ve açık kalır**, diğer açılar kapalı durur. Mikrofonlar A1 ve A2'ye konur. |
| 3 | 4 (3 konuşmacı + genel plan) | 3 | Senaryo 2 ile aynı mantık: V1–V4 ve A1–A3. |

Diğer durumlar:
- **Genel plan tespiti:** Karede en çok yüz görünen kamera genel plan sayılır.
- **Tek kamerayla art arda çekilmiş klipler:** Sürekli çalışan bir mikrofon varsa her klip ayrı bir "take" olarak sırayla dizilir.
- **Açı değiştirme:** Kaba kurguda istediğiniz açının klibini açmanız (D tuşu) yeterli. Otomatik kamera seçimi (multicam) sonraki adım olarak planlandı.

## Kullanım

1. Resolve'da bir proje açın. Ham klasörden çalışırken fps'i ayarlamanız gerekmez: montaj adımı ana kameranın fps'ini bulup timeline'ı ona uydurur (bkz. aşağıda).
2. Panelde **Kaynak** seçin:
   - **Ham klasörden:** klasörleme → senkron → montaj timeline'ı → analiz → kurgu.
   - **Açık timeline'dan:** kendi hazırladığınız timeline doğrudan analiz edilip kesilir.
3. **Proje klasörü** alanını boş bırakırsanız Caesar, açık projenin medyasına bakarak daha önce kullandığı klasörü
   (içinde `_AutoEdit/state.json` olan) kendisi bulur: önce medya dosyalarının üst klasörlerine, sonra
   `~/Movies/AutoEdit` altına bakar; analizi olan ve timeline'ı bu projede bulunan klasörü seçer, başka projenin
   klasörünü almaz. Bulamazsa çıktılar `~/Movies/AutoEdit/<timeline adı>` klasörüne yazılır.
4. Adımları işaretleyin ve **Çalıştır**'a basın.

### Onay ekranı

Analiz bittiğinde bir onay penceresi açılır:

- **Üst satır:** Kaç aday bulunduğunu, kaçının güvenli, kaçının kontrol gerektirdiğini ve onaylananlar kesilirse videonun kaç saniye kısalacağını gösterir.
- **Liste:** Varsayılan olarak sadece kontrol gerektirenler görünür. Her satırda tür, zaman, süre, güven puanı, nedeni ve çevresindeki kelimeler yer alır, örneğin `…temel hak [ııı] özgürlükler…`.
- **Çift tık ya da "Resolve'da göster":** Oynatma kafası o noktanın yarım saniye öncesine gider; oynatıp dinleyebilirsiniz.
- **Kararlar:** "✔ Kes" ya da "— Tut" ile karar verin, sonra **Uygula**'ya basın. Yeni bir timeline oluşturulur; kaynak timeline'a dokunulmaz.

Kesilmeyen şüpheli yerler yeni timeline'da **sarı marker** olarak kalır.

### Güven puanı nasıl hesaplanıyor?

- **Sessizlik:** Bölgenin ses seviyesi konuşmanın en az 22 dB altındaysa net sessizlik sayılır (puan 100). Daha az fark varsa puan düşer, çünkü bu kısık konuşma ya da sesi düşen bir cümle sonu olabilir.
- **Dolgu sesi (ııı/eee):** Whisper'ın güven oranına göre puanlanır. Önceki ya da sonraki kelimeye koruma payından daha yakınsa, yani **kelimeye yapışıksa**, puan sert düşer ve kontrol listesine girer.
- **Yazısız ses:** Ses olduğu halde Whisper'ın bir şey yazmadığı yerlerdir; yutulmuş ııı, nefes ya da tekrar olabilir. Her zaman kontrol listesine girer ve varsayılan olarak tutulur.
- **Çok mikrofonlu çekim:** Analizden önce her mikrofon kendi gürültü tabanına göre kısılır (kapı). Böylece mikrofon sayısı arttıkça katlanan gürültü sessizlik tespitini bozmaz.

### Ayarlar (kare cinsinden, panelde)

| Ayar | Varsayılan | Anlamı |
|---|---|---|
| Min. sessizlik | 9 | Bundan kısa sessizliklere dokunulmaz |
| Baş koruma | 3 | Sonraki kelimenin başından önce bırakılan pay |
| Son koruma | 2 | Önceki kelimenin sonundan sonra bırakılan pay |
| Güvenli eşik | 70 | Bu puanın üstündeki adaylar otomatik onaylanır |

Kelime başını ya da sonunu yediğini görürseniz koruma paylarını artırın.

## Adımlar

| Adım | Ne yapar |
|---|---|
| 1 · Klasörleme | Dosyaları kamera, mikrofon, görsel, b-roll, müzik, ses efekti ve "other" (isimlik, logo, ayraç, arka plan, altbant, sponsor) olarak ayırır. Diskte ve Resolve bin'lerinde aynı düzeni kurar (bkz. *Klasör düzeni*). Sponsor videoları ve isimlikler footage'a ve senkron montaja girmez. İşlem geri alınabilir. |
| 2 · Senkron | Tüm kamera × mikrofon çiftlerini dalga formuyla eşler ve take'leri kurar. |
| 3 · Montaj | Önce ana kameranın (toplam süresi en uzun kamera klipleri) fps'ini bulup timeline'ı ona uydurur. Sonra senkronlu, kesilmemiş montaj timeline'ını kurar. Çok kameralı çekimde açılar üst üste dizilir, her mikrofon ayrı kanala konur. |
| 4 · Analiz | Timeline'daki konuşma kanallarını birleştirip Whisper ile kelime zamanlı transkript çıkarır. Müzik kanalları otomatik olarak dışarıda tutulur. **Kaydın dili** bu sayfada seçilir (Türkçe, İngilizce, Almanca… ya da Otomatik). Her konuşma bölümünün dili ayrıca tanınır; seçilen dil dışında konuşulan yerler (ör. İngilizce çekimdeki Türkçe sohbet) kaba kurguda "Başka dil" olarak kesilir — tanıma %80+ eminse otomatik, değilse onay ekranında (`speech.cut_other_language`). |
| 5 · Kaba kurgu | Güven puanlı adaylar ve onay ekranı: sessizlik, kısa duraklama (kelime arası nefes, enerjiden), ııı, tekrar ve yeniden başlanan cümle (sesten), yeniden çekilen cümle (metinden), tek başına onay kelimeleri ("Aynen.", "Tamam.") ve "Dedim" işaretleri. Claude'a bağlanılabiliyorsa (API anahtarı ya da Claude hesabı) 5 sn+ **içerik blokları** da önerilir (çekim arası konuşma, uzun yeniden çekim, editoryal kısaltma; `content_cut` ayarı). Bunlar varsayılan olarak otomatik kesilmez, onay ekranında "İçerik bloğu" olarak kontrol edilir; Claude'a bağlanılamazsa atlanır. Claude ayrıca **söz dolgularını** seçer: "yani, işte, hani, mesela, şey, dolayısıyla, aslında, böyle, şimdi…" kelimelerinden elle kurgularınızda atılan türden olanlar (anlam taşıyan kullanımlar kalır; `word_cut` ayarı). Hepsi onay ekranında "Söz dolgusu" olarak gelir, onaylanmadan kesilmez (`word_cut.auto_cut` ile otomatik yapılabilir). Varsayılan ayarlar elle yapılmış bir kaba kurguyla (israil seçim) karşılaştırılarak seçildi. Tüm kanallar senkronu bozulmadan kesilir; altyazı da kurguya göre kaydırılır. |
| 6 · Konuşan mikrofon | Kaba kurgunun kopyasında her mikrofon kanalını, sahibinin konuştuğu yerlerden (5 kare payla) böler; konuşma olmayan parçaları silmeden kapatır. Böylece sadece konuşanın mikrofonu açık kalır. |
| 7 · Görsel plan | Kurgunun metninde görsel gereken yerleri renkli marker'la işaretler: kişi fotoğrafı (yeşil, adın ilk geçtiği yer), haber ekran görüntüsü (sarı), kavram kutusu (mor, info kutusu başlığı + açıklaması), veri animasyonu (mavi, sayının verildiği bölümün başı-sonu) ve yaratıcı görsel (pembe). Liste `gorsel_plan.md` ve Excel'de açılan `gorsel_plan.csv` dosyalarına yazılır. Örnekler liderler-lula kurgusunda gerçekten kullanılan ve kullanılmayan önerilerden (`worker/visual_examples.json`, `tests/gorsel_ornekleri.py` üretir). |
| 8 · Yayın paketi | 5 başlık, açıklama, YouTube bölümleri (timeline'da yeşil marker), etiketler, hashtag'ler ve 3 thumbnail fikri hazırlar. Her thumbnail fikri için o andaki kamera karesini JPG olarak kaydeder. |
| 9 · Renk | Pozlama, beyaz dengesi ve cilt tonunu (skin line) ayarlar, sonucu ilk node'a ASC CDL olarak yazar. |

### Üretilen dosyalar (`<proje klasörü>/_AutoEdit/`)

```
analiz/                analiz karışımı + kelime zamanları (JSON)
transkript/            .txt, montaj .srt, kaba kurgu .srt
kesim_adaylari.json    tüm adaylar, puanları ve kararlarınız
gorsel_plan.md/.csv/.json
yayin/                 yayin_paketi.md (kopyala-yapıştır), thumbnail_aday_*.jpg
renk_cdl.json, autoedit.log, state.json
```

## Klasör düzeni

Klasörleme adımı diskte proje klasörünün altında ve Resolve bin'lerinde aynı düzeni kurar:

```
MediaFiles/
  01_footages/            kamera kayıtları
  02_audio/               mikrofonlar (Resolve'da kamerayla birlikte 01_footages bin'inde)
  03_media/
    01_images/            ek görseller
    02_video/             b-roll
    03_music/             müzik
    04_sound_effect/      ses efektleri (whoosh, sfx)
    05_other/             isimlik (kj), logo, ayraç, arka plan, altbant
      <sponsor adı>/       sponsor dosyaları (ör. getir-finans, fluxus)
```

- **Sponsorlar** üç yolla tanınır: diskte zaten `05_other/<ad>/` ya da `sponsor/<ad>/` altında duruyorsa o klasörün
  adıyla; `config.json` içindeki `organize.sponsors` listesinden (sponsor adı → dosya adında geçen kelimeler, ör.
  `"getir-finans": ["getir", "gf"]`); adında "sponsor" geçiyorsa genel `sponsor` klasörüne. Yeni bir sponsor için
  listeye bir satır eklemeniz yeterli.
- **İsimlik ve grafikler:** `kj`, isimlik, altbant, logo, `seperator`, `bg`/`background`, `daire`, `isaretleyici` gibi
  adlar ve `05_other` klasöründe duran dosyalar `05_other`'a gider.
- `03_media` ya da `02_video` klasöründe duran videolar b-roll sayılır, footage'a taşınmaz.
- Taşıma (`disk_mode: move`) geri alınabilir: geri alma listesi `_AutoEdit/organize_manifest_<zaman>.json` dosyasına yazılır.

## Çekim düzeni (çok kameralı çekim)

Panelin **⚙ Çekim düzeni** sayfasında kaç kamera ve kaç mikrofonla çekildiğini seçip her konuşmacının
kamerasını ve mikrofonunu eşlersiniz. Proje klasörü seçildiğinde (ya da panel açıldığında) projede düzen
yoksa panel bu sayfayı kendisi açar.

- Adı aynı olan video ve ses (ör. `omer.mov` ve `omer.wav`) kendiliğinden aynı konuşmacıya konur.
- Konuşmacıya ait olmayan kamera **genel plan**dır. Kaydı birkaç dosyaya bölünmüşse kamera sayısını dosya
  sayısı kadar artırıp her parçayı bir genel plan satırına seçin.
- Tabloda seçilmeyen ses dosyaları (ör. ses masasının `Stereo Mix.wav` kaydı) senkrona ve montaja alınmaz.
- Montaj: V1 genel plan (açık), V2… konuşmacı kameraları (kapalı); A1… mikrofonlar, ardından genel plan ve
  konuşmacı kameralarının kendi sesleri (kapalı). Kanallar konuşmacı adlarıyla adlandırılır.
- Düzen `_AutoEdit/state.json`'a dosya adlarıyla yazılır; "Düzeni kaldır" eski otomatik eşleştirmeye döner.

## Claude ile konuş (Genel bakış sayfası)

Genel bakış sayfasının altındaki sohbet kutusuna, açık projeye özel istediğiniz işi yazıp **Gönder**'e basın:
"kaba kurgudaki en uzun kesimleri listele", "bu projede neden boşluk kaldı?", "Mikrofon timeline'ının bir
kopyasında sponsor bölümünü sona taşı" gibi.

- Claude, Claude Code (`claude` komutu) olarak proje klasöründe çalışır. Proje klasörünü, `_AutoEdit` içindeki
  analizi, transkripti ve kayıtları okuyabilir. Açık Resolve projesinin ve timeline'ların adlarını da bilir.
- **Claude değişiklik yapabilsin** kapalıyken (varsayılan) yalnızca dosya okur. Açıkken komut çalıştırabilir,
  dosya yazabilir ve Resolve'a dışarıdan bağlanıp timeline'larla çalışabilir. Bunun için Resolve'da
  *Tercihler > Sistem > Genel > External scripting using = Local* ayarlı olmalı. Medya dosyalarını silmemesi,
  var olan timeline yerine kopyasında çalışması ve büyük işlerden önce onay istemesi söylenir.
- Claude'un yaptığı her adım (okuduğu dosya, çalıştırdığı komut) sohbette gri satır olarak görünür.
  **Durdur** çalışan isteği hemen keser.
- Sohbet projeye kaydedilir (`_AutoEdit/claude_sohbet.json`); panel yeniden açılınca aynı projede kaldığı
  yerden devam eder. **Yeni sohbet** eskisini `.eski.json` olarak saklayıp temiz başlar.
- Bağlantı Yaratıcı sayfasındakiyle aynıdır: API anahtarı varsa o, yoksa Claude hesabınız (`/login`).
  Ayarlar `config.json` → `chat` (`model`, `allow_changes`, `timeout_sec`).

## Yaratıcı sayfası (Claude ile görsel / animasyon)

Paneldeki soldaki listenin en altındaki **✨ Yaratıcı** sayfası, transkriptteki bir cümle için Claude'a görsel ya da animasyon ürettirir:

1. **Transkripti yükle:** Analiz adımının transkripti listelenir (kaba kurgu yaptıysanız zamanlar kurguya göredir).
   İsterseniz **SRT seç…** ile başka bir altyazı dosyasını da transkript olarak kullanabilirsiniz.
2. Bir ya da birkaç **cümle seçin** (çift tık = Resolve'da o ana git), **komutu** yazın.
   **Seçilenleri kopyala** seçili cümleleri (Shift / ⌘ ile çoklu seçim) sırayla panoya kopyalar. **Metin olarak göster**
   işaretliyken transkript düz metin olarak açılır; istediğiniz kısmı fareyle seçip ⌘C ile kopyalayabilirsiniz.
   Örnek: *"Bu cümledeki üç ilkeyi sırayla beliren ikonlu kartlar olarak göster, lacivert-turuncu."*
3. **Tür** seçin: *Görsel (PNG)* ya da *Animasyon (MOV, şeffaf ProRes 4444)*. **Süre** boşsa cümle süresi kullanılır
   (en az 4 sn).
4. **✨ Claude ile üret:** Claude bir SVG tasarlar (animasyonda anahtar kareleriyle), Caesar bunu timeline
   çözünürlüğünde çizer ve `<proje klasörü>/claude assetler/` içine kaydeder (yanında düzenlenebilir `.svg` ve komutu
   içeren `.json` da durur). **Timeline'a yerleştir** işaretliyse dosya `07_Claude` bin'ine alınır ve cümlenin başladığı
   kareye, en üstteki **Claude** adlı video kanalına konur (o aralık doluysa yeni bir Claude kanalı açılır).

Sayfa açılınca transkript kendiliğinden yüklenmeye çalışılır. Üretim başlamazsa sebebi sayfanın altındaki durum
kutusunda turuncu bir uyarı olarak yazar: transkript yok (analizi olan klasörü seçin, 4. adımı çalıştırın ya da SRT
seçin), cümle seçilmemiş ya da komut boş.

**Claude bağlantısı:** API anahtarı (`~/Library/Application Support/AutoEdit/anthropic_key`) varsa o kullanılır.
Yoksa Claude **hesabınız** kullanılır: Claude masaüstü uygulamasıyla gelen ya da kurduğunuz `claude` (Claude Code)
komutu çağrılır. Bunun için bir kez giriş yapmanız yeter:

1. Terminal'de `claude` komutunu çalıştırın. Komut bulunamazsa masaüstü uygulamasının içindeki sürümü çalıştırın:
   `~/Library/Application Support/Claude/claude-code/<sürüm>/<kimlik>/claude.app/Contents/MacOS/claude`.
2. Açılan ekranda `/login` yazıp **Claude account with subscription** seçeneğini seçin.
3. Tarayıcıda Claude hesabınızla giriş yapıp izin verin, sonra `/exit` ile çıkın.

Giriş yapılmamışsa Yaratıcı ve diğer Claude'lu adımlar "Claude hesabı hatası: Not logged in" der. Üretimler
aboneliğinizin kullanım hakkından düşer. Seçim `config.json` içinde `concepts.provider`
(`auto` | `anthropic` | `claude_account`), model `creative.model` ayarıyla değiştirilebilir. Bu bağlantı içerik bloğu,
kavram ve yayın paketi adımlarında da kullanılır.

## Bilinmesi gerekenler / sınırlar

- **Kesimde kopyalanmayanlar:** Kaba kurgu, kaynak timeline'daki medya kliplerini (açık/kapalı durumlarıyla) kopyalar. Başlıklar, Fusion klipleri, efektler ve renk ayarları API üzerinden kopyalanamaz. Bu yüzden önce kurgu, sonra renk ve grafik yapın.
- **Kenar payı ve ses geçişi:** Kesimler sert kesimdir; Resolve API'si geçiş (transition) ekleyemez. Bu yüzden duraklama kesimi kelimenin sesi düştüğü yerde başlar ve bir sonraki kelimenin hemen önünde biter (`pause_tail_frames` 0, `pause_head_frames` 0), birleşim sessizlikte kalır. Elle kurgularda (fransa) kesim ~1 kare sonra ve kelimeye daha sıkı yapılıp her kesime 2 karelik ses geçişi konmuştu. Aynı sıkılığı istiyorsanız `pause_tail_frames: 1`, `pause_head_frames: -1` yapın ve kaba kurgudan sonra ses kanallarındaki tüm kesimlere 2 karelik ses geçişi ekleyin (Tercihler > Kullanıcı > Kurgu'da standart geçiş süresini 2 kare yapın; varsayılan 1 sn kesilen sesi duyurur). Geçiş eklemeden bu ayar sert kesimde tık riskini artırır.
- **Resolve API sınırları:** Voice Isolation ve Fairlight efektleri API'de yok; ses temizliği gerekiyorsa Resolve'da elle yapın.
- **Timeline fps'i:** Resolve proje fps'ini sadece projede hiç timeline yokken değiştirebiliyor. Boş bir projede Caesar proje fps'ini kameraya göre ayarlar (29,97 ve 23,976 dahil) ve daha önce alınmış ses dosyalarını yeni fps'le yeniden alır. Timeline'ı olan bir projede sadece montaj timeline'ının fps'i değiştirilebilir ve API bunu yalnız tam sayılarda (24, 25, 30, 50, 60) kabul ediyor. Harici mikrofon varken timeline proje fps'inin üstüne çıkarılmaz. Uyduramazsa log'a uyarı yazar; kurgu yine boşluksuz ve senkron olur ama kare dönüşümü yapılır. En temizi, boş bir projeyle başlamak.
- **Log çekim:** Renk adımı görüntünün Rec.709 olduğunu varsayar. S-Log/V-Log çekiyorsanız projeyi Color Managed yapın.
- **Timecode:** "Resolve'da göster" drop-frame (29,97 DF) timeline'larda bir iki kare sapabilir.
- **Gerçek Resolve testi:** Eklenti sahte bir Resolve API'si ile test edildi. İlk denemeyi kısa bir çekimle yapın ve sorun görürseniz `autoedit.log` dosyasını paylaşın.

## Komut satırı

Resolve açıkken ve *Tercihler › Sistem › Genel › External scripting = Local* ayarı açıkken terminalden de çalıştırabilirsiniz. Terminalde onay ekranı olmadığı için sadece güvenli adaylar kesilir; şüpheliler sarı marker olarak kalır.

```bash
APP=~/Library/Application\ Support/AutoEdit
"$APP/venv/bin/python" "$APP/app/run_cli.py" ~/Cekimler/Bolum12 --mode shorten --head 4
"$APP/venv/bin/python" "$APP/app/run_cli.py" ~/Movies/AutoEdit/podcast --source timeline --steps analyze roughcut publish
```

## Geliştirme / test

```bash
python3 tests/test_timemap.py                    # adaylar, take kurma, altyazı, sınıflandırma
python3 tests/test_pipeline_mock.py /tmp/ae      # 3 çekim senaryosu uçtan uca (sahte Resolve)
AUTOEDIT_CAM_FPS=30 AUTOEDIT_END_EXCLUSIVE=1 python3 tests/test_pipeline_mock.py /tmp/ae  # kamera/timeline fps farkı, Resolve 21
python3 tests/test_panel_mock.py /tmp/ae         # panel + onay ekranı + Yaratıcı + Claude sohbeti (sahte arayüz)
python3 tests/test_chat.py /tmp/ae               # Claude sohbeti: oturum devamı, durdurma, geçmiş (sahte claude komutu)
python3 tests/test_otiocut.py                    # kaba kurgu/mikrofon timeline'ının OTIO ile kurulması
python3 tests/test_creative.py /tmp/ae           # Yaratıcı: PNG/MOV çizimi ve timeline'a yerleştirme (sahte Claude)
python3 tests/test_content.py                    # içerik bloğu (sahte Claude yanıtı)
<venv>/bin/python tests/eval_elle_kurgu.py       # elle kaba kurgularla karşılaştırma (+ içerik bloğu sonuçları)
<venv>/bin/python tests/eval_elle_kurgu.py --claude    # içerik bloklarını Claude'a çapraz doğrulamayla yeniden sor
<venv>/bin/python tests/eval_elle_kurgu.py --ornekler  # worker/content_examples.json'u elle kurgulardan üret
python3 tests/eval_kelime.py --ornekler          # worker/word_examples.json'u (söz dolgusu örnekleri) üret
<venv>/bin/python tests/eval_kelime.py --claude <set>  # söz dolgusu seçimini Claude'a çapraz doğrulamayla sor ve kıyasla
<venv>/bin/python tests/eval_kenar.py              # cümle sonu payını (speech.sentence_end_pads) elle kurgularda sına
python3 tests/gorsel_ornekleri.py                # worker/visual_examples.json'u elle kurgulardaki görsellerden üret
```
