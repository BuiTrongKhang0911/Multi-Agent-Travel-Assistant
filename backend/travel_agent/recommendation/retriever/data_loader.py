"""Merge source POIs and assign explicit runtime-only identities to manual rows."""
import copy
import hashlib
import json
import unicodedata
from pathlib import Path

from travel_agent.paths import POI_CATALOGUE
from travel_agent.poi_identity import canonical_poi_id, poi_identity

PLANNING_SOURCE = POI_CATALOGUE
HCMC_SCOPE = 'hcm_tourism_pool'


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFD', str(value or '').casefold().replace('đ', 'd')) if c.isalnum())


def read_poi_rows(source, raw):
    text = raw.decode('utf-8-sig')
    if source.suffix == '.jsonl':
        rows = []
        for line in text.split('\n'):
            if line.strip():
                poi = json.loads(line)
                poi['_id'] = poi['_id']['$oid']
                rows.append({'poi': poi})
        if source.resolve() == POI_CATALOGUE:
            from travel_agent.shared.labels.schema import attach_rows
            by_id = {r['poi']['_id']: r['poi'] for r in rows}
            for poi in by_id.values():
                poi.pop('location', None)  # Derived GeoJSON is also hidden by MongoPoiRepository.
            with source.with_name('tags.mongo.jsonl').open(encoding='utf-8') as tags:
                attach_rows(rows, by_id, (t for t in map(json.loads, tags) if t['origin'] == 'base'))
        return rows
    rows = json.loads(text)
    if not isinstance(rows, list):
        raise ValueError('Source must be a POI JSON array or MongoDB Extended JSON Lines')
    return rows


def load_sources(paths):
    records, positions, aliases, manifest = [], {}, {}, []
    changes, manual = [], []
    for source in paths:
        source = Path(source)
        curated = source.resolve() == PLANNING_SOURCE
        raw = source.read_bytes()
        rows = read_poi_rows(source, raw)
        manifest.append(dict(path=str(source.resolve()), sha256=hashlib.sha256(raw).hexdigest(), records=len(rows)))
        for number, row in enumerate(rows, 1):
            poi = copy.deepcopy(row.get('poi', row))
            poi.pop('well_known', None)
            identity = poi_identity(poi)
            key = (normalized(poi.get('canonical_name')), normalized(poi.get('street_address') or poi.get('address')))
            if identity is None:
                if not all(key):
                    raise ValueError('Manual POI needs name and address for runtime identity')
                identity = 'local:' + hashlib.sha256('|'.join(key).encode()).hexdigest()[:24]
                poi['fsq_place_id'] = identity
                manual.append(dict(runtime_id=identity, original_fsq_place_id=None, source=str(source), row=number, name=poi.get('canonical_name')))
            elif not isinstance(identity, str) or not identity.strip():
                raise ValueError('Malformed POI identity')
            identity_key = canonical_poi_id(identity)
            position = positions.get(identity_key)
            if position is None and all(key):
                position = aliases.get(key)
            if position is not None:
                previous = records[position]['poi']
                # Later source is the reviewed centre pool; refresh its facts.
                kept_id = poi_identity(previous)
                poi.pop('fsq_place_id', None)
                poi.pop('_id', None)
                id_field = '_id' if '_id' in previous else 'fsq_place_id'
                poi[id_field] = kept_id
                records[position] = {'poi': poi}
                if curated:
                    records[position]['_source_scope'] = HCMC_SCOPE
                positions[identity_key] = position
                changes.append(dict(source=str(source), row=number, kept_id=kept_id, incoming_id=identity,
                                    name=poi.get('canonical_name'),
                                    reason='same_id' if identity_key == canonical_poi_id(kept_id)
                                    else 'same_normalized_name_and_address'))
            else:
                position = len(records)
                record = {'poi': poi}
                if curated:
                    record['_source_scope'] = HCMC_SCOPE
                records.append(record)
                positions[identity_key] = position
            if all(key):
                aliases[key] = position
    return records, dict(sources=manifest, merged_records=len(records), updates=changes, manual_runtime_id_map=manual,
                         identity_policy='local: IDs are internal runtime references, not Foursquare IDs. Source files are never changed.',
                         merge_policy='Later source wins for same ID/exact normalized name+address. No fuzzy entity merge.')
