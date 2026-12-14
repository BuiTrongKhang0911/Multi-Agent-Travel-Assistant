"""Named places and exhaustive text matching. MongoDB holds the full records."""
import json
import os
import re
from functools import lru_cache
from uuid import uuid4

import httpx
from dotenv import dotenv_values

from travel_agent.paths import env_path
from travel_agent.planning.text import fold
from travel_agent.recommendation.retriever.hybrid_search import vi_tokens
from travel_agent.shared.administrative_boundaries.registry import registry, valid_point
from travel_agent.shared.poi_resolver.retriever import normalize, names, strip_generic

ALIAS = 'travel_poi_names'


def compact_phrases(words):
    """Index consecutive words so a missing space need not be guessed at query time."""
    for start in range(len(words)):
        for end in range(start + 2, min(len(words), start + 6) + 1):
            phrase = ''.join(words[start:end])
            if len(phrase) >= 5:
                yield phrase


def text_terms(text):
    """Keep compound Vietnamese terms and unsegmented, accent-free words."""
    return sorted(set(fold(text).split()) | {fold(t) for t in vi_tokens(text) if fold(t)})


def document(poi):
    point = valid_point(poi)
    boundaries = registry()
    zones = [f['properties']['area_id'] for f in boundaries.features
             if point and boundaries.covers(f, point)]
    for feature in boundaries.resolve(poi.get('city') or '', 'city'):
        zones.append(feature['properties']['area_id'])
    labels = [normalize(n) for n in names(poi)]
    compact = sorted({term for label in labels for term in compact_phrases(label.split())})
    text = ' '.join([poi.get('canonical_name') or '', *(poi.get('aliases') or []),
                     poi.get('description') or ''])
    return {'id': str(poi['_id']), 'names': labels, 'compact': compact, 'terms': text_terms(text),
            'address': normalize(poi.get('address')), 'zones': sorted(set(zones))}


@lru_cache(maxsize=1)
def client():
    settings = {**dotenv_values(env_path()), **os.environ}
    key = settings.get('TYPESENSE_API_KEY')
    if not key:
        raise RuntimeError('Configure TYPESENSE_API_KEY before looking up named places')
    return httpx.Client(base_url=settings.get('TYPESENSE_URL') or 'http://127.0.0.1:8108',
                        headers={'X-TYPESENSE-API-KEY': key}, timeout=15, trust_env=False)


def rebuild(repo):
    """Publish a complete generation only after all imports succeeded."""
    http = client()
    name = ALIAS + '_' + uuid4().hex
    fields = [{'name':'terms', 'type':'string[]'}, {'name':'names', 'type':'string[]'}, {'name':'address', 'type':'string'},
              {'name':'zones', 'type':'string[]', 'facet':True}, {'name':'compact', 'type':'string[]'}]
    http.post('/collections', json={'name':name, 'fields':fields}).raise_for_status()
    path = '/collections/' + name
    count = 0
    projection = {k:1 for k in ('canonical_name','aliases','address','longitude','latitude','city','description')}
    try:
        for page in repo.pages(projection=projection, page_size=100):
            data = '\n'.join(json.dumps(document(row['poi'])) for row in page)
            response = http.post(path + '/documents/import', content=data).raise_for_status()
            outcomes = [json.loads(line) for line in response.text.splitlines()]
            if len(outcomes) != len(page) or not all(item['success'] for item in outcomes):
                raise RuntimeError('Incomplete Typesense import')
            count += len(page)
        if not count or http.get(path).raise_for_status().json()['num_documents'] != count:
            raise RuntimeError('Unexpected document count')
    except Exception:
        http.delete(path)
        raise
    previous = http.get('/aliases/' + ALIAS)
    if previous.status_code != 404:
        previous.raise_for_status()
    http.put('/aliases/' + ALIAS, json={'collection_name':name}).raise_for_status()
    if previous.is_success:
        old = previous.json()['collection_name']
        if old.startswith(ALIAS + '_'):
            http.delete('/collections/' + old).raise_for_status()
    return count


def text_ids(query, page_size=100):
    """Any matching term qualifies. The agent ranks by quality after Mongo filtering."""
    terms = text_terms(query)
    if not terms:
        return set()
    # Only folded ASCII words and spaces enter the filter. Pin one index generation.
    http = client()
    name = http.get('/aliases/' + ALIAS).raise_for_status().json()['collection_name']
    params = dict(q='*', filter_by='terms:=[' + ','.join(terms) + ']',
                  include_fields='id', per_page=page_size, page=1)
    found = set()
    while True:
        data = http.get('/collections/' + name + '/documents/search', params=params).raise_for_status().json()
        hits = data['hits']
        found.update(hit['document']['id'] for hit in hits)
        if len(found) == data['found'] and not data.get('search_cutoff'):
            return found
        if len(hits) < page_size or params['page'] * page_size >= data['found'] or data.get('search_cutoff'):
            raise RuntimeError('Incomplete Typesense text results')
        params['page'] += 1


def search_ids(targets, limit=30):
    results = [[] for _ in targets]
    searches = []
    positions = []
    for i, target in enumerate(targets):
        zones = list(target.zones())
        name = normalize(target.name)
        if not name or not all(zones):
            continue
        address = re.sub(r'^(?:so |duong |street )', '', normalize(target.address_hint))
        params = dict(collection=ALIAS, q=(name+' '+address).strip(),
                      query_by='names,address' if address else 'names',
                      prefix=False, num_typos='2,0' if address else 2,
                      per_page=limit, include_fields='id', split_join_tokens='fallback',
                      enable_typos_for_numerical_tokens=False)
        if zones:
            params['filter_by'] = ' && '.join('zones:=['+','.join(ids)+']' for ids in zones)
        # Keep a separate name search when an address term would drown out the brand.
        variants = [params]
        if address:
            variants.append(dict(params, q=name, query_by='names', num_typos=2))
        if ' ' in name:
            variants.append(dict(params, q=name.replace(' ', ''), query_by='names', num_typos=2))
        short = strip_generic(name)
        if short and short != name:
            variants.append(dict(params, q=short, query_by='names', num_typos=1))
        joined = name.replace(' ', '')
        if len(joined) >= 5:
            variants.append(dict(params, q=joined, query_by='compact', num_typos=0, drop_tokens_threshold=0))
        for variant in variants:
            searches.append(variant)
            positions.append(i)
    for start in range(0, len(searches), 20):
        batch = searches[start:start+20]
        response = client().post('/multi_search', json={'searches':batch}).raise_for_status()
        items = response.json()['results']
        if len(items) != len(batch):
            raise RuntimeError('Incomplete Typesense multi-search response')
        for offset, item in enumerate(items):
            if 'error' in item:
                raise RuntimeError(item['error'])
            group = results[positions[start+offset]]
            for hit in item['hits']:
                identity = hit['document']['id']
                if identity not in group:
                    group.append(identity)
    return results
