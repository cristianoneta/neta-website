import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from check_data_freshness import TARGETS, inspect


NOW = datetime(2026, 9, 15, 15, tzinfo=timezone.utc)


def fixture(timestamp: str) -> Path:
    root = Path(tempfile.mkdtemp())
    for target in TARGETS:
        path = root / target.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({target.field: timestamp}), encoding="utf-8")
    return root


fresh = inspect(fixture("2026-09-15T14:00:00Z"), NOW)
assert all(item["fresh"] for item in fresh)

stale_root = fixture("2026-09-15T14:00:00Z")
(stale_root / "data/map/state.json").write_text(
    json.dumps({"updated_at": "2026-09-15T06:59:59Z"}), encoding="utf-8"
)
stale = inspect(stale_root, NOW)
assert next(item for item in stale if item["name"] == "Map of NETA")["fresh"] is False

invalid_root = fixture("2026-09-15T14:00:00Z")
(invalid_root / "metadata.json").write_text("{}", encoding="utf-8")
invalid = inspect(invalid_root, NOW)
ranking = next(item for item in invalid if item["name"] == "economic ranking")
assert ranking["fresh"] is False and ranking["error"]

print("Production worker freshness tests passed")

# Use real publisher output. A stale checkout cannot invalidate a live generation,
# nor can a fresh checkout replace a corrupt or unavailable production response.
import hashlib
from datetime import timedelta
import check_published_data as production
import run_server_data as server


def check_published():
    source = server.SOURCE_ROOT
    now = max(datetime.fromisoformat(json.loads((source / t.path).read_text())[t.field].replace("Z", "+00:00"))
              for t in TARGETS) + timedelta(seconds=1)
    with tempfile.TemporaryDirectory() as folder:
        public = Path(folder)
        generation = server.publish(source, public, "a" * 40, now)
        def fetch(path, limit):
            assert path == "current/manifest.json" or path.startswith(generation + "/")
            return (public / path).read_bytes()
        assert production.monitor(now, fetch)["ok"]
        late = production.monitor(now + timedelta(hours=3), fetch)
        assert not late["ok"] and not late["workers"][2]["fresh"]
        for invalid in ("checksum", "inventory", "path", "future", "unavailable"):
            def broken(path, limit):
                if invalid == "unavailable":
                    raise OSError("no publication")
                raw = fetch(path, limit)
                if invalid == "checksum" and path.endswith("metadata.json"):
                    return raw + b" "
                if path == "current/manifest.json":
                    value = json.loads(raw)
                    if invalid == "inventory":
                        value["files"]["unexpected"] = hashlib.sha256(b"").hexdigest()
                    elif invalid == "path":
                        value["generation"] = "../current"
                    elif invalid == "future":
                        value["published_at"] = (now + timedelta(minutes=2)).isoformat()
                    return json.dumps(value).encode()
                return raw
            try:
                production.monitor(now, broken)
            except (ValueError, OSError):
                continue
            raise AssertionError("Invalid publication accepted: " + invalid)


check_published()
print("Production generation checks passed")
