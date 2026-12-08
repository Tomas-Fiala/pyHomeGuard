"""Načtení popisu streamu (SDP) z RTSP služby HomeGuard."""

import re
import socket
from http.client import parse_headers
from urllib.request import (
    HTTPDigestAuthHandler,
    Request,
    parse_http_list,
    parse_keqv_list,
)


class RtspError(Exception):
    pass


def describe(socket_file, url, sequence, authorization=None):
    request = [
        f"DESCRIBE {url} RTSP/1.0",
        f"CSeq: {sequence}",
        "Accept: application/sdp",
    ]
    if authorization:
        request.append(f"Authorization: Digest {authorization}")
    socket_file.write(("\r\n".join(request) + "\r\n\r\n").encode("utf-8"))
    socket_file.flush()

    status_line = socket_file.readline(1024)
    if not (match := re.fullmatch(rb"RTSP/1\.0 (\d{3}) [^\r\n]*\r\n", status_line)):
        raise RtspError("Neplatná nebo chybějící odpověď RTSP.")
    headers = parse_headers(socket_file)
    if headers.get("CSeq") != str(sequence):
        raise RtspError("Odpověď RTSP má nesprávné pořadové číslo.")
    length = int(headers.get("Content-Length", "0"))
    if not 0 <= length <= 65_536:
        raise RtspError("Odpověď RTSP má nepodporovanou délku.")
    body = socket_file.read(length)
    if len(body) != length:
        raise RtspError("Neúplná odpověď RTSP.")
    return int(match[1]), headers, body


def stream_url(host, port, channel, substream):
    address = f"[{host}]" if ":" in host else host
    return f"rtsp://{address}:{port}/ch{channel:02d}/{int(substream)}"


def describe_stream(host, port, channel, substream, username, password):
    url = stream_url(host, port, channel, substream)
    with socket.create_connection((host, port), timeout=5) as sock:
        with sock.makefile("rwb") as stream:
            status, headers, body = describe(stream, url, 1)
            authenticated = status == 401
            if authenticated:
                status, _, body = describe(stream, url, 2, digest(headers, url, username, password))
    if status != 200:
        raise RtspError(f"Rekordér odpověděl stavem RTSP {status}.")
    if not body.startswith(b"v=0"):
        raise RtspError("Rekordér neposlal popis streamu ve formátu SDP.")
    codecs = re.findall(rb"(?im)^a=rtpmap:\d+ ([\w.+-]+)/\d+", body)
    return {
        "channel": channel,
        "stream": "sub" if substream else "main",
        "authenticated": authenticated,
        "codecs": [codec.decode("ascii") for codec in codecs],
    }


def digest(headers, url, username, password):
    for header in headers.get_all("WWW-Authenticate", []):
        scheme, _, parameters = header.partition(" ")
        if scheme.lower() == "digest":
            challenge = parse_keqv_list(parse_http_list(parameters))
            break
    else:
        raise RtspError("Rekordér nenabídl ověření RTSP Digest.")

    if any(char in username for char in '\r\n"\\'):
        raise RtspError("Uživatelské jméno obsahuje znak nepodporovaný v RTSP Digest.")
    request = Request(url, method="DESCRIBE")
    request.selector = url
    auth = HTTPDigestAuthHandler()
    auth.add_password(challenge.get("realm"), url, username, password)
    value = auth.get_authorization(request, challenge)
    if not value or "\r" in value or "\n" in value:
        raise RtspError("Výzva RTSP Digest má nepodporovaný formát.")
    return value
