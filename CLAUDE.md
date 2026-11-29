# Pusula Workbench ve Claude Code

Depo kökünden `python3 -m pusula` kullan. `python3 -m pusula demo --workspace .pusula-demo` çevrimdışı araştırma örneğini ve dört gerçek Python testini çalıştırır. `python3 -m unittest discover -v` Pusula’nın kendi test paketini çalıştırır. [README](README.md) · [Proje kuralları](AGENTS.md)

Pusula aracılığıyla geliştirme için önce kaynak proje dışında şartname ve doğrulama dosyaları hazırla. Temiz, commit’lenmiş kaynak projeyi `project-init` ile kaydet. Canlı Claude uyumluluğu için `python3 -m pusula doctor --require-claude --json` kullan. Olağan Claude Code oturum açma akışı ve varsayılan abonelik modu geçerlidir. Her `collect` veya `research` çağrısında kullanıcının kaynak veri izinlerini koru.

Aday çalışma dizininde sana verilen dosya araçlarıyla şartnameyi uygula. Kayıt sırasında sabitlenmiş kabul dosyalarını koru. Yeni test eklemen gerekiyorsa ayrı dosya ekle. Görev çıktısını istenen JSON biçiminde ve gerçek görev kimliğiyle döndür. Test çalıştırma ve kabul kararını Pusula denetleyicisine bırak. İnsan incelemesi aday diff’ini, manuel kontrolleri ve yayın kararını kapsar.
