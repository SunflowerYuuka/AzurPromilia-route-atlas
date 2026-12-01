# LoFTR Complete Portable Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish v0.2.1 as a single self-contained, windowed Windows x64 LoFTR CUDA EXE with selectable CPU fallback while preserving the ordinary v0.2.0 release.

**Architecture:** Add a frozen-LoFTR bootstrap that verifies the bundled checkpoint and pre-initializes CUDA before calling the shared Tk application. Build it from isolated pinned Python 3.12 CUDA wheels using PyInstaller one-file GUI mode. The ordinary v0.2.0 executable remains unchanged and is not duplicated in v0.2.1.

**Tech Stack:** Windows x64, CPython 3.12, PyInstaller, PyTorch CUDA 12.6, Kornia 0.8.1, OpenCV, existing Tkinter application, LoFTR outdoor checkpoint.

**Spec:** `docs/superpowers/specs/2026-12-02-loftr-portable-release-design.md`

## Global Constraints

- Keep v0.2.0 light build and release unchanged.
- Bundle Python/Tk, torch, Kornia, CUDA user libraries, app, data and checkpoint; never download model weights at runtime.
- Do not bundle NVIDIA kernel/display drivers.
- Bundled checkpoint SHA-256: `21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`.
- Do not upload an EXE or ZIP at or above GitHub's 2 GiB per-asset limit; if measured sizes exceed the limit, stop and ask the user before changing the release architecture.
- Do not package user recordings, route databases, temporary captures, credentials or local model-cache folders beyond the single verified checkpoint.
- Preserve ROI scaling, freeze on loss, conservative geometric rejection and clear CUDA/CPU status.
- Keep accuracy claims scoped to measured experiments; prior LoFTR A/B was 373/404 accepted and p95 398 ms on one RTX 4060 Ti, not a universal accuracy/latency guarantee.

## Review Focus

- Missing/corrupt bundled weight: reject with a GUI error after SHA verification; tested in Task 1.
- No CUDA device or broken CUDA runtime: offer explicit CPU/cancel dialog, no hidden switch; tested in Task 1.
- Unicode extraction path and one-file `_MEIPASS`: resolve all bundled data from frozen root; tested in Task 4.
- Window move/resize and scaled ROI: recompute client rectangle, pause for one sample on geometry change, then reacquire; tested in Task 3.
- Wrong region or ambiguous duplicate terrain: LoFTR rejects and freezes rather than choosing a plausible alternative; tested in Task 3.

---

### Task 1: Frozen application bootstrap and CUDA/CPU choice

**Files:** Create `loftr_frozen.py`; modify `overlay.py`; create `tests/test_loftr_launcher.py`.

**Interfaces:** `prepare_runtime(root: Path, choose_device: Callable[[str], bool], cuda_available: Callable[[], bool]) -> str`. Returns `"cuda"` or `"cpu"`; raises a specific startup error on cancellation or invalid checkpoint. Bundle weight at `<frozen-root>/models/loftr_outdoor.ckpt`.

- [ ] Write tests `test_bundled_checkpoint_hash_is_verified`, `test_cuda_initialization_uses_bundled_path`, `test_cuda_failure_allows_explicit_cpu_or_cancel`, `test_missing_or_tampered_checkpoint_shows_startup_error`, and `test_offline_bootstrap_never_requests_network`.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_launcher.py -v`; confirm intended initial failures.
- [ ] Implement the frozen-root loader; hash-check checkpoint; instantiate local `DenseVerifier`; initialize selected device; write `AZUR_LOFTR_WEIGHTS`/`AZUR_LOFTR_DEVICE` into process environment; call existing `app.main()` in the same process.
- [ ] Re-run the five tests and ordinary-mode no-torch test `python -B -m unittest discover -s tests -p test_dense_verify.py -v`; all must pass.

### Task 2: CUDA package inventory, redistributability and size gate

**Files:** Create `requirements-loftr-win.txt`, `tools/build_loftr_windows.py`, `assets/susu/loftr-checkpoint-NOTICE.md`; modify `tests/test_loftr_build.py`.

**Interfaces:** `inventory_runtime(env: Path, checkpoint: Path) -> dict[str, object]` reports Python/Torch/Kornia/CUDA versions, checkpoint hash, required binaries, required license notices, and estimated bundle size. `build(work: Path) -> tuple[Path, Path]` produces the EXE and ZIP.

- [ ] Write tests `test_rejects_wrong_python_or_torch_cuda_version`, `test_requires_matching_checkpoint_hash`, `test_requires_license_notice_for_each_cuda_runtime`, `test_rejects_predicted_asset_over_2gib`, and `test_bundle_file_allowlist_excludes_machine_data`.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_build.py -v`; confirm initial failures.
- [ ] Inventory the existing Python 3.12.13 / torch 2.13.0+cu126 / Kornia 0.8.1 environment and the 46,341,978-byte checkpoint; identify CUDA runtime redistribution DLLs and their actual license notices. Do not collect the entire Conda environment wholesale.
- [ ] Implement a build manifest that stages only required runtimes, app modules, 8,425-point map snapshot, fixed app assets, checkpoint and notices. Run the size/license gate **before** PyInstaller and stop if either EXE or ZIP is ≥2 GiB or any required CUDA component lacks a redistributable notice.
- [ ] Re-run build inventory tests; run the size inventory in the validated environment. If the gate refuses, return to the user with evidence and request approval for a different architecture.

