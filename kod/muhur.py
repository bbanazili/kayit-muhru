"""Erişim kayıtlarını günlük mühürleyen çekirdek. Flask'tan bağımsızdır; saat dışarıdan verilir.

Fikir kaynağı: CodeByPinar/damga (MIT). Kod oradan alınmadı.
"""
import gzip
import hashlib
import io
import json
import os
import re
import threading
import zipfile
import zlib
from datetime import date, datetime, timedelta, timezone
from ipaddress import IPv4Address
from pathlib import Path

TR = timezone(timedelta(hours=3))
ILK = "0" * 64
KAYNAK = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAC = r"(?P<mac>(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})"
IP = r"(?P<ip>\d{1,3}(?:\.\d{1,3}){3})"
# ISC dhcpd, dnsmasq ve MikroTik satır biçimleri. Gerçek cihazla denenmedi, örnek satırlarla denendi.
VERILDI = [re.compile(rf"DHCPACK on {IP} to {MAC}"), re.compile(rf"DHCPACK\([^)]*\) {IP} {MAC}"),
           re.compile(rf"(?<!de)assigned {IP} (?:to|for) {MAC}")]
BIRAKILDI = [re.compile(rf"DHCPRELEASE of {IP} from {MAC}"), re.compile(rf"DHCPRELEASE\([^)]*\) {IP} {MAC}"),
             re.compile(rf"deassigned {IP} (?:to|for|from) {MAC}")]


OZET = re.compile(r"[0-9a-f]{64}")
SATIR_SINIRI = 8000


def defter_satiri(s):
    """Defter satırını katı denetler; en küçük biçim farkı ValueError'dur."""
    def tekil(ciftler):
        if len({a for a, _ in ciftler}) != len(ciftler):
            raise ValueError("yinelenen anahtar")
        return dict(ciftler)
    k = json.loads(s, object_pairs_hook=tekil)
    if not isinstance(k, dict) or k.keys() != {"sira", "kaynak", "gun", "satir", "boyut", "ozet", "muhur_zamani", "onceki", "zincir"}:
        raise ValueError("alanlar")
    if any(type(k[a]) is not int or k[a] < 0 for a in ("sira", "satir", "boyut")) or any(type(k[a]) is not str for a in ("kaynak", "gun", "ozet", "muhur_zamani", "onceki", "zincir")):
        raise ValueError("tür")
    if not all(OZET.fullmatch(k[a]) for a in ("ozet", "onceki", "zincir")) or not KAYNAK.fullmatch(k["kaynak"]):
        raise ValueError("biçim")
    if str(date.fromisoformat(k["gun"])) != k["gun"] or datetime.fromisoformat(k["muhur_zamani"]).tzinfo is None:
        raise ValueError("tarih")
    return k


def ozet(veri):
    return hashlib.sha256(veri).hexdigest()


def zincir_degeri(onceki, k):
    return ozet(f"{onceki}|{k['sira']}|{k['kaynak']}|{k['gun']}|{k['satir']}|{k['boyut']}|{k['ozet']}|{k['muhur_zamani']}".encode())


def satir_coz(satir):
    """('ver'|'birak', ip, mac) ya da None."""
    for durum, kaliplar in (("birak", BIRAKILDI), ("ver", VERILDI)):
        for kalip in kaliplar:
            if e := kalip.search(satir):
                return durum, e["ip"], e["mac"].lower()
    return None


