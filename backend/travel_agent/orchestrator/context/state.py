"""Small immutable turn records. Store IDs, never the whole Mongo catalogue."""
from copy import deepcopy
from travel_agent.poi_identity import poi_identity


def candidate(p):
    return {'_id': poi_identity(p) or p.get('poi_id') or p.get('id'),
            'name': p.get('canonical_name') or p.get('name'), 'address': p.get('address')}


def snapshot(task, key, sources, refs, previous):
    result = task.get('result') or {}
    agent = task['agent']
    record = dict(id=key, agent=agent, request=task['request'], sources=sources,
                  previous=previous, status=task['status'], refs=refs, issues=[],
                  names=[candidate(p)['name'] for p in result.get('pois', [])],
                  ids=[poi_identity(p) for p in result.get('pois', [])])
    issues = record['issues']

    def issue(reason, slot='', target='', choices=()):
        issues.append(dict(id=f'{key}_c{len(issues)+1}', task=key, reason=reason,
                           slot=str(slot), target=target, candidates=[candidate(p) for p in choices]))

    if task['status'] != 'completed':
        return record
    if agent == 'recommendation':
        record['search_plan'] = result.get('search_plan')
        record['groups'] = []
        for i, group in enumerate(result.get('search_results', [])):
            ids = [poi_identity(p) for p in group['pois']]
            geo = group.get('geography') or {}
            record['groups'].append(dict(ids=ids, target=group['target'], anchor=geo.get('anchor_poi_id'),
                requested_count=group['requested_count'], count_explicit=group.get('count_explicit', True)))
            if group.get('status') == 'needs_clarification':
                issue(geo.get('reason', 'missing_information'), i, geo.get('query',''), geo.get('choices', []))
            elif not ids:
                issue('no_results', i)
            elif group.get('count_explicit') and len(ids) < group['requested_count']:
                issue('insufficient_results', i)
        if not record['groups']:
            issue('missing_information')
    elif agent == 'tour_guide':
        record['targets'] = result.get('targets', [])
        record['resolved_targets'] = [(p['matches'][0].get('poi_id') or p['matches'][0].get('_id'))
                                      if p.get('matches') and p['status']=='matched' else None
                                      for p in result.get('places', [])]
        for i, place in enumerate(result.get('places', [])):
            if place['status'] != 'matched':
                issue(place['status'], i, place.get('query'), place.get('matches', []))
        if not result.get('places'):
            issue('missing_information')
    else:
        session = deepcopy(result.get('session') or {})
        for row in session.pop('unresolved', []):
            issue(row['reason'], row['key'], row['name'], row['matches'])
        record.update(session=session, planning_status=result.get('planning_status'), events=[])
        for event in result.get('dependency_events', []):
            poi = event['poi']
            record['events'].append({**{k:v for k,v in event.items() if k not in ('poi','room')},
                                     '_id':poi_identity(poi), 'name':candidate(poi)['name']})
        if not issues and (not record['events'] or record['planning_status']=='asked_conflict'):
            status = record['planning_status']
            issue('constraint_conflict' if status == 'asked_conflict' else
                  'missing_information' if status == 'asked_user' else 'infeasible')
    if issues:
        record['status'] = 'waiting'
    return record


def legacy(turn, number):
    """Best effort for chats saved before task snapshots existed."""
    records = []
    for i, t in enumerate(turn.get('tasks', []), 1):
        if not t.get('agent'):
            continue
        plan = t.get('plan') or {}
        places = t.get('places') or []
        data = dict(pois=places, session=plan.get('revision_context') or {},
                    dependency_events=[dict(poi=e, day=d['day'], weekday=d.get('weekday'),
                        kind=e.get('kind'), start=e.get('start'), end=e.get('end'))
                        for d in plan.get('days', []) for e in d['events'] if poi_identity(e)],
                    places=[{'status':'matched'} for _ in places],
                    search_results=[{**g,'pois':[{'_id':pid} for pid in g['place_ids']]}
                                    for g in t.get('groups', [])])
        r = snapshot({**t,'request':t.get('request') or turn['query'],'result':data},
                     f't{number}_task_{i}', [], {}, None)
        if t.get('choices'):
            r.update(status='waiting', issues=[dict(id=r['id']+'_c1', task=r['id'], slot='0',
                reason='ambiguous', target='', candidates=list(map(candidate,t['choices'])))])
        records.append(r)
    return records


def history(turns):
    records, closed, messages = {}, [], []
    number = 0
    for turn in turns:
        memory = turn.get('_memory')
        number = memory['number'] if memory else number+1
        messages.append(turn['query'][:800])
        if turn.get('status') == 'failed':
            continue
        rows = memory['records'] if memory else legacy(turn, number)
        records.update((r['id'], r) for r in rows)
        if memory:
            closed.extend(memory.get('closed', []))
    last = turns[-1] if turns else {}
    question = last.get('answer','')[:600] if last.get('stage')=='clarification_required' else None
    return dict(number=number+1, records=records, closed=closed, messages=messages[-4:], last_question=question)


def restore_source(row, repository):
    from ..dependencies import DependencyError
    ids = set(row['ids'])
    ids.update(e['_id'] for e in row.get('events', []))
    ids.update(pid for g in row.get('groups', []) for pid in g['ids'])
    pois = {p['poi']['_id']:p['poi'] for p in repository.by_ids(list(ids))}
    if ids - pois.keys():
        raise DependencyError('Địa điểm đã lưu không còn trong danh mục. Bạn muốn chọn lại không?')
    result = dict(pois=[pois[i] for i in row['ids']], places=[{'status':'matched'} for _ in row['ids']],
                  search_results=[{**g,'geography':{'anchor_poi_id':g.get('anchor')},'pois':[pois[i] for i in g['ids']]} for g in row.get('groups',[])],
                  plan=bool(row.get('events')), planning_status=row.get('planning_status'),
                  dependency_events=[{**e,'poi':pois[e['_id']]} for e in row.get('events',[])])
    return dict(id=row['id'], agent=row['agent'], status=row['status'], result=result)
