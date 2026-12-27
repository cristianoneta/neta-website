#!/usr/bin/env python3
"""Verify the immutable JSON generation selected by public-data.js."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.request import HTTPRedirectHandler, Request, build_opener

from check_data_freshness import inspect, parse_utc
from run_server_data import MAX_BYTES, PUBLIC_FILES, SOURCE_ROOT, validate_state

ORIGIN = "https://data.cosmoot.com/data/neta-website/"
REGISTRY = "data/recovery/wynd-pools.json"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(path, limit):
    request = Request(ORIGIN + path, headers={"Accept": "application/json",
                       "Cache-Control": "no-cache", "User-Agent": "NETA publication monitor/1.0"})
    with build_opener(NoRedirect).open(request, timeout=15) as response:
        if response.status != 200 or response.geturl() != request.full_url:
            raise ValueError("Unexpected publication response")
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized observation: " + path)
    return raw


def monitor(now, fetch=download):
    manifest = json.loads(fetch("current/manifest.json", 16000))
    files = manifest["files"]
    if (type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or not re.fullmatch("[0-9a-f]{40}", manifest["source_revision"])
            or parse_utc(manifest["published_at"]) > now + timedelta(minutes=1)
            or not isinstance(files, dict) or set(files) != set(PUBLIC_FILES)
            or not all(re.fullmatch("[0-9a-f]{64}", digest) for digest in files.values())):
        raise ValueError("Invalid production manifest")
    generation = "generation-" + hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    if generation != manifest["generation"]:
        raise ValueError("Publication identity mismatch")

    with TemporaryDirectory() as temp:
        root = Path(temp)

        def copy_verified(name):
            raw = fetch(generation + "/" + name, MAX_BYTES)
            if hashlib.sha256(raw).hexdigest() != files[name]:
                raise ValueError("Published checksum mismatch: " + name)
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(copy_verified, PUBLIC_FILES))
        # Pool identities are fixed in the site, never supplied by the data host.
        (root / REGISTRY).write_bytes((SOURCE_ROOT / REGISTRY).read_bytes())
        workers = inspect(root, now)
        if all(row["fresh"] for row in workers):
            validate_state(root, now)
        return {"checked_at": now.isoformat(), "generation": generation, "workers": workers,
                "ok": all(row["fresh"] for row in workers)}


def main():
    try:
        report = monitor(datetime.now(timezone.utc))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        report = {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:240]}
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
