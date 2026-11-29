# Araştırma verisi JSON biçimi

Pusula v0.1 ABD iPhone pazarında İngilizce verilerle çalışır. Aynı JSON biçimini katalog toplama, yerel içe aktarma, analiz ve trendler kullanır. Dosya UTF-8 kodlu olmalı. Bir veri kümesi 1–5000 gözlem içerir. Her gözlemin `id` değeri veri kümesinde benzersiz olmalı. JSON sayıları sonlu olmalı.

## Üst düzey alanlar

| Alan | Değer |
| --- | --- |
| `schema_version` | `1` |
| `market` | `"US"` |
| `language` | `"en-US"` |
| `device` | `"iphone"` |
| `synthetic` | Uydurma örnekler için `true`, gerçek kaynak verisi için `false` |
| `ai_allowed` | Veri kümesinin yapay zekâya aktarımına izin varsa `true`, yerel kullanım için `false` |
| `rights_basis` | Veriyi elde etme, kaydetme ve izin verilmişse yapay zekâyla işleme dayanağını anlatan metin |
| `observations` | Gözlem nesneleri dizisi |

Üst düzeyde tam olarak bu alanları kullanın. `ai_allowed` ve `rights_basis` zorunludur. Yapay zekâya aktarım iznini veri lisansına ve geçerli kullanım koşullarına göre verin. `collect` varsayılan olarak yerel kayıt alır. `--allow-ai` katalog veri kümesinde bu izni açıklar.

## Gözlem alanları

| Alan | Kullanım |
| --- | --- |
| `id` | Kaynaktaki bu gözlemi tanımlayan benzersiz metin |
| `app_id`, `app_name` | Aynı uygulamaya ait kayıtları bağlamak için kararlı uygulama kimliği ve görünen ad |
| `metric`, `unit`, `evidence_type`, `value` | Aşağıdaki tabloda verilen ölçüm ve kanıt alanları |
| `source_name`, `source_url` | Kaynak adı ve kullanıcı bilgisi içermeyen geçerli HTTPS bağlantısı |
| `observed_at` | Kaydın alındığı, zaman dilimi içeren ISO 8601 zaman damgası |
| `effective_date` | Ölçümün ait olduğu `YYYY-MM-DD` tarihi |
| `keyword` | `keyword_rank` için zorunlu arama terimi. Diğer metrikler için isteğe bağlı |
| `ai_allowed` | İsteğe bağlı satır düzeyi değer. `false` bu kaydın yapay zekâyla işlenmesini engeller |
| `retention_until` | İsteğe bağlı son saklama günü, `YYYY-MM-DD` |

`observed_at` gelecekte olamaz. `effective_date`, gözlemin takvim gününü veya bugünü geçemez. Satırda ayrıca `market`, `language` ve `device` alanları kullanılabilir. Verilirlerse üst düzey kapsamla aynı olmalı.

`research` üst düzeyde `ai_allowed: true` ister ve yapay zekâ izni kapalı ya da saklama süresi geçmiş bir satır içeren kümeyi reddeder. `retention_until` dahil olunan son UTC günüdür. Saklama süresi kontrolü araştırma sırasında yapılır. Süresi dolan veri, rapor ve günlükleri yerel saklama politikanıza göre siz temizlersiniz.

## Ölçüm ve kanıt türleri

| `metric` | `evidence_type` | `unit` | `value` |
| --- | --- | --- | --- |
| `catalog` | `observed` | Örneğin `metadata` | Katalog meta verisi nesnesi |
| `review` | `observed` | Örneğin `text` | Kaydedilen yorum metni |
| `keyword_rank` | `observed` | `position` | Gerçek sıra ölçümü, pozitif tam sayı. `keyword` zorunlu |
| `popularity` | `published_index` | `index` | Kaynağın yayımladığı 0–100 arası endeks |
| `downloads` | `estimated` | `count` | Sıfır veya üzeri indirme tahmini |
| `revenue` | `estimated` | `USD` | Sıfır veya üzeri ABD doları cinsinden gelir tahmini |

Sentetik veri kümesinde her satır `evidence_type: "synthetic"` kullanır. Demo, sıradan rapordan ayırt edilebilmesi için veri ve çıktı üzerinde sentetik etiketini taşır. `research` komutunda sentetik veriyi kullanmak için açıkça `--allow-synthetic` gerekir. Model çağrısı olmadan çalışmak için ayrıca `--engine demo` seçin. Demo motoru gerçek veri kümesini kabul etmez.

Apple katalog sonuçlarında görülen konum organik arama sırası ölçümü olarak kullanılamaz. Yorumdaki gözlem, bir metnin bir kaynakta yayımlanmış olmasıdır. Yorum, kullanıcının iddiasının doğru olduğunu, görüşün yaygınlığını veya talebin büyüklüğünü tek başına kanıtlamaz. Popülerlik için kaynağın endeksini, indirme ve gelir için kaynağın tahmin niteliğini raporda koruyun.

## Çalıştırılabilir sentetik örnek

Aşağıdaki örneği `ornek-veri.json` olarak kaydedin. `example.com` bağlantısı uydurma verinin yer tutucusudur.

```json
{
  "schema_version": 1,
  "market": "US",
  "language": "en-US",
  "device": "iphone",
  "synthetic": true,
  "ai_allowed": true,
  "rights_basis": "Original fictional dataset for an offline Pusula example.",
  "observations": [
    {
      "id": "fictional-timer-rank-2024-02-01",
      "app_id": "fictional-sample-timer",
      "app_name": "Fictional Sample Timer",
      "metric": "keyword_rank",
      "keyword": "shift timer",
      "unit": "position",
      "value": 12,
      "evidence_type": "synthetic",
      "source_name": "Fictional Pusula example",
      "source_url": "https://example.com/pusula-demo/shift-timer",
      "observed_at": "2024-02-01T15:00:00Z",
      "effective_date": "2024-02-01"
    }
  ]
}
```

```bash
python3 -m pusula import-data --workspace .pusula-import-demo ornek-veri.json
python3 -m pusula research --workspace .pusula-import-demo --engine demo --allow-synthetic
python3 -m pusula trends --workspace .pusula-import-demo --mode demo --window 7
```

Bu örneğin araştırma raporu, demo motorunun bilinen örnek yorumlarıyla eşleşmediği için `needs_more_data` döndürür. Tek eski sayısal gözlemle trend sonucu `insufficient_history` olur.

## Trend geçmişi

`trends` UTC bugünüyle biten 7 veya 30 günlük pencereyi ondan önceki eşit uzunluktaki pencereyle karşılaştırır. Her kaynaktan uygulama, anahtar kelime, metrik ve kapsam başına bir seri oluşur. Aynı seride birden fazla günlük kayıt varsa en yeni gözlem kullanılır. Kaynak adı ve bağlantısını günler arasında tutarlı kullanın. Seri için iki pencerenin her gününde ölçüm bulunduğunda medyan, sıra ölçümleri için ayrıca ilk 10 payı hesaplanır. Eksik pencereler `insufficient_history` döndürür. `--mode live` gerçek, `--mode demo` sentetik veri kümelerini kullanır. Katalog ve yorum satırları sayısal trend serisi oluşturmaz.
