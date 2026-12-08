# pyHomeGuard

English · [Čeština](README.cs.md)

pyHomeGuard is a Linux client for viewing live video and managing HomeGuard recorders on a local network. It was developed with an **HGDVK4400S** recorder, hardware revision **DM-441**, and firmware **V8.1.0-20210716**. Compatibility with other models and firmware depends on their web API and RTSP support.

## Features

- View camera substreams in a grid. Double-click a preview to open its main stream full-screen, and press **Esc** to return to the overview.
- Right-click a preview to choose its original aspect ratio, 16:9, 4:3, or fill. The client remembers the setting for each channel.
- Open **Recorder settings** to read and change general settings, date and time, NTP, daylight saving time, on-screen display (OSD), and motion detection, including the detection area.
- Use the command-line client to check ports, identify the recorder, read its settings, and inspect RTSP stream metadata.

Video uses RTSP on port 554. Recorder settings use the web API on port 80.

## How the project started

The project began with an effort to connect to a home recorder from Linux. Static analysis of the Homeguardsafe PRO 5.31.1 Android APK helped identify how the app discovers supported settings, reads their current values, and submits changes. Playback and read requests were tested on the recorder. Settings writes were tested in a simulation.

**OpenAI Codex** helped analyze the APK, implement the client, and test the command-line tools, playback, and desktop interface.

## Installation on Linux

The desktop client requires Python 3.12 or newer, GTK 4, PyGObject, and Cairo support for PyGObject. On Debian or Ubuntu with Python 3.12 or newer as the system Python, install the following packages.

```bash
sudo apt install git python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-4.0
```

Clone the repository and create a virtual environment. The `--system-site-packages` flag makes the system GTK and Cairo packages available inside it. Cloning the private repository requires an authenticated GitHub account with access.

```bash
git clone https://github.com/Tomas-Fiala/pyHomeGuard.git
cd pyHomeGuard
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python homeguard_gui.py
```

## First connection

The interface starts in English. Use the language selector in the top-right corner to switch to **Čeština**. The client remembers the choice between launches.

Open **Connection settings** and enter the recorder's IP address, username, and password. The client saves the username and password as plain text in the local `login.txt` file. The recorder address and interface preferences are stored in `.homeguard-gui.json`. Git ignores both files.

## Command-line client

The command-line client reads the username and password from the first two lines of `login.txt`. It uses the IP address saved by the desktop client, or an address supplied through `--host`.

```bash
.venv/bin/python homeguard.py info
.venv/bin/python homeguard.py settings --section motion --channel 1
.venv/bin/python homeguard.py rtsp --channel 1 --substream
```