class Depo:
    def __init__(self, kok):
        self.kok = Path(kok)
        self.acik, self.arsiv = self.kok / "acik", self.kok / "arsiv"
        self.defter = self.kok / "muhur-defteri.jsonl"
        self.kilit = threading.RLock()
        self._muhurlu = None  # defterde kayıtlı (kaynak, gün) çiftleri; her satırda defter okunmasın diye
        for k in (self.acik, self.arsiv):
            k.mkdir(parents=True, exist_ok=True)

    # --- toplama ---
    def ekle(self, kaynak, satir, an):
        """Satırı alındığı günün açık dosyasına yazar. Mühürlü güne yazılamaz."""
        return self.ekle_toplu(kaynak, [(satir, an)]) == 1

    def ekle_toplu(self, kaynak, satirlar):
        if not KAYNAK.fullmatch(kaynak):
            raise ValueError("Kaynak adı geçersiz")
        gunler = {}
        for satir, an in satirlar:
            temiz = "".join(c if c.isprintable() else " " for c in satir).strip()
            if len(temiz) > SATIR_SINIRI:
                temiz = temiz[:SATIR_SINIRI] + " [KESILDI]"
            if temiz:
                an = an.astimezone(TR)
                gunler.setdefault(an.date(), []).append(f"{an.isoformat(timespec='seconds')} {temiz}\n")
        with self.kilit:
            if self._muhurlu is None:
                self._muhurlu = {(k["kaynak"], k["gun"]) for k in self.defteri_oku()[0]}
            if any((kaynak, str(g)) in self._muhurlu or self._arsiv_yolu(kaynak, g).exists() for g in gunler):
                raise ValueError("Bu gün mühürlendi, kayıt eklenemez")
            for gun, metin in gunler.items():
                yol = self.acik / kaynak / f"{gun}.log"
                yol.parent.mkdir(exist_ok=True)
                with open(yol, "a", encoding="utf-8", newline="\n") as f:
                    f.writelines(metin)
        return sum(map(len, gunler.values()))

    def _arsiv_yolu(self, kaynak, gun):
        return self.arsiv / kaynak / f"{gun}.log.gz"

    def defteri_oku(self):
        """(kayıtlar, bozuk satır numaraları)"""
        kayitlar, bozuk, gorulen = [], [], set()
        if self.defter.exists():
            for no, s in enumerate(self.defter.read_bytes().split(b"\n"), 1):
                if not s:
                    continue
                try:
                    k = defter_satiri(s)
                    if (k["kaynak"], k["gun"]) in gorulen:
                        raise ValueError("yinelenen gün")
                    gorulen.add((k["kaynak"], k["gun"]))
                    kayitlar.append(k)
                except (ValueError, TypeError, RecursionError):
                    bozuk.append(no)
        return kayitlar, bozuk

    @staticmethod
    def _zincir_saglam(defter):
        onceki = ILK
        for i, k in enumerate(defter, 1):
            if k["sira"] != i or k["onceki"] != onceki or zincir_degeri(onceki, k) != k["zincir"]:
                return False
            onceki = k["zincir"]
        return True

    # --- mühürleme ---
    def muhurle(self, simdi):
        """Biten günleri sıkıştırır, özetini alır, deftere zincirler. Bugünün dosyasına dokunmaz."""
        simdi = simdi.astimezone(TR)
        with self.kilit:
            defter, bozuk = self.defteri_oku()
            # Değişmiş arşiv yeni günlerin mühürlenmesini durdurmaz, sorun panelde kalır; bozuk zincir durdurur.
            if bozuk or not self._zincir_saglam(defter):
                raise ValueError("Mühür defteri bozuk; önce doğrulama yapın")
            bekleyen = sorted((y.stem, y.parent.name, y) for y in self.acik.glob("*/*.log"))
            kayitli = {(k["kaynak"], k["gun"]): k for k in defter}
            yeni, silinecek = [], []
            for gun, kaynak, yol in bekleyen:
                if date.fromisoformat(gun) >= simdi.date():
                    continue
                icerik = yol.read_bytes()
                paket = gzip.compress(icerik, 9, mtime=0)
                hedef = self._arsiv_yolu(kaynak, gun)
                eski = kayitli.get((kaynak, gun))
                if (eski and eski["ozet"] != ozet(paket)) or (hedef.exists() and hedef.read_bytes() != paket):
                    raise ValueError(f"{kaynak} {gun} için ikinci bir dosya var; elle bakılmalı")
                silinecek.append(yol)
                hedef.parent.mkdir(exist_ok=True)
                gecici = hedef.with_suffix(".tmp")
                with open(gecici, "wb") as f:
                    f.write(paket)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(gecici, hedef)
                if eski:  # önceki çalışma deftere yazdıktan sonra yarıda kalmış
                    continue
                son = defter[-1] if defter else None
                k = {"sira": len(defter) + 1, "kaynak": kaynak, "gun": gun, "satir": icerik.count(b"\n"), "boyut": len(paket),
                     "ozet": ozet(paket), "muhur_zamani": simdi.isoformat(timespec="seconds"), "onceki": son["zincir"] if son else ILK}
                k["zincir"] = zincir_degeri(k["onceki"], k)
                defter.append(k)
                yeni.append(k)
            if yeni:
                gecici = self.defter.with_suffix(".tmp")
                with open(gecici, "w", encoding="utf-8", newline="\n") as f:
                    f.writelines(json.dumps(k, ensure_ascii=False) + "\n" for k in defter)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(gecici, self.defter)
                self._muhurlu = {(k["kaynak"], k["gun"]) for k in defter}
            for yol in silinecek:  # açık dosya ancak defter diske yazıldıktan sonra silinir
                yol.unlink()
            return yeni

    # --- doğrulama ---
    def dogrula(self):
        """Her dosyayı yeniden özetler, zinciri baştan hesaplar. {'durum': bos|saglam|bozuk, 'sonuc', 'sorun'} döner."""
        with self.kilit:
            defter, bozuk = self.defteri_oku()
            sorun = [f"Mühür defterinin {n}. satırı okunamıyor" for n in bozuk]
            sonuc, onceki, bilinen = [], ILK, set()
            for i, k in enumerate(defter, 1):
                durum = []
                yol = self._arsiv_yolu(k["kaynak"], k["gun"])
                bilinen.add(yol)
                if not yol.is_file():
                    durum.append("dosya yok")
                elif ozet(yol.read_bytes()) != k["ozet"]:
                    durum.append("dosya değişmiş")
                if k["sira"] != i or k["onceki"] != onceki or zincir_degeri(k["onceki"], k) != k["zincir"]:
                    durum.append("zincir kopuk")
                onceki = k["zincir"]
                sonuc.append({**k, "durum": durum})
                sorun += [f"{k['kaynak']} {k['gun']}: {d}" for d in durum]
            for yol in sorted(self.arsiv.glob("*/*.log.gz")):
                if yol not in bilinen:
                    sorun.append(f"{yol.parent.name} {yol.name[:10]}: defterde olmayan dosya")
            return {"durum": "bozuk" if sorun else "saglam" if sonuc else "bos", "sonuc": sonuc, "sorun": sorun}

    def tanik(self, kod):
        """Dışarıda saklanan mühür kodu defterde duruyor mu? Defterin baştan yazılmasını yalnız bu yakalar."""
        kod = "".join(kod.split()).lower()
        if not OZET.fullmatch(kod):
            raise ValueError("Mühür kodu 64 karakterdir; tamamını yapıştırın")
        return next((k for k in self.defteri_oku()[0] if k["zincir"] == kod), None)

    # --- sorgu ---
    def _satirlar(self, kaynak, gun):
        arsiv, acik = self._arsiv_yolu(kaynak, gun), self.acik / kaynak / f"{gun}.log"
        if arsiv.is_file():
            try:
                metin = gzip.decompress(arsiv.read_bytes())
            except (OSError, EOFError, zlib.error) as h:
                raise ValueError(f"{kaynak} {gun} dosyası açılamıyor") from h
        elif acik.is_file():
            metin = acik.read_bytes()
        else:
            return None
        return metin.decode("utf-8", errors="replace").splitlines()

    def kim_kullaniyordu(self, ip, an, geriye_gun=7):
        """O anda IP'nin atandığı cihazı her kaynakta ayrı arar. Aynı IP iki ağda varsa iki sonuç döner.

        Kira süresi kayıtta yoktur: bırakma ya da yeniden atama görülmediyse sonuç yalnız 'son görülen atama'dır.
        """
        ip, an = str(IPv4Address(ip.strip())), an.astimezone(TR)
        with self.kilit:
            saglam = {(k["kaynak"], k["gun"]) for k in self.dogrula()["sonuc"] if not k["durum"]}
            sonuclar, eksik = [], {}
            gunler = [an.date() - timedelta(days=n) for n in range(geriye_gun, -2, -1)]
            for kaynak in sorted({y.parent.name for k in (self.acik, self.arsiv) for y in k.glob("*/*.log*")}):
                atama = bitis = None
                bitis_nedeni, dhcp_gunleri = "", set()
                for gun in gunler:
                    for s in self._satirlar(kaynak, gun) or []:  # dosya sırası alım sırasıdır
                        c = satir_coz(s)
                        if not c:
                            continue
                        dhcp_gunleri.add(gun)
                        if c[1] != ip or bitis:
                            continue
                        durum, _, mac = c
                        zaman = datetime.fromisoformat(s.split(" ", 1)[0])
                        ayni = atama and atama["mac"] == mac
                        if zaman <= an:
                            if durum == "ver" and not ayni:
                                atama = {"mac": mac, "zaman": zaman, "son_zaman": zaman, "satir": s}
                            elif durum == "ver":
                                atama.update(son_zaman=zaman, satir=s)
                            elif durum == "birak" and ayni:
                                atama = None
                        elif atama and durum == "birak" and ayni:
                            bitis, bitis_nedeni = zaman, "bıraktı"
                        elif atama and durum == "ver" and not ayni:
                            bitis, bitis_nedeni = zaman, "adres başka cihaza verildi"
                if dhcp_gunleri:
                    eksik[kaynak] = [str(g) for g in gunler if g <= an.date() and g not in dhcp_gunleri]
                if atama:
                    kullanilan = [g for g in gunler if atama["zaman"].date() <= g <= (bitis or an).date()]
                    acik = [g for g in kullanilan if (self.acik / kaynak / f"{g}.log").exists()]
                    var = [g for g in kullanilan if self._arsiv_yolu(kaynak, g).exists()]
                    muhur = "bozuk" if any((kaynak, str(g)) not in saglam for g in var) else "acik" if acik else "saglam"
                    bosluk = [str(g) for g in kullanilan if g not in dhcp_gunleri]
                    sonuclar.append({"kaynak": kaynak, **atama, "bitis": bitis, "bitis_nedeni": bitis_nedeni, "muhur": muhur, "bosluk": bosluk})
        return {"ip": ip, "an": an, "sonuclar": sonuclar, "eksik_gun": eksik}

    # --- teslim paketi ---
    def paket(self, bas, son, ip, talep, simdi, tam_dosya=False):
        """Teslim zip'i. IP verildiyse yalnız o IP'nin satırları girer (başka özel adresler maskelenir); IP yoksa tam gün dosyaları açıkça (tam_dosya) istenmelidir."""
        if not timedelta(0) <= son - bas <= timedelta(days=62):
            raise ValueError("Tarih aralığı 1 ile 63 gün arasında olmalı")
        if not talep.strip():
            raise ValueError("Talep eden makam ve yazı numarası yazılmalı")
        ip = str(IPv4Address(ip.strip())) if ip.strip() else ""
        aranan = re.compile(rf"(?<![\d.]){re.escape(ip)}(?![\d.])") if ip else None
        if not ip and not tam_dosya:
            raise ValueError("IP adresi yazılmalı ya da tam gün dosyaları açıkça istenmeli")
        ozel = re.compile(r"(?<![\d.])(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?![\d.])")
        macre = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
        odare = re.compile(r"\boda=\S+")
        def maskele(s, hedef_mac):  # IP süzgecinde başka misafirlerin özel IP, MAC ve oda bilgisi satırdan gizlenir
            if not ip:
                return s
            s = ozel.sub(lambda m: m.group(0) if m.group(0) == ip else "x.x.x.x", s)
            s = macre.sub(lambda m: m.group(0) if m.group(0).lower() in hedef_mac else "xx:xx:xx:xx:xx:xx", s)
            return s if re.search(rf"\bip={re.escape(ip)}(?![\d.])", s) else odare.sub("oda=x", s)
        with self.kilit:
            dogrulama = self.dogrula()
            if dogrulama["sorun"]:
                raise ValueError(f"Doğrulama tutmadı ({dogrulama['sorun'][0]}); paket hazırlanmadı")
            secili = [k for k in dogrulama["sonuc"] if bas <= date.fromisoformat(k["gun"]) <= son]
            if not secili:
                raise ValueError("Bu aralıkta mühürlü gün yok")
            dosyalar, eslesen = {}, []
            for k in secili:
                veri = self._arsiv_yolu(k["kaynak"], k["gun"]).read_bytes()
                if ozet(veri) != k["ozet"]:
                    raise ValueError(f"{k['kaynak']} {k['gun']} paketlenirken değişti; paket hazırlanmadı")
                if tam_dosya:
                    dosyalar[f"kayitlar/{k['kaynak']}/{k['gun']}.log.gz"] = veri
                satirlar = gzip.decompress(veri).decode("utf-8", errors="replace").splitlines()
                eslesen += [(k['kaynak'], s) for s in satirlar if not aranan or aranan.search(s)]
            # Zincir ancak bütün defterle yeniden hesaplanabilir; defterde kayıt içeriği yoktur.
            dosyalar["muhur-defteri.jsonl"] = self.defter.read_bytes()
        # Hedef cihazın MAC'i: aranan IP'nin hemen yanında (to/from/mac=) yazan MAC; başka MAC'ler maskelenir.
        eslesme = re.compile(rf"(?<![\d.]){re.escape(ip)}(?![\d.])(?:\)?\s+(?:to|for|from)|\s+mac=|\s)\s*(?:mac=)?(?P<mac>{macre.pattern})") if ip else None
        hedef_mac = {m["mac"].lower() for _, s in eslesen if eslesme and (m := eslesme.search(s))}
        eslesen = [f"{kaynak} | {maskele(s, hedef_mac)}" for kaynak, s in eslesen]
        dosyalar["eslesen-kayitlar.txt"] = "".join(s + "\n" for s in eslesen).encode()
        kapsam = ("Mühürlü gün dosyaları pakettedir; her birinin SHA-256 özeti defterdeki 'ozet' alanıyla aynı olmalıdır." if tam_dosya else
                  "Başka kişilerin kaydını içerdiği için mühürlü gün dosyaları pakete konmadı; süzülmüş satırlar bu paketle tek başına mühre bağlanamaz.")
        dosyalar["OKU-BENI.txt"] = (
            f"Kayıt teslim paketi\nHazırlanma: {simdi.astimezone(TR).isoformat(timespec='seconds')}\nTalep: {' '.join(talep.split())[:300]}\n"
            f"Aralık: {bas} - {son}\nSüzgeç: {ip or 'yok'}\nEşleşen satır: {len(eslesen)}\nMühürlü gün: {len(secili)}\n\n{kapsam}\n"
            "Doğrulama: sha256sum -c SHA256SUMS\nZincir: SHA-256(onceki|sira|kaynak|gun|satir|boyut|ozet|muhur_zamani)\n\n"
            "Bu paket nitelikli zaman damgası içermez; hukuki yeterlilik için kurumun hukuk birimine danışılır.\n").encode()
        dosyalar["SHA256SUMS"] = "".join(f"{ozet(v)}  {a}\n" for a, v in sorted(dosyalar.items())).encode()
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
            for a, v in sorted(dosyalar.items()):
                z.writestr(a, v)
        return tampon.getvalue()
