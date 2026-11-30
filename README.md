# Pusula Workbench

Pusula, ABD iPhone pazarı için kaynaklı araştırmadan yeni bir iOS projesine ve testlerle denetlenen geliştirmeye ilerleyen yerel bir terminal aracıdır. **v0.2**, seçilen araştırma önerisinden ürün planı, SwiftUI/Xcode projesi, ürüne ait XCTest dosyaları ve projeye özgü `CLAUDE.md` oluşturur. Claude Code planlama ve geliştirmeyi yapar; Pusula kayıtları, zorunlu kontrolleri ve yeniden denemeleri yönetir.

Araştırma, ürün planlama ve ürün eleştirisi ayrı görevlerdir. Geliştirme sırasında Claude ayrı bir Git çalışma kopyasında düzenleme yapar. Pusula korunan talimatları ve kabul testlerini denetler, testleri ayrı süreçte çalıştırır ve sonucu incelemenize sunar. Eksik test veya değiştirilmiş kural, yalnızca modelin “bitti” demesiyle kabul edilmez.

## Beş dakikada çevrimdışı deneme

Depoyu klonlayıp `pusula-workbench` dizinine geçin. Tam demo için Python **3.11 veya üstü**, `git` ve süreç gruplarının denetlenebildiği bir POSIX ortamı gerekir. Kaynak dosyaları indirildikten sonra çalıştırmak için `pip`, Claude hesabı, API anahtarı, internet ve Xcode gerekmez.

```bash
git clone https://github.com/skyfelongrock/pusula-workbench.git
cd pusula-workbench
python3 -m pusula --version
python3 -m pusula doctor --json
python3 -m pusula demo --workspace .pusula-demo
```

Yeni iOS proje akışını aynı kurulumda deneyin:

```bash
DENEME=$(mktemp -d)
python3 -m pusula demo-app --workspace "$DENEME/durum" --output "$DENEME/ShiftPresets" --json
python3 -m pusula check-app --workspace "$DENEME/durum" --project "$DENEME/ShiftPresets" --json
```

Bu komutlar sentetik araştırmayı ve ürün eleştirisini tamamlar; gerçek bir yerel Git deposunda `ShiftPresets.xcodeproj`, Swift kaynakları, dört ürün testi, iki yerleşim testi, `Pusula.json`, `CLAUDE.md`, `spec.json` ve `verification.json` oluşturur. Simülatör seçilmediği için sonuç **`configuration_required`**, `structure_valid: true`, **`execution_verified: false`** olur. Proje oluşturulmuştur; iOS üzerinde test edilmesi Mac ve Xcode gerektirir. [Araştırmadan uygulamaya tüm adımlar](docs/APP-WORKFLOW.md)

Önceden paylaşılan v0.1 ZIP dosyası yeni komutları içermez. v0.2 için güncel depoyu kullanın; mevcut klonda `git pull --ff-only` çalıştırın.

Demo uydurma uygulama yorumlarıyla bir araştırma raporu üretir. Ayrıca bir okuma hedefi uygulamasının **dört gerçek Python birim testini** ayrı bir Git çalışma kopyasında yürütür. Beklenen çıktı `ready_for_review` ve `Testler: passed — 4 çalıştırıldı`. [Arkadaş testi](docs/FRIEND-TEST.md) çıktı ve dosyaları adım adım gösterir.

```bash
python3 -m pusula report --workspace .pusula-demo --open
python3 -m pusula demo --workspace .pusula-pause --pause-after-analysis
python3 -m pusula status --workspace .pusula-pause
python3 -m pusula resume --workspace .pusula-pause
python3 -m pusula events --workspace .pusula-pause --json
```

Duraklatma örneğinde `resume`, kaydedilen analizi tekrar çalıştırmadan eleştiriyi ve raporu tamamlar. Aynı çalışma alanında dört testi de yürütmek için `python3 -m pusula demo --workspace .pusula-pause` çalıştırın. HTML raporu `.pusula-demo/reports/report.html` yolundan doğrudan da açabilirsiniz.

## Gerçek pazar araştırması

