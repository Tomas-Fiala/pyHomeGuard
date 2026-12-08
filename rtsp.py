"""Read an SDP stream description from the HomeGuard RTSP service."""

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
        raise RtspError("The RTSP response is invalid or missing.")
    headers = parse_headers(socket_file)
    if headers.get("CSeq") != str(sequence):
        raise RtspError("The RTSP response has an unexpected sequence number.")
    length = int(headers.get("Content-Length", "0"))
    if not 0 <= length <= 65_536:
        raise RtspError("The RTSP response length is unsupported.")
    body = socket_file.read(length)
    if len(body) != length:
        raise RtspError("The RTSP response is incomplete.")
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
        raise RtspError(f"The recorder returned RTSP status {status}.")
    if not body.startswith(b"v=0"):
        raise RtspError("The recorder did not return an SDP stream description.")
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
        raise RtspError("The recorder did not offer RTSP Digest authentication.")

    if any(char in username for char in '\r\n"\\'):
        raise RtspError("The username contains a character unsupported by RTSP Digest.")
    request = Request(url, method="DESCRIBE")
    request.selector = url
    auth = HTTPDigestAuthHandler()
    auth.add_password(challenge.get("realm"), url, username, password)
    value = auth.get_authorization(request, challenge)
    if not value or "\r" in value or "\n" in value:
        raise RtspError("The RTSP Digest challenge has an unsupported format.")
    return value
