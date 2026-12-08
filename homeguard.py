#!/usr/bin/env python3
"""Diagnose and configure a HomeGuard recorder on the local network."""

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
        raise ValueError("The first two lines must contain the username and password.")
    return username, password


def probe(args):
    reached = False
    ports = ((args.web_port, "web"), (args.port, "klient"), (args.rtsp_port, "RTSP"))
    for port, service in ports:
        try:
            with socket.create_connection((args.host, port), timeout=3):
                print(f"{port:5}  {service:7}  TCP connected")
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
        # This firmware returns "web". The public pyswann parser expects "http_port".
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
        print("pyswann is missing. Install the packages in requirements.txt in the virtual environment.", file=sys.stderr)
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
        # The library formats this message from the recorder's response type and code.
        print(f"Login failed ({error}).", file=sys.stderr)
        return 1
    except RemoteClosedError:
        print(f"The recorder closed the connection on port {port} without responding to the login request.", file=sys.stderr)
        return 1
    except TimeoutError:
        print("The recorder did not respond in time.", file=sys.stderr)
        return 1
    except SettingsError as error:
        print(error, file=sys.stderr)
        return 1
    except (SwannError, OSError, ValueError) as error:
        print(f"The operation on port {port} failed ({type(error).__name__}).", file=sys.stderr)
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
        print(f"The RTSP request failed ({type(error).__name__}).", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=configured_host(), help="recorder address")
    parser.add_argument("--port", type=int, default=PORT, help="client TCP port (default: 9000)")
    parser.add_argument("--web-port", type=int, default=80)
    parser.add_argument("--tcp", action="store_true", help="use the client protocol with info")
    parser.add_argument("--login-file", type=Path, default=LOGIN_FILE)
    parser.add_argument("--rtsp-port", type=int, default=554)
    parser.add_argument("--channel", type=int, help="channel for RTSP, OSD, or motion detection, starting at 1")
    parser.add_argument("--substream", action="store_true", help="request the RTSP substream")
    parser.add_argument("--section", choices=SECTIONS, help="section to read with settings")
    parser.add_argument("--range", action="store_true", help="show allowed values with settings")
    parser.add_argument("--device-name", help="recorder name for set-general")
    parser.add_argument("--menu-timeouts", type=int, help="menu timeout in seconds")
    parser.add_argument("--session-timeout", type=int, help="web session timeout")
    parser.add_argument(
        "--preview-session-timeout",
        action=argparse.BooleanOptionalAction,
        help="enable or disable the live view timeout",
    )
    parser.add_argument("command", choices=("probe", "info", "rtsp", "settings", "set-general"))
    args = parser.parse_args()
    if not args.host:
        parser.error("Use --host or configure the recorder IP address in the desktop client.")
    for port_option in ("port", "web_port", "rtsp_port"):
        if not 1 <= getattr(args, port_option) <= 65535:
            parser.error(f"--{port_option.replace('_', '-')} must be between 1 and 65535")
    if args.channel is not None and not 1 <= args.channel <= 99:
        parser.error("--channel must be between 1 and 99")
    if args.tcp and args.command != "info":
        parser.error("--tcp is available with info")
    has_changes = any(getattr(args, field) is not None for field in GENERAL_FIELDS)
    if (args.command == "set-general") != has_changes:
        parser.error("Write options require set-general, and set-general requires at least one write option.")
    if args.command == "settings":
        args.section = args.section or "general"
        if args.channel is not None and (args.section not in ("osd", "motion") or args.range):
            parser.error("--channel can filter current osd or motion settings")
    elif args.section or args.range:
        parser.error("--section and --range are available with settings")
    if args.command == "probe":
        return probe(args)
    try:
        username, password = load_credentials(args.login_file)
    except (OSError, ValueError):
        print(
            "The credentials file must be readable UTF-8 "
            "and contain the username and password on its first two lines.",
            file=sys.stderr,
        )
        return 2
    if args.command == "rtsp":
        return print_stream(args, username, password)
    return print_recorder_data(args, username, password)


if __name__ == "__main__":
    sys.exit(main())
