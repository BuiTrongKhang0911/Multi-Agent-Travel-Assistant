"""Resolve independent names once per task, with ID validation scoped to each query."""
import asyncio
import json

from travel_agent.orchestrator.orchestrator import StrictModel
from .prompts import BATCH_PROMPT
from .resolver import CANDIDATE_LIMIT, PlaceChoice, validate_choice
from .retriever import BRANCH_SEPARATOR, address_of, normalize, rank_names, tour_guide_records


class Identity(PlaceChoice):
    poi_ids: list[str]


class Decision(Identity):
    ref: str


class Decisions(StrictModel):
    results: list[Decision]


def prepare(target, records, guide):
    ranked = rank_names(tour_guide_records(records) if guide else records,
                        target.name, location_hint=target.address_hint)
    candidates = ranked[:CANDIDATE_LIMIT]
    candidates.extend(c for c in ranked[CANDIDATE_LIMIT:] if c['covers'])
    visible = []
    for candidate in candidates:
        poi = candidate['poi']
        visible.append({key:poi.get(key) for key in ('_id','canonical_name','aliases','category')} |
                       {'address':address_of(poi), 'description':(poi.get('description') or '')[:280]})
    return candidates, visible


def check_area_branches(target, choice, candidates):
    """A ward printed in only one address cannot distinguish branches inside that ward."""
    if target.address_hint or not (target.ward or target.district) or choice.status != 'matched':
        return choice
    query = normalize(target.name)
    if len(query.split()) < 2:
        return choice
    branches = []
    for candidate in candidates:
        poi = candidate['poi']
        parts = BRANCH_SEPARATOR.split(poi['canonical_name'], maxsplit=1)
        if len(parts) == 2 and (normalize(parts[0]) + ' ').startswith(query + ' '):
            branches.append(poi)
    selected = next((p for p in branches if p['_id'] in choice.poi_ids), None)
    if not selected or not selected.get('category'):
        return choice
    ids = [p['_id'] for p in branches if p.get('category') == selected['category']]
    if len(ids) < 2:
        return choice
    return Identity(poi_ids=ids, reason='Multiple branches share this name inside the verified area.')


async def resolve_many(repo, targets, caller, request, trace=None, *, guide=False, usages=None):
    targets = list(dict.fromkeys(targets))
    if not targets:
        return {}
    pools = await asyncio.to_thread(repo.lookup_many, targets)
    resolved = {}
    pending = {}
    payload = []
    size = 0

    def emit(stage, value):
        if trace:
            trace('place_lookup.' + stage, value)

    async def flush():
        if not payload:
            return
        data = {'request_context':request, 'lookups':payload.copy()}
        emit('input',data)
        prompt = BATCH_PROMPT
        if usages is not None:
            prompt += ('\nResolve each named place independently. Use itinerary_usage only to disambiguate '
                       'what is being visited, not to infer a location or substitute another venue. '
                       'The name may omit a generic venue prefix. A branch named after the place '
                       'does not identify the place itself.')
        if any('verified_area' in row for row in payload):
            prompt += (
                '\nFor each lookup with verified_area ALL its candidates have already passed every '
                'listed area constraint by coordinates. Treat every one of them as located in that area, '
                'even when its written address omits the ward or district. If a chain has multiple '
                'branches in that area and no additional branch clue, return ALL its matching branches. '
                'Example: two branches of a cafe inside the same ward, only one address prints the ward. '
                'When the user only names the chain and ward, return both IDs.'
            )
        for attempt in range(2):
            try:
                raw = await asyncio.wait_for(caller(prompt, json.dumps(data, ensure_ascii=False)), timeout=300)
                output = Decisions.model_validate_json(raw) if isinstance(raw, str) else Decisions.model_validate(raw)
                if len(output.results) != len(pending) or {r.ref for r in output.results} != pending.keys():
                    raise ValueError('Identity batch returned missing, repeated or unknown refs')
                checked = {}
                for item in output.results:
                    target, candidates = pending[item.ref]
                    by_token = {f'{item.ref}_{i}': c['poi']['_id'] for i, c in enumerate(candidates, 1)}
                    if any(token not in by_token for token in item.poi_ids):
                        raise ValueError('Identity answer contains an ID outside its lookup')
                    choice = Identity(poi_ids=[by_token[token] for token in item.poi_ids], reason=item.reason)
                    checked[target] = choice, candidates
                break
            except ValueError:
                if attempt:
                    raise
                prompt += ('\nRepair the response. Include every ref exactly once and copy only its local _id '
                           'strings verbatim. Return [] for a missing match.')
        for target, (choice, candidates) in checked.items():
            choice = check_area_branches(target, choice, candidates)
            choice, matches, _ = validate_choice(choice, candidates, candidates, target.address_hint,
                                                  Identity, True, True, emit)
            resolved[target] = (choice, matches)
        pending.clear()
        payload.clear()

    for i, (target, records) in enumerate(zip(targets, pools, strict=True)):
        candidates, visible = prepare(target, records, guide)
        if not candidates:
            resolved[target] = (Identity(poi_ids=[],reason='No name candidates'), [])
            continue
        ref = f'p{i+1}'
        for number, candidate in enumerate(visible, 1):
            candidate['_id'] = f'{ref}_{number}'
        row = dict(ref=ref, query=target.name, location_hint=target.address_hint, candidates=visible)
        area = target.model_dump(include={'city','district','ward'}, exclude_none=True)
        if usages and target in usages:
            row['itinerary_usage'] = sorted(usages[target])
        if (request or usages is not None) and area:
            row['verified_area'] = area
        length = len(json.dumps(row,ensure_ascii=False))
        if len(payload) >= 10 or size + length > 60000:
            await flush()
            size = 0
        pending[ref] = target, candidates
        payload.append(row)
        size += length
    await flush()
    return resolved
