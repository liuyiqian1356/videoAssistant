"""Increment APP_VERSION's patch component once per release, or print the current version."""
import argparse
from pathlib import Path
import re


branding = Path(__file__).resolve().parents[1] / "app" / "branding.py"
source = branding.read_text(encoding="utf-8")
match = re.search(r'(?m)^APP_VERSION\s*=\s*"(\d+)\.(\d+)\.(\d+)"\s*$', source)
if not match:
    raise SystemExit(f"Could not read semantic APP_VERSION from {branding}")

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--current", action="store_true", help="Read the version without changing it")
args = parser.parse_args()
if args.current:
    print(".".join(match.groups()))
    raise SystemExit(0)

major, minor, patch = map(int, match.groups())
version = f"{major}.{minor}.{patch + 1}"
source = source[:match.start(1)] + version + source[match.end(3):]
branding.write_text(source, encoding="utf-8")
print(version)
