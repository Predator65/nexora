# Nexora

**Linux masaüstü için dinamik etkinlik adası.**

![Nexora arayüzü](docs/preview.png)

Nexora, medya oynatıcılarını ve odak zamanlayıcısını ekranın üst veya alt kenarında bulunan tek bir kompakt kapsülde birleştirir.

## Özellikler

- MPRIS uyumlu medya oynatıcılarında parça ve sanatçı bilgisi, oynatma kontrolleri.
- Birden fazla etkinliğin aynı anda gösterilmesi.
- 5–60 dakika odak ön ayarları, ilerleme çubuğu ve süre sonu bildirimi.
- Pil seviyesi, sistem tepsisi, kalıcı konum ve azaltılmış hareket ayarı.
- Terminalden kontrol ve tek çalışan örnek.
- Olay odaklı medya güncellemeleri, sürekli çizim döngüsü yok.

## Pardus kurulumu

```sh
sudo apt install ./nexora_0.1.0_all.deb
nexora
```

Kaynak koddan çalıştırmak için:

```sh
sudo apt install python3-pyqt6 libnotify-bin
python3 nexora.py
```

## Terminal komutları

```sh
nexora show --edge top
nexora toggle
nexora timer --minutes 25
nexora status
nexora stop
nexora quit
```

Kapsüle tıklayarak genişlet; sağ tıklayarak veya Ayarlar düğmesiyle konumu ve odak süresini değiştir.

## Paket oluşturma

```sh
./packaging/build-deb.sh
```

Paket `dist/` klasörüne yazılır.

## Uyumluluk

Pardus 23.3 (GNOME, X11, Qt 6.4) üzerinde doğrulandı. XFCE/KDE ve Wayland için konumlandırma davranışı masaüstü ortamına bağlıdır ve gerçek ortam testleri beklemektedir. Linux dışındaki platformlar şu anda hedeflenmiyor.

## Lisans

GPL-3.0-or-later.
