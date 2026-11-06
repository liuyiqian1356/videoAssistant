"""Fetch the official standalone Node runtime for this Mac and verify its checksum."""
import hashlib
import platform
import tarfile
import urllib.request
from pathlib import Path

VERSION = '24.14.1'
ROOT = Path(__file__).resolve().parents[1] / 'vendor' / 'fablecut' / 'node'
arch = {'arm64': 'arm64', 'x86_64': 'x64'}.get(platform.machine())
if arch is None:
    raise RuntimeError(f'Unsupported macOS architecture: {platform.machine()}')
name = f'node-v{VERSION}-darwin-{arch}'
base = f'https://nodejs.org/dist/v{VERSION}/'
ROOT.mkdir(parents=True, exist_ok=True)
archive = ROOT / f'{name}.tar.gz'
checks = urllib.request.urlopen(base + 'SHASUMS256.txt', timeout=60).read().decode()
expected = next(line.split()[0] for line in checks.splitlines() if line.endswith(archive.name))
if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
    with urllib.request.urlopen(base + archive.name, timeout=120) as response:
        archive.write_bytes(response.read())
if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
    raise RuntimeError('Node.js archive checksum mismatch')
with tarfile.open(archive) as bundle:
    for source, destination in [('bin/node', 'node'), ('LICENSE', 'LICENSE-mac')]:
        member = bundle.extractfile(f'{name}/{source}')
        if member is None:
            raise RuntimeError(f'Missing Node.js archive member: {source}')
        (ROOT / destination).write_bytes(member.read())
(ROOT / 'node').chmod(0o755)
print(f'Verified Node.js {VERSION} darwin-{arch}: {expected}')
