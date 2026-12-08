#!/usr/bin/env python3
"""Diagnostika a nastavení rekordéru HomeGuard v místní síti."""

import argparse
import asyncio
import json
import socket
import sys
from pathlib import Path

from recorder_settings import GENERAL_FIELDS, SECTIONS, SettingsError, read_settings, update_general


PORT = 9000
LOGIN_FILE = Path(__file__).with_name("login.txt")
PREFERENCES = LOGIN_FILE.with_name(".homeguard-gui.json")


def configured_host():
    try:
        host = json.loads(PREFERENCES.read_text(encoding="utf-8"))["host"]
    except (OSError, ValueError, TypeError, KeyError):
        return ""
    return host if isinstance(host, str) else ""


def load_credentials(path):
    with path.open(encoding="utf-8-sig") as file:
        username = file.readline().rstrip("\n")
        password = file.readline().rstrip("\n")
    if not username or not password:
        raise ValueError("První dva řádky musí obsahovat jméno a heslo.")
    return username, password


def probe(args):
    reached = False
    ports = ((args.web_port, "web"), (args.port, "klient"), (args.rtsp_port, "RTSP"))
    for port, service in ports:
        try:
            with socket.create_connection((args.host, port), timeout=3):
                print(f"{port:5}  {service:7}  TCP připojeno")
                reached = True
        except OSError as error:
            print(f"{port:5}  {service:7}  {error.strerror or str(error)}")
    return 0 if reached else 1


async def tcp_identity(client, username, password):
    try:
        await client.connect()
        await client.authenticate(username, password)
        info = client.device_info
        if info is None:
            return {"authenticated": True}
        return {
            "authenticated": True,
            "model": info.model,
            "name": info.name,
            "firmware": info.firmware_version,
            "channels": info.channel_count,
        }
    finally:
        await client.close()


async def web_identity(client):
    try:
        await client.login()
        # Firmware vrací klíč "web". Veřejný parser pyswann vyžaduje "http_port".
        info, _ = await client._post("/API/SystemInfo/Base/Get")
        return {
            "authenticated": True,
            "model": info.get("device_type"),
            "name": info.get("device_name"),
            "hardware": info.get("hardware_version"),
            "firmware": info.get("software_version"),
        }
    finally:
        await client.close()


async def web_settings(client, args):
    try:
        if args.command == "set-general":
            changes = {
                field: getattr(args, field)
                for field in GENERAL_FIELDS
                if getattr(args, field) is not None
            }
            return await update_general(client, changes)
        return await read_settings(client, args.section, limits=args.range, channel=args.channel)
    finally:
        await client.close()


def print_recorder_data(args, username, password):
    try:
        from swann import SwannClient
        from swann.exceptions import AuthenticationError, RemoteClosedError, SwannError
        from swann.http import SwannHttpClient
    except ImportError:
        print("Chybí knihovna pyswann. Nainstalujte requirements.txt do virtuálního prostředí.", file=sys.stderr)
        return 2
    port = args.port if args.tcp else args.web_port
    try:
        if args.tcp:
            client = SwannClient(
                args.host,
                port,
                tcp_primary=True,
                http_port=None,
                connect_timeout=5,
                response_timeout=6,
            )
            result = asyncio.run(tcp_identity(client, username, password))
        else:
            client = SwannHttpClient(
                args.host, port, username=username, password=password, timeout=5
            )
            if args.command == "info":
                result = asyncio.run(web_identity(client))
            else:
                result = asyncio.run(web_settings(client, args))
    except AuthenticationError as error:
        # Knihovna odvozuje tento popis z typu a kódu odpovědi rekordéru.
        print(f"Přihlášení se nezdařilo ({error}).", file=sys.stderr)
        return 1
    except RemoteClosedError:
        print(f"Rekordér na portu {port} ukončil spojení bez odpovědi na přihlášení.", file=sys.stderr)
        return 1
    except TimeoutError:
        print("Rekordér neodpověděl v časovém limitu.", file=sys.stderr)
        return 1
    except SettingsError as error:
        print(error, file=sys.stderr)
        return 1
    except (SwannError, OSError, ValueError) as error:
        print(f"Operace na portu {port} se nezdařila ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def print_stream(args, username, password):
    from http.client import HTTPException

    from rtsp import RtspError, describe_stream

    try:
        result = describe_stream(
            args.host, args.rtsp_port, args.channel or 1, args.substream, username, password
        )
    except RtspError as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, HTTPException) as error:
        print(f"Dotaz RTSP se nezdařil ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=configured_host(), help="adresa rekordéru")
    parser.add_argument("--port", type=int, default=PORT, help="klientský TCP port (výchozí 9000)")
    parser.add_argument("--web-port", type=int, default=80)
    parser.add_argument("--tcp", action="store_true", help="u příkazu info použít klientský protokol")
    parser.add_argument("--login-file", type=Path, default=LOGIN_FILE)
    parser.add_argument("--rtsp-port", type=int, default=554)
    parser.add_argument("--channel", type=int, help="kanál od 1 pro RTSP, OSD nebo detekci pohybu")
    parser.add_argument("--substream", action="store_true", help="dotaz na vedlejší RTSP stream")
    parser.add_argument("--section", choices=SECTIONS, help="skupina parametrů u příkazu settings")
    parser.add_argument("--range", action="store_true", help="povolené hodnoty u příkazu settings")
    parser.add_argument("--device-name", help="název rekordéru pro set-general")
    parser.add_argument("--menu-timeouts", type=int, help="časový limit menu v sekundách")
    parser.add_argument("--session-timeout", type=int, help="časový limit webové relace")
    parser.add_argument(
        "--preview-session-timeout",
        action=argparse.BooleanOptionalAction,
        help="zapnout nebo vypnout časový limit živého náhledu",
    )
    parser.add_argument("command", choices=("probe", "info", "rtsp", "settings", "set-general"))
    args = parser.parse_args()
    if not args.host:
        parser.error("Použij --host nebo nastav IP adresu v grafickém klientu.")
    for port_option in ("port", "web_port", "rtsp_port"):
        if not 1 <= getattr(args, port_option) <= 65535:
            parser.error(f"--{port_option.replace('_', '-')} musí být v rozsahu 1 až 65535")
    if args.channel is not None and not 1 <= args.channel <= 99:
        parser.error("--channel musí být v rozsahu 1 až 99")
    if args.tcp and args.command != "info":
        parser.error("--tcp se používá s příkazem info")
    has_changes = any(getattr(args, field) is not None for field in GENERAL_FIELDS)
    if (args.command == "set-general") != has_changes:
        parser.error("Parametry pro zápis se používají s příkazem set-general a vyžadují alespoň jednu změnu.")
    if args.command == "settings":
        args.section = args.section or "general"
        if args.channel is not None and (args.section not in ("osd", "motion") or args.range):
            parser.error("--channel lze použít pro aktuální hodnoty osd nebo motion")
    elif args.section or args.range:
        parser.error("--section a --range se používají s příkazem settings")
    if args.command == "probe":
        return probe(args)
    try:
        username, password = load_credentials(args.login_file)
    except (OSError, ValueError):
        print(
            "Soubor s přihlašovacími údaji musí být čitelný UTF-8 "
            "a obsahovat jméno a heslo na prvních dvou řádcích.",
            file=sys.stderr,
        )
        return 2
    if args.command == "rtsp":
        return print_stream(args, username, password)
    return print_recorder_data(args, username, password)


if __name__ == "__main__":
    sys.exit(main())