Canlı model kullanımı için resmi Claude Code CLI’ı kurup normal oturum açma akışını kullanın. Ardından CLI uyumluluğunu `doctor` ile kontrol edin. Pusula’nın aradığı bayraklar `--safe-mode`, `--restricted`, `--permission-prompts`, `--json-schema` ve `--strict-mcp-config`. `doctor` kurulum ve bayrakları kontrol eder. Her model çağrısından önce Pusula resmi `claude auth status` ile oturum ve faturalandırma kipini ayrıca doğrular. Varsayılan akış desteklenen bir Claude aboneliği gerektirir. API anahtarıyla ücretli kullanım açıkça `--allow-api-key` seçilmesini gerektirir. Kimlik bilgilerini Claude Code yönetir, Pusula oturum belirteçlerini toplamaz.

```bash
python3 -m pusula doctor --require-claude --json
python3 -m pusula collect --workspace .pusula-us --term 'shift timer' --term 'interval timer' --limit 20 --allow-ai
python3 -m pusula research --workspace .pusula-us --preflight
python3 -m pusula research --workspace .pusula-us
python3 -m pusula report --workspace .pusula-us --open
```

`collect` Apple iTunes Search API’dan ABD katalog meta verisini getirir. Apple’ın katalog sonuç sırasından organik App Store arama sırası çıkarılamaz. `--allow-ai` bu veri kümesinin Claude’a aktarılmasına izin verir. Yalnızca yerel kayıt almak için bayrağı çıkarın. `research`, izinli veriyi parçalara ayırır ve her parça için analiz ile ayrı bir eleştiri çalıştırır. `ready_for_review` çıktısı, raporu kanıt bağlantılarıyla birlikte insan incelemesine sunar.

`--preflight` yerel olarak kaynak alanlarını, AI kullanım iznini ve parti sınırlarını denetler. Gözlem sayısını, veri türlerindeki boşlukları, tarih aralığını ve planlanan ilk Claude çağrılarını gösterir. Ön kontrol model çağrısı başlatmadan ve çalışma alanına yazmadan çalışır. [Araştırma adımları ve hata giderme](docs/RESEARCH-RECOVERY.md)

Elinizde yetkili bir veri dışa aktarımı varsa [JSON veri biçimine](docs/DATA-FORMAT.md) göre hazırlayın. İçe aktarma, çalışma alanının araştırmada kullanacağı güncel veri kümesini seçer. İsterseniz `research --dataset /mutlak/yol/veri.json` ile dosyayı doğrudan verin.

```bash
python3 -m pusula import-data --workspace .pusula-us /mutlak/yol/us-iphone-veri.json
python3 -m pusula research --workspace .pusula-us
python3 -m pusula trends --workspace .pusula-us --mode live --window 7
python3 -m pusula trends --workspace .pusula-us --mode live --window 30
python3 -m pusula trends --workspace .pusula-demo --mode demo --window 7
```

Trendler her seri için bitişik iki tam pencere ister. Yedi günlük karşılaştırma için 14, 30 günlük karşılaştırma için 60 gün gerekir. Bunun için günlük sayısal ölçümler içe aktarın. Katalog ve yorum verisiyle veya eksik günlerle çıktı `insufficient_history` olur.

### İsteğe bağlı yerel zamanlama

Kendi makinenizde `cron` kullanıyorsanız örnek satırları `crontab -e` ile ekleyebilirsiniz. `/mutlak/yol` ile başlayan yer tutucuları kendi yollarınızla değiştirin. İlk satır günlük katalog kaydı alır. Diğer satırlar düzenli olarak içe aktardığınız sayısal serileri haftalık ve aylık kontrol eder. Komutlar model çağrısı içermez.

```cron
15 8 * * * cd /mutlak/yol/pusula-workbench && /mutlak/yol/python3 -m pusula collect --workspace .pusula-us --term 'shift timer' >> /mutlak/yol/pusula-cron.log 2>&1
30 8 * * 1 cd /mutlak/yol/pusula-workbench && /mutlak/yol/python3 -m pusula trends --workspace .pusula-us --mode live --window 7 >> /mutlak/yol/pusula-cron.log 2>&1
45 8 1 * * cd /mutlak/yol/pusula-workbench && /mutlak/yol/python3 -m pusula trends --workspace .pusula-us --mode live --window 30 >> /mutlak/yol/pusula-cron.log 2>&1
```

