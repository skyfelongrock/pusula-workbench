# Araştırmadan iPhone uygulamasına

Pusula, seçtiğiniz bir araştırma önerisini gereksinimlere, Swift kaynak koduna ve davranış testlerine dönüştürür. Ayrı bir eleştiri görevi, planın öneriye dayanıp dayanmadığını ve testlerin istenen davranışı sınayıp sınamadığını inceler. Desteklenen bir planla yerel bir Git deposunda SwiftUI uygulaması, Xcode projesi, projeye özgü `CLAUDE.md` ve çalıştırılabilir kabul kuralları oluşturabilirsiniz.

## Çevrimdışı deneme

Depo dizininde çalıştırın. `mktemp` her deneme için boş bir üst dizin açar. Pusula kayıtları ile uygulama kaynakları burada ayrı klasörlerde tutulur.

```bash
DENEME=$(mktemp -d)
ALAN="$DENEME/durum"
PROJE="$DENEME/ShiftPresets"

python3 -m pusula demo-app --workspace "$ALAN" --output "$PROJE" --json
python3 -m pusula check-app --workspace "$ALAN" --project "$PROJE" --json
git -C "$PROJE" log -1 --oneline
```

`demo-app`, iki kurgusal kullanıcı yorumuna dayanan vardiya zamanlayıcısı örneğini kullanır. Örnekteki `AppCore`, adlandırılmış zamanlayıcı gruplarını kaydeder ve başlangıç saati değiştiğinde her zamanlayıcının tarihini yeniden hesaplar. `Tests/ProductAcceptanceTests.swift` içindeki dört XCTest bu davranışları örnekler. Simülatör seçilmediği için oluşturma durumu `configuration_required` olur. `check-app` dosya ve proje yapısını denetler. Çıktıdaki `execution_verified: false`, iOS testlerinin henüz çalıştırılmadığını gösterir.

## Araştırma önerisini seçin

İzinli ABD iPhone veri kümenizle araştırma çalıştırın. `VERI` değişkenini kendi JSON dosyanıza göre ayarlayın.

```bash
ALAN="$PWD/.pusula-us"
VERI="/mutlak/yol/us-iphone-veri.json"
python3 -m pusula research --workspace "$ALAN" --dataset "$VERI" --json
```

Araştırma çıktısındaki `workflow_id` değerini aşağıdaki ilk soruya, ardından `ideas` çıktısından seçtiğiniz önerinin kimliğini ikinci soruya girin.

```bash
printf 'Araştırmanın workflow_id değeri: '
read -r ARASTIRMA
python3 -m pusula ideas --workspace "$ALAN" --research-run "$ARASTIRMA" --json
printf 'Seçilen önerinin kimliği: '
read -r ONERI
```

Her veri parçasının güncel, kabul edilmiş bir analizi ve ayrı eleştirisi olmalıdır. Analiz kararı `investigate`, eleştiri kararı `supported` olmalıdır. Pusula kayıtlı girdi ve kabul makbuzlarını doğrular. Veri kullanım iznini ve saklama süresini planı oluştururken, sürdürürken ve projeye aktarırken yeniden kontrol eder. Yalnızca katalog meta verisi, bir öneriyi araştırmaya almak için yeterli değildir. [Veri biçimi ve kullanım izinleri](DATA-FORMAT.md)

## Planı oluşturun ve eleştiriyi tamamlayın

Aşağıdaki iki adımda resmi Claude CLI kullanılır. Adı ve uygulama kimliğini kendi projenize göre seçin. Örnek, plan oluşturulduktan sonra durur. Bu aşamada doğrulanan plan kaynakları çalışma alanında saklanır.

```bash
python3 -m pusula plan-app --workspace "$ALAN" \
  --research-run "$ARASTIRMA" --opportunity "$ONERI" \
  --name ShiftPresets --bundle-id com.example.shiftpresets \
  --minimum-ios 17.0 --pause-after-plan --json
printf 'Planlama çıktısındaki workflow_id: '
read -r PLAN_AKISI
python3 -m pusula resume --workspace "$ALAN" --workflow-id "$PLAN_AKISI" --json
```

| Kimlik | Nereden alınır? | Hangi komutta kullanılır? |
| --- | --- | --- |
| Araştırmanın `workflow_id` değeri | `research` | `ideas --research-run` ve `plan-app --research-run` |
| Önerinin kimliği | `ideas` | `plan-app --opportunity` |
| Planlamanın `workflow_id` değeri | `plan-app` | `resume --workflow-id` |
| Kabul edilmiş `plan_id` | `planned` çıktısı | `create-app --plan-id` |
| Kayıtlı `project_id` | Yapılandırılmış proje kaydı | `verify --project-id` ve `build --project-id` |

