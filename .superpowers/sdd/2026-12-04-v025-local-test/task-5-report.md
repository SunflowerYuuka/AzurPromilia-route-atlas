# Task 5 report — mark current route unexplored

Base: `bc7c7da` (worktree `feature/v025`). Scope: Task 5 only; existing unrelated edits in `overlay.py`, `tests/test_tracking_diagnostics.py`, and `tracking_diagnostics.py` were left untouched and excluded from the commit.

## Implementation

- Added `Exploration.clear_manual_many(area, points)`: deduplicates point keys, deletes only rows whose source is exactly `manual` in one SQLite transaction, calculates remaining-area marks before commit completion, and updates the in-memory cache only after transaction commit. Empty inputs return 0; deletion errors roll back and leave cache unchanged.
- Added route-wide unexplore actions to the saved-route planner and route home/planner picker. Route symbols use the existing catalog-symbol mapping; free waypoints and unmatched IDs are skipped, duplicates counted once. The confirmation gives a removal count and warns the state is shared by other routes in the same area; it says other-source marks and route progress are retained. Cancel and zero-manual-mark routes do not mutate data. Successful updates refresh the home and redraw the current planner.
- Added headless unit tests for duplicate IDs, waypoints, missing IDs, zero input/no-op, another area, other origins including `map-data`, transaction rollback and cache consistency, cancel, current route catalog-symbol mapping, route progress, and a shared-state route scenario. Added a route-mark regression test (not run because its fixture constructs Tk).
- No route file, capture behavior, or progress-writing logic changed.

## TDD evidence and verification

- RED: `python -B -m unittest discover -s tests -p test_unexplore_route.py -v` — failed as expected on missing `clear_manual_many`, `unmark_route`, and `mark_saved_route_unexplored` (6 errors).
- GREEN: same command — `Ran 6 tests ... OK`.
- `python -B -m unittest discover -s tests -p test_exploration.py -v` — 1 passed.
- Safe route-deletion subset: explicit `unittest` invocation excluding `test_navigation_blocks_archive_before_confirmation` — 14 passed, 1 skipped (Windows symlink privilege unavailable).
- `git diff --check` — passed.
- `python -B -m unittest discover -s tests -p test_route_marks.py -v` was attempted before recognizing the fixture is GUI/Tk-based; 8 failures were all in route navigation/capture assertions with the navigation session stuck at index 0, while the new route-unexplore regression passed. The saved-route route-mark test also initially asserted membership of a catalog waypoint object in planner-created route points; corrected it to assert the waypoint slot/type instead. Per instruction, no further GUI/Tk execution was attempted.
- `python -B -m unittest discover -s tests -p test_route_deletion.py -v` was attempted; its existing `test_navigation_blocks_archive_before_confirmation` called `_choose_live_target`, which attempted `tkinter.Toplevel`, then errored because its mocked root was not a Tk interpreter. Remaining tests passed, with one symlink-privilege skip. To avoid rerunning any Tk path, the explicit safe subset above passed. No GUI window was activated, no focus was changed, and no app was launched.
- Full test discovery was not run because the repository suite contains GUI/Tk/native/capture tests and no existing repository-provided guard that safely excludes them was found. In particular, the Tk-containing `test_route_marks.py` suite is not reported as green.

## Self-review

- Transaction failures happen before cache mutation; rollback tests prove both existing manual marks remain on disk and the original store cache remains intact.
- The SQL deletion is constrained to the requested area, requested distinct point IDs, and `source='manual'`. A `map-data` mark therefore remains visible in the cache after removing a manual mark for the same key.
- Unexplore code only reads route points/catalog symbols and exploration marks; it never writes route files or progress.
- Known verification limitation: the brief-listed legacy GUI-based route-mark and route-deletion suites cannot safely complete under the explicit no-Tk/no-native constraint. Their exact outcomes are recorded above; pure database and headless behavior passed.
