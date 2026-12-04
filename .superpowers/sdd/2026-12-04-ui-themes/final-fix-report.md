# Final UI themes review fixes

Base: `849f65e`. Scope: the cross-window test fixture, non-Windows shortcut binding, and a regression for the existing archive ambiguity rule. No startup or archive production logic changed.

- [Theme fixture](<../../../tests/test_ui_themes.py#L55-L101>): the cross-window test now saves a two-point route with `Library.save` before constructing `App`. The manifest's map ID, version and dimensions match the local map asset. The headless test uses the same fixture and exercises real planner startup, selection and drawing with a fake canvas; it checks the selected fixture ID, matching map metadata, the `route_line` coordinates and unchanged theme-only settings bytes. A settings file still prevents an empty initialized library from seeding the sample.
- [Non-Windows bindings](<../../../overlay.py#L1041-L1045>): only supported actions receive fallback bindings. The [fake HUD test](<../../../tests/test_themed_hud.py#L105-L114>) checks that an unknown action cannot bind its own key or steal the configured Interact shortcut. The existing [settings persistence test](<../../../tests/test_themed_settings.py#L193-L209>) confirms unknown keys still survive saves.
- [Archive ambiguity regression](<../../../tests/test_route_deletion.py#L131-L147>): editing a temporary legacy-named manifest creates a second, canonical manifest with the same ID. Archiving returns the explicit non-unique-manifest `ValueError`, preserves both manifests byte-for-byte, and creates no archive directory. No legacy or existing archives were opened.

## Guarded verification

- Fixture RED: the guarded `test_ui_themes.PlannerThemeFixture` failed with `planner.route is None` before seeding. It passed after seeding.
- Fallback RED: guarded `test_themed_hud.ThemedHudTest.test_fallback_ignores_unknown_actions_without_overriding_shortcuts` failed before the filter because `<F22>` was bound to an unknown action. The archive characterization and fixture proof passed in that same run. The fallback passed after filtering.
- Final GREEN: **55 selected, 54 passed, 1 skipped, no failures, 0 forbidden calls intercepted**. Windows denied symlink creation (`WinError 1314`) in `test_archive_rejects_aliased_paths_even_inside_library`; the separate reparse-point test passed. An initial wrapper incorrectly rejected Tcl's positional `useTk=False` and stopped 11 settings tests before interpreter initialization. The signature-aware guard below corrected the wrapper; all 11 passed on rerun.
- `git diff --check` passed. No GUI, Tk window, app entry point, focus operations, networking, real user data, other branches, or unrestricted discovery were used. Native cross-window, checkbox and HUD acceptance remain deferred.

Reproduce the final check from this worktree by piping the following into `python -B -` (PowerShell: set `$env:PYTHONIOENCODING='utf-8'`):

```python
import os, socket, sys, tempfile, tkinter, unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = ['tests']
for key in tuple(os.environ):
    if key.startswith(('AZUR_', 'LOFTR_QA_')):
        del os.environ[key]

blocked_calls = []
def forbidden(*args, **kwargs):
    blocked_calls.append('GUI, app entry point, or network')
    raise AssertionError(blocked_calls[-1])

def tcl_only(self, screenName=None, baseName=None, className='Tk', useTk=True, sync=False, use=None):
    if useTk is not False:
        forbidden()
    return tk_init(self, screenName, baseName, className, useTk, sync, use)

tk_init = tkinter.Tk.__init__
with (tempfile.TemporaryDirectory() as scratch,
      patch.object(tkinter.Tk, '__init__', tcl_only),
      patch.object(tkinter.Tk, 'loadtk', forbidden),
      patch.object(tkinter.Toplevel, '__init__', forbidden),
      patch.object(socket, 'getaddrinfo', forbidden),
      patch.object(socket, 'create_connection', forbidden),
      patch.object(socket.socket, 'connect', forbidden),
      patch.object(socket.socket, 'connect_ex', forbidden),
      patch.object(socket.socket, 'sendto', forbidden)):
    os.environ['AZUR_NAV_DATA'] = str(Path(scratch) / 'data')
    import app
    with patch.object(app, 'main', forbidden):
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'test_ui_themes.ComboboxPopdownThemes', 'test_ui_themes.PlannerThemeFixture',
            'test_themed_hud', 'test_themed_settings', 'test_route_deletion',
            'test_routes', 'test_exploration', 'test_navigation_session',
        ])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        print(f'Forbidden calls intercepted: {len(blocked_calls)}')
        sys.exit(0 if result.wasSuccessful() and not blocked_calls else 1)
```
