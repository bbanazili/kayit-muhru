"""Kurgu otel kaydı: 30 gün, üç kaynak. MAC adresleri yerel yönetimli (02:), IP'ler özel aralık."""
import gzip
import random
from datetime import datetime, time, timedelta

from muhur import TR

GUN = 30


def hazirla(depo, simdi):
    if depo.defter.exists() or any(depo.acik.glob("*/*.log")):
        return
    r = random.Random(5651)
    simdi = simdi.astimezone(TR)
    for geri in range(GUN, -1, -1):
        gun = simdi.date() - timedelta(days=geri)
        taban = datetime.combine(gun, time(0), TR)
        olay = []
        for i in range(14):
            ip = f"10.20.0.{20 + i}"
            mac = "02:" + ":".join(f"{r.randrange(256):02x}" for _ in range(5))
            giris, cikis = r.randrange(6 * 60, 15 * 60), r.randrange(17 * 60, 23 * 60 + 50)
            olay.append((giris, "dhcp", f"dhcpd: DHCPACK on {ip} to {mac} via vlan20"))
            olay.append((cikis, "dhcp", f"dhcpd: DHCPRELEASE of {ip} from {mac} via vlan20"))
            if geri != 9:  # bir gün misafir ağı kaydı bilerek eksik
                olay.append((giris + 1, "misafir-wifi", f"hotspot: oturum acildi ip={ip} mac={mac} oda={r.choice([2, 3, 4])}{r.randrange(1, 9):02d}"))
            for _ in range(4):
                olay.append((r.randrange(giris + 2, cikis), "guvenlik-duvari",
                             f"fw: izin src={ip}:{r.randrange(20000, 60000)} dst=203.0.113.{r.randrange(1, 250)}:443 proto=tcp"))
        kume = {}
        for dakika, kaynak, satir in sorted(olay):
            an = taban + timedelta(minutes=dakika)
            if an <= simdi:
                kume.setdefault(kaynak, []).append((satir, an))
        for kaynak, satirlar in kume.items():
            depo.ekle_toplu(kaynak, satirlar)
    depo.muhurle(simdi)


def _hedef(depo):
    defter, _ = depo.defteri_oku()
    gun = next(k for k in reversed(defter) if k["kaynak"] == "dhcp")["gun"]
    return depo.arsiv / "dhcp" / f"{gun}.log.gz", depo.kok / "deneme-yedek.gz"


def kurcala(depo):
    """Demo: bir satırdaki MAC adresini değiştirip dosyayı yeniden sıkıştırır."""
    yol, yedek = _hedef(depo)
    if yedek.exists():
        return
    asil = yol.read_bytes()
    yedek.write_bytes(asil)
    metin = gzip.decompress(asil).decode()
    yol.write_bytes(gzip.compress(metin.replace(" to 02:", " to 06:", 1).encode(), 9, mtime=0))


def geri_al(depo):
    yol, yedek = _hedef(depo)
    if yedek.exists():
        yol.write_bytes(yedek.read_bytes())
        yedek.unlink()
