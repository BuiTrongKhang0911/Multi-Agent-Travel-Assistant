"""Knowledge base: poi_v2 records + taxonomies + runtime overlays, loaded once per process.

Everything the solver needs is precomputed here (labels, prices, opening intervals, quality scores) so that
no LLM call happens inside optimisation.
"""
from __future__ import annotations

from travel_agent.poi_identity import canonical_poi_id, poi_identity

import json
import math
import threading
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable

from travel_agent.planning.kb import poi_facts as facts
from travel_agent.planning import config
from travel_agent.recommendation.retriever.data_loader import read_poi_rows
from travel_agent.planning.text import fold, norm
from travel_agent.shared.labels.repository import MongoLabelRepository, mongo_label_repository
from travel_agent.shared.labels.catalogue import offline_catalogue
from travel_agent.shared.labels import tagging
from travel_agent.shared.labels.workers import label_workers

_LOCK = threading.Lock()
_STORE = None


def store_with_referenced_pois(store, pois):
    """Use linked records missing from the snapshot for this turn only."""
    additions = {}
    for poi in pois:
        identity = poi_identity(poi)
        role = poi.get('planning_role')
        if (not identity or identity in store.pois or role not in {'sightseeing', 'food', 'lodging'}
                or not poi.get('canonical_name') or not poi.get('category')
                or poi.get('latitude') is None or poi.get('longitude') is None):
            continue
        if role == 'food':
            dining = poi.get('dining') or {}
            if dining.get('serves_main_meal') is None:
                poi = {**poi, 'dining': {**dining, 'serves_main_meal': facts.serves_main_meal(poi['category'])}}
        additions[identity] = poi
    if not additions:
        return store
    return Store(
        [*(poi.raw for poi in store.pois.values()), *additions.values()],
        label_repository=store.label_repository, label_worker_factory=store.label_worker_factory,
    )


@dataclass
class Poi:
    raw: dict
    quality: float = 0.0                   # 0-100, shrunk rating x popularity
    labels: dict = field(default_factory=dict)   # tag -> 'D' | 'S' | 'U' | '?' (runtime tags may store U and ?)
    runtime_rooms: dict = field(default_factory=dict)   # runtime tag -> {room index: relation}, room-specific only
    tag_group_for: Callable[[str], str | None] | None = field(default=None, repr=False, compare=False)

    @property
    def id(self):
        return poi_identity(self.raw)

    @property
    def name(self):
        return self.raw['canonical_name']

    @property
    def role(self):
        return self.raw['planning_role']

    @property
    def category(self):
        return self.raw['category']

    @property
    def lat(self):
        return self.raw['latitude']

    @property
    def lon(self):
        return self.raw['longitude']

    @cached_property
    def schedulable(self):
        return facts.schedulable(self.raw)

    def intervals(self, weekday):
        return facts.intervals(self.raw, weekday)

    # ---- sightseeing
    @property
    def duration(self):
        vd = self.raw.get('visit_duration') or {}
        return vd.get('min_minutes'), vd.get('max_minutes')

    def duration_for(self, variant):
        by = (self.raw.get('visit_duration') or {}).get('by_variant') or {}
        if variant in by:
            return by[variant]['min_minutes'], by[variant]['max_minutes']
        return self.duration

    @property
    def onsite_meals(self):
        return (self.raw.get('onsite_dining') or {}).get('meal_periods') or []

    @property
    def onsite_cost(self):
        c = (self.raw.get('onsite_dining') or {}).get('cost_per_person_vnd')
        return (c['min_amount'] + c['max_amount']) / 2 if c else None

    @cached_property
    def main_type(self):
        """Category used for diversity penalties: first D tag in group loai_diem, else the raw category."""
        tag_group = self.tag_group_for or get_store().tag_group
        for tag, rel in self.labels.items():
            if rel == 'D' and tag_group(tag) == 'loai_diem' and tag != 'tam_linh':
                return tag
        return self.category

    # ---- food
    @property
    def serves_main_meal(self):
        return bool((self.raw.get('dining') or {}).get('serves_main_meal'))

    @cached_property
    def meal_cost(self):
        return facts.meal_cost_per_person(self.raw)[0]

    @cached_property
    def dish_price(self):
        return facts.dish_price(self.raw)

    @cached_property
    def meal_periods(self):
        return facts.meal_periods(self.raw)

    @cached_property
    def dish_tags(self):
        return [t['tag'] for t in (self.raw.get('dining') or {}).get('dish_tags') or []]

    # ---- lodging
    @property
    def star(self):
        s = self.raw.get('star_rating') or {}
        return s.get('value'), s.get('status')

    @cached_property
    def rooms(self):
        return [c for c in facts.valid_rooms(self.raw)]

    # ---- generic
    def is_estimate(self, item):
        return (item.get('price_basis') or '').startswith('project_') or item.get('source_url') is None and \
            (item.get('room') or {}).get('capacity_basis') == 'imputed_peer'


