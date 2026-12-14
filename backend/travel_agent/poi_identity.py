"""POI identity shared by live records and legacy snapshots."""

from hashlib import sha256


def poi_identity(record):
    return record.get("_id") or record.get("fsq_place_id")


def canonical_poi_id(value):
    """Apply the original MongoDB migration rule to older saved POI IDs."""
    if isinstance(value, str) and value.startswith(("local_", "maps_")):
        return sha256(f"travel-assistant-poi:{value}".encode("utf-8")).hexdigest()[:24]
    return value
