"""Profile schema migrations.

Each migration upgrades a raw JSON dictionary by exactly one version. Loading
a file runs every migration from its version up to the current one; files
written by a *newer* ScreenWatcher are refused rather than silently downgraded.

Version history
---------------
1  Minimal hand-writable format::

       {"version": 1, "name": "...", "keywords": ["Accept", "Continue"],
        "interval": 0.5, "mode": "screen" | "region", "region": [x, y, w, h],
        "dry_run": true, "click": "left" | "right" | "double"}

2  Full structured profile (rules, target, ocr, clicks, performance).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from screenwatcher.models.profile import PROFILE_SCHEMA_VERSION


class MigrationError(ValueError):
    pass


def _v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    keywords = data.get("keywords") or []
    if not isinstance(keywords, list):
        raise MigrationError("'keywords' must be a list")
    click = str(data.get("click", "left"))
    rules = []
    for priority, keyword in enumerate(keywords, start=1):
        if isinstance(keyword, str):
            pattern, mode = keyword, "contains"
        elif isinstance(keyword, dict) and "pattern" in keyword:
            pattern, mode = str(keyword["pattern"]), str(keyword.get("mode", "contains"))
        else:
            raise MigrationError(f"unsupported keyword entry: {keyword!r}")
        rules.append(
            {
                "id": uuid.uuid4().hex,
                "pattern": pattern,
                "match_mode": mode,
                "priority": priority,
                "action": {"click_type": click},
            }
        )
    target: dict[str, Any] = {"mode": "screen", "display_index": int(data.get("display", 1))}
    if data.get("mode") == "region":
        region = data.get("region")
        if not (isinstance(region, list) and len(region) == 4):
            raise MigrationError("region mode needs 'region': [x, y, width, height]")
        x, y, w, h = (int(v) for v in region)
        target = {"mode": "region", "region": {"x": x, "y": y, "width": w, "height": h}}
    interval = data.get("interval", 0.25)
    return {
        "schema_version": 2,
        "name": data.get("name", "Imported profile"),
        "target": target,
        "rules": rules,
        "clicks": {"dry_run": bool(data.get("dry_run", True))},
        "performance": {"scan_interval_ms": max(20, round(float(interval) * 1000))},
    }


MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    1: _v1_to_v2,
}


def detect_version(data: dict[str, Any]) -> int:
    if "schema_version" in data:
        return int(data["schema_version"])
    if "version" in data:
        return int(data["version"])
    if "keywords" in data:
        return 1
    return PROFILE_SCHEMA_VERSION


def migrate_profile(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Upgrade raw profile data to the current schema. Returns ``(data, migrated)``."""
    if not isinstance(data, dict):
        raise MigrationError("profile must be a JSON object")
    version = detect_version(data)
    if version > PROFILE_SCHEMA_VERSION:
        raise MigrationError(
            f"profile uses schema version {version}, newer than this ScreenWatcher supports "
            f"({PROFILE_SCHEMA_VERSION}); please update ScreenWatcher"
        )
    if version < 1:
        raise MigrationError(f"invalid schema version {version}")
    migrated = False
    while version < PROFILE_SCHEMA_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            raise MigrationError(f"no migration from schema version {version}")
        data = step(dict(data))
        version += 1
        data["schema_version"] = version
        migrated = True
    return data, migrated
