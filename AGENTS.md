# Release workflow

# Local macOS development launch

- For a user request to run the current source locally, start from `client` with `.venv-mac/bin/python launcher.py` in a persistent `exec_command` session using `sandbox_permissions: "require_escalated"` and `yield_time_ms: 1000`. The GUI needs the macOS desktop session; the default sandbox exits with code 134 (SIGABRT).
- Do not retry `nohup` in the default sandbox, launch the older `client/dist/视频助手.app`, or use the Parallels “终端” app. Those routes did not run the current source. Verify the Python process remains active and, when accessible, the Python window shows the latest UI.
- Keep the terminal session alive while the user tests. Only increment the app version when packaging a release, not when editing or launching locally.

- When the user asks to package the application, build both macOS and Windows with the same version. Increment `client/app/branding.py` once per new release; retries keep that version.
- Build Windows x64 through `.github/workflows/windows-x64.yml`, not a local Windows VM.
- Release delivery preference (updated by the user): after pushing the release commit, wait for the exact commit's Windows workflow and all verification steps to succeed, then provide the published download URLs. Do not automatically download release assets to this Mac's `client/dist`, and do not run `sync_windows_artifact.py --latest` as a default release step. Use that tool only when the user explicitly asks for a local download.
- Publish the locally built and verified macOS DMG to the matching GitHub Release as well, so both platforms can be delivered with download URLs. Local macOS build outputs may remain in `dist`; skipping automatic downloads does not skip either platform's build or verification.
- Verify release metadata (version, commit, asset names, byte sizes and available SHA-256 digests) through the GitHub API and check build-runner verification logs without downloading the assets. Return the actual asset URLs supplied by GitHub rather than guessing filenames.
- Use the existing authenticated GitHub CLI for release monitoring and publishing. A project-local installation is supported at `.local-tools/gh/bin/gh`; credentials must stay in the operating-system credential store and must not be committed or printed. Ask for authorization only if required access is actually missing.
- Keep old packages until the corresponding new packages are built and verified. Only then remove old versioned EXE/DMG packages. Preserve unrelated files in `dist`, user config, activation data and previews.

# Backend deployment

- Existing production instance: `i-bp10hpbfg71375wt265j`, region `cn-hangzhou`. Use the already-configured official Alibaba Cloud Workbench CLI at `/usr/local/bin/workbench`, not direct SSH.
- Read-only check: `workbench exec -i i-bp10hpbfg71375wt265j --timeout 30 -c 'systemctl is-active license-server license-adminweb'`. `workbench upload` transfers release files. Read `workbench <command> --help` before use.
- Existing Chrome Alibaba Cloud session also supports ECS → Remote connection → Workbench → passwordless root; that access is already enabled. Do not reset passwords or alter access permissions.
- Back up both deployed binaries before replacing `/opt/license-server/bin/server` and `adminweb`. Preserve `/opt/license-server/data` and `/etc/license-server/env`. Verify health and the admin page after restarting only the changed services.

# Windows UTF-8 subprocess logs (recurring regression)

- This issue has recurred: Windows defaults to GBK/CP936, while Node, Chromium and FFmpeg emit UTF-8. Reading their logs with bare `open('w+')`, `read_text()` or `subprocess(..., text=True)` can raise `UnicodeDecodeError: 'gbk' codec can't decode ...`.
- Incident fixed for 1.1.15: engineering demo recording failed while polling `worker.log`; error reporting also attempted to decode the same logs and could mask the original error. Asset generation had already completed and did not need rerunning.
- For external runtime text logs, explicitly use `encoding='utf-8', errors='replace'` on both normal reads and diagnostic reads. A live log can end midway through a UTF-8 character, so progress polling must tolerate partial characters. Keep image/video pipes binary; do not decode binary media as text.
- Always specify encoding/error handling on subprocess text output. Do not depend on the developer's macOS locale, Windows system locale, or a global UTF-8 environment variable to make packaged builds work.
- Use `app.browser_capture._runtime_log` for demo runtime logs. Keep `tests/test_demo_log_encoding.py` covering Chinese UTF-8 output under simulated CP936 and partially written characters. Review newly added process/log paths for the same omission before packaging.

- Every Windows release must produce and publish `videoAssistant-<version>-windows-x64.zip` on the build runner, containing the verified EXE, matching double-click checker, third-party license files, README and SHA-256. Validate ZIP CRC and the enclosed EXE hash on the runner before publishing. Generate ZIP/checker versions dynamically; never hard-code a previous version. Do not download these packages locally unless explicitly requested. Treat existing old versioned ZIPs as release packages when cleaning up after a newer verified release.

# Windows extraction incident and compatibility delivery

- Customer 1.1.15 EXE had the official byte length but a different SHA-256; this proves content changed, but does not identify whether downloading, forwarding, storage, or another component caused it. Do not assert a specific cause from that fact alone.
- 1.1.14 vs 1.1.16 comparison found 220 identical native runtime files (including OpenCV, Python and ORT); FFmpeg/ffprobe differed. The cv2 compressed block was also identical between 1.1.14 and 1.1.15. Official ZIPs and complete archive extraction passed. Windows runner frozen startup passed. These checks do not reproduce the affected customer's environment.
- A real GitHub large-asset download subsequently failed locally with `unexpected EOF`. Retry interrupted or hash-mismatched downloads and never install a partial file. File length alone is insufficient. Keep full SHA-256 and CRC validation.
- 1.1.17 adds `videoAssistant-<version>-portable-win64.zip`: a genuine PyInstaller onedir bundle, with EXE and `_internal` already expanded. It avoids cv2/DLL onefile startup extraction. A ZIP containing only a large onefile EXE does not provide this property.
- Directory compatibility packaging must pass actual OpenCV/ORT loads, browser/editor captures, CheckFolder.cmd in non-UI mode, ZIP CRC and file manifest verification. Deliver the full folder and retain `_internal`. Directory mode does not cure a damaged ZIP or establish the incident root cause.
