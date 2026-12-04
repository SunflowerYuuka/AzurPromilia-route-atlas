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

No GUI, Tk, user data, or network access was used.
