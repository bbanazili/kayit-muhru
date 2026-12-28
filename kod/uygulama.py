"""SİSTEK Kayıt Mührü: misafir ağı kayıtlarını toplar, günlük mühürler, sorguya cevap verir.

Çalıştırma: py -3 uygulama.py [--demo] [--port 8121] [--syslog 5514]
"""
import argparse
import hmac
import logging
import os
import re
import secrets
import socket
import threading
import time
from ipaddress import IPv4Address
from datetime import date, datetime, timedelta
from html import escape as k
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, abort, request

import demo as demo_verisi
from muhur import KAYNAK, TR, Depo

KOK = Path(__file__).resolve().parents[1]
PORT = 8121
AY = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
EK_CSS = """
.km-takvim{display:grid;grid-template-columns:repeat(30,minmax(0,1fr));gap:3px}
.km-gun{height:26px;border-radius:4px;background:#0B7A3E}.km-gun.yok{background:repeating-linear-gradient(45deg,#fff,#fff 4px,#d9d9d4 4px,#d9d9d4 7px);border:1px solid #c9c9c3}
.km-gun.kotu{background:#C4162A;outline:3px solid #C4162A55}.km-gun.acik{background:#fff;border:2px dashed #9A5B00}
.km-kaynak{margin:0 0 14px}.km-kaynak b{display:block;margin:0 0 6px;font-size:14px}
.km-lejant{display:flex;flex-wrap:wrap;gap:16px;font-size:13px}.km-lejant i{display:inline-block;width:16px;height:16px;border-radius:4px;vertical-align:-3px;margin-right:6px}
.km-kod{font-family:var(--sx-mono);word-break:break-all;font-size:14px}.km-cevap{font-size:19px;line-height:1.5;margin:0 0 8px}
.km-iki{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:18px;margin:18px 0}
.km-satir{font-family:var(--sx-mono);font-size:12.5px;overflow-wrap:anywhere;background:#f4f4f1;padding:10px;border-radius:8px}
"""


def css():
    for yol in (os.environ.get("SISTEK_UI_CSS"), "/opt/sistek/ortak/sistek-ds.css", KOK.parent / "ortak" / "sistek-ds.css",
                "D:/Sistek/SISTEK-Urunler/ortak/sistek-ds.css"):
        if yol and Path(yol).is_file():
            return re.sub(r"@import[^;]+;", "", re.sub(r"@import url\([^)]*\);", "", Path(yol).read_text(encoding="utf-8")))  # dış yazı tipi yok
    return "body{font-family:Segoe UI,sans-serif;margin:24px}"


