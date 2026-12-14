"""Export the three live MongoDB collections to verified Extended JSON Lines files."""
import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from bson import BSON, json_util

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.import_pois import CATALOGUE, COLLECTIONS, snapshot, validate_catalogue
from travel_agent.mongo import mongo_database


def export(db, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as temp:
        stage = Path(temp)
        for name in COLLECTIONS:
            path = stage / f"{name}.mongo.jsonl"
            with path.open("w", encoding="utf-8", newline="\n") as stream:
                for row in db[name].find({}):
                    stream.write(json_util.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

        validate_catalogue((stage / CATALOGUE.name).read_bytes())
        rows = snapshot(stage)
        for name, docs in rows.items():
            # Also catches changes to field types during Extended JSON conversion.
            if {BSON.encode(x) for x in docs} != {BSON.encode(x) for x in db[name].find({})}:
                raise ValueError(f"{name} changed during export or failed the BSON round trip")
        if db.labels.find_one({"_id": "__lease:catalogue"}):
            raise RuntimeError("Label assignment is in progress. Retry when it finishes.")

        # Keep a rollback copy until all three replacements have succeeded.
        replaced = []
        try:
            for name in COLLECTIONS:
                target = destination / f"{name}.mongo.jsonl"
                backup = stage / (target.name + ".old")
                if target.exists():
                    shutil.copy2(target, backup)
                (stage / target.name).replace(target)
                replaced.append((target, backup))
        except OSError:
            for target, backup in reversed(replaced):
                if backup.exists():
                    backup.replace(target)
                else:
                    target.unlink()
            raise
        return {name: len(docs) for name, docs in rows.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=CATALOGUE.parent)
    args = parser.parse_args()
    print(json.dumps(export(mongo_database(), args.out), indent=2))
