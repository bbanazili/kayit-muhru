"""Demo olmayan kipi uçtan uca dener: UDP syslog satırı gönderir, panelden sorgular."""
import base64, os, shutil, socket, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime
from pathlib import Path
K = Path(__file__).resolve().parents[1]
if (K / "veri").exists(): raise SystemExit("veri klasörü dolu; deneme yapılmadı")
P = "deneme-yalniz-yerel"; e = {**os.environ, "SISTEK_PAROLA": P}; komut = [sys.executable, "uygulama.py", "--port", "8122", "--syslog", "5514", "--cihaz", "127.0.0.1=dhcp"]
p = subprocess.Popen(komut, cwd=K / "kod", env=e, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
def iste(yol, veri=None):
    r = urllib.request.Request("http://127.0.0.1:8122" + yol, urllib.parse.urlencode(veri).encode() if veri else None, {"Authorization": "Basic " + base64.b64encode(f"a:{P}".encode()).decode()})
    try: return urllib.request.urlopen(r, timeout=5).read().decode()
    except urllib.error.HTTPError as h: return f"HTTP {h.code}"
try:
    for _ in range(60):
        try: print(iste("/saglik").strip()); break
        except OSError: time.sleep(.2)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as g: g.sendto(b"<30>dhcpd: DHCPACK on 10.0.0.5 to 02:00:00:00:00:0a via x", ("127.0.0.1", 5514))
    time.sleep(1.2); c = iste("/sorgu", {"ip": "10.0.0.5", "an": f"{datetime.now():%Y-%m-%dT%H:%M:%S}"})
    print("son görülen" in c and "02:00:00:00:00:0a" in c and "henüz mühürlenmedi" in c)
    i = subprocess.run([*komut[:3], "8123", *komut[4:]], cwd=K / "kod", env=e, capture_output=True, text=True, timeout=20); print("ikinci süreç:", i.returncode, i.stderr.strip()[-80:])
finally:
    p.terminate(); p.wait(5); shutil.rmtree(K / "veri", ignore_errors=True)
