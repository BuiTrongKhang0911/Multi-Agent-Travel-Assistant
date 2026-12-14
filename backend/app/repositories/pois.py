"""Bounded POI queries for the live agents."""

from functools import lru_cache

from bson import ObjectId
from pymongo.errors import PyMongoError

from travel_agent.shared.labels.schema import attach_base
from travel_agent.mongo import mongo_database
from travel_agent.poi_identity import canonical_poi_id
from travel_agent.recommendation.retriever.data_loader import HCMC_SCOPE

from .poi_search import INTERNAL_FIELDS

DEFAULT_PROJECTION = {field: 0 for field in INTERNAL_FIELDS}
EARTH_RADIUS_M = 6371008.8


class PoiCatalogueUnavailable(RuntimeError):
    pass


def _record(poi):
    if not isinstance(poi.get('_id'), ObjectId):
        raise PoiCatalogueUnavailable('MongoDB POI requires an ObjectId.')
    return {'poi': {**poi, '_id': str(poi['_id'])}, '_source_scope': HCMC_SCOPE}


def _object_ids(values):
    return [ObjectId(value) for ref in values if ObjectId.is_valid(value := canonical_poi_id(ref))]


class MongoPoiRepository:
    def __init__(self, database):
        self.collection = database['pois']
        self.assignments = database['tags']

    def by_ids(self, identities):
        ids = _object_ids(identities)
        return attach_base([_record(poi) for poi in self.collection.find({'_id': {'$in': ids}}, DEFAULT_PROJECTION)], self.assignments) if ids else []

    @lru_cache(maxsize=1)
    def sightseeing_tags(self):
        return set(self.assignments.distinct('tag', {'origin': 'base', 'role': 'sightseeing',
                                                     'scope': 'poi', 'relation': 'D'}))

    def tag_ids(self, tag):
        return set(self.assignments.distinct('poi_id', {'origin':'runtime', 'tag': tag, 'relation': 'D'}))

    def exists(self):
        try:
            if self.collection.find_one({}, {'_id': 1}) is None:
                raise PoiCatalogueUnavailable('Danh mục MongoDB chưa có địa điểm.')
        except PyMongoError as error:
            raise PoiCatalogueUnavailable('Chưa kết nối được danh mục địa điểm MongoDB.') from error

    def _filters(self, *, role=None, city=None, geometry=None, ward_geometry=None, origin=None, radius=None, ids=None):
        match = {}
        for field, value in (('planning_role', role), ('city', city)):
            if value:
                match[field] = value
        if ids is not None:
            match['_id'] = {'$in': _object_ids(ids)}
        constraints = []
        for boundary in (geometry, ward_geometry):
            if boundary:
                constraints.append({'location': {'$geoWithin': {'$geometry': boundary}}})
        if origin is not None and radius is not None:
            lon_lat = [origin[1], origin[0]]
            constraints.append({'location': {'$geoWithin': {'$centerSphere': [lon_lat, radius / EARTH_RADIUS_M]}}})
        if constraints:
            match['$and'] = constraints
        return match

    def pages(self, *, role=None, city=None, geometry=None, ward_geometry=None, origin=None, radius=None, ids=None, page_size=64, projection=None, extra=None, sort=None, limit=0):
        match = self._filters(role=role, city=city, geometry=geometry, ward_geometry=ward_geometry, origin=origin, radius=radius, ids=ids)
        if extra:
            match = {'$and': [match, extra]}
        with self.collection.find(match, projection or DEFAULT_PROJECTION, batch_size=page_size
                                  ).sort(sort or [('_id', 1)]).limit(limit) as cursor:
            page = []
            for poi in cursor:
                page.append(_record(poi))
                if len(page) == page_size:
                    yield attach_base(page, self.assignments)
                    page = []
            if page:
                yield attach_base(page, self.assignments)

    def text_pages(self, query, *, ids=None, **options):
        """Intersect all Typesense hits with the existing MongoDB constraints."""
        from .typesense_search import text_ids

        allowed = None if ids is None else {str(oid) for oid in _object_ids(ids)}
        if allowed == set():
            return
        hits = text_ids(query)
        if allowed is not None:
            hits = hits.intersection(allowed)
        if hits:
            yield from self.pages(ids=hits, **options)

    def lookup_many(self, targets, limit=30):
        from .typesense_search import search_ids

        groups = search_ids(targets, limit)
        ids = set().union(*groups)
        lookup = {row['poi']['_id']: row for row in self.by_ids(ids)}
        return [[lookup[i] for i in group if i in lookup] for group in groups]


@lru_cache(maxsize=1)
def poi_repository():
    return MongoPoiRepository(mongo_database())
