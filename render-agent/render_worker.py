#!/usr/bin/env python3
"""Media Factory render agent.

Claims one job at a time from the Media Factory cloud control plane, downloads the
approved storyboard's assets, assembles the MP4 with FFmpeg, audits every scene,
and uploads the result. It never invents a status: progress values come from real
render steps, and a job only completes when the validation report passes.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VERSION = "1.0.0"
QUALITY_GATES = (90, 95)
DEFAULT_GATE = 95
FPS = 24
ARTIFACT_LIMIT = 120 * 1024 * 1024
HTTP_TIMEOUT = 90


def now_ms() -> int:
    return int(time.time() * 1000)


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def normalize_gate(value: Any) -> int:
    try:
        gate = int(float(value))
    except (TypeError, ValueError):
        gate = DEFAULT_GATE
    return min(QUALITY_GATES) if gate < DEFAULT_GATE else max(QUALITY_GATES)


def redact(text: Any, secrets: List[str]) -> str:
    out = str(text or "")
    for secret in secrets:
        if secret:
            out = out.replace(secret, "••••")
    return out


class Http:
    """Minimal JSON/download helper with the worker bearer token."""

    def __init__(self, origin: str, token: str):
        self.origin = origin.rstrip("/")
        self.token = token
        self.secrets = [token]

    def _request(self, method: str, url: str, body: Optional[bytes] = None,
                 headers: Optional[Dict[str, str]] = None,
                 timeout: int = HTTP_TIMEOUT):
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", f"Bearer {self.token}")
        # Cloudflare rejects the stock python-urllib agent with error 1010.
        request.add_header("User-Agent", f"MediaFactoryRenderAgent/{VERSION}")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        return urllib.request.urlopen(request, timeout=timeout)

    def json(self, method: str, path: str, payload: Optional[dict] = None) -> Dict[str, Any]:
        body = json.dumps(payload or {}).encode("utf-8") if method != "GET" else None
        try:
            with self._request(method, self.origin + path, body,
                               {"Content-Type": "application/json"} if body else {}) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"ok": False, "error": f"HTTP {error.code}"}
            parsed.setdefault("_status", error.code)
            return parsed
        except Exception as error:  # network failure
            return {"ok": False, "error": redact(error, self.secrets)}
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "error": "non-JSON control-plane response"}

    def download(self, url: str, dest: Path) -> Path:
        if url.startswith("/"):
            url = self.origin + url
        use_auth = url.startswith(self.origin)
        request = urllib.request.Request(url, method="GET")
        if use_auth:
            request.add_header("Authorization", f"Bearer {self.token}")
        request.add_header("User-Agent", f"MediaFactoryRenderAgent/{VERSION}")
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response, dest.open("wb") as handle:
            shutil.copyfileobj(response, handle)
        if dest.stat().st_size == 0:
            raise RuntimeError(f"downloaded an empty file from {url[:120]}")
        return dest

    def upload(self, job_id: str, path: Path, kind: str, name: str, content_type: str) -> Dict[str, Any]:
        if path.stat().st_size > ARTIFACT_LIMIT:
            raise RuntimeError(f"{name} exceeds the {ARTIFACT_LIMIT // (1024 * 1024)} MB artifact limit")
        query = urllib.parse.urlencode({"kind": kind, "name": name})
        url = f"{self.origin}/api/worker/jobs/{job_id}/artifact?{query}"
        with self._request("PUT", url, path.read_bytes(), {"Content-Type": content_type}) as response:
            return json.loads(response.read().decode("utf-8", "replace"))


def find_binary(name: str) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for candidate in (f"/usr/bin/{name}", f"/usr/local/bin/{name}", f"/opt/homebrew/bin/{name}"):
        if Path(candidate).exists():
            return candidate
    return None


def ffmpeg(args: List[str], timeout: int = 1800) -> None:
    binary = find_binary("ffmpeg")
    if not binary:
        raise RuntimeError("ffmpeg is not installed on this agent")
    proc = subprocess.run([binary, "-y", "-hide_banner", "-loglevel", "error"] + args,
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + (proc.stderr or "").strip()[-600:])


def probe(path: Path) -> Dict[str, Any]:
    binary = find_binary("ffprobe")
    if not binary:
        return {"ok": False, "error": "ffprobe not installed"}
    proc = subprocess.run([binary, "-v", "error", "-print_format", "json",
                           "-show_format", "-show_streams", str(path)],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        return {"ok": False, "error": (proc.stderr or "")[:200]}
    data = json.loads(proc.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    duration = float((data.get("format") or {}).get("duration") or 0)
    return {
        "ok": True,
        "duration": duration,
        "codec": video.get("codec_name", ""),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "audio": {"codec": audio.get("codec_name", ""), "channels": audio.get("channels", 0)},
        "size": path.stat().st_size if path.exists() else 0,
    }


def pil_available() -> bool:
    try:
        import PIL  # noqa: F401
        return True
    except Exception:
        return False
