# Araştırma ve hata giderme

Komutları Pusula kaynak dizininden çalıştırın. Uygulama kataloğunu `collect` ile alın. Yorum ve sayısal pazar verilerini sağlayıcınızın izin verdiği biçimde hazırlayıp `import-data` ile ekleyin. Araştırma, seçilen güncel veri kümesini kullanır. Birden fazla kaynağı birlikte analiz etmek için gözlemleri tek veri kümesinde, her kaydın kendi kaynak adresi ve kimliğiyle birleştirin. [Veri biçimi](DATA-FORMAT.md)

## Araştırma adımları

1. **Ön kontrol.** Kaynak adreslerini, alanları, tarihleri, kullanım iznini ve parti boyutunu denetleyin. Çıktıdaki mevcut ve eksik veri türlerine, zaman aralığına ve ilk çağrı sayısına bakın. Gözlem ve kaynak adı sayısı kapsama ilişkin bilgi verir. Temsil gücü insan incelemesi gerektirir.
2. **Parti analizi.** Her Claude çağrısı bir parti, görev kimliği, araştırma kuralları ve varsa önceki denemenin kısa doğrulama geri bildirimini alır. Analiz, iddiaları kaynak kimliklerine bağlar ve karşı kanıt ile belirsizlikleri kaydeder.
3. **Bağımsız eleştiri.** Ayrı bir Claude çağrısı, analizi aynı özgün gözlemlerle karşılaştırır. Sonuç, olumlu ya da olumsuz hükmüyle kaydedilir. Kesilen akış, geçerli ilk analizi yerel SQLite ve kabul dosyalarından tekrar kullanır.
4. **Rapor ve seçim.** HTML, Markdown ve JSON raporunda eleştirisi tamamlanan parti sayısını, kanıt kapsamını ve kaynak bağlantılarını inceleyin. `ideas` yalnız özgün görev ve eleştiri kayıtları geçerli olan akışı kullanır. Katalog verisi uygulamaları tanımlar. Talep veya fırsat değerlendirmesi için yetkili yorum, organik sıra veya başka uygun pazar ölçümleri ekleyin.

```bash
python3 -m pusula doctor --require-claude --json
python3 -m pusula research --workspace .pusula-us --preflight --json
python3 -m pusula research --workspace .pusula-us
python3 -m pusula report --workspace .pusula-us --open
```

İçe aktarmadan dosya denetlemek için `research --preflight --dataset /mutlak/yol/veri.json` kullanın. Ön kontrol model çağrısı yapmaz. Canlı çalışmada her parti için önce bir analiz, ardından bir eleştiri çağrısı planlanır. Hata durumunda yapılan ek denemeler çağrı sayısını artırabilir.

## Bağlam yönetimi

Yeni bir araştırmada bir kanıt partisi en fazla 60 gözlem ve varsayılan olarak 60.000 UTF-8 bayt içerir. `--batch-bytes` için 4.096–60.000 aralığından bir değer seçebilirsiniz. Bir gözlem bütün olarak partiye girer. Tek başına sığmazsa ön kontrol gözlem sırasını, kimliğini ve gereken boyutu gösterir. Kaynak kaydını düzenleme hakkınız varsa daha dar bir dışa aktarım hazırlayın ve kaynak bağlantısını koruyun.

Eleştirinin okuyacağı analiz 40.000 UTF-8 baytla, araştırma isteminin tamamı 128.000 UTF-8 baytla sınırlıdır. Bunlar Pusula’nın yerel boyut sınırlarıdır. Claude’un model bağlamı, araç çıktıları ve belirteç kullanımı ayrıca değişebilir. Görevler Pusula’nın yerel kayıtlarından beslenen ayrı çağrılar kullanır. Eski araştırma kayıtları kilitlendikleri parti düzeniyle devam eder.

## Hata alındığında

```bash
python3 -m pusula diagnose --workspace .pusula-us
python3 -m pusula diagnose --workspace .pusula-us --task GOREV_KIMLIGI --json
```

