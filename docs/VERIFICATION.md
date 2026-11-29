# Doğrulama kaydı — v0.2.0

Bu kayıt modelin kendi başarı beyanından ayrı olarak yürütülen kontrolleri açıklar. Komutları tam kaynak deposunda tekrar çalıştırabilirsiniz.

## v0.2 yerel doğrulama — 30 Kasım 2026

- Linux x86_64, Python 3.12.14, Git 2.56.1.
- `python3 -m unittest discover -v`: **204 test, 0 başarısızlık, 0 hata**, 27,978 saniye.
- Yeni `demo-app`: sentetik araştırma analizi, araştırma eleştirisi, ürün planı ve ürün eleştirisi kabul edildi. Her görev tek denemede tamamlandı. **14 dosyalı** bağımsız bir Git projesi oluşturuldu; Xcode projesi, Swift kodu, dört ürün XCTest'i, iki yerleşim testi ve sözleşme dosyaları mevcut.
- `check-app`: üretilmiş proje için `structure_valid: true`, `configuration_required`, `execution_verified: false`. Xcode veya Swift çalıştırılmadı.
- Gerçek CLI çağrılarıyla planı durdurma/sürdürme, öneri seçme, proje oluşturma, simülatör matrisini kaydetme ve talimat değişikliğinde engelleme doğrulandı.
- Yerel bağımsız OpenStep ayrıştırıcısı, dört farklı uygulama adı için üretilen 48 nesneli PBX belgesini okudu; XML'e çevrilen sonuç Python `plistlib` üzerinden aynı nesne grafiğini verdi. Bu, biçim kontrolüdür; derleme kanıtı değildir.
- v0.2 wheel ağ erişimi olmadan oluşturulup ayrı bir hedef dizine kuruldu. Kaynak dizininin dışında çalıştırılan kurulu paket, aynı 14 dosyalı iOS demosunu ve dört gerçek Python testini içeren eski demoyu tamamladı.
- Eski `demo` akışı kaynak deposunda da `ready_for_review` ve **4 gerçek Python testi: passed** üretti. Uyumluluk testi, paket sürümünün değişmesinin mevcut v0.1 araştırma kayıtlarını bozmadığını doğruladı.
- Modül ve bütünleştirme incelemesi bağımsız bir inceleyiciyle yapıldı. Erişilebilirlik testinin giriş dosyasıyla zayıflatılması ve kesinti sonrası yalnız Git index'inde duran kullanıcı taslağının ezilmesi senaryoları önce yeniden üretildi; düzeltmelerden sonra engellendikleri doğrulandı.
- `git diff --check` başarılı. v0.2 için GitHub Actions yeniden çalıştırılmadı; önceki iş akışı devre dışı kalır.

### Yeni kabul ve kesinti kontrolleri

| Durum | Doğrulanan sonuç |
| --- | --- |
| Olumsuz, eksik, değişmiş veya süresi dolmuş araştırma | Ürün planlama/projeye aktarma engellenir; eski rapor yetki sağlamaz. |
| Eksik gereksinim veya test incelemesi | Ürün eleştirisi kabul edilmez; tam olumsuz eleştiri yeniden yanıt zorlamadan korunur. |
| Bilinmeyen/eksik kural veya değişmiş `CLAUDE.md` | Sözleşme ve geliştirme kabulü engellenir. |
| Xcode hedefi, test üyeliği, test planı veya iOS tabanı değişikliği | Yapı denetimi engeller; eski başarılı makbuz tekrar kullanılamaz. |
| Büyük yazı testi düzeneğini normal boyuta değiştirme | Üretilen küçük uygulama giriş dosyasının koruması engeller. |
| Yeni projeyi kurduktan sonra kayıt kesintisi | Aynı komut aynı başlangıç commit'iyle kaydı tamamlar. |
| Yapılandırmanın ortasında veya commit'ten sonra kesinti | Aynı parametrelerle devam eder; kaynaklar ve testler korunur. |
| Kullanıcının çalışma dosyasında veya Git index'inde ayrı değişikliği | İşlem engellenir; kullanıcı taslağı üzerine yazılmaz. |
| Simülatör matrisi henüz seçilmemiş | Dosyalar üretilir; `configuration_required` döner ve proje kabulü verilmez. |

## v0.1'de çalıştırılan ortam ve kapsam

- Linux x86_64, Python 3.12.14, Git.
- `python3 -m unittest discover -v`: **147 test, 0 başarısızlık, 0 hata**.
- `python3 -m pusula demo --workspace .pusula-demo`: sentetik araştırma ve ayrı eleştiri; HTML, Markdown ve JSON raporları; ayrı Git çalışma kopyasında **4 gerçek Python domain testi, hepsi başarılı**.
- `demo --pause-after-analysis` → `resume`: aynı analiz kimliği ve tek analiz denemesi korunarak eleştiri ve rapor tamamlandı.
- Python wheel, ağ erişimi olmadan oluşturuldu ve kaynak dizini dışında temiz bir hedef dizine kuruldu. Kurulu paketin demosu `ready_for_review` üretti ve 4 gerçek testi geçirdi.
- `git diff --check` başarılı.

## GitHub Actions — tek seferlik yayın doğrulaması

