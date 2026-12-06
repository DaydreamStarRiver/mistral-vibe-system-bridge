"""Fetch verified upstream files and materialize patched sources for local review."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache"
PATCHES = {
    "vibe": "0001-vibe-acp-host-system-prompt.patch",
    "magpie-plugin": "0002-magpie-system-prompt-transport.patch",
}


def download(url: str, accept: str = "application/octet-stream") -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "mistral-vibe-system-bridge", "Accept": accept}
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(attempt + 1)
    raise RuntimeError("Download attempts exhausted")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch_sources(name: str, upstream: dict, offline: bool) -> Path:
    root = CACHE / "upstream" / name
    repo = upstream["repository"].removeprefix("https://github.com/")
    commit = upstream["commit"]
    for relative, expected in upstream["files"].items():
        target = root / relative
        if not target.is_file():
            if offline:
                raise RuntimeError(f"Missing cached source {name}/{relative}")
            url = f"https://raw.githubusercontent.com/{repo}/{commit}/{relative}"
            try:
                data = download(url)
            except (urllib.error.URLError, TimeoutError):
                # GitHub's authenticated-free content API is a fallback for
                # networks that cannot reach raw.githubusercontent.com.
                url = f"https://api.github.com/repos/{repo}/contents/{relative}?ref={commit}"
                metadata = json.loads(download(url, "application/vnd.github+json"))
                data = base64.b64decode(metadata["content"])
            if hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError(f"Download hash mismatch for {name}/{relative}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        if digest(target) != expected:
            raise RuntimeError(f"Cached source changed {name}/{relative}")
    return root


def git_apply(target: Path, patch: Path, *options: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "apply", "--whitespace=error", *options, str(patch)],
        cwd=target,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def prepare(name: str, upstream: dict, offline: bool) -> Path:
    source = fetch_sources(name, upstream, offline)
    target = CACHE / "patched" / name
    patch = ROOT / "patches" / PATCHES[name]
    identity = {
        "commit": upstream["commit"],
        "patch_sha256": digest(patch),
    }
    marker = target / ".system-bridge-build.json"
    if marker.is_file():
        previous = json.loads(marker.read_text(encoding="utf-8"))
        if all(previous.get(key) == value for key, value in identity.items()):
            for file, expected in previous["files"].items():
                path = target / file
                if not path.is_file() or digest(path) != expected:
                    raise RuntimeError(f"Generated source changed {name}/{file}")
            return target
        raise RuntimeError(
            f"Patch inputs changed. Move {target} aside before preparing again."
        )
    if target.exists():
        raise RuntimeError(f"Incomplete output already exists at {target}; move it aside")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target)
    check = git_apply(target, patch, "--check")
    if check.returncode:
        raise RuntimeError(check.stderr.strip())
    applied = git_apply(target, patch)
    if applied.returncode:
        raise RuntimeError(applied.stderr.strip())
    identity["files"] = {
        str(file.relative_to(target)).replace("\\", "/"): digest(file)
        for file in target.rglob("*")
        if file.is_file()
    }
    marker.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use only the verified cache")
    options = parser.parse_args()
    lock = json.loads((ROOT / "upstream.lock.json").read_text(encoding="utf-8"))
    for name, upstream in lock["upstreams"].items():
        print(f"Prepared {name} at {prepare(name, upstream, options.offline)}")


if __name__ == "__main__":
    main()
