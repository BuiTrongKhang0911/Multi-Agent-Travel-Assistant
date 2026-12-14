"""Atomically update reports that may be open in a Windows editor."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep


def save_report(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                   prefix=path.name + '.', suffix='.tmp', delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            json.dump(value, temporary, ensure_ascii=False, indent=2, default=str)
            temporary.write('\n')
        for attempt in range(5):
            try:
                temporary_path.replace(path)
                return
            except PermissionError as error:
                if getattr(error, 'winerror', None) not in (5, 32, 33) or attempt == 4:
                    raise
                sleep(0.1 * 2**attempt)
    finally:
        temporary_path.unlink(missing_ok=True)