def panel_parolasi(klasor):
    if os.environ.get("SISTEK_PAROLA"):
        return os.environ["SISTEK_PAROLA"]
    dosya = Path(klasor) / "panel-parola.txt"
    dosya.parent.mkdir(parents=True, exist_ok=True)
    if not dosya.exists():
        with os.fdopen(os.open(dosya, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(secrets.token_urlsafe(15))
        print(f"Panel parolası oluşturuldu: {dosya}")
    parola = dosya.read_text(encoding="utf-8").strip()
    if not parola:
        raise SystemExit(f"Panel parolası boş: {dosya}")
    return parola


def tarih(g):
    return f"{g.day} {AY[g.month - 1]} {g.year}"


def an_yaz(z):
    return f"{tarih(z)} {z:%H.%M}"


def takvim(depo, dogrulama, bugun):
    durum = {(s["kaynak"], s["gun"]): ("kotu" if s["durum"] else "") for s in dogrulama["sonuc"]}
    kaynaklar = sorted({a for a, _ in durum} | {y.parent.name for y in depo.acik.glob("*/*.log")})
    parca = []
    for kaynak in kaynaklar:
        kutular = []
        for geri in range(29, -1, -1):
            gun = bugun - timedelta(days=geri)
            sinif = durum.get((kaynak, str(gun)))
            if sinif is None:
                sinif = "acik" if (depo.acik / kaynak / f"{gun}.log").exists() else "yok"
            ad = {"": "mühürlü", "kotu": "doğrulanamadı", "acik": "gün sürüyor", "yok": "kayıt yok"}[sinif]
            kutular.append(f'<span class="km-gun {sinif}" role="img" aria-label="{tarih(gun)}: {ad}" title="{tarih(gun)}: {ad}"></span>')
        parca.append(f'<div class="km-kaynak"><b>{k(kaynak)}</b><div class="km-takvim">{"".join(kutular)}</div></div>')
    return "".join(parca) or '<div class="sx-bos">Henüz kayıt yok. Cihazın syslog çıkışını bu bilgisayara yönlendirin.</div>'


def uygulama_olustur(veri_klasoru, ayar=None, demo=False):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
    saat = (ayar or {}).get("saat", lambda: datetime.now(TR))
    depo = Depo(veri_klasoru)
    app.extensions["depo"] = depo
    toplama = app.extensions["toplama"] = {"hata": "", "muhur": ""}
    girissiz = demo and os.environ.get("SISTEK_GIRIS_YOK") == "1"
    parola = "" if girissiz else panel_parolasi(veri_klasoru)

    def sayfa(cevap="", hata="", form=None):
        form = form or {}
        simdi = saat()
        d = depo.dogrula()
        son = d["sonuc"][-1] if d["sonuc"] else None
        ornek = simdi - timedelta(days=1)
        durum = ('<span class="sx-rozet iyi">Sağlam</span>' if d["durum"] == "saglam" else
                 '<span class="sx-rozet kotu">Sorun var</span>' if d["sorun"] else '<span class="sx-rozet notr">Mühür yok</span>')
        sorun = f'<div class="sx-bilgi kotu" role="alert"><b>Doğrulama tutmadı.</b> {"; ".join(k(s) for s in d["sorun"][:5])}</div>' if d["sorun"] else ""
        for ad, baslik in (("hata", "Kayıt toplanamıyor."), ("muhur", "Mühürleme yapılamıyor.")):
            if toplama[ad]:
                sorun = f'<div class="sx-bilgi kotu" role="alert"><b>{baslik}</b> {k(toplama[ad])}</div>' + sorun
        kutu = f'<div class="sx-bilgi kotu" role="alert">{k(hata)}</div>' if hata else cevap
        dene = ('<form method="post" action="/deneme"><button class="sx-btn sx-btn-ikincil" name="is" value="boz">Bir satırı gizlice değiştir</button> '
                '<button class="sx-btn sx-btn-hayalet" name="is" value="geri">Geri al</button></form>') if demo else ""
        def d_(ad, varsayilan=""):
            return k(form.get(ad, varsayilan), quote=True)
        govde = f"""<div class="sx-sayfa-bas"><div><h1>Misafir ağı kayıtları</h1><p class="sx-alt">Her günün kaydı mühürlenir; sonradan değiştirilen gün kırmızıya döner.</p></div><div class="sx-eylem">{dene}</div></div>
{sorun}{kutu}
<div class="sx-kpiler"><div class="sx-kpi"><div class="sx-kpi-etiket">Son doğrulama</div><div class="sx-kpi-deger">{durum}</div><div class="sx-kpi-alt">{an_yaz(simdi)}</div></div>
<div class="sx-kpi"><div class="sx-kpi-etiket">Mühürlü dosya</div><div class="sx-kpi-deger">{len(d["sonuc"])}</div><div class="sx-kpi-alt">{f"{sum(s['satir'] for s in d['sonuc']):,}".replace(",", ".")} satır</div></div>
<div class="sx-kpi"><div class="sx-kpi-etiket">Son mühür</div><div class="sx-kpi-deger">{tarih(date.fromisoformat(son["gun"])) if son else "yok"}</div><div class="sx-kpi-alt">{k(son["kaynak"]) if son else ""}</div></div></div>
<section class="sx-kart"><div class="sx-kart-bas"><h2>Son 30 gün</h2></div><div class="sx-kart-ic">{takvim(depo, d, simdi.date())}
<div class="km-lejant"><span><i style="background:#0B7A3E"></i>Mühürlü</span><span><i style="border:2px dashed #9A5B00"></i>Gün sürüyor</span><span><i class="km-gun yok"></i>Kayıt yok</span><span><i style="background:#C4162A"></i>Doğrulanamadı</span></div></div></section>
<div class="km-iki"><section class="sx-kart"><div class="sx-kart-bas"><h2>Bu adresi kim kullanıyordu?</h2></div><div class="sx-kart-ic"><form class="sx-form" method="post" action="/sorgu">
<div class="sx-alan"><label for="ip">IP adresi</label><input id="ip" name="ip" required maxlength="45" value="{d_("ip", "10.20.0.25" if demo else "")}"></div>
<div class="sx-alan"><label for="an">Tarih ve saat</label><input id="an" name="an" type="datetime-local" required value="{d_("an", f"{ornek:%Y-%m-%d}T16:00")}"></div>
<button class="sx-btn sx-btn-ana">Bul</button></form></div></section>
<section class="sx-kart"><div class="sx-kart-bas"><h2>Teslim paketi</h2></div><div class="sx-kart-ic"><form class="sx-form" method="post" action="/paket">
<div class="sx-alan"><label for="talep">Talep eden makam ve yazı no</label><input id="talep" name="talep" required maxlength="300"></div>
<div class="sx-alan"><label for="bas">İlk gün</label><input id="bas" name="bas" type="date" required value="{ornek - timedelta(days=2):%Y-%m-%d}"></div>
<div class="sx-alan"><label for="son">Son gün</label><input id="son" name="son" type="date" required value="{ornek:%Y-%m-%d}"></div>
<div class="sx-alan"><label for="pip">Yalnız bu IP (isteğe bağlı)</label><input id="pip" name="ip" maxlength="45"></div>
<p><label><input type="checkbox" name="tam" value="1"> Tam gün dosyalarını da ekle (öteki misafirlerin kaydını içerir)</label></p>
<button class="sx-btn sx-btn-ikincil">Zip hazırla</button></form></div></section></div>
<section class="sx-kart"><div class="sx-kart-bas"><h2>Son mühür kodu</h2></div><div class="sx-kart-ic"><p>Bu kodu her gün başka bir yere gönderin. Biri bütün defteri baştan yazarsa, yalnız dışarıdaki kod bunu gösterir.</p>
<p class="km-kod">{k(son["zincir"]) if son else "Henüz mühür yok"}</p><form class="sx-form" method="post" action="/tanik"><div class="sx-alan"><label for="kod">Sakladığınız kod</label><input id="kod" name="kod" required maxlength="80" value="{d_("kod")}"></div>
<button class="sx-btn sx-btn-ikincil">Defterde ara</button></form></div></section>
<p class="sx-dipnot">Prototip. Nitelikli zaman damgası, içerik filtresi ve kullanıcı doğrulaması içermez; tek başına 5651 uyumu sağlamaz.</p>"""
        rozet = '<span class="sx-rozet uyari">Demo verisi</span>' if demo else ""
        return (f'<!doctype html><html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Kayıt Mührü · SİSTEK</title>'
                f'<style>{css()}{EK_CSS}</style></head><body class="sx"><a class="sx-atla" href="#icerik">İçeriğe geç</a><header class="sx-app"><div class="sx-app-ic">'
                f'<a class="sx-marka" href="/"><span class="sx-logo" aria-hidden="true">S</span><span class="sx-marka-yazi"><b>SİSTEK</b><small>KAYIT MÜHRÜ</small></span></a>'
                f'<div class="sx-sag">{rozet}</div></div></header><main class="sx-icerik" id="icerik">{govde}</main></body></html>')

    @app.before_request
    def koru():
        if request.path == "/saglik":
            return None
        if not girissiz:
            y = request.authorization
            if not y or not hmac.compare_digest((y.password or "").encode(), parola.encode()):
                return Response("Giriş gerekli", 401, {"WWW-Authenticate": 'Basic realm="SISTEK Kayit Muhru", charset="UTF-8"'})
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            kaynak = request.headers.get("Origin")
            if (request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")
                    or (kaynak is not None and urlsplit(kaynak).netloc != request.host)):
                abort(403)
        return None

    @app.after_request
    def basliklar(y):
        y.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
                          "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; base-uri 'none'"})
        return y

    @app.get("/saglik")
    def saglik():
        return ({"durum": "kayit toplanamiyor"}, 503) if toplama["hata"] or toplama["muhur"] else {"durum": "tamam"}

    @app.get("/")
    def ana():
        return sayfa()

    @app.post("/sorgu")
    def sorgu():
        f = request.form
        try:
            an = datetime.fromisoformat(f.get("an", "")).replace(tzinfo=TR)
            if an > saat():
                raise ValueError("Gelecekteki bir an sorgulanamaz")
            s = depo.kim_kullaniyordu(f.get("ip", ""), an)
        except (ValueError, OverflowError) as h:
            mesaj = str(h) if str(h).startswith("Gelecek") or "açılamıyor" in str(h) else "IP adresini ve tarihi kontrol edin."
            return sayfa(hata=mesaj, form=f), 400
        eksik = "".join(f'<p>{k(a)}: DHCP kaydı olmayan gün {", ".join(g)}. Sonuç eksik olabilir.</p>' for a, g in s["eksik_gun"].items() if g) or ("" if s["eksik_gun"] else "<p>Bu günlerde hiç DHCP kaydı yok.</p>")
        parca = []
        for b in s["sonuclar"]:
            kesin = b["bitis"] and b["muhur"] == "saglam" and not b["bosluk"]
            bitis = f'{an_yaz(b["bitis"])}: {b["bitis_nedeni"]}.' if b["bitis"] else "Bıraktığına dair kayıt yok; kira süresi dolmuş olabilir."
            uyari = {"bozuk": "<p><b>Bu kaydın bulunduğu gün değiştirilmiş. Sonuca güvenmeyin.</b></p>", "acik": "<p>Gün henüz mühürlenmedi.</p>", "saglam": ""}[b["muhur"]]
            yenileme = "" if b["son_zaman"] == b["zaman"] else f', son yenileme {an_yaz(b["son_zaman"])}'
            parca.append(f'<div class="sx-bilgi {"kotu" if b["muhur"] == "bozuk" else "" if kesin else "uyari"}" role="status"><div><p class="km-cevap"><b>{k(s["ip"])}</b>, {an_yaz(an)}: '
                         f'{"kayıtlı" if kesin else "son görülen"} cihaz <b>{k(b["mac"])}</b></p><p>Kaynak {k(b["kaynak"])}. {an_yaz(b["zaman"])}: aldı{yenileme}. {bitis}</p>{uyari}<p class="km-satir">{k(b["satir"])}</p></div></div>')
        if len(parca) > 1:
            parca.insert(0, '<div class="sx-bilgi uyari">Bu adres birden çok ağda kullanılıyor. Hangi ağın sorulduğunu netleştirin.</div>')
        c = "".join(parca) or f'<div class="sx-bilgi uyari" role="status">{k(s["ip"])} için {an_yaz(an)} anında cihaz kaydı bulunamadı.</div>'
        c += f'<div class="sx-bilgi uyari">{eksik}</div>' if eksik else ""
        return sayfa(c, form=f)

    @app.post("/tanik")
    def tanik():
        try:
            b = depo.tanik(request.form.get("kod", ""))
        except ValueError as h:
            return sayfa(hata=str(h), form=request.form), 400
        if b:
            return sayfa(f'<div class="sx-bilgi" role="status">Kod defterde: {k(b["kaynak"])}, {tarih(date.fromisoformat(b["gun"]))}.</div>', form=request.form)
        return sayfa(hata="Bu kod defterde yok. Defter sonradan yazılmış ya da kod yanlış girilmiş olabilir.", form=request.form)

    @app.post("/paket")
    def paket():
        f = request.form
        try:
            veri = depo.paket(date.fromisoformat(f.get("bas", "")), date.fromisoformat(f.get("son", "")), f.get("ip", ""), f.get("talep", ""), saat(), f.get("tam") == "1")
        except ValueError as h:
            return sayfa(hata=str(h) if "isoformat" not in str(h) and "address" not in str(h) else "Tarihi ve IP adresini kontrol edin."), 400
        return Response(veri, mimetype="application/zip", headers={"Content-Disposition": f'attachment; filename="kayit-paketi-{saat():%Y%m%d-%H%M}.zip"'})

    @app.post("/deneme")
    def deneme():
        if not demo:
            abort(404)
        demo_verisi.kurcala(depo) if request.form.get("is") == "boz" else demo_verisi.geri_al(depo)
        return sayfa()

    return app


