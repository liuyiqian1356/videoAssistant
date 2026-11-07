# Release workflow

- When the user asks to package the application, build both macOS and Windows with the same version. Increment `client/app/branding.py` once per new release; retries keep that version.
- Build Windows x64 through `.github/workflows/windows-x64.yml`, not a local Windows VM.
- After pushing the release commit, run `client/.venv-mac/bin/python client/tools/sync_windows_artifact.py --latest` from this repository. It finds the workflow for the exact release commit, waits for success, downloads and verifies the artifact, then installs the versioned EXE and latest alias into `client/dist`.
- Do not ask the user to click the artifact download on every release. Use authenticated GitHub CLI. A project-local installation is supported at `.local-tools/gh/bin/gh`; credentials must stay in the operating-system credential store and must not be committed or printed.
- If CLI authentication is missing or expired, complete the release tooling first, then request the one-time GitHub authorization. Do not describe automatic download as configured until an authenticated download has succeeded.
- Keep old packages until the corresponding new packages are built and verified. Only then remove old versioned EXE/DMG packages. Preserve unrelated files in `dist`, user config, activation data and previews.
