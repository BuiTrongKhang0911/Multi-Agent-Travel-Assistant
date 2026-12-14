"""Derived geographic fields for MongoDB. Text search is served by Typesense."""
from pymongo import UpdateOne

from travel_agent.recommendation.retriever.geography import coordinates

# Also hide legacy fields while reading older, pre-migration catalogues.
INTERNAL_FIELDS = ('search_names', 'lexical_vi', 'lexical_folded', 'lexical_names',
                   'location', 'planning_ready', 'planning_priority')


def prepare_geography(collection):
    """Sync the GeoJSON point from canonical coordinates without replacing POIs."""
    pending = []
    count = 0
    for poi in collection.find({}, {'latitude': 1, 'longitude': 1, 'location': 1}):
        point = coordinates(poi)
        if not point:
            if 'location' not in poi:
                continue
            update = {'$unset': {'location': ''}}
        else:
            count += 1
            location = {'type': 'Point', 'coordinates': [point[1], point[0]]}
            if poi.get('location') == location:
                continue
            update = {'$set': {'location': location}}
        pending.append(UpdateOne({'_id': poi['_id']}, update))
        if len(pending) == 100:
            collection.bulk_write(pending)
            pending.clear()
    if pending:
        collection.bulk_write(pending)
    collection.create_index([('planning_role', 1), ('city', 1), ('_id', 1)])
    collection.create_index([('location', '2dsphere'), ('planning_role', 1)])
    return count
