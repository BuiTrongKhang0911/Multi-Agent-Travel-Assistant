"""Offline task graph and POI selection metrics. Never infer handoffs from answers."""
import json
from collections import Counter

GUIDE = 'tour_guide'


def load_gold(suite):
    return {r['case_id']: r['orchestration'] for r in
            map(json.loads, (suite / 'gold.jsonl').read_bytes().splitlines())}


def capture(folder, result):
    """Retain only routing evidence that would otherwise disappear with the cache."""
    memory = {r['id'].split('_', 1)[1]: r for r in result.get('_memory', {}).get('records', [])}
    trace = {}
    for task in result['task_results']:
        key = task['id']
        row = memory.get(key, {})
        path = folder / 'tasks' / key / 'dependency_handoff.json'
        entry = {}
        if row.get('previous'):
            entry['previous'] = row['previous']
        if row.get('sources'):
            entry['sources'] = row['sources']
        if row.get('refs'):
            entry['input_ids'] = list(row['refs'].values())
        if path.exists():
            packet = json.loads(path.read_bytes())
            entry['status'] = packet['status']
            entry['selected_ids'] = [v['poi']['_id'] for v in packet.get('references', {}).values()]
            if packet.get('reason'):
                entry['reason'] = packet['reason']
        if entry:
            trace[key] = entry
    return trace


def prf(tp, fp, fn):
    return dict(tp=tp, fp=fp, fn=fn,
                precision=tp/(tp+fp) if tp+fp else None,
                recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if tp+fp+fn else None)


def compare(expected, actual):
    gold, predicted = Counter(expected), Counter(actual)
    tp = sum((gold & predicted).values())
    return prf(tp, sum(predicted.values())-tp, sum(gold.values())-tp)


def hem(correct, total, unavailable):
    return dict(correct=correct, total=total, unavailable=unavailable,
                exact_match=correct/total if total else None)


def aggregate(scores):
    scores = list(scores)
    def pooled(key):
        return prf(*(sum(s[key][f] for s in scores) for f in ('tp','fp','fn')))
    return dict(turns=len(scores), node=pooled('node'), edge=pooled('edge'),
                handoff=hem(*(sum(s['handoff'][f] for s in scores)
                              for f in ('correct','total','unavailable'))))


def resolve(ref, outputs):
    """Bind a gold selector against source results, independent of predicted links."""
    sources = [t for t in outputs[ref['turn']-1]['task_results'] if t['agent']==ref['agent']]
    if len(sources) != 1 or sources[0]['status'] != 'completed':
        return None
    data = sources[0]['result']
    if ref['agent'] == 'planning':
        events = [e for e in data.get('dependency_events', [])
                  if e['kind']=='sight' and e['day']==ref['day']]
        ids = [e['poi']['_id'] for e in sorted(events, key=lambda e:e['start'])]
    elif ref['agent'] == GUIDE:
        places = data.get('places', [])
        if any(p['status']!='matched' for p in places):
            return None
        ids = [m['poi_id'] for p in places for m in p['matches']]
    else:
        for group in data.get('search_results', []):
            unique = {p.get('poi',p)['_id'] for p in group['pois']}
            if not unique or (group.get('count_explicit', True) and len(unique)<group['requested_count']):
                return None
        ids = [p.get('poi', p)['_id'] for p in data.get('pois', [])]
    pos = ref['position']
    return ids[pos-1 if pos>0 else pos] if pos and len(ids)>=abs(pos) else None


def score(gold, outputs):
    """One turn. Each logical agent occurs once in these gold graphs."""
    turn = len(outputs)
    current = outputs[-1]
    trace = current['orchestration_trace']
    tasks = current['routing'].get('tasks', current['task_results'])
    lookup = {f"t{i}_{t['id']}": (i,t['agent']) for i,o in enumerate(outputs,1)
              for t in o['routing'].get('tasks',o['task_results'])}
    nodes = {g['agent']:g for g in gold}
    if len(nodes)!=len(gold):
        raise ValueError('Gold requires unique logical agents per turn')
    actual_nodes, actual_edges, expected_edges, checks = [], [], [], []
    for agent in sorted(set(nodes) | {t['agent'] for t in tasks}):
        spec = nodes.get(agent, {})
        matches = [t for t in tasks if t['agent']==agent]
        entries = [trace.get(t['id'], {}) for t in matches]
        refs = spec.get('references', [])
        if spec.get('modify_turn'):
            expected_edges.append(('modify',spec['modify_turn'],agent,agent))
        if not spec.get('reuse'):
            expected_edges.extend(sorted({('reference',r['turn'],r['agent'],agent) for r in refs}))
        sources = []
        for task, entry in zip(matches,entries):
            links = entry.get('sources') or [f't{turn}_{x}' for x in task.get('depends_on',[])]
            sources.append(set(links))
            actual_edges.extend(('reference',*lookup.get(x,(0,x)),agent) for x in links)
            if entry.get('previous'):
                key = entry['previous']
                actual_edges.append(('modify',*lookup.get(key,(0,key)),agent))
        split = (1 < len(matches) <= spec.get('allow_split',1)
                 and len({t['request'].strip().casefold() for t in matches})==len(matches)
                 and (not refs or all(sources) and len(set.union(*sources))==sum(map(len,sources))))
        actual_nodes.extend([agent] * (1 if split else len(matches)))
        if not refs:
            continue
        wanted = [resolve(r, outputs) for r in refs]
        field = 'input_ids' if spec.get('reuse') else 'selected_ids'
        received = [pid for e in entries for pid in e.get(field,[])]
        expected = sorted(set(wanted)) if None not in wanted else None
        ok = sorted(received)==expected if expected is not None else None
        if split and ok:
            # Two correct IDs swapped between two independent requests must fail.
            for src,entry in zip(sources,entries):
                origin = {lookup.get(x) for x in src}
                subset = {pid for r,pid in zip(refs,wanted) if (r['turn'],r['agent']) in origin}
                ok &= sorted(subset)==sorted(entry.get(field,[]))
        checks.append(dict(agent=agent, expected=expected, actual=received, match=ok))
    return dict(node=compare(nodes.keys(),actual_nodes), edge=compare(expected_edges,actual_edges),
                handoff=hem(sum(c['match'] is True for c in checks),
                            sum(c['match'] is not None for c in checks),
                            sum(c['match'] is None for c in checks)),
                expected_edges=expected_edges, actual_edges=actual_edges, checks=checks)