## Yeni iOS projesi ve kurallar

`ideas` uygun araştırma önerilerini listeler. `plan-app` seçilen öneriden gereksinimler, Swift iş kodu ve davranış testleri üretir; ayrı bir eleştiri bunları inceler. `create-app` ancak güncel ve desteklenen bir planı projeye aktarır. `configure-app` Mac'inizde kurulu en az iki farklı iPhone ve iki farklı iOS sürümünü kaydeder; ardından `build` geliştirme ve test döngüsünü çalıştırır. [Komutlar ve örnek çıktı](docs/APP-WORKFLOW.md)

| Kontrol | Uygulanan davranış |
| --- | --- |
| Projeye özgü talimatlar | `CLAUDE.md`, `Pusula.json` sözleşmesinden üretilir ve işçiye her çağrıda açıkça verilir. |
| Zorunlu kurallar | Altı sabit kontrolün eksilmesi, bilinmeyen kontrol veya talimat/şartname kayması engellenir. |
| Kabul testleri | Her ürün gereksinimi tam XCTest kimlikleriyle eşlenir. Test kaynakları ve test planı kayıt sırasında sabitlenir. |
| iOS ve ekran boyutları | Açıkça seçilen simülatör matrisinin her hedefinde ürün testleri ile normal/büyük yazı boyutu kontrolleri çalıştırılır. |
| Kesintiden devam | Planlama `resume` ile; oluşturma ve yapılandırma aynı komutu tekrarlayarak devam eder. Mevcut kullanıcı değişiklikleri ezilmez. |
| Sonuç | `check-app` yapıyı denetler. Gerçek Xcode kanıtı yalnız `verify`/`build` ile oluşur; `ready_for_review` insan incelemesi gerektirir. |

Başlangıç ekranı ürünün başlığını ve amacını gösterir. Ürüne özgü ekranlar ve kalıcı depolama geliştirme aşamasında tamamlanır. Küçük uygulama giriş dosyası, büyük yazı boyutu test düzeneğini korumak için sabittir; `ContentView.swift`, `AppCore.swift` ve yeni kaynak dosyaları geliştirilebilir. Şablon bağımsız, yerel bir SwiftUI uygulamasıyla sınırlıdır. Özel yaşam döngüsü, harici paketler ve farklı Xcode yapı ayarları için şablonun denetlenen biçimde genişletilmesi gerekir.

## Var olan projenizde doğrulama ve geliştirme

Tüm komutları Pusula kaynak dizininden çalıştırın. Kaynak proje temiz, commit’lenmiş bir Git kökü olmalı. Şartnameyi, doğrulama JSON’unu ve Pusula çalışma alanını kaynak proje dizininin dışında tutun. Şartnameyi [örnek şartnameye](examples/demo-spec.json), doğrulama dosyasını [Python](examples/unit-policy.json) veya [Xcode](examples/ios-policy.json) örneğine göre düzenleyin. Her şartname maddesini doğrulama dosyasındaki en az bir tam test kimliğine bağlayın. Zorunlu kabul testlerini önce yazıp kaynak projeye commit’leyin.

```bash
PUSULA_PROJECT=/mutlak/yol/projem
PUSULA_SPEC=/mutlak/yol/pusula-ayarlar/spec.json
PUSULA_VERIFICATION=/mutlak/yol/pusula-ayarlar/verification.json
PUSULA_WORKSPACE=/mutlak/yol/pusula-dev

python3 -m pusula project-init --workspace "$PUSULA_WORKSPACE" --project "$PUSULA_PROJECT" --spec "$PUSULA_SPEC" --verification "$PUSULA_VERIFICATION"
python3 -m pusula verify --workspace "$PUSULA_WORKSPACE" --json
python3 -m pusula doctor --require-claude --json
python3 -m pusula build --workspace "$PUSULA_WORKSPACE" --json
```

