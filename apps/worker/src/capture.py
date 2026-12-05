"""RTMP stream capture via ffmpeg subprocess."""

from __future__ import annotations

import select
import subprocess
import time
from typing import Callable, Generator

import numpy as np

from .config import get_settings
from .qvs import redact_stream_url

# Output resolution after ffmpeg scale (original is 2560x1440)
CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720

# Timeout for detecting a stalled stream (seconds)
READ_TIMEOUT = 30


def create_ffmpeg_process(rtmp_url: str, fps_interval: int | None = None) -> subprocess.Popen:
    """Start ffmpeg process to read RTMP stream and output raw frames to stdout.

    Args:
        rtmp_url: RTMP stream URL
        fps_interval: Seconds between frames (default: from settings)
    """
    interval = fps_interval or get_settings().frame_interval
    vf = f"fps=1/{interval},scale={CAPTURE_WIDTH}:{CAPTURE_HEIGHT}"
    # rw_timeout: microseconds; abort if no data for 30s at network level
    rw_timeout = str(READ_TIMEOUT * 1_000_000)
    cmd = [
        "ffmpeg",
        "-rw_timeout", rw_timeout,
        "-i", rtmp_url,
        "-an",                    # no audio
        "-vf", vf,
        "-f", "rawvideo",
        "-pix_fmt", "bgr24",
        "-loglevel", "error",
        "-",                      # output to stdout
    ]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _read_exact(pipe, size: int, timeout: float) -> bytes:
    """Read exactly `size` bytes from pipe with a per-read timeout.

    Raises TimeoutError if no data arrives within `timeout` seconds.
    """
    buf = bytearray()
    while len(buf) < size:
        ready, _, _ = select.select([pipe], [], [], timeout)
        if not ready:
            raise TimeoutError(f"No data for {timeout}s")
        chunk = pipe.read(size - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _last_stderr_line(process: subprocess.Popen) -> str:
    """Return the last non-empty stderr line from an exited ffmpeg process."""
    if process.stderr is None:
        return ""
    try:
        raw = process.stderr.read()
    except Exception:
        return ""
    if not raw:
        return ""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def capture_frames(
    rtmp_url: str,
    fps_interval: int | None = None,
    url_resolver: Callable[[], str] | None = None,
    refresh_cooldown: float = 60.0,
) -> Generator[np.ndarray, None, None]:
    """Yield frames from an RTMP stream via ffmpeg.

    Each frame is scaled to CAPTURE_WIDTH x CAPTURE_HEIGHT.
    Automatically reconnects on stream stalls or disconnects. When `url_resolver`
    is provided, refreshes the dynamic stream URL on startup and on disconnects
    (rate-limited by `refresh_cooldown`).

    Args:
        rtmp_url: Fallback RTMP stream URL
        fps_interval: Override frame interval (seconds)
        url_resolver: Optional callable returning the latest stream URL
        refresh_cooldown: Minimum seconds between `url_resolver` calls

    Yields:
        numpy array (BGR, 1280x720) for each captured frame
    """
    frame_size = CAPTURE_WIDTH * CAPTURE_HEIGHT * 3
    # Allow more time for the first frame (connection + keyframe wait)
    first_frame_timeout = READ_TIMEOUT * 3
    interval = fps_interval or get_settings().frame_interval
    frame_timeout = max(READ_TIMEOUT, interval * 3)

    current_url = rtmp_url
    last_refresh = 0.0
    reconnect_delay = 5

    def _maybe_refresh(force: bool = False) -> None:
        nonlocal current_url, last_refresh
        if url_resolver is None:
            return
        now = time.monotonic()
        if not force and (now - last_refresh) < refresh_cooldown:
            return
        last_refresh = now
        try:
            resolved = url_resolver()
            if resolved and resolved != current_url:
                print(
                    f"[capture] Updated stream URL -> {redact_stream_url(resolved)}"
                )
                current_url = resolved
        except Exception as e:
            print(f"[capture] Dynamic URL refresh failed, keeping current URL: {e}")

    _maybe_refresh(force=True)

    while True:
        process = create_ffmpeg_process(current_url, fps_interval)
        first = True
        got_frame = False
        try:
            while True:
                timeout = first_frame_timeout if first else frame_timeout
                raw = _read_exact(process.stdout, frame_size, timeout)
                first = False
                if len(raw) != frame_size:
                    break
                got_frame = True
                reconnect_delay = 5
                frame = np.frombuffer(raw, dtype=np.uint8).reshape(
                    (CAPTURE_HEIGHT, CAPTURE_WIDTH, 3)
                )
                yield frame
        except TimeoutError as e:
            print(f"[capture] Stream stalled: {e}")
        except Exception as e:
            print(f"[capture] Stream error: {e}")
        finally:
            process.kill()
            process.wait()
            err_line = _last_stderr_line(process)
            if err_line:
                print(f"[capture] ffmpeg stderr: {err_line}")

        _maybe_refresh(force=False)
        print(f"[capture] Stream disconnected, reconnecting in {reconnect_delay}s...")
        time.sleep(reconnect_delay)
        if not got_frame:
            reconnect_delay = min(reconnect_delay * 2, 30)
