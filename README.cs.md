# pyHomeGuard

[English](README.md) · Čeština

pyHomeGuard je linuxový klient pro živý náhled z rekordérů HomeGuard a úpravu jejich nastavení v místní síti. Vyvíjel se na rekordéru **HGDVK4400S** s hardwarem **DM-441** a firmwarem **V8.1.0-20210716**. Kompatibilita s jinými modely a verzemi firmwaru závisí na jejich webovém API a RTSP.

## Co klient umí

- V přehledu přehrává vedlejší streamy v mřížce. Dvojklik otevře hlavní stream vybraného kanálu přes celou obrazovku a **Esc** vrátí přehled.
- Pravým kliknutím na náhled lze zvolit původní poměr stran, 16:9, 4:3 nebo vyplnění celé plochy. Volba se ukládá pro každý kanál zvlášť.
- Přes **Vzdálené parametry** lze číst a upravovat obecné nastavení, datum a čas, NTP, letní čas, popisky kanálů (OSD) a detekci pohybu včetně výběru oblasti v mřížce.
- Příkazový klient umí ověřit dostupnost portů, přečíst identitu rekordéru, vypsat jeho nastavení a získat popis RTSP streamu.

Video používá RTSP na portu 554 a nastavení webové API na portu 80.

## Jak projekt vznikl

Projekt začal snahou připojit se k domácímu rekordéru z Linuxu. Výchozím bodem byla mobilní aplikace Homeguardsafe PRO 5.31.1 a vlastní rekordér. Statická analýza APK pomohla dohledat, jak si aplikace zjišťuje aktuální a povolené hodnoty parametrů a jak je ukládá. Čtecí požadavky a přehrávání se ověřily přímo na rekordéru. Zápis nastavení se zkoušel v simulaci.

Při vývoji byl použit **OpenAI Codex**. Pomohl s analýzou APK, implementací a testováním příkazového klienta, přehrávání i grafického rozhraní.

## Instalace na Linuxu

Pro grafické rozhraní je potřeba Python 3.12 nebo novější, GTK 4, PyGObject a podpora Cairo pro PyGObject. Na Debianu nebo Ubuntu se systémovým Pythonem 3.12 nebo novějším nainstaluj potřebné balíčky:

```bash
sudo apt install git python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-4.0
```

Naklonuj repozitář a vytvoř virtuální prostředí. Volba `--system-site-packages` zpřístupní systémové balíčky GTK a Cairo i uvnitř prostředí. Přístup do soukromého repozitáře vyžaduje přihlášení ke GitHubu.

```bash
git clone https://github.com/Tomas-Fiala/pyHomeGuard.git
cd pyHomeGuard
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python homeguard_gui.py
```

## První připojení

Výchozí jazyk je angličtina. Vpravo nahoře vyber **Čeština**. Volba se ukládá pro příští spuštění.

V okně otevři **Nastavení připojení** (v angličtině **Connection settings**) a zadej IP adresu, přihlašovací jméno a heslo rekordéru. Klient ukládá jméno a heslo do místního souboru `login.txt` v prostém textu a IP adresu do `.homeguard-gui.json`. Git oba soubory ignoruje.

## Příkazový klient

Příkazový klient načítá jméno a heslo z prvních dvou řádků `login.txt`. Použije IP adresu uloženou grafickým klientem, případně je možné zadat vlastní adresu pomocí `--host`.

```bash
.venv/bin/python homeguard.py info
.venv/bin/python homeguard.py settings --section motion --channel 1
.venv/bin/python homeguard.py rtsp --channel 1 --substream
```
