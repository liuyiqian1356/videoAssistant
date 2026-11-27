# Release workflow

# Local macOS development launch

- For a user request to run the current source locally, start from `client` with `.venv-mac/bin/python launcher.py` in a persistent `exec_command` session using `sandbox_permissions: "require_escalated"` and `yield_time_ms: 1000`. The GUI needs the macOS desktop session; the default sandbox exits with code 134 (SIGABRT).
- Do not retry `nohup` in the default sandbox, launch the older `client/dist/视频助手.app`, or use the Parallels “终端” app. Those routes did not run the current source. Verify the Python process remains active and, when accessible, the Python window shows the latest UI.
- Keep the terminal session alive while the user tests. Only increment the app version when packaging a release, not when editing or launching locally.

- When the user asks to package the application, build both macOS and Windows with the same version. Increment `client/app/branding.py` once per new release; retries keep that version.
- Build Windows x64 through `.github/workflows/windows-x64.yml`, not a local Windows VM.
- After pushing the release commit, run `client/.venv-mac/bin/python client/tools/sync_windows_artifact.py --latest` from this repository. It finds the workflow for the exact release commit, waits for success, downloads and verifies the artifact, then installs the versioned EXE and latest alias into `client/dist`.
- Do not ask the user to click the artifact download on every release. Use authenticated GitHub CLI. A project-local installation is supported at `.local-tools/gh/bin/gh`; credentials must stay in the operating-system credential store and must not be committed or printed.
- If CLI authentication is missing or expired, complete the release tooling first, then request the one-time GitHub authorization. Do not describe automatic download as configured until an authenticated download has succeeded.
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

- Every Windows release must also produce `client/dist/videoAssistant-<version>-windows-x64.zip`. The automatic sync tool builds it from the verified EXE and includes the matching double-click checker, third-party license files, README and SHA-256. Validate ZIP CRC and the enclosed EXE hash before replacing an existing ZIP. Generating a ZIP/checker must read the release version dynamically; never hard-code a previous version. Treat old versioned ZIPs as release packages when cleaning up after a newer verified release.
