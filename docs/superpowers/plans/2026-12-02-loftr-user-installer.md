# LoFTR User-Space Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish v0.2.1 with a consent-first, no-admin LoFTR installer that provisions a hash-locked Python 3.12/CUDA 12.6 runtime under LocalAppData, while preserving the normal lightweight app.

**Architecture:** Keep the existing ordinary EXE and v0.2.0 Release untouched. A PowerShell 5.1 installer downloads Python.org's 3.12.10 full app-local ZIP (with Tcl/Tk), locked wheels, and the model only after consent. It uses a private `site-packages` path; a standard-library helper verifies archive hashes and safely extracts wheel contents, preserving metadata and `.data` relocation. Release archives contain no Python runtime, wheels, or model checkpoint. A GUI launcher invokes only this private `pythonw.exe`, verifies the manifest/checkpoint, initializes CUDA, and offers explicit CPU/cancel fallback.

**Tech Stack:** Windows PowerShell 5.1 / .NET Framework; CPython 3.12.10 x64 full app-local ZIP; PyTorch 2.13.0+cu126 official CUDA index; Kornia 0.8.1; locked OpenCV/NumPy wheels; LoFTR outdoor checkpoint; `zipfile`-based wheel extractor.

**Spec:** `docs/superpowers/specs/2026-12-02-loftr-portable-release-design.md`

## Global Constraints

- No admin rights; no changes to system PATH, registry, global Python, or GPU driver.
- Plan assumes the 3.12.10 Windows full app-local ZIP is sufficient for Tk/OpenCV/torch CUDA without Windows Installer state; Task 2 must prove Tcl/Tk and native DLL imports in that exact runtime before package installation proceeds. If it lacks required GUI/runtime files, stop and request a new design choice rather than silently substituting another Python distribution.
- Default private runtime: `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR\runtime`; route data stays separate from normal `%LOCALAPPDATA%\AzurPromiliaNavigator`.
- CPython source: `https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip`, SHA-256 `8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d`; never probe/reuse another Python or Conda install.
- The full Python ZIP includes pip, but the installer deliberately does not use it; all wheel names, versions, URLs, sizes and SHA-256 values are locked. The installer verifies ZIP paths and safely extracts into the private site-packages directory; it does not install pip or mutate global Python search paths.
- PyTorch `2.13.0+cu126` wheel is fetched only from the fixed official PyTorch CUDA 12.6 index. A user-selected HTTPS PyPI mirror can serve only ordinary locked PyPI wheels; it cannot rewrite the torch or checkpoint host.
- Kornia `0.8.1`; all other package versions are pinned to tested Windows wheels.
- Checkpoint source: `https://huggingface.co/kornia/loftr/resolve/ccc5764ce31dc3f36622379a598f7bea239e2e44/loftr_outdoor.ckpt`, SHA-256 `21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`; use a pinned revision/blob URL in the lock.
- Before network access or directory creation, show exact sources, versions, target, approximate total download, GPU-driver prerequisite and require consent.
- Failed hashes/incompatibilities stop installation. Downloads stage within the fixed product LocalAppData tree and are atomically promoted after validation. Retry never deletes the ordinary-app data.
- CPU fallback is explicit and marked slow/experimental. CUDA driver must already be installed; no driver package is downloaded.
- No automatic uninstall in this first release; README shows the private runtime path.
- v0.2.1 includes the ordinary lightweight EXE, LoFTR GUI launcher, install script, app/map assets, notices and checksums; it excludes Python, wheels, Torch/CUDA runtime, model checkpoint, recordings, routes, caches and credentials.
- GitHub's per-asset limit is 2 GiB. Every v0.2.1 Release asset is small app/installer/source/notice material and must remain below that limit; never package the 2.59 GB torch wheel or model/runtime artifacts in a release asset.

## Review Focus

- Consent declined: zero network requests and zero runtime/staging directories (Task 2).
- Mirror URL redirects to HTTP, outside selected origin, or supplies a wheel with wrong hash: reject without promoting; torch remains official (Tasks 1–2).
- Wheel ZIP path traversal or malformed `.data` relocation: reject before any file escapes staging (Task 2).
- Interrupted install or prior ordinary data: safely resume/retry private staging without deleting/replacing unrelated data (Task 2).
- Missing runtime, bad manifest/checkpoint, CUDA init failure: clear GUI installer guidance or CPU/cancel choice, no file picker (Task 3).

---

### Task 1: Lock schema and source/hash validation

**Files:** `requirements-loftr-win.txt`, `tools/loftr_requirements_lock.py`, `tests/test_loftr_lock.py`; checkpoint attribution stays in the existing `assets/susu/NOTICE.md` plus the installer release manifest.

