"""Read the planning fields in pages. Only the constraint-aware selector limits candidates."""

from travel_agent.planning.kb.store import Store
from travel_agent.poi_identity import poi_identity


PLANNING_FIELDS = {field: 1 for field in (
    'canonical_name', 'aliases', 'category', 'planning_role', 'latitude', 'longitude',
    'rating', 'opening_hours', 'costs', 'labels.tag', 'labels.relation',
    'star_rating', 'dining', 'onsite_dining', 'visit_duration', 'address',
)}


def planning_store_for_request(repo, base, spec, required_ids, references, previous_sights,
                               *, named_pois=(), expanded=False):
    """Keep explicit references even when they fall outside the ordinary role filters."""
    pinned = {poi_identity(row['poi']) for row in references.values()}
    pinned.update(required_ids)
    pinned.update(previous_sights)
    named = [item.get('poi', item) for item in named_pois]
    pinned.update(poi_identity(poi) for poi in named)
    roles = ['sightseeing', 'food']
    if (spec.get('core', {}).get('days', 1) > 1
            or any(r.get('params', {}).get('target') == 'hotel'
                   or r.get('template') in ('hotel_has', 'hotel_star') for r in spec['requirements'])):
        roles.append('lodging')

    def records():
        # These predicates are necessary for every ordinary candidate, including
        # relaxed solutions. Keep day/meal scopes and room-level ANDs in select().
        for role in roles:
            extra = {'dining.serves_main_meal': True} if role == 'food' else None
            for page in repo.pages(role=role, projection=PLANNING_FIELDS, extra=extra):
                for row in page:
                    if poi_identity(row['poi']) not in pinned:
                        yield row
        yield from named
        if pinned:
            yield from repo.by_ids(pinned)

    return Store(records(), label_repository=base.label_repository,
                 label_worker_factory=base.label_worker_factory, available_sight_tags=repo.sightseeing_tags())