| Durum | Yapılacak işlem |
| --- | --- |
| `research_preflight` | `error` alanındaki veri yolu, gözlem veya limit bilgisini düzeltip `--preflight` çalıştırın. Parti sayısı sınırı için `--max-batches` değerini gözden geçirin. |
| `context_limit` | İlgili denemenin `context.json` dosyasından parti ve istem boyutunu kontrol edin. Daha küçük bir `--batch-bytes` değeriyle ön kontrol ve yeni araştırma çalıştırın. |
| `authentication`, `configuration`, `executable` | `doctor --require-claude --json` ve `claude auth status` ile kurulum ve oturumu kontrol edin. CLI yolu veya model gibi sabit ayarlar değişecekse yeni bir akış başlatın. |
| `validation` | `gates.json` içindeki başarısız kuralı okuyun. Test sorunu varsa `verification/receipt.json` içindeki test kimliklerini ve yürütme tanılarını inceleyin. |
| `negative_review` | Eleştirinin gerekçelerini raporda okuyun. Veri eksiğini giderip yeni araştırma çalıştırın. |
| Kesinti veya giderilmiş geçici hata | Kuyruktaki göreve `resume` ile devam edin. Engelli görev için çıktı `retry` gösteriyorsa önce onu, ardından gösterilen `resume` komutunu çalıştırın. Bir görev en fazla üç deneme kullanır. |

```bash
python3 -m pusula research --workspace .pusula-us --batch-bytes 20000 --max-batches 24 --preflight
python3 -m pusula research --workspace .pusula-us --batch-bytes 20000 --max-batches 24 --fresh
```

`diagnose` deneme dosyalarının yollarını gösterir. `runtime.json` süreç çıkışını ve hata türünü, `context.json` yerel istem boyutunu, `gates.json` denetim sonuçlarını kaydeder. Bazı dosyalar ancak ilgili aşama başladıysa oluşur. Destek için aşama, görev kimliği, hata türü ve gerekiyorsa kişisel bilgilerden arındırılmış bir hata satırı yeterlidir. Ham günlükleri ve çalışma alanını yerelde tutun.

## Paylaşılabilir günlük

Gerçek bir `research` çalışması ön kontrol, analiz, eleştiri ve rapor aşamalarını kaydeder. Bir aşama engellenirse veya deneme sonradan başarılı olsa bile, önceki denemelerin durumları günlüğe girer. Ön kontrolde görev açılmadan duran çalışmalarda hata kodu görünür. Kesilen işte henüz başlamayan aşamalar `pending` olarak listelenir. `research --preflight` yerelde yazmadan çalıştığı için kendi komut çıktısını verir.

```bash
python3 -m pusula diagnose --workspace .pusula-us --share > pusula-destek.json
```

Varsayılan çıktı son araştırma çalışmasını seçer ve görev kimliklerini, veri türü eksiklerini, analiz kararını, eleştiri hükmünü, deneme durumlarını, ölçülen istem boyutunu ve başarısız kural kodlarını gösterir. `--workflow-id AKIS_KIMLIGI` ile önceki bir çalışmayı seçebilirsiniz. Birden fazla çalışma alanınız varsa araştırmayı çalıştırdığınız dizini `--workspace` ile verin.

İnceleme için modelin belirttiği belirsizlikleri, önerdiği sonraki doğrulamaları veya eleştiri açıklamalarını da ekleyebilirsiniz. Bu seçenek yerel hata metinlerini de ekler. Dosyayı paylaşmadan önce kişisel bilgileri, gizli değerleri ve paylaşma izniniz olmayan kaynak alıntılarını çıkarın.

```bash
python3 -m pusula diagnose --workspace .pusula-us --share --include-notes > pusula-destek-notlu.json
```

Kaynak kayıtları, istem metinleri, ham Claude günlükleri ve yerel dosya yolları varsayılan dışa aktarımın dışında kalır. Özet oluşturulduğunda araştırma veya Claude tekrar çalışmaz.
