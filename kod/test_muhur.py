import gzip, io, json, re, socket, tempfile, threading, time, unittest, zipfile, hashlib, os
from base64 import b64encode
from datetime import date, datetime, timedelta
import demo, muhur
from muhur import TR, Depo
from uygulama import cihazlari_coz, syslog_dinle, tek_yazici, uygulama_olustur

S = datetime(2026, 12, 26, 0, 50, tzinfo=TR)
def an(g, sa=12, dk=0): return datetime(2026, 12, g, sa, dk, tzinfo=TR)
A, B = "02:00:00:00:00:0a", "02:00:00:00:00:0b"

class Cekirdek(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.d = Depo(self.t.name)
    def tearDown(self): self.t.cleanup()
    def doldur(self, gunler=(20, 21, 22)):
        for g in gunler:
            self.d.ekle("dhcp", f"DHCPACK on 10.0.0.5 to {A} via x", an(g, 9)); self.d.ekle("dhcp", f"DHCPRELEASE of 10.0.0.5 from {A} via x", an(g, 18))
        self.d.muhurle(S)
    def arsiv(self, g): return self.d.arsiv / "dhcp" / f"2026-12-{g}.log.gz"
    def test_saglam(self):
        self.doldur(); r = self.d.dogrula(); self.assertEqual(r["durum"], "saglam"); self.assertEqual(len(r["sonuc"]), 3)
    def test_bugun_muhurlenmez(self):
        self.d.ekle("dhcp", "x", S); self.assertEqual(self.d.muhurle(S), [])
    def test_gece_yarisi_siniri(self):
        self.d.ekle("dhcp", "x", an(25, 23, 59)); self.assertEqual(self.d.muhurle(an(25, 23, 59)), []); self.assertEqual(len(self.d.muhurle(an(26, 0, 0))), 1)
    def test_muhurlu_gune_eklenmez(self):
        self.doldur(); self.assertRaises(ValueError, self.d.ekle, "dhcp", "x", an(21))
    def test_yarida_kalan_muhur(self):
        self.d.ekle("dhcp", "x", an(20)); y = self.d.acik / "dhcp" / "2026-12-20.log"; v = y.read_bytes(); self.d.muhurle(S)
        y.write_bytes(v); self.assertEqual(self.d.muhurle(S), []); self.assertFalse(y.exists()); self.assertEqual(self.d.dogrula()["durum"], "saglam")
        y.write_bytes(b"baska\n"); self.assertRaises(ValueError, self.d.muhurle, S); self.assertTrue(y.exists())
    def test_degisen_dosya(self):
        self.doldur(); y = self.arsiv(21); y.write_bytes(gzip.compress(gzip.decompress(y.read_bytes()).replace(b"0a", b"0b")))
        self.assertEqual(self.d.dogrula()["sorun"], ["dhcp 2026-12-21: dosya değişmiş"])
    def test_silinen_dosya(self):
        self.doldur(); self.arsiv(20).unlink(); self.assertIn("dhcp 2026-12-20: dosya yok", self.d.dogrula()["sorun"])
    def test_defterden_satir_silme(self):
        self.doldur(); s = self.d.defter.read_text(encoding="utf-8").splitlines(); self.d.defter.write_text("\n".join([s[0], s[2]]) + "\n", encoding="utf-8")
        r = self.d.dogrula()["sorun"]; self.assertTrue(any("zincir kopuk" in x for x in r)); self.assertTrue(any("defterde olmayan" in x for x in r))
    def test_sondan_silme_dosyayla_yakalanir(self):
        self.doldur(); s = self.d.defter.read_text(encoding="utf-8").splitlines(); self.d.defter.write_text("\n".join(s[:2]) + "\n", encoding="utf-8")
        self.assertEqual(self.d.dogrula()["durum"], "bozuk")
    def test_bastan_yazilan_defteri_yalniz_tanik_yakalar(self):
        self.doldur(); kod = self.d.defteri_oku()[0][-1]["zincir"]; self.assertTrue(self.d.tanik(kod)); self.assertRaises(ValueError, self.d.tanik, kod[:16])
        with tempfile.TemporaryDirectory() as t:
            s = Depo(t)
            for g in (20, 21, 22): s.ekle("dhcp", f"DHCPACK on 10.0.0.5 to {B} via x", an(g, 9))
            s.muhurle(S); self.assertEqual(s.dogrula()["durum"], "saglam"); self.assertIsNone(s.tanik(kod))
    def test_bozuk_defter(self):
        self.doldur(); self.d.defter.write_text("{bozuk\n[]\n1\n", encoding="utf-8"); r = self.d.dogrula(); self.assertEqual(r["durum"], "bozuk"); self.assertRaises(ValueError, self.d.muhurle, S)
    def test_defterde_yol_kacisi(self):
        self.doldur(); k = json.loads(self.d.defter.read_text(encoding="utf-8").splitlines()[0]); k["kaynak"] = "../../x"
        self.d.defter.write_text(json.dumps(k) + "\n", encoding="utf-8"); self.assertEqual(self.d.defteri_oku(), ([], [1]))
    def test_kaynak_adi(self):
        for a in ("../x", "A", "", "a/b", "a\n"): self.assertRaises(ValueError, self.d.ekle, a, "x", S)
    def test_satir_enjeksiyonu(self):
        self.d.ekle("dhcp", f"a\n2026-12-20T09:00:00+03:00 DHCPACK on 10.0.0.9 to {B}", an(20)); self.d.muhurle(S)
        self.assertEqual(len(gzip.decompress(self.arsiv(20).read_bytes()).splitlines()), 1)
    def kim(self, ip, a, *k): return [(x["mac"], x["bitis"], x["muhur"]) for x in self.d.kim_kullaniyordu(ip, a, *k)["sonuclar"]]
    def test_kim(self):
        self.doldur(); self.assertEqual(self.kim("10.0.0.5", an(21, 12)), [(A, an(21, 18), "saglam")]); self.assertEqual(self.kim("10.0.0.5", an(21, 9)), [(A, an(21, 18), "saglam")])
        self.assertEqual(self.kim("10.0.0.5", an(21, 19)), []); self.assertEqual(self.kim("10.0.0.50", an(21, 12)), []); self.assertRaises(ValueError, self.d.kim_kullaniyordu, "::1", an(21))
        y = self.arsiv(21); y.write_bytes(gzip.compress(gzip.decompress(y.read_bytes()).replace(b"0a", b"0b"))); self.assertEqual(self.kim("10.0.0.5", an(21, 12)), [(B, an(21, 18), "bozuk")])
    def test_el_degistirme_ve_eksik_gun(self):
        self.d.ekle("dhcp", f"dhcp1 assigned 10.0.0.7 to {A}", an(20, 9)); self.d.ekle("dhcp", f"dhcp1 assigned 10.0.0.7 for {B} ali", an(20, 11)); self.d.ekle("fw", "src=10.0.0.7", an(19))
        self.assertEqual(self.kim("10.0.0.7", an(20, 10)), [(A, an(20, 11), "acik")]); self.assertEqual(self.kim("10.0.0.7", an(20, 12)), [(B, None, "acik")])
        self.assertEqual(self.d.kim_kullaniyordu("10.0.0.7", an(20, 10), 1)["eksik_gun"], {"dhcp": ["2026-12-19"]})
    def test_arsivi_silinen_gune_yazilmaz(self):
        self.doldur(); self.arsiv(21).unlink(); self.assertRaises(ValueError, self.d.ekle, "dhcp", "x", an(21)); self.assertRaises(ValueError, Depo(self.t.name).ekle, "dhcp", "x", an(21))
    def test_deftersiz_arsiv_saglam_degil(self):
        self.doldur((20,)); y = self.d.arsiv / "dhcp" / "2026-12-23.log.gz"; y.write_bytes(gzip.compress(f"{an(23, 9).isoformat()} DHCPACK on 10.0.0.8 to {B} via x\n".encode())); self.assertEqual(self.kim("10.0.0.8", an(23, 10)), [(B, None, "bozuk")])
    def test_yenileme_ve_bosluk(self):
        for a in (an(20, 9), an(20, 15)): self.d.ekle("dhcp", f"DHCPACK on 10.0.0.5 to {A} via x", a)
        self.d.ekle("dhcp", f"DHCPRELEASE of 10.0.0.5 from {A} via x", an(22, 8)); self.d.ekle("ag-b", f"DHCPACK on 10.0.0.9 to {B} via x", an(21)); self.d.muhurle(S)
        r = self.d.kim_kullaniyordu("10.0.0.5", an(21, 12), 1); x = r["sonuclar"][0]
        self.assertEqual((x["zaman"], x["son_zaman"], x["bosluk"], r["eksik_gun"]), (an(20, 9), an(20, 15), ["2026-12-21"], {"ag-b": ["2026-12-20"], "dhcp": ["2026-12-21"]}))
    def test_cihaz_tanimlari(self):
        self.assertEqual(cihazlari_coz(["10.0.0.1=dhcp", "10.0.0.2=fw"]), {"10.0.0.1": "dhcp", "10.0.0.2": "fw"})
        for c in (["10.0.0.1=a", "10.0.0.2=a"], ["10.0.0.1=a", "10.0.0.1=b"], ["x=a"], ["10.0.0.1"], ["10.0.0.1=../a"]): self.assertRaises(ValueError, cihazlari_coz, c)
    def test_iki_ag_ayni_ip(self):
        self.d.ekle("ag-a", f"DHCPACK on 10.0.0.5 to {A} via x", an(20, 9)); self.d.ekle("ag-b", f"DHCPACK on 10.0.0.5 to {B} via x", an(20, 10)); self.d.ekle("ag-b", f"DHCPRELEASE of 10.0.0.5 from {B} via x", an(20, 11))
        self.assertEqual(self.kim("10.0.0.5", an(20, 10, 30)), [(A, None, "acik"), (B, an(20, 11), "acik")])
    def test_yabanci_birakma_ve_ayni_saniye(self):
        self.d.ekle_toplu("dhcp", [(f"DHCPACK on 10.0.0.5 to {A} via x", an(20, 9)), (f"DHCPRELEASE of 10.0.0.5 from {B} via x", an(20, 11))]); self.assertEqual(self.kim("10.0.0.5", an(20, 10)), [(A, None, "acik")])
        self.d.ekle_toplu("dhcp", [(f"DHCPRELEASE of 10.0.0.5 from {A} via x", an(20, 12)), (f"DHCPACK on 10.0.0.5 to {B} via x", an(20, 12)), (f"DHCPRELEASE of 10.0.0.5 from {B} via x", an(20, 12))]); self.assertEqual(self.kim("10.0.0.5", an(20, 13)), [])
    def test_bos_depo_saglam_sayilmaz(self): self.assertEqual(self.d.dogrula()["durum"], "bos")
    def test_kati_defter(self):
        self.doldur(); asil = self.d.defter.read_text(encoding="utf-8"); k = json.loads(asil.splitlines()[0])
        for degis in ({"satir": "2"}, {"zincir": "<b>"}, {"sira": True}, {"gun": "2026-12-2"}, {"fazla": 1}):
            self.d.defter.write_text(json.dumps({**k, **degis}) + "\n" + "\n".join(asil.splitlines()[1:]), encoding="utf-8"); self.assertEqual(self.d.defteri_oku()[1], [1], degis)
        self.d.defter.write_text(asil + asil.splitlines()[0] + "\n", encoding="utf-8"); self.assertEqual(self.d.defteri_oku()[1], [4])
    def test_kopuk_zincire_muhur_eklenmez(self):
        self.doldur(); s = self.d.defter.read_text(encoding="utf-8").splitlines(); self.d.defter.write_text(s[0] + "\n" + s[2] + "\n", encoding="utf-8")
        self.d.ekle("dhcp", "x", an(23)); self.assertRaises(ValueError, self.d.muhurle, S); self.assertTrue((self.d.acik / "dhcp" / "2026-12-23.log").exists())
    def test_satir_sonu_eksik_defter(self):
        self.doldur(); self.d.defter.write_bytes(self.d.defter.read_bytes().rstrip(b"\n")); self.d.ekle("dhcp", "x", an(23)); self.d.muhurle(S); self.assertEqual((self.d.dogrula()["durum"], len(self.d.defteri_oku()[0])), ("saglam", 4))
    def test_uzun_satir_isaretlenir(self):
        self.d.ekle("dhcp", "x" * 9000, an(20)); self.assertTrue((self.d.acik / "dhcp" / "2026-12-20.log").read_text().endswith("[KESILDI]\n"))
    def test_yazma_hatasi_gorunur(self):
        dur, t = threading.Event(), {"hata": ""}; p = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); p.bind(("127.0.0.1", 0)); port = p.getsockname()[1]; p.close(); self.doldur()
        i = threading.Thread(target=syslog_dinle, args=(self.d, "127.0.0.1", port, {"127.0.0.1": "dhcp"}, dur, lambda: an(21), t)); i.start(); time.sleep(.2)
        with self.assertLogs(level="ERROR"), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as g: g.sendto(b"x", ("127.0.0.1", port)); time.sleep(.3)
        self.assertTrue(i.is_alive()); dur.set(); i.join(); self.assertIn("mühürlendi", t["hata"])
    def test_kaliplar(self):
        for s, b in ((f"DHCPACK(br0) 10.0.0.1 {A} tel", "ver"), (f"x deassigned 10.0.0.1 from {A}", "birak"), (f"DHCPACK on 10.0.0.1 to {A} (tel) via e", "ver"), ("DHCPDISCOVER from x", None)):
            c = muhur.satir_coz(s); self.assertEqual(c and c[0], b, s)
    def test_paket_bagimsiz_dogrulama(self):
        self.doldur(); z = zipfile.ZipFile(io.BytesIO(self.d.paket(date(2026, 12, 20), date(2026, 12, 21), "10.0.0.5", "Örnek makam 1", S, True)))
        for s in z.read("SHA256SUMS").decode().splitlines(): h, a = s.split("  "); self.assertEqual(hashlib.sha256(z.read(a)).hexdigest(), h)
        onceki = "0" * 64
        for s in z.read("muhur-defteri.jsonl").decode().splitlines():
            k = json.loads(s); self.assertEqual(muhur.zincir_degeri(onceki, k), k["zincir"]); onceki = k["zincir"]
        self.assertEqual(len(z.read("eslesen-kayitlar.txt").decode().splitlines()), 4)
    def test_ip_paketi_baskasini_icermez(self):
        self.doldur((20,)); self.d.ekle("fw", f"src=10.0.0.6 mac={B}", an(21)); self.d.muhurle(S)
        z = zipfile.ZipFile(io.BytesIO(self.d.paket(date(2026, 12, 20), date(2026, 12, 21), "10.0.0.5", "a", S))); self.assertFalse([n for n in z.namelist() if n.startswith("kayitlar/")])
        self.assertNotIn(b"10.0.0.6", b"".join(z.read(n) for n in z.namelist()))
    def test_paket_ip_yok_tam_yok_reddedilir(self):
        self.doldur(); self.assertRaises(ValueError, self.d.paket, date(2026, 12, 20), date(2026, 12, 21), "", "a", S)
    def test_paket_baska_ozel_ip_maskelenir(self):
        self.d.ekle("firewall", "fw: izin src=10.0.0.5:4000 dst=10.0.0.77:443", an(20, 10)); self.doldur(gunler=(20,))
        z = zipfile.ZipFile(io.BytesIO(self.d.paket(date(2026, 12, 20), date(2026, 12, 20), "10.0.0.5", "a", S))); m = z.read("eslesen-kayitlar.txt").decode()
        self.assertIn("10.0.0.5", m); self.assertNotIn("10.0.0.77", m); self.assertIn("x.x.x.x", m)
    def test_paket_baska_mac_ve_oda_maskelenir(self):
        self.d.ekle("misafir-wifi", f"hotspot: oturum acildi ip=10.0.0.5 mac={A} oda=204", an(20, 10))
        self.d.ekle("misafir-wifi", "hotspot: ag-ici fw src=10.0.0.9 mac=02:aa:bb:cc:dd:ee oda=305 dst=10.0.0.5", an(20, 11)); self.doldur(gunler=(20,))
        z = zipfile.ZipFile(io.BytesIO(self.d.paket(date(2026, 12, 20), date(2026, 12, 20), "10.0.0.5", "a", S))); m = z.read("eslesen-kayitlar.txt").decode()
        self.assertIn(A, m); self.assertIn("oda=204", m); self.assertNotIn("02:aa:bb:cc:dd:ee", m); self.assertNotIn("oda=305", m); self.assertNotIn("10.0.0.9", m)
    def test_paket_bozuk_gunde_verilmez(self):
        self.doldur(); self.arsiv(21).write_bytes(b"x"); self.assertRaises(ValueError, self.d.paket, date(2026, 12, 20), date(2026, 12, 22), "", "a", S)
    def test_paket_ip_onek_karismaz(self):
        self.d.ekle("fw", "src=10.0.0.50:1", an(20)); self.d.ekle("fw", "src=10.0.0.5:1", an(20)); self.d.muhurle(S)
        z = zipfile.ZipFile(io.BytesIO(self.d.paket(date(2026, 12, 20), date(2026, 12, 20), "10.0.0.5", "a", S))); self.assertEqual(z.read("eslesen-kayitlar.txt").count(b"\n"), 1)
    def test_syslog_gercek_udp(self):
        dur = threading.Event(); p = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); p.bind(("127.0.0.1", 0)); port = p.getsockname()[1]; p.close()
        i = threading.Thread(target=syslog_dinle, args=(self.d, "127.0.0.1", port, {"127.0.0.1": "dhcp"}, dur, lambda: an(20))); i.start(); time.sleep(.2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as g: g.sendto(f"<30>dhcpd: DHCPACK on 10.0.0.5 to {A} via x".encode(), ("127.0.0.1", port))
        time.sleep(.3); dur.set(); i.join(); self.assertEqual(self.kim("10.0.0.5", an(20, 13))[0][0], A)

class Surec(unittest.TestCase):
    def test_tek_yazici(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as t:
            f = tek_yazici(Path(t)); self.assertRaises(SystemExit, tek_yazici, Path(t)); f.close(); tek_yazici(Path(t)).close()

class Web(unittest.TestCase):
    @classmethod
    def setUpClass(c):
        c.t = tempfile.TemporaryDirectory(); os.environ["SISTEK_PAROLA"] = "deneme"; c.app = uygulama_olustur(c.t.name, {"saat": lambda: S}, demo=True)
        demo.hazirla(c.app.extensions["depo"], S); c.i = c.app.test_client(); c.b = {"Authorization": "Basic " + b64encode(b"a:deneme").decode()}
    @classmethod
    def tearDownClass(c): del os.environ["SISTEK_PAROLA"]; c.t.cleanup()
    def test_giris(self):
        self.assertEqual(self.i.get("/").status_code, 401); self.assertEqual(self.i.get("/saglik").json, {"durum": "tamam"}); self.assertEqual(self.i.get("/", headers=self.b).status_code, 200)
    def test_saglik_toplama_hatasi(self):
        t = self.app.extensions["toplama"]; t["hata"] = "<b>disk"; self.assertEqual(self.i.get("/saglik").status_code, 503); self.assertIn("&lt;b&gt;disk", self.i.get("/", headers=self.b).text); t["hata"] = ""
    def test_baska_kaynak(self):
        for h in ({"Origin": "http://kotu.test"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}): self.assertEqual(self.i.post("/tanik", headers={**self.b, **h}).status_code, 403)
    def test_kacis(self):
        r = self.i.post("/tanik", data={"kod": '"><script>x'}, headers=self.b); self.assertNotIn("<script>", r.text); self.assertEqual(r.status_code, 400)
    def test_sorgu_ve_bozuk_girdi(self):
        self.assertIn("kayıtlı cihaz", self.i.post("/sorgu", data={"ip": "10.20.0.25", "an": "2026-12-24T16:00"}, headers=self.b).text)
        for ip, a in (("x", "2026-12-24T16:00"), ("10.20.0.25", "x"), ("10.20.0.25", "2027-01-01T00:00"), ("10.20.0.25", "0001-01-01T00:00")): self.assertEqual(self.i.post("/sorgu", data={"ip": ip, "an": a}, headers=self.b).status_code, 400, (ip, a))
    def test_kurcalama(self):
        self.assertIn("Doğrulama tutmadı", self.i.post("/deneme", data={"is": "boz"}, headers=self.b).text); self.assertEqual(self.i.post("/paket", data={"bas": "2026-12-23", "son": "2026-12-25", "talep": "a"}, headers=self.b).status_code, 400)
        self.assertNotIn("Doğrulama tutmadı", self.i.post("/deneme", data={"is": "geri"}, headers=self.b).text); self.assertEqual(self.i.post("/paket", data={"bas": "2026-12-23", "son": "2026-12-25", "talep": "a", "tam": "1"}, headers=self.b).mimetype, "application/zip")
    def test_paket_bozuk_girdi(self):
        for v in ({"bas": "x", "son": "x", "talep": "a"}, {"bas": "2026-12-24", "son": "2026-12-25", "talep": " "}, {"bas": "2026-12-24", "son": "2026-12-25", "talep": "a", "ip": "z"}): self.assertEqual(self.i.post("/paket", data=v, headers=self.b).status_code, 400)

if __name__ == "__main__": unittest.main()
