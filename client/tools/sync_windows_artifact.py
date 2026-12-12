"""Install the current release's Windows Actions artifact into client/dist."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

CLIENT = Path(__file__).resolve().parents[1]
REPOSITORY = "liuyiqian1356/videoAssistant"
SIDECARS = ("THIRD_PARTY_NOTICES.txt", "FFmpeg-GPLv3-LICENSE.txt", "ffmpeg-build-info.txt")


def github_cli():
    system = shutil.which("gh")
    local = CLIENT.parent / ".local-tools/gh/bin/gh"
    if system:
        return system
    if local.is_file():
        return str(local)
    raise ValueError("找不到 GitHub CLI，请先安装并完成一次 gh auth login")


def gh_json(gh, *args):
    result = subprocess.run([gh, *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return json.loads(result.stdout)


def latest_run(gh, commit):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        runs = gh_json(gh, "run", "list", "-R", REPOSITORY, "--workflow", "windows-x64.yml",
                       "--commit", commit, "--event", "push", "--limit", "20", "--json", "databaseId,headSha")
        matches = [run for run in runs if run.get("headSha") == commit]
        if matches:
            return str(max(matches, key=lambda run: run["databaseId"])["databaseId"])
        time.sleep(5)
    raise ValueError("未找到本次提交的 Windows 构建，请确认发布提交已经推送并触发 Actions")


def download_parallel(gh, endpoint, archive, size, workers=8):
    """Use bounded byte ranges for large artifacts; verify the full digest later."""
    block = (size + workers - 1) // workers
    ranges = [(index, start, min(size - 1, start + block - 1))
              for index, start in enumerate(range(0, size, block))]

    def part(item):
        index, start, end = item
        path = archive.with_name(f"artifact-part-{index:02d}")
        with path.open("wb") as target:
            subprocess.run([gh, "api", endpoint, "-H", f"Range: bytes={start}-{end}"],
                           stdout=target, stderr=subprocess.PIPE, check=True, timeout=600)
        if path.stat().st_size != end - start + 1:
            raise ValueError("下载服务器未正确返回分段内容")
        print(f"Windows 产物分段下载完成 {index + 1}/{len(ranges)}", flush=True)
        return path

    with ThreadPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(part, ranges))
    with archive.open("wb") as target:
        for path in parts:
            with path.open("rb") as source:
                shutil.copyfileobj(source, target)
            path.unlink()


def download_run(gh, run_id, version, stage, expected_commit=None):
    subprocess.run([gh, "run", "watch", run_id, "-R", REPOSITORY, "--exit-status", "--interval", "20"], check=True)
    run = gh_json(gh, "api", f"repos/{REPOSITORY}/actions/runs/{run_id}")
    if run.get("conclusion") != "success":
        raise ValueError("Windows 构建尚未成功，不替换现有 EXE")
    if expected_commit and run.get("head_sha") != expected_commit:
        raise ValueError("构建提交与本地发布提交不一致，不下载其他提交的 EXE")
    if run.get("path", "").split("@")[0] != ".github/workflows/windows-x64.yml":
        raise ValueError("指定运行不是 Windows x64 打包工作流")
    result = gh_json(gh, "api", f"repos/{REPOSITORY}/actions/runs/{run_id}/artifacts", "--paginate", "--slurp")
    artifacts = [item for page in result for item in page.get("artifacts", [])
                 if item.get("name") == f"videoAssistant-windows-x64-{version}" and not item.get("expired")]
    if not artifacts:
        download_release(gh, version, stage, expected_commit)
        return None, None
    if len(artifacts) != 1:
        raise ValueError("没有唯一匹配当前版本的未过期产物")
    artifact = artifacts[0]
    digest = artifact.get("digest", "")
    if not digest.startswith("sha256:") or len(digest) != 71:
        raise ValueError("GitHub 未提供有效的产物 SHA-256，不覆盖现有 EXE")
    # An identical already-downloaded archive avoids transferring hundreds of
    # megabytes again. Cache identity is the authenticated API's digest, not its name.
    downloads = Path.home() / "Downloads"
    cached_archives = [CLIENT / "dist" / f"videoAssistant-windows-x64-{version}.zip",
                       *downloads.glob(f"videoAssistant-windows-x64-{version}*.zip")]
    for cached in cached_archives:
        try:
            with cached.open("rb") as stream:
                cached_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if cached_digest == digest[7:]:
                print("复用 SHA-256 与 GitHub 一致的产物缓存", flush=True)
                return cached, digest[7:]
        except OSError:
            continue
    archive = stage / "windows-artifact.zip"
    endpoint = f"repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip"
    size = artifact.get("size_in_bytes", 0)
    if size >= 32 * 1024 * 1024:
        try:
            download_parallel(gh, endpoint, archive, size)
            return archive, digest[7:]
        except (OSError, ValueError, subprocess.SubprocessError):
            print("分段下载未完成，自动改用单连接下载", flush=True)
    with archive.open("wb") as target:
        subprocess.run([gh, "api", endpoint], stdout=target, check=True)
    return archive, digest[7:]


def download_release(gh, version, stage, expected_commit=None):
    """Fetch the current workflow's Release assets when it skips Actions ZIPs."""
    tag = f"v{version}"
    release = gh_json(gh, "api", f"repos/{REPOSITORY}/releases/tags/{tag}")
    if expected_commit and release.get("target_commitish") != expected_commit:
        raise ValueError("Release 提交与本地发布提交不一致")
    exe = f"videoAssistant-{version}.exe"
    expected = (exe, *SIDECARS)
    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    for name in expected:
        asset = assets.get(name)
        digest = asset.get("digest", "") if asset else ""
        if not digest.startswith("sha256:") or len(digest) != 71:
            raise ValueError(f"Release 缺少有效附件或 SHA-256：{name}")
        downloaded = stage / name
        for attempt in range(3):
            try:
                subprocess.run([gh, "release", "download", tag, "-R", REPOSITORY,
                                "--pattern", name, "--dir", str(stage), "--clobber"], check=True, timeout=600)
                if downloaded.stat().st_size != asset.get("size"):
                    raise ValueError(f"Release 附件大小不一致：{name}")
                with downloaded.open("rb") as stream:
                    actual = hashlib.file_digest(stream, "sha256").hexdigest()
                if actual != digest[7:]:
                    raise ValueError(f"Release 附件 SHA-256 不一致：{name}")
                break
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                downloaded.unlink(missing_ok=True)
                if attempt == 2: raise
                print(f"附件下载/校验未通过，重试 {attempt+1}/2：{name} — {error}", flush=True)
                time.sleep(2)
        print(f"已校验 Release 附件：{name}", flush=True)
    shutil.copyfile(stage / exe, stage / f"视频助手-{version}.exe")



