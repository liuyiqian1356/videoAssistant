# Media core

Rust companion process; no shell expansion and no Python ABI dependency.
`tools/prepare_media_core.py` builds with Cargo.lock, verifies the protocol and
stages the executable and dependency notices. Windows uses static CRT linking.
End users do not install Rust. Both desktop packaging scripts require this core.

- `--run job.json`: inherit actual stdin/stdout/stderr (binary-safe), supervise a
  child process group/job; write atomic result JSON. A cancellation marker,
  deadline or owner-process exit terminates descendants. Normal root exit also
  cleans up remaining descendants. Windows retains an owner process handle to
  avoid confusing a reused PID with the original owner.
- JSON stdin operations `ping`, `pairs`, `overlap`, protocol version 1. All u64
  fingerprints are decimal strings. DCT/interpolation remains in the existing
  Python/NumPy path; Python applies the original final scan threshold. Rust's
  candidate threshold deliberately admits a small rounding margin.
- `command-group` 5.0.1 is vendored with its upstream licenses. The sole behavior
  patch kills and reaps a suspended Windows child if job assignment fails.

Run `python -m unittest discover -s tests -p test_native_core.py -v` from client
for real process-tree, protocol, binary-pipe and matching-parity regressions.
A cross-platform compile check does not prove Windows runtime behavior; the
same tests and frozen self-test must pass on the Windows build runner.

A local matching-only sample (800 videos, five precomputed fingerprints each,
319600 pairs) took 0.468s in the reference Python loop and 0.017s via Rust,
including JSON/worker startup. 100 repeated-tail matches took 0.581s vs 0.374s.
These are one-machine synthetic measurements, excluding media decode/encode,
not guarantees for total video processing speed.
