"""Run with the explicitly trusted/validated python.exe -I -S -B. No pip or downloads.

Installer contract: active/external = probe only; register = explicit consent in
caller + repeat real probe + enroll per user. Exit 0 CUDA, 10 working CPU, 1 fail.
"""
import argparse
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', required=True, choices=('active', 'external', 'register'))
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--weights', type=Path)
    args = parser.parse_args(argv)
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise ValueError('probe requires -I -S -B isolation')
    release = Path(__file__).resolve().parents[1]
    # Never select app code from the working directory, the checkpoint path,
    # or the external environment. ZIP uses the sibling, source the repo root.
    payload = release / 'loftr-runtime' if (release / 'loftr-runtime').is_dir() else release
    sys.path.insert(0, str(payload))
    from loftr_startup import (external_candidate, load_installed_runtime, probe_runtime,
                               register_external, user_root)
    if args.root != user_root():
        raise ValueError('--root must be the current user private runtime')
    lock = release / 'requirements-loftr-win.txt'
    python = Path(sys.executable)
    if args.mode == 'active':
        runtime = load_installed_runtime(args.root, lock)
        console = runtime.python if runtime.external else runtime.python.with_name('python.exe')
        if python != console or args.weights is not None:
            raise ValueError('active probe must use exactly the active interpreter and its model')
    else:
        runtime = external_candidate(args.root, python, lock, args.weights)
    def try_cpu(warning):
        print(warning.splitlines()[0], file=sys.stderr)
        return True
    device = probe_runtime(runtime, payload / 'app.py', try_cpu)
    if args.mode == 'register':
        register_external(runtime)
    print('LoFTR offline inference OK: ' + device.upper())
    return 0 if device == 'cuda' else 10


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print('LoFTR probe failed: ' + str(exc), file=sys.stderr)
        sys.exit(1)