def download_portable(gh, version, stage, expected_commit=None):
    release = gh_json(gh, 'api', f'repos/{REPOSITORY}/releases/tags/v{version}')
    if expected_commit and release.get('target_commitish') != expected_commit:
        raise ValueError('目录包发布提交不一致')
    name = f'videoAssistant-{version}-portable-win64.zip'
    asset = next((a for a in release.get('assets', []) if a['name']==name), None)
    if asset is None:
        raise ValueError('Release缺少Windows目录兼容包')
    digest = asset.get('digest', '')
    if not digest.startswith('sha256:') or len(digest)!=71:
        raise ValueError('目录包缺少有效SHA-256')
    target = stage/name
    for attempt in range(3):
        try:
            subprocess.run([gh,'release','download','v'+version,'-R',REPOSITORY,'-p',name,'-D',str(stage),'--clobber'],check=True,timeout=600)
            if target.stat().st_size!=asset['size']:raise ValueError('目录包下载大小不一致')
            with target.open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=digest[7:]:raise ValueError('目录包下载SHA-256不一致')
            prefix=f'videoAssistant-{version}-portable/'
            with zipfile.ZipFile(target) as bundle:
                if bundle.testzip():raise ValueError('目录包CRC校验失败')
                if prefix+'_internal/cv2/cv2.pyd' not in bundle.namelist():raise ValueError('目录包缺少OpenCV')
                for line in bundle.read(prefix+'SHA256SUMS.txt').decode('utf-8').splitlines():
                    expected,relative=line.split('  ',1)
                    if '..' in Path(relative).parts or Path(relative).is_absolute():raise ValueError('目录包清单路径异常')
                    with bundle.open(prefix+relative) as stream:
                        if hashlib.file_digest(stream,'sha256').hexdigest()!=expected:raise ValueError('目录包文件校验失败：'+relative)
            print('目录包ZIP摘要、CRC和逐文件SHA-256通过',flush=True)
            return target
        except (OSError,ValueError,zipfile.BadZipFile,subprocess.SubprocessError) as error:
            target.unlink(missing_ok=True)
            if attempt==2:raise
            print(f'目录包下载/校验失败，重试{attempt+1}/2：{error}',flush=True)
            time.sleep(2)

