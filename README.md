# pyHomeGuard

Linuxový klient pro rekordéry HomeGuard. Ověřený model je **HGDVK4400S** s firmwarem **V8.1.0-20210716**.

## Spuštění na Linuxu

Grafické rozhraní vyžaduje Python 3.12 nebo novější, GTK 4, PyGObject a podporu Cairo v PyGObject. Na Debianu nebo Ubuntu jsou to například balíčky `python3-venv`, `python3-gi`, `python3-gi-cairo` a `gir1.2-gtk-4.0`.

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python homeguard_gui.py
```

V okně otevři **Nastavení připojení** a zadej IP adresu, přihlašovací jméno a heslo rekordéru. Klient ukládá jméno a heslo do místního souboru `login.txt` v prostém textu a IP adresu do `.homeguard-gui.json`. Git oba soubory ignoruje.

Dvojklik na náhled otevře hlavní stream přes celou obrazovku. Klávesa **Esc** vrátí přehled. Pravé tlačítko mění poměr stran náhledu. Tlačítko **Vzdálené parametry** otevře nastavení rekordéru přes jeho webové API. Video se přehrává přes RTSP.

## Příkazový klient

Příkazový klient načítá jméno a heslo z prvních dvou řádků `login.txt`. Použije IP adresu uloženou grafickým klientem, případně je možné zadat vlastní adresu pomocí `--host`.

```bash
.venv/bin/python homeguard.py info
.venv/bin/python homeguard.py settings --section motion --channel 1
.venv/bin/python homeguard.py rtsp --channel 1 --substream
```
