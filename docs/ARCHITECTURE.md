# Mimari

Pusula v0.2, Python standart kütüphanesini, yerel SQLite’ı ve Git’i kullanır. Çevrimdışı demolar, dış hizmet kullanmadan denetleyiciyi, proje üretimini ve Python doğrulayıcısını çalıştırır. Canlı çalışma için aynı denetleyici resmi Claude Code CLI’ı ayrı bir işletim sistemi sürecinde başlatır. Paket sürümü ile uyumlu iş akışı biçiminin sürümü ayrıdır; v0.1 araştırmaları yalnız paket yükseltildiği için geçersizleşmez.

## Görev, deneme ve kabul

`cli.py` komutları, `pipeline.py` iş akışlarını, `state.py` görevleri, denemeleri ve olayları yönetir. Çalışma alanının işletim sistemi kilidi mutasyon yapan eşzamanlı iki denetleyiciyi engeller. `status` ve `events` ile kayıtları okuyabilirsiniz. Bir kesintiden sonraki ilk yazma komutu, kilidi aldıktan sonra eski denemeyi uzlaştırır. Önceki yazıcı sürecin kapandığı teyit edilemezse yeni deneme engellenir ve kayıtlar korunur.

Araştırma, ürün planlama ve Claude geliştirme görevlerinde en fazla üç deneme vardır. Kesilen bir deneme de bu bütçeden düşer. `resume` varsayılan olarak çalışma alanındaki son araştırma, ürün planlama veya geliştirme iş akışını sabitlenmiş girdilerle sürdürür. Başka bir akış için `resume --workflow-id <id>` kullanılır. `retry <görev-kimliği>` deneme hakkı kalan engelli görevi kuyruğa döndürür ve `next` alanında çalışma alanı ile iş akışı kimliğini içeren `<python-yolu> -m pusula --workspace ... resume --workflow-id <id>` komutunu verir. Her `verify` çağrısı yeni, tek denemeli bir doğrulama görevi açar. Böyle bir göreve `retry` verilirse `next` alanı ilgili `verify --project-id <id>` komutunu gösterir. Üretilen komut, çalışan Python yorumlayıcısının tam yolunu kullanır. ZIP’ten çalıştırırken Pusula dizininde bu komutu aynen çalıştırabilirsiniz; paket kurulumu gerekmez.

SQLite şema 3’e geçişte v1 veya v2’den kalmış `running` ya da `interrupted` geliştirme denemeleri uzlaştırılamaz kabul edilir. Önceki doğrulayıcı grubunun kapandığı bu kayıtlardan anlaşılamadığı için eski çalışma alanı yeni deneme açmayı engeller. Önce eski adayda yazma yapabilecek süreçlerin kapandığını elle doğrulayın. Ardından eski çalışma alanını kayıtlarıyla birlikte saklayın ve yeni bir çalışma alanında `project-init` ile başlayın.

Her görevin zorunlu denetim kuralları `policy.py` içinde sürümlenir. Denetleyici yapılandırılmış çıktı, sabitlenmiş girdi, görev kimliği, mevcut kanıt ve gereken testleri kontrol eder. Modelin `reported_complete` durumu yalnızca görev raporudur. Tüm zorunlu kuralların geçtiğine denetleyici karar verir. Görev çıktısı ve kural sonuçları değişmişse `status` kaydı `stale` gösterir. Geliştirme için adayın güncel içeriği ve doğrulama artefaktları da yeniden kontrol edilir.

## Claude Code bağdaştırıcısı

