"""Transcribe a publicly reachable media URL via Supadata, with multi-key
failover (same keys as the other bots, read live from shared_config).
Used to turn an uploaded video into a transcript, so a caption can be written
from what the video actually says."""

import time

import requests

from zernio import _shared_config

BASE = "https://api.supadata.ai/v1"
_FAILOVER = {401, 402, 429}  # bad key / no credit / rate-limited -> try next key


def _keys():
    multi = _shared_config("supadata_api_keys", "SUPADATA_API_KEYS")
    raw = multi if (multi and multi.strip()) else _shared_config("supadata_api_key", "SUPADATA_API_KEY")
    keys = []
    for part in (raw or "").replace("\n", ",").replace(";", ",").split(","):
        part = part.strip()
        if part and part not in keys:
            keys.append(part)
    return keys


def _transcribe_once(url, key, poll_seconds=120):
    headers = {"x-api-key": key}
    try:
        r = requests.get(f"{BASE}/transcript", params={"url": url, "text": "true"},
                         headers=headers, timeout=60)
    except requests.RequestException:
        return "fail", ""

    if r.status_code in _FAILOVER:
        return "exhausted", ""
    if r.status_code == 200:
        try:
            return "ok", (r.json().get("content") or "").strip()
        except Exception:
            return "fail", ""
    if r.status_code != 202:
        return "fail", ""

    # Async job: poll until done.
    try:
        job_id = r.json().get("jobId")
    except Exception:
        job_id = None
    if not job_id:
        return "fail", ""
    deadline = time.time() + poll_seconds
    while time.time() < deadline:
        time.sleep(2)
        try:
            p = requests.get(f"{BASE}/transcript/{job_id}", headers=headers, timeout=60)
        except requests.RequestException:
            return "fail", ""
        if p.status_code in _FAILOVER:
            return "exhausted", ""
        if p.status_code == 202:
            continue
        if p.status_code != 200:
            return "fail", ""
        try:
            d = p.json()
        except Exception:
            return "fail", ""
        status = d.get("status")
        if status in ("failed", "error"):
            return "fail", ""
        content = d.get("content")
        if content is not None and (status in (None, "completed", "done", "succeeded")):
            return "ok", (content or "").strip()
        # still processing -> keep polling
    return "fail", ""


def transcribe_url(url):
    """Return the transcript text, or '' if it couldn't be produced."""
    keys = _keys()
    if not keys:
        return ""
    for index, key in enumerate(keys):
        outcome, text = _transcribe_once(url, key)
        if outcome == "exhausted" and index < len(keys) - 1:
            continue
        return text or ""
    return ""
