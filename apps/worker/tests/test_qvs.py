"""Tests for Qiniu QVS signing, dynamic URL resolution, and capture refresh."""

from __future__ import annotations

import base64
import hashlib
import hmac
from unittest.mock import MagicMock, patch

import httpx
import numpy as np
import pytest

from src.capture import CAPTURE_HEIGHT, CAPTURE_WIDTH, capture_frames
from src.qvs import fetch_qvs_rtmp_url, redact_stream_url, sign_qiniu_v2


class TestSignQiniuV2:
    def test_matches_qiniu_v2_spec(self):
        url = "https://qvs.qiniuapi.com/v1/namespaces/project_meow/streams/camera_food/urls"
        body = '{"playIp":"127.0.0.1"}'
        expected_signing = (
            "POST /v1/namespaces/project_meow/streams/camera_food/urls\n"
            "Host: qvs.qiniuapi.com\n"
            "Content-Type: application/json\n\n"
            '{"playIp":"127.0.0.1"}'
        )
        expected_sig = base64.urlsafe_b64encode(
            hmac.new(b"test-sk", expected_signing.encode("utf-8"), hashlib.sha1).digest()
        ).decode("ascii")

        token = sign_qiniu_v2(
            access_key="test-ak",
            secret_key="test-sk",
            method="POST",
            url=url,
            content_type="application/json",
            body=body,
        )
        assert token == f"Qiniu test-ak:{expected_sig}"


class TestFetchQvsRtmpUrl:
    def test_returns_rtmp_url_and_online_state(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "playUrls": {
                "rtmp": "rtmp://124.236.65.35:2045/project_meow/camera_food?token=abc",
            },
            "onlineState": True,
        }
        with patch("src.qvs.httpx.post", return_value=mock_resp) as mock_post:
            url, online = fetch_qvs_rtmp_url(
                access_key="ak",
                secret_key="sk",
                namespace_id="project_meow",
                stream_id="camera_food",
                play_ip="127.0.0.1",
            )

        assert url == "rtmp://124.236.65.35:2045/project_meow/camera_food?token=abc"
        assert online is True
        mock_resp.raise_for_status.assert_called_once()
        call_kwargs = mock_post.call_args.kwargs
        assert call_kwargs["content"] == b'{"playIp":"127.0.0.1"}'
        assert call_kwargs["headers"]["Authorization"].startswith("Qiniu ak:")
        assert call_kwargs["headers"]["Content-Type"] == "application/json"

    def test_raises_when_rtmp_missing(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"playUrls": {}}
        with patch("src.qvs.httpx.post", return_value=mock_resp):
            with pytest.raises(ValueError, match="missing playUrls.rtmp"):
                fetch_qvs_rtmp_url("ak", "sk", "ns", "st")

    def test_propagates_http_errors(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "401", request=MagicMock(), response=MagicMock()
        )
        with patch("src.qvs.httpx.post", return_value=mock_resp):
            with pytest.raises(httpx.HTTPStatusError):
                fetch_qvs_rtmp_url("ak", "sk", "ns", "st")


class TestRedactStreamUrl:
    def test_strips_query_token(self):
        assert (
            redact_stream_url("rtmp://1.2.3.4:2045/ns/st?e=123&token=secret")
            == "rtmp://1.2.3.4:2045/ns/st"
        )


class TestCaptureDynamicRefresh:
    def test_refreshes_url_on_startup_and_reconnect(self):
        frame_bytes = np.zeros((CAPTURE_HEIGHT, CAPTURE_WIDTH, 3), dtype=np.uint8).tobytes()
        resolved_urls = iter([
            "rtmp://new-ip-1:2045/project_meow/camera_food",
            "rtmp://new-ip-2:2045/project_meow/camera_food",
        ])
        seen_urls: list[str] = []

        def fake_create(url: str, fps_interval=None):
            seen_urls.append(url)
            proc = MagicMock()
            proc.stdout = MagicMock()
            proc.stderr = MagicMock()
            proc.stderr.read.return_value = b"Input/output error\n"
            return proc

        # First call returns EOF (disconnect), second returns a full frame
        read_results = iter([b"", frame_bytes])

        with (
            patch("src.capture.create_ffmpeg_process", side_effect=fake_create),
            patch("src.capture._read_exact", side_effect=lambda *a, **k: next(read_results)),
            patch("src.capture.time.sleep"),
        ):
            gen = capture_frames(
                "rtmp://old-ip:2045/project_meow/camera_food",
                fps_interval=2,
                url_resolver=lambda: next(resolved_urls),
                refresh_cooldown=0.0,
            )
            frame = next(gen)
            gen.close()

        assert frame.shape == (CAPTURE_HEIGHT, CAPTURE_WIDTH, 3)
        assert seen_urls == [
            "rtmp://new-ip-1:2045/project_meow/camera_food",
            "rtmp://new-ip-2:2045/project_meow/camera_food",
        ]

    def test_falls_back_to_current_url_when_resolver_fails(self):
        frame_bytes = np.zeros((CAPTURE_HEIGHT, CAPTURE_WIDTH, 3), dtype=np.uint8).tobytes()
        seen_urls: list[str] = []

        def fake_create(url: str, fps_interval=None):
            seen_urls.append(url)
            proc = MagicMock()
            proc.stdout = MagicMock()
            proc.stderr = MagicMock()
            proc.stderr.read.return_value = b""
            return proc

        with (
            patch("src.capture.create_ffmpeg_process", side_effect=fake_create),
            patch("src.capture._read_exact", return_value=frame_bytes),
        ):
            gen = capture_frames(
                "rtmp://fallback:2045/project_meow/camera_food",
                fps_interval=2,
                url_resolver=MagicMock(side_effect=RuntimeError("API down")),
            )
            frame = next(gen)
            gen.close()

        assert frame.shape == (CAPTURE_HEIGHT, CAPTURE_WIDTH, 3)
        assert seen_urls == ["rtmp://fallback:2045/project_meow/camera_food"]