`runtime.py` resmi `claude -p` komutunu kabuk olmadan, argüman listesiyle başlatır. Her çağrı bir oturum kimliği ve görev için JSON şeması kullanır. Araştırma çağrısına `Read`, geliştirme çağrısına `Read`, `Glob`, `Grep`, `Edit` ve `Write` araçları verilir. Komut kabuğu, alt ajanlar ve MCP çalışma aracı listesi dışındadır. Claude CLI’ın gerekli kısıtlama seçenekleri [README’de](../README.md#gerçek-pazar-araştırması) belirtilir.

POSIX süreç grubu, PID kaydı ve zaman sınırı aynı denemenin yaşam döngüsünü kapsar. Çıktılar sınırlı boyutta `stdout.ndjson`, `stderr.log` ve `runtime.json` dosyalarına yazılır. İzin reddi, eksik veya bozuk yapılandırılmış çıktı, model hatası, sıfır dışı çıkış ve zaman aşımı kabulü engeller. CLI uyumluluğunu `doctor` önceden sınar. Resmi `auth status` çağrısı model isteği öncesinde abonelik veya açıkça izin verilmiş API anahtarı kullanımını doğrular. Pusula’nın desteklediği sağlayıcı resmi Claude servisidir.

## Araştırma

`catalog.py` Apple’ın katalog meta verisini toplar veya yerel veri kümesini kaydeder. `research.py` kaynak, kapsam, veri türü, tarihler ve yapay zekâ kullanım iznini kontrol eder. Her parti için bir analiz görevi ve ayrı bir eleştiri görevi çalışır. Eleştiri, analizdeki iddiaları özgün gözlemlerle karşılaştırır ve kontrol ettiği iddia dizinlerini döndürür. `reports.py` bu görevleri ve kanıt bağlantılarını statik HTML, Markdown ve JSON’a yazar.

Yeni araştırmalar `batch_bytes` değerini iş akışı ve görev girdisine sabitler. `resume`, `retry` ve `ideas` aynı değeri kullanarak orijinal partileri yeniden kurar. Bu alanı taşımayan eski araştırmalar karakter tabanlı bölmeyle devam eder. Yeni akışlarda denetleyici analizin eleştiriye sığmasını kabul sırasında denetler. İşçiye giden istemin bayt sayısı, aşaması ve parti numarası `context.json` dosyasına yazılır. Ön kontrol ile rapor aynı kaynak kapsamı hesaplamasını kullanır. [Araştırma ve hata giderme](RESEARCH-RECOVERY.md)

`diagnose --share`, SQLite aşama olaylarını ve denemelerini araştırma kimliğine göre okur. Kabul edilmiş analiz ve eleştirilerin sayısal özetlerini, yerel bağlam boyutlarını ve kural kodlarını aynı JSON’a yazar. Metin notları açıkça istendiğinde eklenir. Eski koşularda kaydedilmemiş ön kontrol ve rapor olayları için çıktı mevcut görev geçmişini kullanır.

`ready_for_review` raporun insan incelemesine hazır olduğunu söyler. Eksik veri veya çekinceli eleştiri `needs_more_data`, eksik görev, geçersiz kanıt ya da engelleyici eleştiri `blocked` üretebilir. Veri biçimi ve iddia referanslarını otomatik denetleriz. Kaynağın iddiayı gerçekten destekleyip desteklemediğini ve bulgunun hedef pazarı temsil edip etmediğini insan inceler. [Veri biçimi](DATA-FORMAT.md)

## Ürün planı ve yeni proje

`product.py`, işlenmiş bütün araştırma parçalarının güncel analiz ve eleştiri makbuzlarını kontrol eder. Öneri kimliği bu makbuzlara ve önerinin içeriğine bağlıdır. Planlama ve ayrı eleştiri, aynı kalıcı görev altyapısını kullanır. Tam fakat olumsuz eleştiri kayıtta kalır; olumlu yanıt gelene kadar yinelenmez. Planın kimliği de planlama ile eleştiri makbuzlarına bağlıdır. Rapor dosyasının düzenlenmesi bir öneriyi yetkilendiremez.

`app_contract.py`, kabul edilmiş planı ve altı sabit kuralı `Pusula.json` içine alır; `CLAUDE.md`, `spec.json` ve `verification.json` aynı kaynaktan türetilir. `ios_project.py` yerel SwiftUI/XCTest kaynakları, OpenStep biçiminde Xcode projesi, paylaşılan şema ve test planı üretir. Yapı denetimi hedefleri, kaynak üyeliğini, test bağlantılarını ve asgari iOS ayarlarını doğrular. Bu kontrol Swift derlemesi değildir.

`app_bootstrap.py`, projeyi geçici bir kardeş dizinde tamamlar, ilk Git commit'ini oluşturur ve işlemi kaydettikten sonra hedef dizine taşır. Aynı planın temiz çıktısı yeniden kullanılabilir; başka bir dizinin üzerine yazılmaz. `configure-app` dört sözleşme dosyasının eski ve yeni içeriklerini kaydeder; kesilirse aynı parametrelerle devam eder. Simülatörler yapılandırılmadan proje kaydı ve Xcode kabulü oluşmaz.

Üretilmiş proje kaydı sözleşmenin tamamını ve korunan dosyaların özetlerini sabitler. Talimatlar Claude istemine doğrudan eklenir. Sözleşme ve yerel proje yapısı testlerden önce, testlerden sonra ve eski kabul yeniden kullanılmadan önce kontrol edilir. Ürün kodu ve ek kaynak dosyaları geliştirilebilir; talimatlar, kabul testleri ve erişilebilirlik boyutu düzeneğini taşıyan küçük uygulama giriş dosyası korunur.

## Geliştirme

`project-init`, dışarıdan verdiğiniz şartnameyi ve doğrulama ayarlarını, kaynak commit’ini, yerleşik politikayı ve mevcut kabul testi dosyalarının SHA-256 özetlerini bir kayıt dosyasına sabitler. `development.py` bu commit’ten ayrı bir Git worktree oluşturur. `verify.py` testleri adayın dışında tutulan kanıt klasörüne yazar ve `receipt.json` ile hangi commit ve dosya içeriğini hangi şartname, politika ve doğrulama ayarıyla sınadığını kaydeder.

Python doğrulaması gerçek `unittest` keşfi ve tam test kimlikleri kullanır. Xcode bağdaştırıcısı her belirtilen simülatör hedefi için `xcodebuild test` çalıştırır. `xcresulttool` özetinden ve test listesinden kimlikleri, sayıları ve hedefi kontrol eder. Eksik, atlanmış veya başarısız testler kabulü engeller. Aday teste girerken ve çıkarken içeriği aynı kalmış olmalı. Test doğrulaması ve tam demo, POSIX süreç gruplarının gözlemlenebildiği bir ortam gerektirir. Linux doğrulandı. macOS ve deneysel Xcode yolu canlı doğrulama bekler. Windows’ta canlı Claude ve test doğrulaması desteklenmez.

Worktree, geliştirmeyi kaynak proje çalışma dizininden ayırır. Kaynak depo ve worktree Git metaverisini paylaşır. Testler yerel kodu aynı kullanıcı hesabıyla çalıştırır. Bu nedenle Pusula, projeye ve makineye güvenen tek kullanıcı için tasarlanmıştır. Güvenilmeyen test veya proje kodu için ayrı işletim sistemi hesabı ya da yalıtılmış çalışma ortamı gerekir. Adayı kabul etme, birleştirme ve yayınlama insan kararına bağlıdır.

## Çalışma alanı dosyaları

| Yol | İçerik |
| --- | --- |
| `state.sqlite3` | Görevler, denemeler ve sıralı olaylar |
| `datasets/<sha256>.json` | İçe aktarılan, toplanan veya sentetik veri kümeleri |
| `workflows/<id>.json` | Sabitlenmiş iş akışı girdileri |
| `latest-research.json` | Planlama veya geliştirme başlasa da son araştırmayı bulmak için işaretçi |
| `app-plans/<id>.json` | Güncel planlama ve eleştiri makbuzlarına bağlı plan seçimi |
| `app-exports/<id>.json` | Yeni projenin hedefi, ilk commit'i ve dosya bütünlüğü kaydı |
| `app-configurations/<id>.json` | Kesintiden devam edebilen simülatör yapılandırma işlemi |
| `attempts/<görev>/<deneme>/gates.json` | Denetleyicinin zorunlu kural sonuçları |
| `attempts/<görev>/<deneme>/output.json` | Kabul edilmiş görev çıktısı |
| `attempts/<görev>/<deneme>/verification/receipt.json` | Test özeti, tam kimlikler ve artefakt özetleri |
| `projects/<id>.json` | Proje kaydı, şartname, politika ve kabul testi tabanı |
| `candidates/<proje-id>/` | Ayrı Git aday çalışma kopyası |
| `reports/report.{html,md,json}` | Son araştırma akışının yerel raporu |

Çalışma alanında kaynak verileri, istemler ve test çıktıları bulunabilir. Bu dizini yerel tutun ve sürüm kontrolüne eklemeyin. [Doğrulama kaydı](VERIFICATION.md)
