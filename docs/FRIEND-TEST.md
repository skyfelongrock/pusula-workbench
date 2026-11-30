# Arkadaş testi

Depoyu Python 3.11 veya üstü ve Git bulunan bir POSIX ortamında klonla. Tam demo Linux’ta doğrulandı. macOS doğrulaması bekliyor. Dört birim testini içeren tam demo Windows’ta desteklenmiyor. Kaynak dosyaları indirildikten sonra ilk dört adım çevrimdışıdır ve `pip` kurulumu gerektirmez.

```bash
git clone https://github.com/skyfelongrock/pusula-workbench.git
cd pusula-workbench
```

ZIP paketini aldıysan klonlama yerine arşivi açıp içindeki `pusula-workbench` klasörüne geçebilirsin.

## 1. Tam demoyu çalıştır

```bash
python3 --version
git --version
python3 -m pusula --version
python3 -m pusula doctor --json
python3 -m pusula demo --workspace .pusula-demo
```

- [ ] `doctor` çıktısında `demo_ready` değeri `true`.
- [ ] Demo çıktısında `Durum: ready_for_review` ve `Testler: passed — 4 çalıştırıldı` var.
- [ ] `candidate` yolu `.pusula-demo/candidates/` altında.
- [ ] `.pusula-demo/reports/report.html` açılıyor. Üstte `SYNTHETIC DATA` ve `Offline demo sample outputs` görünüyor. `Independent critique` bölümü ve tıklanabilir kanıt kimlikleri var.

```bash
python3 -m pusula report --workspace .pusula-demo --open
python3 -m pusula status --workspace .pusula-demo --json
find .pusula-demo/attempts -name receipt.json -print
```

Markdown ve JSON sürümleri de `.pusula-demo/reports/` altında. `receipt.json` açıldığında `tests_run` değeri `4`, `failed` ve `skipped` alanları boş görünmeli. Makbuzun `evidence_dir` alanında `unit.json`, `unittest.stdout` ve `unittest.stderr` bulunur. Test çıktıları sessiz olduğunda `stdout` ve `stderr` boş olabilir. Test kimliklerini `receipt.json` veya `unit.json` içinde görebilirsin.

## 2. Duraklat ve devam et

Önceki denemeden kayıt kalmışsa `.pusula-pause` için yeni bir çalışma alanı adı seç ve aşağıdaki komutlarda aynı adı kullan.

```bash
python3 -m pusula demo --workspace .pusula-pause --pause-after-analysis
python3 -m pusula status --workspace .pusula-pause
python3 -m pusula resume --workspace .pusula-pause
python3 -m pusula status --workspace .pusula-pause
python3 -m pusula events --workspace .pusula-pause --json
```

- [ ] İlk komut `paused` döndürüyor. İlk durum çıktısında bir `analysis` görevi `accepted` ve `deneme=1`.
- [ ] Devam edince aynı analiz kimliği ve deneme sayısı korunuyor. Ayrı bir `review` görevi `accepted` oluyor ve rapor yolu yazılıyor.
- [ ] Olay çıktısında analiz ve eleştiri kayıtları ayrı görev kimlikleriyle görünüyor. Durumu SQLite dosyası `.pusula-pause/state.sqlite3` saklıyor.

Bu adım araştırmanın devam edebildiğini sınar. Aynı alanda dört birim testini de yürütmek istersen `python3 -m pusula demo --workspace .pusula-pause` çalıştır.

## 3. Eksik trend geçmişini kontrol et

```bash
python3 -m pusula trends --workspace .pusula-demo --mode demo --window 7
python3 -m pusula trends --workspace .pusula-demo --mode demo --window 30
```

- [ ] Her iki komut `insufficient_history` gösteriyor. Demodaki uydurma yorumlar trend hesabına girecek günlük sayısal ölçümler içermiyor.

## 4. Sentetik araştırmadan Xcode projesi oluştur

Aşağıdaki deneme için yeni bir üst dizin aç. Araştırma kayıtları ve üretilen uygulama iki ayrı dizine yazılır.

```bash
DENEME=$(mktemp -d)
ALAN="$DENEME/durum"
PROJE="$DENEME/ShiftPresets"

python3 -m pusula demo-app --workspace "$ALAN" --output "$PROJE" --json
python3 -m pusula check-app --workspace "$ALAN" --project "$PROJE" --json
git -C "$PROJE" status --short
```

- [ ] Demo, kurgusal vardiya zamanlayıcısı örneği için `configuration_required` döndürüyor. Simülatör hedefleri boş.
- [ ] `ShiftPresets.xcodeproj`, `Pusula.json`, `CLAUDE.md` ve `Acceptance.xctestplan` oluştu. Git durum çıktısı boş.
- [ ] `Sources/AppCore.swift` adlandırılmış zamanlayıcı gruplarını kaydediyor ve yeni vardiya başlangıcına uyguluyor. `Tests/ProductAcceptanceTests.swift` içindeki testlerden biri başlangıcı gece yarısından sonraya taşıyor.
- [ ] `check-app` yapısal denetimleri tamamlıyor ve `execution_verified` değeri `false`. Bu demoda Xcode çalıştırılmadı.
- [ ] Aynı `demo-app` komutunu aynı temiz proje yoluyla yeniden çalıştırınca başlangıç commit’i korunuyor. İki çalıştırmadan sonra `git -C "$PROJE" log -1 --oneline` çıktıları aynı.

Bir öneriyi elle seçip planlama ve eleştiriyi ayrı ayrı görmek için [uygulama iş akışına](APP-WORKFLOW.md) geç. Mac’te kurulu iki simülatörle kayıt ve doğrulama adımları da orada.

## 5. İsteğe bağlı macOS ve Claude uyumluluk kontrolü

```bash
python3 -m pusula doctor --require-claude --json
python3 -m pusula doctor --require-xcode --json
```

Claude veya Xcode kurulu değilse ilgili komut çıkış kodu `2` döndürür. `required_flags_missing` Claude sürümünde aranan eksik seçenekleri gösterir. `doctor` model isteği veya simülatör testi başlatmadan çalışır. Canlı akışı özellikle denemek istiyorsan [README’deki komutları](../README.md#gerçek-pazar-araştırması) kullan. Katalog verisini Claude’a aktarmayı seçtiğinde `--allow-ai` ekle ve `.pusula-us` çalışma alanını kullan.

Bir adım aksarsa `python3 -m pusula diagnose --workspace .pusula-us` çalıştır. Kendi denemende kullandığın çalışma alanını ver. Görev kimliğini biliyorsan `--task` ile tek görevi açabilirsin. Görev oluşmadan duran araştırmalar için komutu `--preflight` ile yeniden çalıştır. [Hata giderme adımları](RESEARCH-RECOVERY.md)