30 Kasım 2026 tarihinde (Türkiye saati), yayımlanan `e521ea3154830ebde6ef5c8c6ac2f5dc9cd418e9` commit’i [tek Actions koşusunda](https://github.com/skyfelongrock/pusula-workbench/actions/runs/46318167215) doğrulandı. Koşu numarası 1, deneme sayısı 1 ve sonuç `success`.

- Ubuntu 24.04 üzerinde CPython 3.12.16 kullanıldı.
- **147 test**, 22,498 saniyede başarıyla tamamlandı.
- Çevrimdışı demo, dört gerçek Python testi ve üç rapor biçimi doğrulandı.
- Duraklatılan araştırma, analizi tekrarlamadan devam etti.
- Son adım, kendi iş akışını devre dışı bıraktı ve API üzerinden `disabled_manually` durumunu doğruladı. Koşudan sonra yapılan ayrı bir API okuması da aynı durumu gösterdi.

Bu iş akışında PR veya zamanlama tetikleyicisi yoktur. Elle yeniden etkinleştirilmedikçe çalışmaz. Depo genelindeki Actions izin ayarı ayrıdır; burada doğrulanan kapatma tek seferlik iş akışına aittir. Canlı Claude, Apple API ve Xcode bu koşuda kullanılmadı.

## Kontrol edilen hata sınıfları

| Sınıf | Doğrulanan davranış |
|---|---|
| Yanlış tamamlanma | Yalnız `VERDICT: PASS` içeren çıktı kabul edilmez; denemeler sınırlıdır. |
| Olumsuz eleştiri | Geçerli bir ret raporda kalır; olumlu cevap alınana kadar tekrar edilmez. |
| Eksik kanıt | Var olmayan kanıt kimliği, eksik kontrol, bozuk çıktı ve atlanan test başarıya dönüşmez. |
| Kanıt bütünlüğü | Değişmiş/silinmiş çıktı veya gate kaydı geçerli kabul olarak tekrar kullanılmaz. |
| Değişen kod | Kaynak, test, şartname ve doğrulama ayarı değişiklikleri eski test sonucunu geçersiz kılar. |
| Kabul testini zayıflatma | Sabit test dosyasını değiştirmek veya silmek engellenir; değiştirilmiş kabul testi yürütülmeden durdurulur. Yeni test dosyası eklenebilir. |
| Kesinti | Claude ve doğrulama işçileri PID kaydı tamamlanmadan işe başlayamaz. Gerçek CLI denetleyicisi testin ortasında zorla kapatıldığında, yaşayan ilk test süreci ikinci doğrulayıcının başlamasını engeller. |
| Süreç artığı | Yaşayan ya da kimliği belirsiz eski süreç grubu varken yeni yazıcı başlatılmaz. |
| Kontrol noktası | Değiştirilmiş model, ücretlendirme seçimi, görev veya aday proje ayarı devam etmeden önce durdurulur. Son akış işaretçisi yalnız tamamlanmış kontrol noktasını seçer. |
| Hedefli devam | Eski görevin yeniden deneme komutu başka bir akışa kaymaz; üretilen komutlar paket kurulmadan aynen çalıştırıldı. |
| Süre sınırı | Test CLI süreçleri ve alt süreçleri zaman aşımı/iptalde temizlenir; belirsiz temizlik kabul sayılmaz. |
| Ücretlendirme seçimi | Saklanmış API kimliği de açık seçim gerektirir; belirsiz abonelik bilgisi model çağrısını durdurur. |
| Veri karışması | Sentetik/gerçek veriler ve çalıştırma biçimleri ayrı gösterilir; trend komutu `--mode` ile seçim yapar. |
| Dönem eksikliği | 7/30 gün karşılaştırması eksik 14/60 günlük geçmişten uydurulmaz. |
| Rapor güvenliği | HTML metni/anahtar kelime/URL bağları kaçışlanır; arama terimi kanıt satırında görünür. |

## Bu sürümde canlı olarak doğrulanmayanlar

- Gerçek Claude Code çalıştırması, arkadaşınızın hesabı ve abonelik limiti davranışı. Runtime testleri yerel bir CLI protokol fikstürü kullanır; gerçek bir Claude yanıtı değildir.
- macOS süreç yönetimi ve gerçek Xcode/Simulator çalıştırması. Xcode adaptörü deneysel; `.xcresult` şema uyumu hedef Mac'te doğrulanmalıdır. Bilinmeyen şema veya eksik hedef başarısız/engelli sonuç üretir.
- Canlı Apple Search API ağ isteği. Toplayıcı testleri kontrollü yerel HTTP sınırını kullanır.
- Windows'ta canlı Claude bağdaştırıcısı ve test doğrulaması; bu sürüm gözlemlenebilir POSIX süreç grupları gerektirir.
- 48 saatlik gerçek kullanım, ücretli ASO sağlayıcısı entegrasyonu veya App Store yayını.

## Güven sınırı

Araç tek kullanıcının güvendiği bilgisayarda çalışır. Ayrı Git çalışma kopyası ve CLI araç kısıtları işletim sistemi sandbox'ı değildir. Kullanıcının test kodu çalıştırılır. Kaynak/kanıt bütünlüğü ve zorunlu kontroller doğrulanır; testlerin bütün olası hataları yakaladığı, her pazar yorumunun doğru olduğu veya fikrin ticari başarısı garanti edilmez. `ready_for_review` insan incelemesine hazır aday anlamındadır.

[Arkadaş test adımları](FRIEND-TEST.md) · [Mimari](ARCHITECTURE.md)