def extract_verified(archive, stage, files, sha256=None):
    if sha256:
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != sha256.lower():
            raise ValueError("ZIP 的 SHA-256 与 GitHub Artifact 不一致")
    with zipfile.ZipFile(archive) as contents:
        for name in files:
            with contents.open(name) as stream, (stage / name).open("wb") as target:
                shutil.copyfileobj(stream, target)


def verify_exe(path):
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("产物缺少 Windows EXE 文件头")
        stream.seek(0x3C)
        offset = struct.unpack("<I", stream.read(4))[0]
        stream.seek(offset)
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError("产物不是 Windows x64 EXE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path, help="浏览器下载的 Actions ZIP")
    source.add_argument("--run", help="Actions 运行编号，需要已登录的 GitHub CLI")
    source.add_argument("--latest", action="store_true", help="自动找到当前提交的构建，等待成功并下载校验到 dist")
    parser.add_argument("--sha256", help="浏览器下载 ZIP 的 GitHub Artifact SHA-256")
    args = parser.parse_args()
    if args.sha256 and not args.archive:
        parser.error("--sha256 只能和 --archive 一起使用")

    version = subprocess.check_output(
        [sys.executable, str(CLIENT / "tools/bump_version.py"), "--current"], text=True, encoding="utf-8", errors="replace"
    ).strip()
    exe = f"视频助手-{version}.exe"
    files = (exe, *SIDECARS)
    dist = CLIENT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".windows-artifact-", dir=dist) as temporary:
        stage = Path(temporary)
        if args.archive:
            extract_verified(args.archive, stage, files, args.sha256)
        else:
            gh = github_cli()
            subprocess.run([gh, "auth", "status", "--hostname", "github.com"], check=True)
            if args.latest:
                dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no", "--", "app"],
                                                cwd=CLIENT, text=True, encoding="utf-8", errors="replace").strip()
                if dirty:
                    raise ValueError("客户端源码尚有未提交修改，请先提交并推送本次发布，再自动匹配构建")
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=CLIENT, text=True, encoding="utf-8", errors="replace").strip() if args.latest else None
            run_id = latest_run(gh, commit) if args.latest else args.run
            archive, digest = download_run(gh, run_id, version, stage, commit)
            if archive is not None:
                extract_verified(archive, stage, files, digest)

        verify_exe(stage / exe)
        if any(not (stage / name).stat().st_size for name in SIDECARS):
            raise ValueError("产物的第三方许可文件不完整")
        shutil.copyfile(stage / exe, stage / "视频助手.exe")
        shutil.copyfile(stage / exe, stage / f"videoAssistant-{version}.exe")
        shutil.copyfile(stage / exe, stage / "videoAssistant.exe")
        if __package__:
            from .package_windows_zip import build as build_zip
        else:
            from package_windows_zip import build as build_zip
        archive = build_zip(stage, version)
        checker = f"CheckPackage-{version}.cmd"
        portable = download_portable(gh,version,stage,commit) if not args.archive else None
        extra = ()
        if portable:
            if __package__:
                from .make_portable_zip_check import build as make_zip_check
            else:
                from make_portable_zip_check import build as make_zip_check
            zip_checker = make_zip_check(portable, stage / f"CheckPortableZip-{version}.cmd")
            extra = (portable.name, zip_checker.name)
        for name in (*SIDECARS, exe, "视频助手.exe", f"videoAssistant-{version}.exe", "videoAssistant.exe", checker, archive.name, *extra):
            (stage / name).replace(dist / name)
    print(dist / exe)
    print(dist / archive.name)
    if portable: print(dist / portable.name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        sys.exit(f"同步 Windows 产物失败：{exc}")
