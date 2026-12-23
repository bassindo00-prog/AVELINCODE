"""Generate update-manifest.json from real built Windows and Android release artifacts.

Never fabricates checksums or URLs: computes real SHA-256 hashes of actual files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate AVELIN CODE update-manifest.json")
    ap.add_argument("--version", required=True, help="Release version (e.g. 1.1.0)")
    ap.add_argument("--tag", required=True, help="Git tag (e.g. v1.1.0)")
    ap.add_argument("--repo", default="bassindo00-prog/AVELINCODE", help="GitHub owner/repo")
    ap.add_argument("--windows-asset", type=Path, help="Path to built Windows Setup EXE")
    ap.add_argument("--android-asset", type=Path, help="Path to built signed Android APK")
    ap.add_argument("--android-version-code", type=int, default=10000)
    ap.add_argument("--min-supported", default="1.0.0")
    ap.add_argument("--changelog-file", type=Path, help="Optional newline-separated changelog file")
    ap.add_argument("--version-json", type=Path, default=Path("version.json"))
    ap.add_argument("--output", type=Path, required=True, help="Output update-manifest.json path")
    args = ap.parse_args()

    version = args.version.lstrip("v")
    channel = "beta" if "-" in version else "stable"
    base_url = f"https://github.com/{args.repo}/releases/download/{args.tag}"

    changelog: list[str] = []
    if args.changelog_file and args.changelog_file.exists():
        changelog = [
            ln.lstrip("-* ").strip()
            for ln in args.changelog_file.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
    elif args.version_json.exists():
        meta = json.loads(args.version_json.read_text(encoding="utf-8"))
        changelog = list(meta.get("release_notes") or [])

    manifest: dict = {
        "version": version,
        "tag": args.tag,
        "channel": channel,
        "release_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "min_supported_version": args.min_supported,
        "changelog": changelog,
    }

    if args.windows_asset and args.windows_asset.exists():
        manifest["windows"] = {
            "filename": args.windows_asset.name,
            "download_url": f"{base_url}/{args.windows_asset.name}",
            "sha256": sha256_file(args.windows_asset),
            "size_bytes": args.windows_asset.stat().st_size,
        }

    if args.android_asset and args.android_asset.exists():
        manifest["android"] = {
            "filename": args.android_asset.name,
            "download_url": f"{base_url}/{args.android_asset.name}",
            "sha256": sha256_file(args.android_asset),
            "size_bytes": args.android_asset.stat().st_size,
            "version_code": args.android_version_code,
        }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Generated manifest: {args.output} (version={version}, channel={channel})")


if __name__ == "__main__":
    main()
