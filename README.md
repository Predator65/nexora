# Nexora

**Linux masaüstü için dinamik etkinlik adası.**

![Kompakt dinamik çentik](docs/notch.png)

![Nexora arayüzü](docs/preview.png)

![Yüzen uygulama çubuğu](docs/dock.png)

![Optik cam kırılması testi](docs/lens.png)

![Nexora konsolu](docs/console.png)

![Hızlı kontrol paneli](docs/quick.png)

![Wi-Fi ağ paneli](docs/wifi.png)

![Görünüm ayarları](docs/settings.png)

Nexora, medya oynatıcılarını ve odak zamanlayıcısını ekranın üst veya alt kenarında bulunan tek bir kompakt kapsülde birleştirir.

## Özellikler

- Dock üzerinde ayrı animasyonlu Wi-Fi, ses ve saat kısayolları. Otomatik gizlemede imleç geçiş bölgesi ve optik lensin geçiş sonunda yeniden hizalanması.

- Animasyonlu Wi-Fi ağ ekranı, mikrofon sessize alma, gerçek medya ilerlemesi ve şarj durumu.

- Koyu, ekran kenarına birleşen dinamik çentik; açılma ve kapanmada şekil geçişleri, hızlı kontrol kartlarında etkin durum animasyonları.

- Akıllı otomatik gizleme: etkin pencere dock alanıyla çakıştığında dock gizlenir, ekranın alt kenarına imleç getirildiğinde tekrar görünür. Tam ekran uygulamalarda görünmez.

- Uygulama sağ tık menüsü, açık pencereler, favori yönetimi, favori sırasını sürükleyerek değiştirme.
- Dosya araması (`dosya: ad`), klavye gezinimi, desteklenen donanımlarda Bluetooth ve parlaklık kontrolü.
- Canlı görünüm ayarları: simge boyutu, büyütme, optik kırılma ve animasyon tercihleri; dört hazır profil, JSON içe/dışa aktarımı.

- Hızlı uygulama arama, basit hesap makinesi, takvim ve rahatsız etmeyin kontrolü.

- GNOME üzerinde dock ve durum kapsülünde canlı optik kırılma: pencere ve masaüstü katmanlarını örnekleyen GLSL lens, renk ayrışması ve kenar ışığı.

- Saat, ağ ve ses durumunu aynı optik cam dock yüzeyinde gösteren birleşik durum bölümü.
- Yalnızca uygulamaları gösteren dock; uygulama durumları değişirken var olan simgeler yeniden oluşturulmaz.

- Daha saydam, ayrı compositor cam katmanı ve komşu simge büyümesi, tıklama sıçraması ve yumuşak dock geçişleri.
- Cam hızlı kontrol paneli: ses, Wi-Fi, görünüm ve ekran/Bluetooth ayarlarına erişim.

- Yüzen, ortalanmış uygulama çubuğu, sistem simgeleri, favoriler, çalışan uygulama noktaları ve simge büyüme animasyonu.
- Ada dışında tıkladığında otomatik daralma (X11 XInput2; Wayland ortamında odak kaybı).
- Ekranın kenarına birleşen çentik formu, yarı saydam cam katmanları ve yumuşak geçişler.
- Ada içinde Bash komutları çalıştıran, çıktı gösteren ve çalışma dizini seçilebilen konsol.
- MPRIS uyumlu medya oynatıcılarında parça ve sanatçı bilgisi, oynatma kontrolleri.
- Birden fazla etkinliğin aynı anda gösterilmesi.
- 5–60 dakika odak ön ayarları, ilerleme çubuğu ve süre sonu bildirimi.
- Pil seviyesi, sistem tepsisi, kalıcı konum ve azaltılmış hareket ayarı.
- GNOME 43–44 paneli ve Dash to Panel üzerinde yerel görev çubuğu düğmesi, bulanık cam menü ve isteğe bağlı cam panel teması.
- Terminalden kontrol ve tek çalışan örnek.
- Olay odaklı medya güncellemeleri, sürekli çizim döngüsü yok.

## Pardus kurulumu

```sh
sudo apt install ./nexora_0.9.1_all.deb
nexora
```

Kaynak koddan çalıştırmak için:

```sh
sudo apt install python3-pyqt6 python3-gi gir1.2-glib-2.0 libnotify-bin
python3 nexora.py
```

## Görev çubuğu entegrasyonu

GNOME 43 veya 44 üzerinde `.deb` paketini kurduktan sonra oturumu kapatıp tekrar aç. Ardından eklentiyi etkinleştir:

```sh
gnome-extensions enable nexora@predator65.github.io
```

Yüzen uygulama çubuğu, GNOME favorilerini ve çalışan uygulamaları gösterir. Panel menüsündeki Yüzen uygulama çubuğu anahtarıyla dock açılıp kapatılabilir. Nexora dock açıkken GNOME paneli, Dash to Panel ve Dash to Dock tamamen gizlenir ve ekran kenarındaki ayrılmış alan bırakılır. Yalnızca Nexora dock görünür. Dock içindeki saat bölümüne sağ tıklayıp sistem çubuğunu geri getirme seçeneği seçildiğinde sistem paneli eski konumuyla geri gelir; Nexora panel düğmesinden dock tekrar açılabilir.

Panelin sağındaki Nexora düğmesinden adayı, konsolu ve odak zamanlayıcısını yönetebilirsin. Cam görev çubuğu anahtarı, Dash to Panel kullanıyorsan onun renk, gradyan ve saydamlık seçeneklerine de uygulanır. Kapatıldığında önceki değerler geri yüklenir. GNOME'un hareket azaltma tercihi menü animasyonunu da etkiler. Qt adası yarı saydam çizilir, GNOME panel menüsü yerel compositor bulanıklığı kullanır.

## Terminal komutları

```sh
nexora show --edge top
nexora open
nexora toggle
nexora console
nexora quick
nexora wifi
nexora search
nexora calendar
nexora settings
nexora timer --minutes 25
nexora status
nexora stop
nexora quit
```

Kapsüle tıklayarak genişlet; sağ tıklayarak veya Ayarlar düğmesiyle konumu ve odak süresini değiştir.

Konsol, etkileşimsiz Bash komutlarını çalıştırır. `cd` ile dizin değiştirebilir, `clear` ile çıktıyı temizleyebilirsin. Tam ekran TUI ve etkileşimli terminal programları için sistem terminalini kullan. Cam görünümü yarı saydam gradyan ve ışık katmanlarından oluşur. Arka plan bulanıklığı masaüstü ortamına bağlıdır.

## Paket oluşturma

```sh
./packaging/build-deb.sh
```

Paket `dist/` klasörüne yazılır.

## Uyumluluk

Pardus 23.3 (GNOME, X11, Qt 6.4) üzerinde doğrulandı. XFCE/KDE ve Wayland için konumlandırma davranışı masaüstü ortamına bağlıdır ve gerçek ortam testleri beklemektedir. Linux dışındaki platformlar şu anda hedeflenmiyor.

## Lisans

GPL-3.0-or-later.
