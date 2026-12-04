# Task 2: Windows session-cap lock initialization race

## Root cause

`_reserve()` previously opened `.session-cap.lock` with `a+b` in every spawned process, then each process checked its length and could write/flush the initialization byte before acquiring the Windows `msvcrt` byte lock. When multiple workers first initialize the path concurrently, one worker's `lock.flush()` raised `PermissionError` (observed at `tracking_diagnostics.py:82` before the fix).

## Change

- `tracking_diagnostics.py:78-92`: initialize using exclusive `xb` creation. Only the process that successfully creates the file writes and flushes the one-byte sentinel. A contender receiving `FileExistsError` waits for the byte with a monotonic deadline (`LOCK_INIT_TIMEOUT`, 2 seconds) and short sleeps; expiry raises `OSError('session-cap lock initialization timed out')`. The stale or partial lock file is not changed or deleted. Windows process-safe locking remains `msvcrt.locking`.
- `tests/test_tracking_diagnostics.py:105-125`: extended the existing four-process fresh-root cap test to assert that `.session-cap.lock` remains the expected one-byte `b'0'` sentinel after simultaneous initialization, in addition to cap and existing-session assertions.
- `tests/test_tracking_diagnostics.py:127-147`: added a deterministic stale-lock regression that creates a zero-byte lock file and verifies bounded completion with a clear `OSError`, while the file remains zero bytes.

## Verification

- Baseline reproduction: `python -m unittest tests.test_tracking_diagnostics.DiagnosticTests.test_multiprocess_reservation_respects_cap_and_never_removes_existing -v` failed with a spawned worker `PermissionError` at `lock.flush()` (line 82 in the pre-fix source); the parent observed a non-zero child exit.
- After the initial fix: the multiprocess cap test passed **8 consecutive runs**. After adding the deadline: it passed **5 consecutive runs** using `python -m unittest tests.test_tracking_diagnostics.DiagnosticTests.test_multiprocess_reservation_respects_cap_and_never_removes_existing -v`.
- TDD for the stale case: before the deadline implementation, `python -m unittest tests.test_tracking_diagnostics.DiagnosticTests.test_stale_empty_lock_fails_after_bounded_wait_without_removing_it -v` failed because the worker thread remained alive after 2 seconds. After implementation, that test passed in approximately 2 seconds and verified the file remained empty.
- Full diagnostics target: `python -m unittest tests.test_tracking_diagnostics -v` — **12 tests passed**.
- `git diff --check` — passed (only Git line-ending conversion warnings were emitted).

## Follow-up: expose asynchronous reservation failures in settings

`App.configure()` now passes the active navigator's diagnostic error queue into the settings view. The diagnostics page drains the queue on the Tk event loop, retains the latest failure for display, refreshes when the page is opened and when the log-directory button is clicked, and polls every 500 ms while the dialog exists. No Tk widget is updated from the writer thread. No file cleanup or deletion was added.

- TDD: the headless settings test initially failed because no UI-loop refresh was scheduled. It now verifies the error appears on tab selection, the timer schedules its next poll, and the status remains visible after the queue is consumed and the log action is invoked.
- `python -m unittest tests.test_themed_settings tests.test_tracking_diagnostics -v` — **26 tests passed**.
- `python -m unittest tests.test_home_flow tests.test_themed_settings -v` — **15 tests passed**, but the existing home-flow test emitted a Tk callback exception from `susu_ui.py` (`NameError: Path is not defined`); this unrelated file was not changed.

No GUI was launched. No user data or network access was used.

## Follow-up: UI review findings

- Diagnostic exception text is whitespace-normalized and capped at 160 characters before display.
- The recurring Tk `after` callback identifier is retained and cancelled on dialog close, successful save, or destroy. The callback checks window existence before it polls and before it reschedules.
- `App.save_settings()` now excludes underscore-prefixed UI-only keys. A headless test drives the real JSON writer and proves `_diagnostics_errors`, `_diagnostics_directory`, and `_diagnostics_filename` are absent from the saved config while remaining in live settings.
- RED/GREEN regressions cover text bounds, timer cancellation/no reschedule after destroy, and private-field persistence.
- `python -m unittest tests.test_themed_settings tests.test_tracking_diagnostics -v` — **29 tests passed**.
- No GUI was launched.
