"""Load the backend POI catalogue into the local MongoDB Compose service."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from bson import json_util

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.repositories.poi_search import prepare_geography
from travel_agent.mongo import mongo_database

CATALOGUE = BACKEND / "data" / "pois.mongo.jsonl"
COLLECTIONS = ("pois", "labels", "tags")
HEX_ID = re.compile(r"[0-9a-f]{24}")


def validate_catalogue(raw):
    seen = set()
    cities = Counter()
    for number, line in enumerate(raw.decode("utf-8").split("\n"), 1):
        if not line.strip():
            continue
        poi = json.loads(line)
        identity = poi.get("_id") if isinstance(poi, dict) else None
        oid = identity.get("$oid") if isinstance(identity, dict) and len(identity) == 1 else None
        if not isinstance(oid, str) or HEX_ID.fullmatch(oid) is None:
            raise ValueError(f"Invalid ObjectId at line {number}.")
        if "fsq_place_id" in poi:
            raise ValueError(f"Legacy POI ID at line {number}.")
        if oid in seen:
            raise ValueError(f"Duplicate ObjectId {oid} at line {number}.")
        seen.add(oid)
        city = poi.get("city")
        if city is not None and not isinstance(city, str):
            raise ValueError(f"Invalid city at line {number}.")
        cities[city or "<missing>"] += 1
    if not seen:
        raise ValueError("The backend POI catalogue is empty.")
    return {
        "source": "backend/data/pois.mongo.jsonl",
        "source_sha256": sha256(raw).hexdigest(),
        "poi_count": len(seen),
        "city_counts": dict(sorted(cities.items())),
    }


def snapshot(directory):
    rows = {}
    for name in COLLECTIONS:
        path = directory / f"{name}.mongo.jsonl"
        docs = [json_util.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
        if not docs or len({json_util.dumps(x["_id"]) for x in docs}) != len(docs):
            raise ValueError(f"Empty collection or duplicate IDs in {path}")
        rows[name] = docs
    labels = {x["_id"] for x in rows["labels"]}
    if "__lease:catalogue" in labels:
        raise ValueError("Do not restore a temporary label lock.")
    rooms = {str(p["_id"]): {c["room"]["room_id"] for c in p.get("costs", []) if c["type"] == "room"}
             for p in rows["pois"]}
    for tag in rows["tags"]:
        pid = tag["poi_id"]
        if pid not in rooms or tag["label_id"] not in labels:
            raise ValueError(f"Orphan tag {tag['_id']}")
        refs = [tag["room_id"]] if tag.get("room_id") else tag.get("rooms", [])
        if not set(refs).issubset(rooms[pid]):
            raise ValueError(f"Missing room for {tag['_id']}")
    return rows


def create_tag_indexes(db):
    db.tags.create_index([('origin', 1), ('tag', 1), ('relation', 1), ('poi_id', 1)])
    db.tags.create_index([('poi_id', 1), ('origin', 1)])
    db.tags.create_index('label_id')


def restore(db, rows):
    if any(db[name].find_one({}, {"_id": 1}) for name in db.list_collection_names()):
        raise ValueError("Import requires an empty database. Existing data left untouched.")
    for name in COLLECTIONS:
        db[name].insert_many(rows[name])
    create_tag_indexes(db)
    prepare_geography(db.pois)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-only", action="store_true", help="Validate all three files without importing.")
    parser.add_argument("--with-runtime", action="store_true", help="Compatibility flag. Runtime labels are always included.")
    args = parser.parse_args()
    report = validate_catalogue(CATALOGUE.read_bytes())
    rows = snapshot(CATALOGUE.parent)
    report["collections"] = {key: len(batch) for key, batch in rows.items()}
    if not args.prepare_only:
        restore(mongo_database(), rows)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