class Store:
    def __init__(self, rows=None, *, label_repository=None, label_worker_factory=None, available_sight_tags=None):
        self.label_repository = label_repository
        self.label_worker_factory = label_worker_factory
        self.runtime_tags = {}
        self.runtime_tag_aliases = {}
        self._runtime_overrides = {}
        if rows is None:
            rows = read_poi_rows(config.DATA_FILE, config.DATA_FILE.read_bytes())
        definitions = (label_repository.base_labels() if isinstance(label_repository, MongoLabelRepository)
                       else offline_catalogue())
        self.taxonomy = definitions['sightseeing'].copy()
        self.unlabelled_tags = {}
        self.hotel_tags = definitions['lodging'].copy()
        self.food_definitions = definitions['food'].copy()
        self.food_aliases = {alias: key for key, info in self.food_definitions.items()
                             for alias in info.get('former_keys', ())}
        self.dish_groups = {k: v['members'] for k, v in self.food_definitions.items()
                            if 'dish_group' in v['kinds']}
        self.dish_tags = {k for k, v in self.food_definitions.items() if 'dish' in v['kinds']}
        self.pois = {}
        for row in rows:
            poi = Poi(row.get('poi', row), tag_group_for=self.tag_group)
            poi.labels = {l['tag']: l['relation'] for l in poi.raw.get('labels') or []}
            self.pois[poi.id] = poi
        used = {t for p in self.pois.values() if p.role == 'sightseeing' for t, r in p.labels.items() if r == 'D'}
        if available_sight_tags is not None:
            used.update(available_sight_tags)
        self.unlabelled_tags = {t: info for t, info in self.taxonomy.items() if t not in used}
        self.taxonomy = {t: info for t, info in self.taxonomy.items() if t in used}
        self.reload_runtime()
        self._score_quality()

    def _score_quality(self):
        """60% Bayesian-shrunk star score + 40% log popularity, per role. 0-100."""
        for role in ('sightseeing', 'food', 'lodging'):
            members = [p for p in self.pois.values() if p.role == role]
            best = {}
            for p in members:
                cand = [(r['score'] / r['scale'], r['review_count']) for r in p.raw.get('rating') or []
                        if r.get('review_count')]
                best[p.id] = max(cand, key=lambda x: x[1]) if cand else None
            counts = [b[1] for b in best.values() if b]
            top = max(counts) if counts else 1
            prior, m = 0.8, 50
            for p in members:
                b = best[p.id]
                if not b:
                    p.quality = 40.0
                    continue
                s, n = b
                bayes = (n * s + m * prior) / (n + m)
                pop = math.log1p(n) / math.log1p(top)
                p.quality = round(100 * (0.6 * bayes + 0.4 * pop), 2)

    # ---- taxonomy helpers
    def tag_group(self, tag):
        return tagging.tag_info(self, 'sight', tag).get('group')

    def builtin_tags(self, target):
        return {'sight': self.taxonomy, 'hotel': self.hotel_tags}.get(target, {})

    def all_sight_tags(self):
        return {**self.taxonomy, **tagging.runtime_tags_for_target(self, 'sight')}

    def synonyms(self):
        """normalized phrase -> ('sight'|'dish_group'|'dish'|'hotel', key)."""
        out = {}
        for tag, info in self.all_sight_tags().items():
            out[norm(tag.replace('_', ' '))] = ('sight', tag)
            for vi in info.get('vi', []):
                out.setdefault(norm(vi), ('sight', tag))
        for group in self.dish_groups:
            out.setdefault(norm(group), ('dish_group', group))
        for tag in self.dish_tags:
            out.setdefault(norm(tag), ('dish', tag))
        for tag, info in self.hotel_tags.items():
            for vi in info.get('vi', []):
                out.setdefault(norm(vi), ('hotel', tag))
        return out

    def dishes_in(self, key):
        """Members describe meaning only. POIs carry their own reviewed group assignments."""
        return {self.food_aliases.get(key, key)}

    def by_role(self, role, schedulable=True):
        return [p for p in self.pois.values() if p.role == role and (p.schedulable or not schedulable)]

    def find_by_name(self, text, role=None):
        """Exact name or alias, then the same without accents (users often type without them), then substring,
        then whole words without accents. With a role, a step counts only if it finds a POI of that role; when no
        step does, the first step that found anything is returned (the name may belong to another kind of place)."""
        q, fq = norm(text), fold(text)
        pois = list(self.pois.values())
        steps = (
            lambda: [p for p in pois if norm(p.name) == q or q in (norm(a) for a in p.raw.get('aliases') or [])],
            lambda: [p for p in pois if fq and (fold(p.name) == fq
                                                 or fq in (fold(a) for a in p.raw.get('aliases') or []))],
            lambda: [p for p in pois if q and q in norm(p.name)],
            lambda: [p for p in pois if fq and f' {fq} ' in f' {fold(p.name)} '],
        )
        first = []
        for step in steps:
            hits = step()
            if not hits:
                continue
            if role is None:
                return hits
            same = [p for p in hits if p.role == role]
            if same:
                return same
            first = first or hits
        return first

    def reload_runtime(self):
        """Refresh MongoDB runtime tags while retaining the catalogue's built-in labels."""
        tags, runtime = self.label_repository.load(self.pois) if self.label_repository is not None else ({}, {})
        for (pid, tag), previous in self._runtime_overrides.items():
            poi = self.pois[pid]
            if previous is None:
                poi.labels.pop(tag, None)
            else:
                poi.labels[tag] = previous
            poi.runtime_rooms.pop(tag, None)
        self._runtime_overrides = {}
        self.runtime_tags = tags
        self.runtime_tag_aliases = {
            former: key for key, info in tags.items() for former in info.get('former_keys', ())
            if former not in tags
        }
        self._coverage = {}
        builtins = {role: self.builtin_tags(target) for target, role in tagging.ROLE_OF_TARGET.items()}
        for key, labels in runtime.items():
            pid, _, room = key.partition('#r')
            poi = self.pois.get(pid) or self.pois.get(canonical_poi_id(pid))
            if poi is None:
                continue
            for tag, relation in labels.items():
                if tags.get(tag, {}).get('role') != poi.role or tag in builtins.get(poi.role, {}):
                    continue
                keys = (tag, *(alias for alias in tags[tag].get('former_keys', ())
                                if self.runtime_tag_aliases.get(alias) == tag))
                for name in keys:
                    if name in builtins.get(poi.role, {}):
                        continue
                    ref = (poi.id, name)
                    self._runtime_overrides.setdefault(ref, poi.labels.get(name))
                    if room:
                        poi.runtime_rooms.setdefault(name, {})[int(room)] = relation
                    else:
                        poi.labels[name] = relation
                if not room and relation != '?':
                    self._coverage.setdefault(tag, set()).add(poi.id)

    def runtime_coverage(self, tag):
        """Return POI IDs with a completed D, S or U assessment."""
        return self._coverage.get(tag, set())


def get_store():
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = Store(label_repository=mongo_label_repository(), label_worker_factory=label_workers)
        return _STORE