Tek adımda tamamlamak için `--pause-after-plan` seçeneğini çıkarabilirsiniz. Planlama, seçilen öneriyi, uygulama ayarlarını ve model/faturalandırma seçeneklerini sabitler. Eksiksiz bir eleştiri `rejected` veya `needs_more_data` kararı verdiyse sonuç `blocked` olur. Eleştiri kayıtta korunur ve proje oluşturacak bir `plan_id` verilmez. Çevrimdışı örneği bu adımlarla elle izlemek isterseniz örnek araştırma kimliğini kullanın, `ideas` komutuna `--allow-synthetic`, `plan-app` komutuna `--engine demo --allow-synthetic` ekleyin. Canlı Claude için kimlik doğrulama ve açık API faturalandırma seçenekleri ana kılavuzda açıklanır. [Gerçek pazar araştırması](../README.md#gerçek-pazar-araştırması)

## Xcode projesini üretin

Çıktı için çalışma alanı dışında, henüz var olmayan bir dizin seçin. Alakasız mevcut dizinler ve kullanıcı değişiklikleri korunur. Aynı planla tamamlanmış temiz bir oluşturmayı aynı yolda tekrar çağırabilirsiniz.

```bash
printf 'Kabul edilen plan_id: '
read -r PLAN
PROJE="$(mktemp -d)/ShiftPresets"
python3 -m pusula create-app --workspace "$ALAN" --plan-id "$PLAN" --output "$PROJE" --json
python3 -m pusula check-app --workspace "$ALAN" --project "$PROJE" --json
```

| Dosya | İşlevi |
| --- | --- |
| `Pusula.json` | Planı, kökenini ve zorunlu kuralları içerir. |
| `CLAUDE.md`, `spec.json`, `verification.json` | Sözleşmeden türetilen proje talimatları, gereksinimler ve doğrulama ayarlarıdır. |
| `Sources/AppCore.swift` | Seçilen ürünün iş davranışını içerir. |
| `Tests/ProductAcceptanceTests.swift` | Gereksinimlere eşlenen davranışları XCTest ile sınar. |
| `UITests/LayoutTests.swift` | Ana içeriğin normal ve büyük erişilebilirlik yazı boyutlarında ekrana sığmasını sınar. |
| `*.xcodeproj`, `Acceptance.xctestplan` | Uygulama ve test hedeflerini, paylaşılan şemayı ve test planını bağlar. |

Başlangıç ekranı başlığı ve ürün amacını gösterir; kullanıcıya özel ekranlar geliştirme aşamasında tamamlanır. Küçük `Sources/<UygulamaAdı>App.swift` giriş dosyası, erişilebilirlik yazı boyutu test düzeneğiyle birlikte sabittir. `ContentView.swift`, `AppCore.swift` ve ek kaynak dosyaları değiştirilebilir. Yaşam döngüsü girişini, harici paketleri veya şablonun sabit Xcode yapı ayarlarını değiştirmek için şablonun denetlenen biçimde genişletilmesi gerekir.

## Mac üzerinde simülatörleri seçin ve doğrulayın

Xcode bulunan Mac üzerinde kurulu simülatörleri listeleyin. En az iki farklı iPhone adı ve iki farklı sayısal iOS sürümü seçin. Sürümler projenin asgari iOS sürümünü karşılamalıdır. Örneğin 17.0 tabanlı bir projede iOS 16.4 kullanılamaz. Aşağıdaki sorulara, Mac’inizdeki gerçek ad ve sürümlerle `platform=iOS Simulator,name=…,OS=…` biçiminde tam hedef dizgilerini girin.

```bash
python3 -m pusula doctor --require-xcode --json
xcrun simctl list devices available
printf 'Birinci iPhone hedefi: '
read -r HEDEF_1
printf 'İkinci iPhone hedefi: '
read -r HEDEF_2
python3 -m pusula configure-app --workspace "$ALAN" --project "$PROJE" \
  --destination "$HEDEF_1" --destination "$HEDEF_2" --json
```

`configure-app` temiz, üretilmiş projedeki hedefleri günceller, yeni başlangıç sürümünü Git’e kaydeder ve `project_id` verir. Hedeflerinizi baştan biliyorsanız aynı `--destination` seçeneklerini `plan-app` veya `create-app` komutunda da verebilirsiniz.

Oluşturma ya da yapılandırma kesilirse aynı komutu aynı parametrelerle tekrar çalıştırın. Pusula tamamlanmış dosyaları yeniden yazmadan veya kullanıcı değişikliklerini ezmeden kayıtlı işlemi tamamlar. Yapılandırma sırasında bir kaynak dosyasını ayrıca değiştirdiyseniz bu değişikliği koruyup çözmeden devam etmez. `create-app` sonrasındaki yapılandırma veya geliştirme yeni bir başlangıç sürümü oluşturduğunda, ilk oluşturmayı tekrarlamak yerine mevcut projeyi kullanın.

```bash
printf 'Kaydedilen project_id: '
read -r KAYIT
python3 -m pusula verify --workspace "$ALAN" --project-id "$KAYIT" --json
python3 -m pusula build --workspace "$ALAN" --project-id "$KAYIT" --json
```

`verify`, seçilen simülatörlerdeki testleri aday çalışma kopyasında çalıştırır. Her hedefte beklenen test kimlikleri, başarısızlık ve atlama sayıları doğrulama sonucunda yer alır. `build`, Claude ile ayrı aday kopyayı geliştirir ve kabul denetimlerini çalıştırır. Kaynak projedeki başlangıç commit’i, talimatlar, test planı ve kabul testleri kayda bağlı kalır. Değişiklikleri, çıktıdaki aday dizininde `git diff` ile inceleyebilirsiniz.
