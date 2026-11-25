"""Print a small, offline report about saved native Ubuntu Starter joins."""
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path


PREVIEW4_CACHE = "24599fd2c25fb6e05f88e0e5b75e63ccae61cd53127d5525afbdc321a1544c51"
STAGES = {
    "Session: ": "staging workspace opened",
    "BULK_STAGE|private_copy|": "private copy selected",
    "BULK_STAGE|cache_ntfs|": "NTFS cache selected",
    "CLIENT_PREPARATION_PROGRESS|": "staging files",
    "BULK_STAGE_SUMMARY|": "bulk staging completed",
    "CLIENT_PREPARED|": "preparation completed",
    "CLIENT_PREPARATION_CONSUMED|": "prepared files accepted",
}


def read_json(path):
    try:
        if path.stat().st_size <= 4 * 1024 * 1024:
            value = json.loads(path.read_bytes())
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    return {}


def stamp(path):
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds")


def recent(paths):
    return sorted((p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)


def inspect_log(path):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 2 * 1024 * 1024))
        lines = stream.read(2 * 1024 * 1024).decode("utf-8", errors="replace").splitlines()
    stage = "no staging marker in log tail"
    frame = None
    for line in lines:
        for prefix, description in STAGES.items():
            if line.startswith(prefix):
                stage = description
        match = re.search(r'File ".*?([A-Za-z_][A-Za-z0-9_]*\.pyw?)", line (\d+)', line)
        if match:
            frame = f"{match[1]} line {match[2]}"
        if re.search(r'\bWinError\s+144\b|not top-level directory', line, re.I):
            print("  Error 144 recorded at stage:", stage)
            if frame:
                print("  Last Python frame before error:", frame)
            return
    print("  Last stage:", stage)


def report(state):
    print("Clan Wars Ubuntu saved join report")
    launches = recent((state / "linux-launches").glob("*/launch.json"))
    if launches:
        record = launches[0]
        print("Latest Steam dispatch:", stamp(record))
        folder = read_json(record).get("package")
        if isinstance(folder, str) and Path(folder).is_absolute():
            package = Path(folder)
            build = read_json(package / "package-manifest.json").get("build_id")
            print("Build currently at dispatched path:", build if isinstance(build, str)
                  and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", build) else "unknown")
            module = package / "bulk_asset_cache.py"
            if module.is_file() and module.stat().st_size < 1024 * 1024:
                print("Matches Preview 4 cache fix:",
                      hashlib.sha256(module.read_bytes()).hexdigest() == PREVIEW4_CACHE)
        bridge = record.parent / "bridge.log"
        if bridge.is_file():
            inspect_log(bridge)
    else:
        print("No saved Steam dispatch record.")
    joins = recent((state / "joins").glob("*/status.json"))[:3]
    if not joins:
        print("No saved join status.")
    for status in joins:
        result = read_json(status)
        error = str(result.get("error") or "")
        print("Join:", stamp(status), "| 144 in status:",
              bool(re.search(r"\bWinError\s+144\b|not top-level directory", error, re.I)))
        for log in recent((status.parent / "game").glob("*/owner/stdout.log"))[:3]:
            print("  Preparation log" if log.parents[1].name.startswith("prepare-") else "  Game log")
            inspect_log(log)


if __name__ == "__main__":
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    report(data / "ClanWarsUbuntuStarter")
