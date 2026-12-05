"""Qiniu QVS dynamic stream URL resolver."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from urllib.parse import urlparse

import httpx

QVS_API_BASE = "https://qvs.qiniuapi.com"


def sign_qiniu_v2(
    access_key: str,
    secret_key: str,
    method: str,
    url: str,
    content_type: str | None = None,
    body: str = "",
) -> str:
    """Compute a Qiniu V2 management Authorization header value."""
    parsed = urlparse(url)
    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"

    lines = [f"{method.upper()} {path_and_query}", f"Host: {parsed.netloc}"]
    if content_type:
        lines.append(f"Content-Type: {content_type}")

    signing_str = "\n".join(lines) + "\n\n"
    if body and content_type and content_type != "application/octet-stream":
        signing_str += body

    digest = hmac.new(
        secret_key.encode("utf-8"),
        signing_str.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    encoded = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"Qiniu {access_key}:{encoded}"


def redact_stream_url(url: str) -> str:
    """Strip query string (which may carry auth tokens) before logging."""
    return url.split("?", 1)[0]


def fetch_qvs_rtmp_url(
    access_key: str,
    secret_key: str,
    namespace_id: str,
    stream_id: str,
    play_ip: str = "127.0.0.1",
    timeout: float = 10.0,
    api_base: str = QVS_API_BASE,
) -> tuple[str, bool | None]:
    """Query Qiniu QVS API for the latest dynamic RTMP play URL.

    Returns:
        (rtmp_url, online_state)
    """
    url = f"{api_base.rstrip('/')}/v1/namespaces/{namespace_id}/streams/{stream_id}/urls"
    content_type = "application/json"
    raw_body = json.dumps({"playIp": play_ip}, separators=(",", ":"))
    auth = sign_qiniu_v2(
        access_key=access_key,
        secret_key=secret_key,
        method="POST",
        url=url,
        content_type=content_type,
        body=raw_body,
    )
    headers = {
        "Authorization": auth,
        "Content-Type": content_type,
    }
    resp = httpx.post(url, content=raw_body.encode("utf-8"), headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    rtmp_url = (data.get("playUrls") or {}).get("rtmp")
    if not rtmp_url:
        raise ValueError(f"QVS response missing playUrls.rtmp: keys={sorted(data.keys())}")
    return str(rtmp_url), data.get("onlineState")
