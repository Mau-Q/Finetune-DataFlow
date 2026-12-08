"""MinerU 4.0 upload/job client; no model inference runs on this machine."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request
import zipfile


def parse_pdf(api_url, source, archive, tier, timeout, log, progress=print, poll_seconds=3):
    base = api_url.rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path:
        raise ValueError("MinerU api_url must be an HTTP(S) origin without /v1 or another path")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    job_id = None

    def event(message):
        log.write(message + "\n")
        log.flush()
        progress(message)

    def request(path, body=None, method=None, headers=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"MinerU remote timeout; job_id={job_id}")
        url = urllib.parse.urljoin(base + "/", path)
        if urllib.parse.urlsplit(url).netloc != parsed.netloc or urllib.parse.urlsplit(url).scheme != parsed.scheme:
            raise ValueError("MinerU returned a URL outside the configured API origin")
        headers = dict(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        with opener.open(req, timeout=min(60, remaining)) as response:
            data = response.read()
            if "json" in response.headers.get("Content-Type", ""):
                return json.loads(data)
            return data

    pdf = Path(source).read_bytes()
    sha = hashlib.sha256(pdf).hexdigest()
    event(f"MinerU remote upload: {len(pdf)} bytes, tier={tier}")
    upload = request("/v1/uploads", {"filename": Path(source).name, "bytes": len(pdf),
                     "mime_type": "application/pdf", "purpose": "parse", "sha256sum": sha})
    if upload.get("status") == "completed" and upload.get("file"):
        completed = upload
        event("MinerU remote reused previously uploaded PDF")
    else:
        if not upload.get("upload_url"):
            raise ValueError("MinerU upload has no URL or completed File object")
        request(upload["upload_url"], pdf, "PUT", upload.get("upload_headers") or {"Content-Type": "application/pdf"})
        completed = request(f"/v1/uploads/{upload['id']}/complete", {"sha256sum": sha})
    job = request("/v1/parse/jobs", {"files": [{"source": {"type": "file_id", "file_id": completed["file"]["id"]}}],
                                   "tier": tier, "ocr_mode": "auto", "output_formats": ["zip"]})
    job_id = job["job_id"]
    event("MinerU remote job_id=" + job_id)
    previous, last_log = None, time.monotonic()
    while True:
        state = request("/v1/parse/jobs/" + job_id)
        status = state["status"]
        if status != previous or time.monotonic() - last_log >= 30:
            event(f"MinerU remote {job_id}: {status}; elapsed={time.monotonic()-started:.1f}s")
            previous, last_log = status, time.monotonic()
        if status in {"completed", "partial", "failed", "canceled"}:
            if status != "completed" or state["files"][0]["status"] != "completed":
                raise RuntimeError("MinerU remote parse failed: " + json.dumps(state, ensure_ascii=False))
            break
        time.sleep(min(poll_seconds, max(0, deadline-time.monotonic())))
    ref = state["files"][0]["output_files"]["zip"]
    data = request("/v1/files/" + ref["file_id"] + "/content")
    if not isinstance(data, bytes) or len(data) != ref["bytes"]:
        raise ValueError("MinerU result size differs from API response")
    temporary = Path(str(archive) + ".part")
    temporary.write_bytes(data)
    try:
        with zipfile.ZipFile(temporary) as bundle:
            if bundle.testzip() is not None:
                raise ValueError("MinerU ZIP integrity check failed")
            doc = json.loads(bundle.read("structured_content.json"))
            if not doc.get("is_full_document") or not doc.get("pages"):
                raise ValueError("MinerU returned an incomplete document")
            if not str(doc.get("metadata", {}).get("producer", {}).get("version", "")).startswith("4."):
                raise ValueError("Expected MinerU 4 structured content")
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    result = {"backend": "remote_api", "api_url": base, "remote_job_id": job_id,
              "elapsed_seconds": round(time.monotonic()-started, 3),
              "server_parse": state["files"][0].get("parse")}
    event("MinerU remote completed: " + json.dumps(result, ensure_ascii=False))
    return result
