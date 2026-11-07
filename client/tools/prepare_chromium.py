"""Fetch a pinned, verified Windows Chromium runtime for offline screenshots."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1] / "vendor/chromium"
REQUIRED = ("chrome-headless-shell.exe", "icudtl.dat", "headless_lib_data.pak", "LICENSE.headless_shell")


def prepare():
    metadata = json.loads((ROOT / "VERSION.json").read_text(encoding="utf-8"))
    version = metadata["version"]
    expected_url = f"https://storage.googleapis.com/chrome-for-testing-public/{version}/win64/chrome-headless-shell-win64.zip"
    if metadata["url"] != expected_url:
        raise ValueError("Chromium download must use the pinned official Google URL")
    ROOT.mkdir(parents=True, exist_ok=True)
    archive = ROOT / f"chromium-{version}-win64.zip"
    valid = False
    if archive.is_file():
        with archive.open("rb") as source:
            valid = hashlib.file_digest(source, "sha256").hexdigest() == metadata["sha256"]
    if not valid:
        pending = archive.with_suffix(".download")
        try:
            with urllib.request.urlopen(expected_url, timeout=120) as response, pending.open("wb") as target:
                shutil.copyfileobj(response, target)
            with pending.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != metadata["sha256"]:
                    raise ValueError("Chromium archive SHA-256 mismatch")
            pending.replace(archive)
        finally:
            pending.unlink(missing_ok=True)
    destination = ROOT / "win64"
    with tempfile.TemporaryDirectory(prefix="chromium-stage-", dir=ROOT) as temporary:
        stage = Path(temporary) / "runtime"
        stage.mkdir()
        with zipfile.ZipFile(archive) as contents:
            for member in contents.infolist():
                parts = PurePosixPath(member.filename).parts
                if not parts or parts[0] != "chrome-headless-shell-win64" or any(part in ("..", ".") for part in parts):
                    raise ValueError("Unexpected Chromium archive member")
                target = stage.joinpath(*parts[1:])
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with contents.open(member) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
        for filename in REQUIRED:
            if not (stage / filename).is_file():
                raise ValueError(f"Missing Chromium resource: {filename}")
        (stage / "runtime.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        if destination.exists():
            shutil.rmtree(destination)
        stage.rename(destination)
    print(f"Verified bundled Chromium {version} win64")


if __name__ == "__main__":
    prepare()
