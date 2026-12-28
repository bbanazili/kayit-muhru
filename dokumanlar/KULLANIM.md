# Kayıt Mührü (prototip, 26.12.2026)

Demo: `cd kod`, `$env:SISTEK_GIRIS_YOK='1'; py -3 uygulama.py --demo`, sayfa http://127.0.0.1:8121/
Gerçek kayıt: `py -3 uygulama.py --syslog 5514 --syslog-adres <bu bilgisayarın IP'si> --cihaz <cihaz IP'si>=dhcp`
Test: `py -3 -m unittest test_muhur` (42), uçtan uca: `py -3 canli_deneme.py`

- Tanınan DHCP satırları: ISC dhcpd, dnsmasq, MikroTik. Yalnız örnek satırla denendi, gerçek cihazla denenmedi.
- Yalnız IPv4. Kira süresi okunmaz; bırakma kaydı yoksa cevap "son görülen cihaz" olur.
- Mühür kodu her gün başka bir yerde saklanmalı; defterin tümden yeniden yazılmasını yalnız o gösterir.
- Yok: nitelikli zaman damgası, içerik filtresi, misafir doğrulaması, saklama süresi yönetimi, büyük kayıt hacmi denemesi. Tek başına 5651 uyumu sağlamaz.
- Fikir kaynağı https://github.com/CodeByPinar/damga (MIT); kod alınmadı.
- Codex (gpt-6.3-astra) iki tur denetledi (19 + 8 Kırmızı), hepsi düzeltildi; son düzeltmeler yeniden denetlenmedi.
