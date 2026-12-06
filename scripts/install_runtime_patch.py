"""Apply the prepared ACP source patch to an installed, pinned Vibe wheel."""

from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import tempfile

PROJECT = Path(__file__).resolve().parents[1]


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def atomic_write(path: Path, content: bytes) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".system-bridge-")
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared-root", type=Path, required=True)
    options = parser.parse_args()
    installed = distribution("mistral-vibe")
    if installed.version != "3.2.0":
        raise SystemExit(f"Unsupported Vibe version {installed.version}; expected 3.2.0")

    relative = Path("vibe/acp/agent.py")
    target = Path(installed.locate_file(relative))
    helper = target.with_name("host_system_prompt.py")
    desired = (options.prepared_root / relative).read_bytes()
    desired_helper = (options.prepared_root / "vibe/acp/host_system_prompt.py").read_bytes()
    compile(desired, str(target), "exec")
    compile(desired_helper, str(helper), "exec")

    lock = json.loads((PROJECT / "upstream.lock.json").read_text(encoding="utf-8"))
    expected = lock["upstreams"]["vibe"]["files"][relative.as_posix()]
    original = target.read_bytes()
    if original == desired and helper.is_file() and helper.read_bytes() == desired_helper:
        print(f"Runtime patch already installed at {target.parent}")
        return
    if sha256(original) != expected:
        raise SystemExit("Installed ACP source differs from the supported upstream revision")
    if helper.exists() and helper.read_bytes() != desired_helper:
        raise SystemExit("An existing host-system-prompt module needs review")

    backup = target.with_name("agent.py.before-system-bridge")
    if backup.exists():
        if sha256(backup.read_bytes()) != expected:
            raise SystemExit("An existing ACP backup differs from the expected upstream file")
    else:
        with backup.open("xb") as output:
            output.write(original)

    created_helper = not helper.exists()
    try:
        atomic_write(helper, desired_helper)
        # Refuse a concurrent package update or a local edit.
        if target.read_bytes() != original:
            raise RuntimeError("Installed ACP source changed during patch installation")
        atomic_write(target, desired)
    except Exception:
        if target.read_bytes() == desired:
            atomic_write(target, original)
        if created_helper:
            helper.unlink(missing_ok=True)
        raise
    print(f"Runtime patch installed at {target.parent}")


if __name__ == "__main__":
    main()
