<p align="center"><img src="syncwork/assets/syncwork-logo.svg" alt="SyncWork" width="220"></p>

# SyncWork

[English](README.md) · **Türkçe**

Tek kullanıcılı, internetsiz çalışan Python masaüstü uygulaması. Proje bazlı işler, takvim,
personel sorumluluğu, toplantı notları ve şifreli ek dosyalarını bir araya getirir.
Arayüz Türkçe ve İngilizce kullanılabilir; resimli kullanım kılavuzu uygulamanın içindedir (F1).

**İçindekiler:** [Başlatma](#başlatma) · [Ekran turu](#ekran-turu) · [Ek dosyaları](#ek-dosyaları-ve-resimler) ·
[Genel arama ve klavye](#genel-arama-ve-klavye) · [Veri güvenliği](#veri-güvenliği-ve-sınırlar) · [Geliştirme](#geliştirme-ve-test)

## Başlatma

`Baslat.bat` dosyasına çift tıklayın. Bu bilgisayarda `.venv` ortamı hazırlanmıştır.
İlk açılışta en az 6 karakterlik kendi parolanızı oluşturun; hazır veya varsayılan
parola yoktur. Sonraki açılışlarda aynı parola istenir.

Başka bilgisayarda Python 3.13 veya uv kurduktan sonra `Kurulum.bat` çalıştırın.
Kurulum internet ister; normal kullanım internetsizdir.

## Ekran turu

Ekran görüntüleri `preview.py` ile örnek verilerden üretilir; aynı resimler uygulama içi kullanım kılavuzunda da kullanılır.

### Giriş

İlk açılışta en az 6 karakterlik kendi parolanızı oluşturun. Hazır parola ve parola kurtarma yoktur. Giriş yapınca soldaki
menüde Genel Bakış, İşlerim, Takvim, Projeler, Toplantı Notları, Personel ve Ayarlar sıralanır; **Ctrl+L** uygulamayı
kilitleyip bu ekrana döner.

<p align="center"><img src="syncwork/manual/images/tr/08-login.png" alt="Giriş ekranı" width="380"></p>

### Genel Bakış

Açık, bugün son gün ve geciken iş sayaçları (tıklayınca o işler listelenir), bugünün akışı ve önümüzdeki 7 gün, en fazla beş
**Bugün Odaklan** önerisi ve **Başkalarından Beklediklerim**: sorumlu kişiye göre açık takip işleri.

![Genel Bakış](syncwork/manual/images/tr/01-overview.png)

### İşlerim

Durum, öncelik, projeler, disiplin (Elektronik, Mekanik, Yazılım, Proje, Üretim, Satın Alma, Kalite), sorumlu, son tarih ve işin açıldığı ve
kapandığı zaman. Proje, kişi, disiplin ve duruma göre süzün, arayın, **Benim İşlerimi Göster**'i işaretleyin; bir işe sağ
tıklayıp durumunu veya önceliğini değiştirin, sabitleyin, kopyalayın, yapıştırın ya da silin.

![İşlerim](syncwork/manual/images/tr/02-tasks.png)

### İş penceresi ve ekler

Son tarih, çalışma planı ve takip zamanı birbirinden bağımsızdır. Bir iş birden fazla projeye bağlanabilir; devam ederken veya
tamamlanınca **Çözüm** notu yazılabilir. Ekler küçük önizleme, dosya adı, **açıklama** (hücreye çift tıklayıp yazın) ve
boyutla listelenir; düğmeyle, sürükle-bırakla veya Ctrl+V ile ekran görüntüsü yapıştırarak eklenir.

![İş penceresi ve ekleri](syncwork/manual/images/tr/09-task-attachments.png)

### Ekleri uygulama içinde görmek

Resim, PDF ve metin dosyaları yerleşik görüntüleyicilerde, yalnızca bellekte çözülerek açılır. **STEP** modeli CAD programı
olmadan tüm eksenlerden (izometrik ile ön, arka, üst, alt, sol, sağ) gösterilir; **KiCad** şeması, kartı ve footprinti
uygulamanın kendi çiziminde, yakınlaştırma, kaydırma ve kart katmanlarıyla açılır, KiCad kurulu olması gerekmez. **Harici
Programla Aç** bunları yine KiCad'de veya CAD programında açar; Word ve Excel geçici, salt okunur bir kopyadan kurulu programla
açılır.

![PDF görüntüleyici](syncwork/manual/images/tr/10-pdf-viewer.png)

| STEP modeli tüm eksenlerden | KiCad olmadan KiCad kartı |
|---|---|
| ![STEP görünümleri](syncwork/manual/images/tr/14-step-views.png) | ![KiCad kart görüntüleyici](syncwork/manual/images/tr/15-kicad-board.png) |

### Takvim

Renkli günlerde çalışma planı, son tarih, takip veya toplantı vardır; bir günü seçince kayıtlar sağda listelenir. Izgaranın
başında ve sonunda görünen önceki ve sonraki ayın günleri soluktur ve tıklanmaz; aya oklarla geçin. **+ Yeni İş** ve
**+ Toplantı** seçili günle başlar.

![Takvim](syncwork/manual/images/tr/03-calendar.png)

### Projeler

Her projenin işleri, toplantıları, bilgi notları ve ekleri tek yerde. **Ekler** sekmesi projenin kendi, işlerinin ve
toplantılarının dosyalarını açıklamalarıyla birlikte listeler; listelere daha fazla yer vermek için ayırıcıyı sürükleyin.

![Projeler](syncwork/manual/images/tr/04-projects.png)

### Toplantı notları

Katılımcılar, bir veya birden fazla proje, gündem ve notlarla toplantılar. Toplantı penceresinde notlar, bilgi notları,
bağlantılı işler ve ekler için ayrı sekmeler vardır (her biri kayıt sayısını gösterir); **Kaydet** pencereyi kapatmaz,
toplantı Word'e aktarılabilir. **İş Oluştur / Seçili Metni Al** toplantıya bağlı yeni bir iş
açar; notlarda seçili metin işin açıklaması olur.

| Toplantı listesi | Toplantı penceresi |
|---|---|
| ![Toplantı Notları](syncwork/manual/images/tr/05-meetings.png) | ![Toplantı penceresi](syncwork/manual/images/tr/11-meeting.png) |

### Bilgi notları

Bir veya birden fazla projeye (onay kutulu listeden seçilir) bağlı kısa notlar; bağımsız olarak ya da toplantıda seçilen
metinden oluşturulur. Nottan kendi işinizi veya takip işi oluşturun; iş notun projelerini alır ve toplantıya bağlı kalır.

<p align="center"><img src="syncwork/manual/images/tr/13-info-note.png" alt="Proje listesi açık bilgi notu" width="560"></p>

### Personel

E-posta, firma/bölüm ve görevle kişiler ve açık iş sayıları; Excel'den aktarım (önce e-posta, sonra ad ile eşleşir; boş
hücreler kayıtlı değerleri silmez). Kişiler silinmez, pasife alınır. Bir kişiye sağ tıklayıp işlerini görün.

![Personel](syncwork/manual/images/tr/06-people.png)

### Genel arama

Her ekranda düğmelerin yanındaki arama kutusu (Ctrl+F) işlerde, projelerde, personelde, toplantılarda, bilgi notlarında ve ek
adları ile açıklamalarında arar; Türkçe karakter farklarını önemsemez. Sonuçlarda eşleşen alan ve metnin bir parçası görünür.

<p align="center"><img src="syncwork/manual/images/tr/12-search.png" alt="Genel arama" width="700"></p>

### Ayarlar ve kullanım kılavuzu

Personel listesinden kendinizi seçin (adınız kendi işlerinizde sorumlu olarak görünür), dili değiştirin, parolayı değiştirin,
bildirimleri ayarlayın, ekleri doğrulayıp ek dosyasını sıkıştırın, şifreli yedek alıp geri yükleyin. **Kullanım Kılavuzu**
sekmesi (veya **F1**) iki dilde resimli kılavuzu açar.

![Ayarlar](syncwork/manual/images/tr/07-settings.png)

## Listeler, tarihler ve projeler

- Sağ tık menüleri: her listede o ekrana uygun işlemler (aç, durum, tamamlandı, Word çıktısı, kopyala,
  yapıştır, yeniden adlandır, açıklama yaz, sil, pasife al…).
- Silme: yanlışlıkla açılan iş, toplantı ve bilgi notu kendi penceresindeki **Sil** ile,
  onay alındıktan sonra silinir. Silinen toplantının bilgi notları ve bağlantılı işleri korunur.

Tüm listelerde sütun başlığına tıklayınca liste o sütuna göre sıralanır (artan,
azalan, varsayılan). Tarihler kronolojik, sayılar sayısal, durum iş akışına ve
öncelik yüksekten düşüğe göre sıralanır; boş tarihler en sona gelir. Seçilen
sıralama oturum boyunca korunur. Sütunlar listenin tüm genişliğini doldurur; bir
sütunun kenarını sürükleyerek genişletebilirsiniz, sığmazsa yatay kaydırma çıkar.

İş ve toplantı listelerinde çift tıklama düzenleme ekranını açar. Tarih alanında
“Belirle” işaretlenmedikçe tarih zorunlu değildir. Son tarih, planlanan çalışma
ve takip tarihi birbirinden bağımsızdır. Takip işinde sorumlu personel zorunludur.
Geçmişi korumak için personel ve projeler silinmez, pasife alınır.

İş ekranındaki **Projeleri Seç** düğmesiyle birden fazla projeyi işaretleyebilirsiniz.
Ortak iş tek kayıttır; seçili her projede görünür ve bir kez tamamlanır.
Seçimleri temizlerseniz iş Genel / Projesiz olarak saklanır. Proje filtresi,
arama, proje sayıları ve Bugün Odaklan kartları tüm bağlantılı projeleri kullanır.
Toplantılar da birden fazla projeye bağlanabilir: toplantı ekranındaki **Projeler**
kutusunu açıp projeleri işaretleyin (liste açık kalır). Toplantı listesi, proje filtresi,
Projeler sayfasının Toplantılar/Ekler sekmeleri ve arama tüm bağlı projeleri kullanır.
Bilgi notları da birden fazla projeye bağlanabilir: bilgi notu ekranındaki **Projeler**
kutusundan projeleri işaretleyin. Toplantıdan eklenen not, toplantının tüm projeleriyle
başlar; nottan oluşturulan iş de notun tüm projelerine bağlanır. Not, seçilen her projenin
Bilgi Notları sekmesinde görünür. Mevcut toplantıların ve bilgi notlarının projesi ilk
girişte otomatik olarak yeni yapıya taşınır (eski alan da korunur).

Çoklu proje güncellemesi, mevcut tek proje bağlantılarını ilk girişte otomatik
taşır. Geçiş öncesinde aynı klasörde `work_calendar.before-multiproject.wcal`
şifreli yedeği oluşturulur. Eski yedekler geri yüklendiğinde de yeni yapıya taşınır.

## Dil ve kullanım kılavuzu

**Ayarlar → Dil / Language** ile arayüzü Türkçe veya İngilizce yapabilirsiniz.
Değişiklik hemen uygulanır; seçim `data/preferences.json` dosyasında saklanır ve
giriş ekranında da kullanılır. Kayıtlarınızın içeriği (iş başlıkları, notlar) çevrilmez.

Resimli kullanım kılavuzu **Ayarlar → Kullanım Kılavuzu** sekmesindedir; her
ekrandan **F1** ile açılır. Kılavuz seçili dilde gösterilir.

## Ek dosyaları ve resimler

İş, toplantı ve proje ekranlarındaki **Ekler → + Dosya / Resim Ekle** ile şu türleri
ekleyebilirsiniz: resim (PNG, JPEG, WebP, BMP, GIF, SVG), PDF, Word (DOC, DOCX),
Excel (XLS, XLSX, CSV), metin (TXT), CAD (STEP, STP) ve KiCad (şema `.kicad_sch`, kart
`.kicad_pcb`, footprint `.kicad_mod`, proje `.kicad_pro`, sembol kütüphanesi `.kicad_sym`).
SVG uygulama içinde açılır.
STEP modeline çift tıklayınca uygulama içinde tüm eksenlerden görünümler (solda izometrik,
sağda ön/arka/üst/alt/sol/sağ) gösterilir; görünümler bir kez arka planda çizilip şifreli saklanır.
KiCad şeması, kartı ve footprinti uygulamanın kendi çiziminde açılır (KiCad kurulu olması
gerekmez): fare tekerleğiyle yakınlaştırma, sürükleyerek kaydırma ve kartta katmanları
gizleyip gösterme vardır; çizim bellekte yapılır, şifresiz kopya yazılmaz. Proje ve sembol
kütüphanesi metin olarak açılır. Dosyaları Gezgin'den panele sürükleyip
bırakabilir veya panel seçiliyken Ctrl+V ile yapıştırabilirsiniz (ekran görüntüsü
PNG olarak eklenir). Her dosya en fazla 50 MB, resimler en fazla 40 megapiksel
olabilir. Uzantısı içeriğiyle uyuşmayan dosyalar (ör. `.pdf` adlı program) reddedilir.

Eke çift tıklayınca (veya **Aç**) dosya açılır:

- Resim, PDF ve TXT/CSV uygulamanın içinde açılır; diske şifresiz kopya çıkarılmaz.
  PDF görüntüleyicide yakınlaştırma ve sayfaya sığdırma vardır.
- Word ve Excel dosyaları Windows'taki ilgili programla açılır. Bunun için geçici,
  **salt okunur ve şifresiz** bir kopya oluşturulur; uygulama kilitlenince,
  kapanınca veya bir sonraki açılışta silinir. Kopyada yapılan değişiklikler eke
  kaydedilmez; değiştirmek için **Farklı Kaydet** ile saklayıp yeniden ekleyin.
  Office'in "Son kullanılanlar" listesi dosya adını gösterebilir.
- PDF ve TXT/CSV görüntüleyicilerinde **Harici Programla Aç** de vardır.
- KiCad dosyalarında **Harici Programla Aç** dosyayı bilgisayardaki en yeni KiCad sürümüyle
  açar: şema Eeschema'da, kart Pcbnew'de, proje KiCad proje yöneticisinde. Footprint ve
  sembol kütüphanesi Windows'un bu tür için seçtiği programla açılır. Word/Excel'deki gibi
  geçici, salt okunur bir kopya kullanılır; KiCad'deki değişiklikler eke kaydedilmez.
- **Farklı Kaydet**, kullanıcının bilerek istediği şifresiz bir kopya üretir.
- Ekler küçük önizleme, dosya adı, açıklama ve boyutla liste olarak görünür; **Açıklama**
  hücresine çift tıklayarak (veya sağ tık → **Açıklama Yaz…**) dosya hakkında kısa bir not
  yazabilirsiniz. Açıklamalar genel aramada da bulunur.
- Eke sağ tıklayıp **Yeniden Adlandır…** (veya F2) ile adını değiştirebilirsiniz; uzantı
  korunur, içerik değişmez. Düzenleme ekranlarında **Kaydet** ile, Projeler sayfasının
  Ekler sekmesinde hemen uygulanır.

Eklenen ve kaldırılan ekler yalnızca **Kaydet** ile kayıtla birlikte uygulanır;
**Vazgeç** değişiklikleri iptal eder. Kaynak dosya sonradan taşınsa veya silinse de
ek açılır. Toplantı Word çıktısı eklerin adlarını ve açıklamalarını listeler.

Tüm ekler tek bir dosyada, `data/work_calendar.attachments.bin` içinde saklanır.
Her ek bu dosyada ayrı bir kayıttır ve kendine ait rastgele 256 bit anahtarla
AES-256-GCM ile şifrelenir. Anahtar, ek adı, türü, küçük resim ve kaydın dosyadaki
yeri şifreli veritabanında durur. Böylece ekler veritabanını büyütmez ve kayıtlar
hızlı kalır; parola değişimi ekleri yeniden şifrelemeyi gerektirmez. Bir kayıt
değiştirilirse uygulama bunu fark eder. **Ayarlar → Ekleri Doğrula** tüm ekleri denetler.

Yeni ekler dosyanın sonuna yazılır. Kaldırılan bir ekin anahtarı silindiği için
verisi okunamaz; kapladığı yer uygulama açılırken (boş yer büyüdüğünde) veya
**Ayarlar → Ek Dosyasını Sıkıştır** ile geri kazanılır. Sıkıştırma yarıda kalırsa
kayıtlar bir sonraki açılışta dosya taranarak yeniden bulunur. Kaydetme başarısız
olursa dosyaya eklenen kayıtlar geri kesilir. Diskte görünen tek bilgi ek dosyasının
toplam boyutudur.

Önceki sürümlerden gelen veriler ilk girişte otomatik olarak bu yapıya taşınır:
veritabanı içindeki iş resimleri (öncesinde `work_calendar.before-attachments.wcal`)
ve her eki ayrı dosyada tutan `data/attachments/` klasörü (öncesinde veritabanı ve o
dosyaları içeren `work_calendar.before-pack.wcalbak` yedeği alınır; taşınan dosyalar
ve boşalan klasör silinir).

## Genel arama ve klavye

Her ana ekranda düğmelerin yanındaki (Ayarlar'da sekmelerin sağındaki) Genel arama
alanına kelime veya cümle yazıp Enter ya da Ara düğmesine basın. Sonuçlar ayrı pencerede kayıt türü, başlık, proje, eşleşen alan
ve metin parçasıyla listelenir. Satıra tek tıklamak kaydı açar. Yön tuşlarıyla
satır seçip Enter ile de açabilirsiniz. Sonuç penceresinde tekrar arama yapılabilir.

Arama; tamamlanan işler ve pasif kayıtlar dahil işleri, proje ad/açıklamalarını,
personel alanlarını, toplantı gündem/not/katılımcı bilgilerini, bilgi
notlarını, ek dosya adlarını ve açıklamalarını kapsar. Ek içeriklerinde ve resimlerde arama yapılmaz.
Türkçe büyük/küçük harf ve aksan farkları göz ardı edilir; cümle sırası korunur.
Arama yerel, açılmış şifreli veritabanının bellekteki kayıtlarında çalışır.

- F1: Kullanım kılavuzunu aç.
- Ctrl+F: Genel aramaya odaklan ve metni seç (sonuç penceresinde kendi arama alanı).
- Ctrl+N: Aktif bölüme göre yeni iş, proje, toplantı veya personel oluştur.
- Ctrl+S: Açık düzenleme formunu kaydet.
- F5: Ana ekranı veya arama sonuçlarını yenile.
- Ctrl+L: Oturumu kilitle ve giriş ekranına dön (ayrı bir kilit düğmesi yoktur).
- Esc: Açık formu/sonuç penceresini kapat veya vazgeç.
- Ek listesinde: Ctrl+V yapıştır, Delete kaldır, Enter aç, F2 yeniden adlandır.
- Tab / Shift+Tab: Alanlar arasında ilerle / geri git.
- Ctrl+A/C/V/X/Z: Metin alanlarında seç, kopyala, yapıştır, kes ve geri al.
- Alt+F4: Etkin pencereyi kapat (Windows davranışı).

## Mevcut toplantı uygulaması

İlk başarılı girişten sonra `syncwork/ui.py` içindeki `LEGACY_PATH` ile
gösterilen eski toplantı uygulaması veritabanı varsa salt okunur açılıp
toplantılar, katılımcılar ve bağlantıları yeni şifreli kasaya aktarılır.

Eski dosya ve uygulama değiştirilmez. Aynı kaynak yoldaki aynı kayıt ikinci kez
aktarılmaz. Bu tek yönlü başlangıç aktarımıdır; eski uygulamada sonradan yapılan
düzenlemeler canlı eşitlenmez. Ayarlar ekranından başka kaynak dosya seçilebilir.
Eski serbest metin “Yapılacaklar” alanı korunur: toplantı açıldığında Toplantı
Notları'nın sonunda “Yapılacaklar:” başlığıyla görünür ve kaydedince notlara
katılır. Yanlış sorumlu veya tarih atamamak için otomatik işlere ayrılmaz. İstenen metni seçip bilgi notu olarak
ekleyin, ardından “Bana İş Oluştur” veya “Takip İşi Oluştur” kullanın.

Excel sütunları: Ad Soyad (zorunlu), E-posta, Şirket/Firma, Görev/Rol. Boş adlar
atlanır; mevcut kişiler e-posta veya ad üzerinden güncellenir.
Katılımcılar, toplantı ekranındaki Katılımcılar düğmesinden seçilir.

## Veri güvenliği ve sınırlar

Veri dosyası: `data/work_calendar.wcal`. İçerik SQLite veritabanıdır; oturum
sırasında yalnızca RAM'de kullanılır. Diskte SQLCipher dosyası yerine, SQLite'ın
serialize edilmiş tamamını içeren AES-256-GCM şifreli bir kapsayıcı tutulur.
Standart SQLite okuyucusu bu dosyayı doğrudan açamaz.

Anahtar, paroladan rastgele 16 bayt tuz ile scrypt (N=32768, r=8, p=1) kullanılarak
türetilir. Her yazmada yeni 12 bayt nonce üretilir. Parola diske yazılmaz.
Dosya başlığı da doğrulanır; yanlış parola veya değiştirilmiş içerik reddedilir.
Kaydetme şifreli geçici dosya + atomik değiştirme kullanır. Kaydetme başarısızsa
bellekteki değişiklik geri alınır. Aynı kasayı iki süreç açamaz.

Bu, diskteki uygulama verisini korur; açık oturumun RAM'i, işletim sistemi
swap/hibernation/crash dump dosyaları ve ekran görüntüleri üzerinde güvence vermez.
Veritabanının tamamı belleğe alındığından kişisel kullanım boyutları hedeflenir.
Windows diskinizi de BitLocker ile korumanız ayrıca mümkündür.

Yedekler `.wcalbak` uzantılı tek dosyadır: şifreli veritabanını ve yalnızca
başvurulan eklerin şifreli kayıtlarını içeren bir ek dosyasını barındırır
(sıkıştırmasız ZIP: `vault.wcal` + `attachments.bin`). Şifreli yedekler
alındıkları tarihteki parolayla açılır. Parola değişimi eski yedekleri
değiştirmez. Geri yükleme önce yedeğin tamamını (veritabanı, ekler, dosya adları)
denetler; sorun varsa hiçbir şeyi değiştirmez. Ardından mevcut durumu
`data/backups` içine tam yedekler; geri yüklenen veri mevcut giriş parolasıyla
saklanır. Eski `.wcal` yedekleri de geri yüklenebilir. Parola unutulursa
sıfırlama veya arka kapı yoktur.

### Veri klasörü

```
data/
├── work_calendar.wcal               şifreli veritabanı
├── work_calendar.attachments.bin    tüm ekler, her biri ayrı şifreli
└── preferences.json                 arayüz dili (şifresiz, yalnızca dil kodu)
```

Yalnızca gerektiğinde oluşanlar:

- `work_calendar.lock`: uygulama açıkken bulunur (tek süreç kilidi).
- `backups/`: her geri yüklemeden önce otomatik alınan güvenlik yedeği.
- `work_calendar.before-*.wcal` / `.before-pack.wcalbak`: veri biçimi güncellemesinden
  önce alınan yedekler. Verilerinizi (ör. **Ayarlar → Ekleri Doğrula** ile) kontrol
  ettikten sonra silebilirsiniz.

Verileri elle kopyalayacaksanız yalnızca `.wcal` dosyasını değil, `data`
klasörünün tamamını kopyalayın; en kolayı **Şifreli Yedek Al** ile tek bir
`.wcalbak` dosyası almaktır.

Word çıktısı, eklerin **Farklı Kaydet** kopyaları ve Word/Excel eklerinin açılırken
oluşturulan geçici kopyaları **şifresizdir**. Dil tercihi (`data/preferences.json`)
şifresizdir ve yalnızca dil kodunu içerir.

Bildirimler uygulama açıkken 30 saniyede bir kontrol edilir ve aynı son tarih
oturumda bir kez bildirilir. Yeniden açılışta kaçırılmış tarihler bildirilir.
Uygulama kapalıyken arka plan servisi veya Windows bildirimi yoktur.
Tarih/saat hesapları İstanbul (UTC+03:00) kullanır.

## Geliştirme ve test

```powershell
.\.venv\Scripts\python.exe SyncWork.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m unittest tests.test_application.AttachmentTests.test_tampered_or_swapped_files_are_rejected -v
.\.venv\Scripts\python.exe preview.py syncwork\manual\images\tr --lang tr --width 1000
.\.venv\Scripts\python.exe preview.py syncwork\manual\images\en --lang en --width 1000
```

Testler gerçek `data/` klasörüne dokunmaz. Son iki komut kılavuz ve README ekran
görüntülerini örnek verilerle yeniden üretir; gerçek veritabanını açmaz.

Kaynaklar: `syncwork/storage.py` şifreleme, atomik kayıt ve şema geçişleri;
`attachments.py` ek dosyası şifrelemesi, tür denetimi, geçici kopyalar;
`service.py` iş kuralları, ekler, yedekleme, aktarım, Word çıktısı; `ui.py`
PySide6 arayüzü ve görüntüleyiciler; `cad_views.py` STEP 3B görünümleri (ayrı süreçte);
`kicad_view.py` KiCad olmadan şema, kart ve footprint çizimi; `i18n.py` ve `lang_en.py` arayüz dili;
`manual/` kullanım kılavuzu (HTML + ekran görüntüleri); `assets/` logo ve ikon
(SVG, simgeli `syncwork.ico`, logonun tamamıyla `logo.ico`; `logo/make_logo.py` üretir, renkleri betiğin başında); `SyncWork.py`
giriş ve tek süreç kilidi; `main.spec` PyInstaller ile `SyncWork.exe` üretmek için (ikon `logo.ico`;
logolar ve kılavuz henüz pakete eklenmiyor). Testler (`tests/`) gerçek kayıtlar yerine geçici
veritabanları kullanır; Qt ekran testleri offscreen çalışır.

Yeni bir arayüz metni eklerken Türkçe metni `tr('...')` içine alın ve İngilizcesini
`syncwork/lang_en.py` dosyasına ekleyin; testler eksik çeviriyi yakalar.

Teknik referanslar:
- https://cryptography.io/en/latest/hazmat/primitives/aead/
- https://docs.python.org/3/library/sqlite3.html
- https://doc.qt.io/qtforpython-6/