def cihazlari_coz(liste):
    """["192.0.2.1=dhcp"] -> {ip: ad}. IP de ad da yinelenemez; yoksa iki cihazın kaydı karışır."""
    sonuc = {}
    for c in liste:
        ip, _, ad = c.partition("=")
        ip = str(IPv4Address(ip.strip()))
        if not KAYNAK.fullmatch(ad) or ip in sonuc or ad in sonuc.values():
            raise ValueError(f"Cihaz tanımı geçersiz ya da yineleniyor: {c}")
        sonuc[ip] = ad
    return sonuc


def tek_yazici(klasor):
    """Aynı veri klasörünü ikinci bir süreç açamaz."""
    klasor.mkdir(parents=True, exist_ok=True)
    f = open(klasor / ".kilit", "a+")
    f.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise SystemExit("Bu veri klasörü başka bir Kayıt Mührü tarafından kullanılıyor.") from None
    return f


def syslog_dinle(depo, adres, port, kaynaklar, dur, saat=lambda: datetime.now(TR), toplama=None):
    """Yalnız tanımlı IP'lerden gelen UDP syslog satırlarını yazar; ötekileri sayar."""
    red, toplama = 0, toplama if toplama is not None else {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind((adres, port))
        s.settimeout(0.5)
        while not dur.is_set():
            try:
                veri, (ip, _) = s.recvfrom(65535)
            except TimeoutError:
                continue
            except ConnectionResetError:
                continue
            if ip not in kaynaklar:
                red += 1
                if red in (1, 100, 10000):
                    logging.warning("Tanımsız cihazdan kayıt geldi: %s (toplam %d)", ip, red)
                continue
            try:
                depo.ekle(kaynaklar[ip], veri.decode("utf-8", errors="backslashreplace"), saat())
                toplama["hata"] = ""
            except (OSError, ValueError) as h:
                logging.exception("Kayıt yazılamadı")
                toplama["hata"] = f"Son kayıt yazılamadı: {h}"


def main():
    a = argparse.ArgumentParser(description="SİSTEK Kayıt Mührü")
    a.add_argument("--demo", action="store_true")
    a.add_argument("--port", type=int, default=PORT)
    a.add_argument("--syslog", type=int, default=0, help="UDP syslog portu; 0 kapalı")
    a.add_argument("--syslog-adres", default="127.0.0.1", help="syslog dinleme adresi; panel adresinden ayrıdır")
    a.add_argument("--cihaz", action="append", default=[], metavar="IP=ad", help="kayıt kabul edilecek cihaz")
    s = a.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    klasor = KOK / ("veri-demo" if s.demo else "veri")
    kilit = tek_yazici(klasor)  # süreç bitene kadar açık kalır
    app = uygulama_olustur(klasor, demo=s.demo)
    depo, adres = app.extensions["depo"], os.environ.get("SISTEK_ADRES", "127.0.0.1")
    if s.demo:
        demo_verisi.hazirla(depo, datetime.now(TR))
        if os.environ.get("SISTEK_GIRIS_YOK") == "1" and adres not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("Parolasız çalışma yalnız bu bilgisayarda kullanılabilir.")
    elif s.syslog:
        toplama = app.extensions["toplama"]
        cihazlar = cihazlari_coz(s.cihaz)
        if not cihazlar:
            raise SystemExit("En az bir --cihaz IP=ad verin.")

        def dinle():
            try:
                syslog_dinle(depo, s.syslog_adres, s.syslog, cihazlar, threading.Event(), toplama=toplama)
            except Exception as h:
                logging.exception("Dinleyici durdu")
                toplama["hata"] = f"Dinleyici durdu: {h}"
        threading.Thread(target=dinle, daemon=True).start()

        def her_gece():
            while True:
                try:
                    depo.muhurle(datetime.now(TR))
                    toplama["muhur"] = ""
                except Exception as h:
                    toplama["muhur"] = str(h)
                    logging.exception("Mühürleme yapılamadı")
                time.sleep(600)
        threading.Thread(target=her_gece, daemon=True).start()
    print(f"Kayıt Mührü: http://{adres}:{s.port}/")
    app.run(host=adres, port=s.port, threaded=True)


if __name__ == "__main__":
    main()