### Task 3: Windowed capture and tracker runtime integration

**Files:** Modify `overlay.py`, `susu_tracker.py`, `settings_ui.py`; create `tests/test_loftr_runtime.py`; retain/update `tests/test_window_capture.py`.

**Interfaces:** `client_roi(roi, client_size, auto_scale=True)` remains the existing physical client-area transform. HUD states are exactly `LoFTR · CUDA` or `LoFTR · CPU` when frozen LoFTR is active; ordinary mode keeps its current label.

- [ ] Add tests `test_device_status_is_visible_and_contains_no_host_paths`, `test_resize_freezes_then_reacquires`, `test_too_small_client_pauses`, `test_low_confidence_keeps_last_position`, and `test_wrong_map_candidate_is_rejected`.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_runtime.py -v`; confirm failures.
- [ ] Implement device-mode status and retain current `SusuTracker`/LoFTR conservative validation. Correct the worker so changing HWND or size invalidates the current lock and next samples reacquire.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_runtime.py -v` and `python -B -m unittest discover -s tests -p test_window_capture.py -v`.

### Task 4: Release docs, one-file build, clean-host smoke and v0.2.1 publication

**Files:** Modify `README.md`, `tools/build_loftr_windows.py`; create `tests/test_loftr_release.py`; produce release-only ZIP and checksum.

**Interfaces:** `build(work)` writes `release/AzurPromilia-LoFTR-Windows-x64.exe`, `release/AzurPromilia-LoFTR-Windows-x64.zip`, and `release/SHA256SUMS-v0.2.1.txt`. The v0.2.1 ZIP contains exactly one `.exe`; it does not include the ordinary light EXE.

- [ ] Add failing tests `test_release_zip_has_only_the_loftr_exe`, `test_release_contains_checkpoint_and_all_notices`, `test_release_excludes_private_material`, and `test_release_archive_crc`.
- [ ] Run `python -B -m unittest discover -s tests -p test_loftr_release.py -v`; verify expected failures.
- [ ] Implement PyInstaller `--onefile --windowed` with the explicit app icon and collected CUDA assets. Add precise README v0.2.1 instructions, size estimate, CUDA driver prerequisite, manual CPU fallback and experimental latency caveat.
- [ ] Build x64 EXE/ZIP. Inspect archive list, licenses, checkpoint hash, size and PE subsystem. Launch from a Unicode temp directory with OS-only `PATH`; assert homepage opens and no `cmd.exe` child. Smoke-test CUDA model initialization and explicit CPU/cancel paths.
- [ ] Run A/B with `python -B tools/dense_replay.py <recording> --weights <checkpoint> --device cuda`; record acceptance, longest loss, p95 runtime and common-fix delta without claiming ground-truth accuracy.
- [ ] Run `python -B -m unittest discover -s tests -v`; expected 0 failures, explicitly name any tests skipped due to private-recording absence.
- [ ] Verify ZIP/EXE each <2 GiB, CRC, hashes, icon, DLL/license inventory; push source through port 7890. Publish v0.2.1 with only the LoFTR ZIP and checksum; verify public tag, target commit, published state and remote asset digest. Leave v0.2.0 untouched.