`verify` Claude kullanmadan adayda testleri çalıştırır. Uygulama geliştirmeden önce yazdığınız kabul testlerinin bir kısmının ilk doğrulamada başarısız olması beklenebilir. Kurulum hatalarını gerçek test hatalarından ayırmak için `diagnostics` ve test çıktılarına bakın. `build` Claude’a düzenleme yetkisi verir ve ardından yeni test kanıtı üretir. Her geliştirme görevi en çok üç deneme kullanır. Tamamlanan adayın yolu komut çıktısında yer alır. İnceleme için `git -C /aday/yolu status --short` ve `git -C /aday/yolu diff` kullanın. Birleştirme ve yayımlama sizin kararınızla yürütülür.

Kayıt, kaynak commit’ini ve mevcut kabul dosyalarını sabitler. Yeni test dosyaları eklenebilir. Sabitlenmiş dosyaların düzenlenmesi, silinmesi ya da değiştirilmesi doğrulamayı durdurur. Şartname ya da kabul testleri gerçekten değişecekse değişikliği kaynak projede inceleyip commit’leyin ve `project-init` ile yeni kayıt oluşturun.

Xcode için macOS’ta `python3 -m pusula doctor --require-xcode --json` çalıştırın. Örnekteki sahte simülatör kimliklerini kendi `xcrun simctl list devices booted` veya `xcrun simctl list devices available` çıktınızdaki kimliklerle değiştirin. `protected_paths` seçilen `.xctestplan` dosyasını ve commit’lenmiş kabul testi kaynaklarını kapsamalı. Her simülatör hedefi için belirttiğiniz tam test kimlikleri doğrulanır.

## Hata aldığınızda günlüğü paylaşın

Araştırma bir hatayla durduysa veya rapor eksik kanıt gösteriyorsa depo kökünden şu komutu çalıştırın. `.pusula-us` yerine hata aldığınız komutta kullandığınız `--workspace` yolunu yazın. Çevrimdışı demo için bu yol `.pusula-demo` olabilir.

```bash
python3 -m pusula diagnose --workspace .pusula-us --share > pusula-destek.json
```

Oluşan `pusula-destek.json` dosyasını size depoyu paylaşan kişiye gönderin. Günlük, araştırmanın durduğu aşamayı, eksik kanıt türlerini ve başarısız denemeleri gösterir. Modelin açıklamaları gerekirse `--share` sonrasına `--include-notes` ekleyin ve göndermeden önce dosyadaki özel bilgileri çıkarın.

Kurulum, proje üretimi ya da test çalıştırma hatası için `python3 -m pusula doctor --json` ve hata aldığınız çalışma alanında `python3 -m pusula diagnose --workspace .pusula-us` çıktılarını inceleyin. Destek isterken başarısız komutu ve ilgili hata satırını paylaşın. [Hata giderme kılavuzu](docs/RESEARCH-RECOVERY.md)

## v0.2 kapsamı ve doğrulama durumu

- Linux’ta çevrimdışı demo ve Python doğrulaması çalıştırıldı. macOS hedef ortamdır ve bu sürümde orada doğrulama yapılmadı. Canlı Claude, gerçek Xcode simülatör testi ve Apple ağı üzerinde çalışma ayrıca doğrulanmayı bekliyor. Windows’ta canlı Claude ve test doğrulaması desteklenmez. Bu nedenle dört birim testini içeren tam demo için Linux gibi desteklenen bir POSIX ortamı kullanın. [Doğrulama kaydı](docs/VERIFICATION.md)
- Yerel SQLite, görev olayları, deneme günlükleri ve Markdown, JSON, statik HTML raporları bulunur. Her çalışma alanında tek denetleyici, her iş akışında aynı anda tek Claude görevi çalışır. Varsayılan Claude zaman sınırı 300 saniyedir.
- Ücretli ASO sağlayıcılarından veri alma, otomatik tarihçe indirme, web sunucusu, otomatik merge ve App Store yayını kapsam dışındadır. Yetkili tarihçe için JSON içe aktarma kullanılabilir.

Depodaki tek GitHub Actions iş akışı, v0.1 yayını için bir kez çalıştırıldı ve devre dışı bırakıldı. v0.2 yerelde doğrulanır; iş akışı yeniden açılmaz.

[Uygulama akışı](docs/APP-WORKFLOW.md) · [Mimari](docs/ARCHITECTURE.md) · [Veri biçimi](docs/DATA-FORMAT.md) · [Kaynaklar](docs/SOURCES.md) · [MIT lisansı](LICENSE)
