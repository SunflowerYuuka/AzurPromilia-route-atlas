# Task 2: Windows session-cap lock initialization race

## Root cause

`_reserve()` previously opened `.session-cap.lock` with `a+b` in every spawned process, then each process checked its length and could write/flush the initialization byte before acquiring the Windows `msvcrt` byte lock. When multiple workers first initialize the path concurrently, one worker's `lock.flush()` raised `PermissionError` (observed at `tracking_diagnostics.py:82` before the fix).

## Change

- `tracking_diagnostics.py:78-86`: initialize using exclusive `xb` creation. Only the process that successfully creates the file writes and flushes the one-byte sentinel. A contender receiving `FileExistsError` waits until the creator has written the byte, then opens the existing file. Windows process-safe locking remains `msvcrt.locking` at line 86; no lock, session, or claim files are deleted.
- `tests/test_tracking_diagnostics.py:105-125`: extended the existing four-process fresh-root cap test to assert that `.session-cap.lock` remains the expected one-byte `b'0'` sentinel after simultaneous initialization, in addition to the cap and existing-session assertions.

## Verification

- Baseline reproduction: `python -m unittest tests.test_tracking_diagnostics.DiagnosticTests.test_multiprocess_reservation_respects_cap_and_never_removes_existing -v` failed with a spawned worker `PermissionError` at `lock.flush()` (line 82 in the pre-fix source); the parent observed a non-zero child exit.
- After the change: the focused test passed **8 consecutive runs** using the same command.
- Full diagnostics target: `python -m unittest tests.test_tracking_diagnostics -v` — **11 tests passed**.
- `git diff --check` — passed (only Git line-ending conversion warnings were emitted).

No GUI, Tk, user data, or network access was used.