**Interfaces:**
- `load_lock(path: Path, mirror_url: str | None = None) -> list[LockedArtifact]`.
- `estimate_download(lock: list[LockedArtifact]) -> int`.
- `LockedArtifact(name: str, version: str, url: str, sha256: str, size: int)`.
- Only ordinary PyPI artifacts with source class `pypi` may be remapped to a validated user HTTPS mirror. Torch and checkpoint records use a distinct immutable source class.

- [ ] Write tests for duplicate/missing package names, malformed SHA, invalid size, non-HTTPS mirror, allowed PyPI mirror remap, rejected torch remap, rejected checkpoint remap and byte-size summation.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_lock.py -v`; confirm failures stem from absent lock parser.
- [ ] Record the exact Python app-local ZIP URL/SHA/size, exact Windows wheel URLs/SHA/size, official torch CUDA wheel URL/SHA, checkpoint revision/SHA, and dependency notices.
- [ ] Implement strict JSON lock parser and mirror validation, including host allow/selection rules; report displayed total from locked artifact sizes.
- [ ] Re-run tests. Separately verify each configured artifact by download to temp and local hash before carrying hashes forward.

### Task 2: Consent-first PowerShell bootstrap and safe wheel extraction

**Files:** Create `Install-LoFTR.ps1`, `Install-LoFTR.cmd`, `tools/install_loftr_runtime.py`, `tests/test_loftr_installer.py` (Python-driven script integration tests). The Python helper is shipped as a reviewed first-party installer component.

**Interfaces:**
- Installer options: `-MirrorUrl`, `-InstallRoot`, `-NoPrompt` (test-only), `-DryRun`; default install root is `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR\runtime`. PowerShell handles mirror choice, preflight, consent and Python archive bootstrap; the verified private Python helper downloads and validates locked wheels and checkpoint.
- `validate_wheel_entries(entries, stage_root) -> list[WheelEntry]` rejects absolute/traversal paths, invalid zip entries and unsafe `.data` destinations.
- `extract_verified_wheel(wheel: Path, stage: Path, source_class: str) -> None` verifies file hash against the lock before extracting only into the private staged site-packages.
- Bootstrap dependencies are Windows PowerShell 5.1/.NET plus the Python standard-library helper that ships with the release; do not require pip to install the runtime.

- [ ] Write tests for no-network on cancel, no-directory creation before consent, fake HTTPS mirror accepted for ordinary PyPI artifacts only, official torch URL invariant, tampered artifact rejection, ZIP slip rejection, `.data/purelib` and `.data/platlib` safe relocation, disk failure leaves old runtime untouched, symlink/junction redirection rejected, and normal-app database unchanged.
- [ ] Run tests and observe expected failures before implementation.
- [ ] Implement preflight UI showing locked source/version/total/target/GPU prerequisite. Require explicit consent before download or file creation.
- [ ] Download the full Python ZIP, check SHA, extract to private staging; invoke the full private Python runtime plus the bundled helper to download, check and extract wheels/checkpoint; use a fixed private site-packages path only. Do not modify global Python state, user site or registry paths.
- [ ] Verify the Python helper performs the single locked-wheel/checkpoint download pass into product cache, checks hashes, safely extracts `.data` mappings, and leaves installation staging until validation succeeds; CUDA torch must use the fixed official index.
- [ ] Check root/runtime/wheel/checkpoint staging paths are not junctions/symlinks. Write atomic runtime manifest; promote only once all artifacts pass. On failure retain only safe verified download cache or remove the installer's own staging files; never touch unrelated data.
- [ ] Run installer tests; verify cancel performs no HTTP or directory creation; verify corrupt wheel/checkpoint cannot be activated and interrupted retry preserves normal-app data.

### Task 3: Installed-runtime GUI launcher, CUDA/CPU selection and HUD

**Files:** Modify `loftr_launcher.pyw`, `overlay.py`, `susu_tracker.py`; create `tests/test_loftr_launcher.py`, `tests/test_loftr_runtime.py`.

**Interfaces:**
- `load_installed_runtime(root: Path, lock_path: Path) -> RuntimeManifest` reads only `active.json` at the fixed runtime root; accepts only `build-` followed by 32 lowercase hex UUID characters, checks lock SHA and checkpoint SHA, and returns validated private `pythonw.exe`, `site-packages` and checkpoint locations.
- `choose_compute_device(cuda_probe, prompt) -> Literal['cuda', 'cpu']` returns explicit device or raises `StartupCancelled`.
- Launcher removes inherited `PYTHONPATH` and explicitly sets the private child interpreter's import paths to the private runtime and shipped app directory, sets existing `AZUR_LOFTR_WEIGHTS`/`AZUR_LOFTR_DEVICE`, invokes only installed `pythonw.exe` and shows installer guidance when the environment is absent.

- [ ] Write tests for no `filedialog`, missing runtime guidance, manifest/checkpoint hash failure, valid runtime path, CUDA success, CUDA failure CPU/cancel, CPU HUD badge/slow warning, no host paths in HUD, and ordinary mode importing no torch.
- [ ] Run launcher tests and observe expected initial failures.
- [ ] Implement manifest/hash validation and GUI-only launcher; never call PowerShell/cmd to start the application and never select an arbitrary existing Python.
- [ ] Pre-initialize Torch/CUDA/LoFTR before navigation. On failure ask Continue in CPU mode / Cancel. Keep an explicit device-mode setting so HUD reports CUDA or CPU and CPU lowers update rate.
- [ ] Re-run tests and existing ordinary mode tests.

### Task 4: Window capture scaling and resize reset

**Files:** Modify `overlay.py`, `settings_ui.py`; update `tests/test_window_capture.py`, create `tests/test_loftr_runtime.py` cases as needed.

**Interfaces:** `client_roi(roi: tuple[int,int,int,int], client_size: tuple[int,int], auto_scale: bool = True) -> tuple[int,int,int,int]` maps the 1920x1080 reference isotropically into physical client coordinates. `LiveSource.read` recomputes HWND/client geometry each frame; a changed HWND or size clears tracker lock, returns one pause sample, and begins fresh capture.

- [ ] Verify failing tests for 1280x720, 1600x900, 1920x1080, undersized windows, move, resize, overlay occlusion and stale-position freeze.
- [ ] Implement only isotropic coordinate projection; do not change DPI, inject input or search the full desktop. The existing custom-ROI checkbox defaults to current behavior.
- [ ] On geometry change clear both base and optional tracker confidence, retain but gray the last trusted dot, then require the existing two-frame confirmation.
- [ ] CPU fallback reduces LoFTR verifier cadence and labels the HUD `LoFTR · CPU · 实验模式（非实时）`; CUDA mode labels `LoFTR · CUDA` and shows measured inference latency. Verify labels reveal no machine paths.
- [ ] Run real HWND tests, `tests/test_window_capture.py` and LOFTR resize/freeze tests.

### Task 5: Lock-driven v0.2.1 archive, full verification and publication

**Files:** Modify `README.md`, `tools/build_windows.py`, `.gitignore`; create `tools/build_loftr_release.py`, `tests/test_loftr_release.py`; produce release artifacts.

**Interfaces:** Build reads only the lock and produces `release/AzurPromilia-LoFTR-Installer-0.2.1.zip`, ordinary EXE and LoFTR GUI launcher, installer scripts, lock, app/map assets and notices. The Python archive is downloaded at install time. It MUST NOT include Python/Torch/CUDA wheels, checkpoint, recordings, route DB, model cache or credentials. SHA manifest lists the release ZIP and external download artifact hashes/sizes.

- [ ] Add failing tests for allowlisted ZIP inventory, absent wheels/runtime/checkpoint/private files, documented install sources/mirror rules, checksum manifest and ZIP CRC.
- [ ] Run release tests and observe expected initial failures.
- [ ] Implement archive creation from the verified allowlist; leave ordinary EXE and v0.2.0 release unmodified. Update README with v0.2.0 normal link; v0.2.1 installer, selected PyPI mirror scope, immutable CUDA/model sources, hashes, no admin, CPU limitations, no auto-uninstaller and private runtime path.
- [ ] In a clean temporary LocalAppData, install without admin; verify consent/cancel, Python/wheel/model hashes, repeat install, injected network failure, GUI launch, CUDA initialization and CPU/cancel route.
- [ ] Run GPU A/B recording and report acceptance, max uninterrupted rejection, p95 update time and common-position delta. State ground-truth limitations; never equate accepted ratio to accuracy.
- [ ] Verify install failure leaves ordinary-mode routes/markers intact and records no machine-wide environment/registry changes; no uninstaller is shipped in this release.
- [ ] Run full tests; expected 0 failures with any missing-user-recording skips enumerated.
- [ ] Verify runtime/archive sizes (<2 GiB each Release asset), source/licenses, ZIP CRC, hashes, GUI subsystem, no console and absence of private files.
- [ ] Push final source through port 7890; publish `v0.2.1` with the installer archive only after public API reports exact tag/commit, `draft=false`, expected assets and matching hashes; leave v0.2.0 intact.
