# VAROLLAB Shadow Trading (sanal, ileriye dönük, 9 ay)

İzole bileşen. `varollab-trading` servisine, paneline, nginx’e ve API anahtarlarına dokunmaz.
Yalnızca Binance **public** piyasa verisi (imzasız GET). Emir endpoint’i yok.

Rapor (VPS üzerinde):

    shadow-report --weekly
    shadow-report --monthly

Çıktı ayrıca `/var/lib/varollab-shadow/reports/` altındadır.


## Bu depo

`varollab-shadow` kaynak paketidir. İki sanal stratejiyi birlikte çalıştırır:

- `H1_lb3_sl2.5_tr3.5_4h`
- `H2_n60_adx25_tr3.5_4h`

Yalnızca kâğıt / shadow izlemedir. Canlı emir gönderilmez. API anahtarı kullanılmaz.

Bu depoya `.env`, veritabanı (`shadow.db`), log, önbellek ve anahtar dosyaları konmaz.
