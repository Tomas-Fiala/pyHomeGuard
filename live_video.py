"""Dekódování živého RTSP videa mimo vlákno grafického rozhraní."""

import threading
import time
from urllib.parse import quote

import av

from rtsp import stream_url


def playback_url(host, channel, substream, username, password):
    credentials = f"{quote(username, safe='')}:{quote(password, safe='')}"
    url = stream_url(host, 554, channel, substream)
    return f"rtsp://{credentials}@{url.removeprefix('rtsp://')}"


class VideoFeed:
    def __init__(self, host, channel, substream, username, password):
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._frame = None
        self._status = "Připojuji…"
        url = playback_url(host, channel, substream, username, password)
        threading.Thread(target=self._run, args=(url, substream), daemon=True).start()

    def close(self):
        self._stop.set()

    def take(self):
        with self._lock:
            frame, self._frame = self._frame, None
            return self._status, frame

    def _publish(self, status, frame=None):
        with self._lock:
            self._status = status
            self._frame = frame

    def _run(self, url, substream):
        while not self._stop.is_set():
            try:
                self._decode(url, substream)
            except av.error.HTTPUnauthorizedError:
                if not self._stop.is_set():
                    self._publish("Přístup odmítnut")
                return
            except (av.error.FFmpegError, OSError, ValueError):
                pass
            if self._stop.is_set():
                return
            self._publish("Signál nedostupný")
            if self._stop.wait(4):
                return
            self._publish("Připojuji…")

    def _decode(self, url, substream):
        with av.open(url, options={"rtsp_transport": "tcp"}, timeout=(5, 5)) as container:
            if not container.streams.video:
                return
            video = container.streams.video[0]
            video.codec_context.thread_count = 1 if substream else 2
            next_frame = 0.0
            for frame in container.decode(video):
                if self._stop.is_set():
                    return
                now = time.monotonic()
                if substream and now < next_frame:
                    continue
                next_frame = now + 0.08
                scale = min(1.0, 960 / frame.width, 540 / frame.height) if substream else 1.0
                rgb = frame.reformat(
                    width=max(1, round(frame.width * scale)),
                    height=max(1, round(frame.height * scale)),
                    format="rgb24",
                )
                plane = rgb.planes[0]
                self._publish("Živě", (rgb.width, rgb.height, plane.line_size, bytes(plane)))
