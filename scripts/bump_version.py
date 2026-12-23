"""Bump AVELIN CODE version across version.json and installer.iss (Semantic Versioning).

Usage:
    python scripts/bump_version.py patch|minor|major|1.2.0 [--notes "Note 1" "Note 2"]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "version.json"
INNO_FILE = ROOT / "installer.iss"
SEMVER_RE = re.compile(r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<pre>[0-9A-Za-z.-]+))?$")


def compute_next(current: str, target: str) -> str:
    m = SEMVER_RE.match(current)
    if not m:
        raise ValueError(f"Invalid current version: {current}")
    maj, min_, pat = int(m.group("major")), int(m.group("minor")), int(m.group("patch"))
    if target == "major":
        return f"{maj + 1}.0.0"
    if target == "minor":
        return f"{maj}.{min_ + 1}.0"
    if target == "patch":
        return f"{maj}.{min_}.{pat + 1}"
    if not SEMVER_RE.match(target):
        raise ValueError(f"Invalid SemVer target: {target}")
    return target.lstrip("v")


def git_changelog_since_last_tag() -> list[str]:
    try:
        last_tag = subprocess.check_output(
            ["git", "describe", "--tags", "--abbrev=0"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
        rev_range = f"{last_tag}..HEAD"
    except Exception:
        rev_range = "HEAD~10..HEAD"
    try:
        out = subprocess.check_output(
            ["git", "log", rev_range, "--pretty=format:%s"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return lines[:30]
    except Exception:
        return []


def main() -> None:
    ap = argparse.ArgumentParser(description="Bump AVELIN CODE semantic version.")
    ap.add_argument("target", help="patch | minor | major | X.Y.Z[-beta.N]")
    ap.add_argument("--notes", nargs="*", help="Release notes entries")
    args = ap.parse_args()

    meta = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    old_ver = meta["version"]
    new_ver = compute_next(old_ver, args.target)
    old_code = int(meta.get("android_version_code", 10000))
    new_code = old_code + 1

    meta["version"] = new_ver
    meta["android_version_code"] = new_code
    meta["channel"] = "beta" if "-" in new_ver else "stable"
    notes = args.notes or git_changelog_since_last_tag()
    if notes:
        meta["release_notes"] = notes

    VERSION_FILE.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    # Sync installer.iss version
    if INNO_FILE.exists():
        iss = INNO_FILE.read_text(encoding="utf-8")
        iss_ver = new_ver.split("-")[0]  # Inno Setup AppVersion numeric prefix
        iss_new = re.sub(
            r'(#define\s+MyAppVersion\s+")[^"]+(")',
            rf"\g<1>{iss_ver}\g<2>",
            iss,
        )
        INNO_FILE.write_text(iss_new, encoding="utf-8")

    print(f"Bumped version: {old_ver} -> {new_ver} (android_version_code: {old_code} -> {new_code})")


if __name__ == "__main__":
    main()
