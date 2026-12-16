"""Sequential multi-agent single-turn benchmark. Run from the repository root."""
import argparse
import asyncio
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from E2E_benchmark.single_agent import run as core
from metrics import single
from metrics.evidence import project

R, G, P = core.AGENTS
VERSION = 1


def dataset():
    manifest = core.read(HERE / 'manifest.json')
    for name, digest in manifest['sha256'].items():
        if sha256(core.input_path(name).read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            raise ValueError('Snapshot mismatch: ' + name)
    cases, refs = [[json.loads(line) for line in (HERE / file).read_bytes().splitlines()]
                   for file in ('cases.jsonl', 'gold.jsonl')]
    assert len(cases) == len(refs) == len({c['query'] for c in cases}) == 130
    assert Counter(c['difficulty'] for c in cases) == dict(easy=30, medium=46, hard=54)
    for i, (case, ref) in enumerate(zip(cases, refs), 1):
        assert case['case_id'] == ref['case_id'] == f'multi_{i:03}'
        seen = set()
        for task in ref['tasks']:
            assert task['agent'] in core.AGENTS and task['agent'] not in seen
            assert task['difficulty'] == case['difficulty']
            assert all(r['agent'] in seen for r in task['refs'])
            seen.add(task['agent'])
        assert len(seen) in (2, 3)
    return manifest, cases, {r['case_id']: r['tasks'] for r in refs}


def resolve(ref, tasks):
    """Select from actual upstream outputs, never the handoff chosen by the router."""
    task = tasks.get((ref['turn'], ref['agent']) if ref.get('turn') else ref['agent'])
    if not task or task['status'] != 'completed':
        return None
    out = task['result']
    if ref['agent'] == P:
        events = sorted((e for e in out.get('dependency_events', [])
                         if e['kind'] == 'sight' and e['day'] == ref['day']),
                        key=lambda e: e['start'])
        ids = [e['poi']['_id'] for e in events]
    elif ref['agent'] == G:
        ids = [m['poi_id'] for p in out.get('places', []) if p['status'] == 'matched'
               for m in p['matches']]
    else:
        ids = [p.get('poi', p)['_id'] for p in out.get('pois', [])]
    k = ref['position']
    return ids[k - 1 if k > 0 else k] if len(ids) >= abs(k) else None


def bind(template, tasks, store):
    task = deepcopy(template)
    gold = task['gold']
    for index, ref in enumerate(task['refs']):
        pid = resolve(ref, tasks)
        if pid not in store.pois:
            return None
        name = store.pois[pid].raw['canonical_name']
        task['query'] += f"\nMốc {index + 1} theo kết quả trước: {name}."
        if task['agent'] == G:
            if pid not in gold['expected_poi_ids']:
                gold['expected_poi_ids'].append(pid)
        elif task['agent'] == R:
            gold['anchor_poi_id'] = pid
            gold['location']['landmark'] = name
        else:
            gold['bound_names'][name] = [pid]
            for req in gold['gold_spec']['requirements']:
                if req['params'].get('name') == f'@{index}':
                    req['params']['name'] = name
    return task


def task_set_ok(tasks, templates):
    expected = Counter(t['agent'] for t in templates)
    counts = Counter(t['agent'] for t in tasks)
    if counts == expected:
        return True
    # The guide scorer combines all completed place lookups and checks exact IDs.
    # Only terminal matched lookups can be split without changing downstream refs.
    if counts[G] <= 1 or expected[G] != 1 or any(
        not r.get('turn') and r['agent'] == G for t in templates for r in t['refs']
    ):
        return False
    guide = next(t for t in templates if t['agent'] == G)
    expected[G] = counts[G]
    return (counts == expected and guide['gold']['expected_status'] == 'matched'
            and all(t['status'] == 'completed' and t['result'].get('places')
                    and all(p['status'] == 'matched' and p.get('matches')
                            for p in t['result']['places'])
                    for t in tasks if t['agent'] == G))


async def evaluate(case, templates, result, store, now, folder, no_judge, *, previous=None):
    tasks = result['task_results']
    actual = {t['agent']: t for t in tasks}
    shape = task_set_ok(tasks, templates)
    if previous:
        actual.update(previous)
    blocked, rows = set(), []
    for template in templates:
        a = template['agent']
        gold = template['gold']
        should_skip = any(not r.get('turn') and r['agent'] in blocked for r in template['refs'])
        if should_skip or gold.get('expected_status') in ('ambiguous', 'not_found'):
            blocked.add(a)
        task = actual.get(a, {})
        row = dict(agent=a, status=task.get('status', 'missing'), code_pass=False)
        rows.append(row)
        bound = None if should_skip else bind(template, actual, store)
        if should_skip:
            row.update(expected_skip=True, code_pass=row['status'] == 'skipped_dependency')
        if bound is None:
            if not should_skip:
                row['error'] = 'missing_upstream_poi'
            if row['status'] != 'completed' or a == P:
                continue
        sub = dict(case_id=case['case_id'], agent=a, query=(bound or template)['query'])
        reference = dict(sub, gold=(bound or template)['gold'])
        if bound:
            branch = await single.grade(sub, reference, result, store, now)
        elif a == R:
            branch = dict(passed=False, precision=0., requirement_coverage=0.,
                          fields={'source_available': False}, candidates=[])
        else:
            branch = dict(passed=False, exact_match=0,
                          statuses=[p['status'] for p in task['result'].get('places', [])])
        evidence = project(result, store, a, include_sources=previous is not None) if a != P else {}
        payload, final = single.review(sub, reference, result, evidence, branch)
        row.update(branch=branch, final=final, code_pass=final['code_pass'],
                   resolved_ids=[resolve(r, actual) for r in template['refs']])
        if payload and payload['final_answer'].strip():
            path = folder / (a + '_judgment.json')
            cached = core.read(path) if path.exists() else None
            if cached and cached['review_id'] == payload['review_id']:
                row['final'] = core.final_answer.score(payload, cached, code_pass=final['code_pass'])
            elif not no_judge:
                judgment, row['final'] = await core.grade_with_judge(payload, final['code_pass'])
                core.save_report(path, judgment)
            else:
                row['judge_pending'] = True
    passed = shape and all(t['code_pass'] for t in rows)
    return dict(case_id=case['case_id'], difficulty=case['difficulty'], pattern=case['pattern'],
                task_set_ok=shape, status='passed' if passed else 'failed', tasks=rows)


def summary(rows):
    scored = [dict(t, status='passed' if t['code_pass'] else 'failed')
              for row in rows for t in row['tasks'] if 'branch' in t]
    report = core.summarize(scored)
    return dict(cases=len(rows), statuses=dict(Counter(row['status'] for row in rows)),
                orchestration=core.orchestration.aggregate(
                    row['orchestration'] for row in rows if 'orchestration' in row),
                by_difficulty={level: dict(Counter(r['status'] for r in rows if r['difficulty'] == level))
                               for level in ('easy', 'medium', 'hard')},
                task_statuses=dict(Counter('expected_skip' if t.get('expected_skip') and t['code_pass']
                                           else 'passed' if t['code_pass'] else 'failed'
                                           for r in rows for t in r['tasks'])),
                missing_upstream=sum(bool(t.get('error')) for r in rows for t in r['tasks']),
                judge_pending=sum(bool(t.get('judge_pending')) for r in rows for t in r['tasks']),
                metrics={k: report[k] for k in (*core.AGENTS, 'conflicts')}, results=rows)


async def main(args):
    manifest, cases, refs = dataset()
    if args.case:
        if set(args.case) - refs.keys():
            raise ValueError('Unknown case ID')
        cases = [c for c in cases if c['case_id'] in args.case]
    cases = cases[:args.limit]
    if args.dry_run:
        print(len(cases), Counter(c['difficulty'] for c in cases))
        return 0
    args.out = core.output_path(args.out, suite=HERE, resume=args.resume)
    cache = args.out / 'cache'
    marker = cache / 'manifest.json'
    config = dict(manifest=manifest, snapshot=core.SNAPSHOT, model=core.execution.AGENT_GEMINI_MODEL,
                  judge=core.final_answer.GROUNDING_VERSION, version=VERSION)
    if marker.exists():
        if not args.resume or core.read(marker) != config:
            raise ValueError('Use --resume for this dataset or a fresh --out')
    else:
        if args.out.exists() and any(p != cache/'local-run' for p in args.out.rglob('*') if p.is_file()):
            raise ValueError('Choose an empty --out')
        cache.mkdir(parents=True, exist_ok=True)
        core.save_report(marker, config)
    graphs = core.orchestration.load_gold(HERE)
    pipeline = core.Pipeline(cache)
    store = core.recommendation.catalogue()
    rows = {p.parent.name: core.read(p) for p in cache.glob('multi_*/score.json')}
    for i, case in enumerate(cases, 1):
        cid = case['case_id']
        folder = cache / cid
        print(f'[{i}/{len(cases)}] {cid} {case["difficulty"]}', end=' ', flush=True)
        try:
            result = await pipeline(case, manifest['current_time'])
            row = await evaluate(case, refs[cid], result, store, manifest['current_time'], folder, args.no_judge)
        except core.GeminiApiError as exc:
            print(f'| STOP HTTP {exc.status_code} | --resume')
            return 1
        record = core.case_record(folder, case, result, row)
        row['orchestration'] = core.orchestration.score(graphs[cid], [record])
        rows[cid] = row
        core.save_report(folder / 'score.json', row)
        core.save_report(args.out / 'cases' / f'{cid}.json', record)
        core.save_report(args.out / 'summary.json', summary([rows[k] for k in sorted(rows)]))
        for t in row['tasks']:
            status = 'PASS' if t['code_pass'] else 'FAIL'
            if t.get('expected_skip') and t['code_pass']:
                status = 'SKIP OK'
            f = t.get('final', {})
            if 'answer_correctness' in f:
                status += f" AC {f['answer_correctness']} Ground {f['groundedness']}"
            print(f"| {t['agent']} {status}", end=' ')
        print('| E2E', row['status'], flush=True)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE / 'result_local')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--no-judge', action='store_true')
    parser.add_argument('--case', nargs='+')
    parser.add_argument('--limit', type=int)
    sys.exit(core.run_cli(main, parser.parse_args()))
