# Pusula Workbench geliştirme kuralları

- Çalışma zamanında Python 3.11 ve üstü ile standart kütüphaneyi kullan. CLI’ın tam kaynak deposundan kurulum yapmadan çalışmasını koru.
- Sentetik demo kaynağını, modellerin protokol fikstürlerini ve gerçek kaynakları açıkça etiketle. Çevrimdışı test ve demo için ağ, Claude hesabı, API anahtarı ve Xcode gereksinimi ekleme.
- Kabul kararını denetleyicide tut. Zorunlu kuralları, sabit test kimliklerini ve kaynak commit’i, içerik, şartname, doğrulama ayarları ve artefaktlar arasındaki bağları koru. Sabit kabul dosyalarında değişiklik için yetkili yeniden kayıt gerekir.
- Claude çağrılarında resmi CLI, mevcut izin sınırları ve açık faturalandırma seçimini koru. İş verisi, kimlik bilgileri, ham oturum günlükleri ve yerel çalışma alanları Git deposunun dışında kalır.
- Doğrulama için `python3 -m unittest discover -v` ve `python3 -m pusula demo --workspace .pusula-demo` kullan. Canlı Claude, Xcode veya Apple davranışına ilişkin ifadeleri gerçekten çalıştırılan kontrollerle sınırla.

[Şartname](docs/SPEC.md) · [Mimari](docs/ARCHITECTURE.md) · [Arkadaş testi](docs/FRIEND-TEST.md)
