"""Verify the frozen data, optionally comparing the active backend files."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-backend', action='store_true')
    args = parser.parse_args()
    files = json.loads((HERE / 'manifest.json').read_bytes())['files']
    failures = []
    for name, entry in files.items():
        path = HERE / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            failures.append(name)
            continue
        if args.check_backend:
            active = HERE.parents[1] / entry['backend_path']
            if not active.is_file() or active.read_bytes().replace(b'\r\n', b'\n') != path.read_bytes().replace(b'\r\n', b'\n'):
                failures.append(entry['backend_path'])
                continue
        print('OK', name)
    if failures:
        raise SystemExit('Missing or changed files: ' + ', '.join(failures))


if __name__ == '__main__':
    main()
