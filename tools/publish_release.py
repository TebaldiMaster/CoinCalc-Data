#!/usr/bin/env python3
"""Publish dist/v1 as a GitHub Release, all or nothing.

Everything goes to a draft, which clients cannot see. The draft is downloaded and verified like a
client would, and only then published. Running again after any interruption finishes the work.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import sign_catalog as sc

TAG_PREFIX = "data-v"


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def list_releases() -> list[dict]:
    # shortcut: newest 100 releases only, paginate if old drafts or versions beyond that ever matter
    return json.loads(gh("api", "repos/{owner}/{repo}/releases?per_page=100"))


def asset_name(file_key: str) -> str:
    """GitHub assets have no folders: currencies/BRL becomes currencies-BRL.json."""
    return file_key.replace("/", "-") + ".json"


def is_pending(manifest: dict, releases: list[dict]) -> bool:
    if manifest["release_channel"] == "unreleased_local":
        sys.exit("Publishing is not active: release_channel is unreleased_local (05.25).")
    current = sc.version_key(manifest["catalog_version"])
    published = [
        sc.version_key(r["tag_name"].removeprefix(TAG_PREFIX))
        for r in releases if not r["draft"] and r["tag_name"].startswith(TAG_PREFIX)
    ]
    if current in published:
        return False
    if published and current < max(published):
        sys.exit(f"{manifest['catalog_version']} is older than a published release.")
    return True


def publish(dist: Path, trusted: dict[str, bytes]) -> bool:
    manifest = json.loads((dist / "manifest.json").read_bytes())
    releases = list_releases()
    if not is_pending(manifest, releases):
        return False
    core = manifest["min_core_version"]
    sc.verify(dist, trusted, core)

    version = manifest["catalog_version"]
    tag = TAG_PREFIX + version
    for release in releases:
        if release["draft"] and release["tag_name"] == tag:  # left by an interrupted run
            gh("api", "-X", "DELETE", f"repos/{{owner}}/{{repo}}/releases/{release['id']}")

    commit = subprocess.run(["git", "-C", str(sc.ROOT), "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
    changed = sorted(name for name, meta in manifest["files"].items() if meta["version"] == version)
    with tempfile.TemporaryDirectory() as tmp:
        assets, received, package = (Path(tmp, name) for name in ("assets", "received", "package"))
        assets.mkdir()
        for name in ("manifest.json", sc.SIG_NAME):
            shutil.copy(dist / name, assets / name)
        for name, meta in manifest["files"].items():
            shutil.copy(dist / meta["path"], assets / asset_name(name))
        gh("release", "create", tag, "--draft", "--title", tag, "--target", commit,
           "--notes", "Changed files: " + (", ".join(changed) or "none, manifest only"),
           *map(str, sorted(assets.iterdir())))

        gh("release", "download", tag, "--dir", str(received))
        package.mkdir()
        for name in ("manifest.json", sc.SIG_NAME):
            shutil.copy(received / name, package / name)
        for name, meta in manifest["files"].items():
            target = package / meta["path"]
            target.parent.mkdir(exist_ok=True)
            shutil.copy(received / asset_name(name), target)
        sc.verify(package, trusted, core)
    gh("release", "edit", tag, "--draft=false", "--latest")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["pending", "publish"])
    if parser.parse_args().command == "pending":
        manifest = json.loads((sc.DIST_DIR / "manifest.json").read_bytes())
        print(json.dumps(is_pending(manifest, list_releases())))
    else:
        print("PUBLISHED" if publish(sc.DIST_DIR, sc.load_trusted()) else "Already published.")


if __name__ == "__main__":
    main()
