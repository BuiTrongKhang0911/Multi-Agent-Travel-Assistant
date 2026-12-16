"""Validate the two E2E judges in parallel against controlled answers."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from time import monotonic
from uuid import uuid4

from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from E2E_benchmark.single_agent import run as e2e
from metrics import final_answer
from benchmark_runtime import output_path

KEYS = {'recommendation': 'GEMINI_API_KEY_JUDGE_RECOMMENDATION',
        'tour_guide': 'GEMINI_API_KEY_JUDGE_TOUR_GUIDE'}
ENV = HERE / '.env'
MODEL = e2e.execution.AGENT_GEMINI_MODEL


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_bytes((json.dumps(data, ensure_ascii=False, indent=2)+'\n').encode())
    temp.replace(path)


def dataset(agent):
    def read(filename):
        return list(map(json.loads,(HERE/agent/filename).read_bytes().splitlines()))
    cases, gold = read('cases.jsonl'), read('gold.jsonl')
    ids = {f'{agent}_{n:03}' for n in range(1,51)}
    lookup = {g['case_id']:g for g in gold}
    if len(cases)!=50 or len(gold)!=50 or set(lookup)!=ids or {c['case_id'] for c in cases}!=ids:
        raise ValueError(f'{agent}: missing or duplicate IDs')
    records = []
    for case in cases:
        cid = case.pop('case_id')
        passed = case.pop('code_pass')
        ref = lookup[cid]
        if case['agent']!=agent or passed is not True or ref['answer_correctness'] not in (0,1):
            raise ValueError(cid)
        payload = final_answer.review_payload(**{('answer' if k=='final_answer' else k): v for k,v in case.items()})
        # Replay the reference annotations locally. Never send these to the provider.
        reference = dict(review_id=payload['review_id'],answer_correct=bool(ref['answer_correctness']),
                         claims=ref['claims'],reason='Reference validation')
        result = final_answer.score(payload,reference,code_pass=passed)
        if result['groundedness']!=ref['groundedness']:
            raise ValueError(f'{cid}: invalid reference fraction')
        records.append((cid,payload,passed,ref))
    return records


def evaluate(cid, prediction, ref):
    ac = prediction['answer_correctness']
    ground = prediction['groundedness']
    return dict(case_id=cid, answer_correctness=ac, gold_ac=ref['answer_correctness'],
                ac_match=ac==ref['answer_correctness'], groundedness=ground,
                gold_groundedness=ref['groundedness'], absolute_error=abs(ground-ref['groundedness']))


def summarize(rows):
    n = len(rows)
    return dict(completed=n, answer_correctness_accuracy=sum(r['ac_match'] for r in rows)/n if n else None,
                groundedness_mae=sum(r['absolute_error'] for r in rows)/n if n else None)


def summary(rows, expected, errors):
    total = [r for group in rows.values() for r in group]
    return dict(model=MODEL, expected=expected,
                agents={a:summarize(v) for a,v in rows.items()}, overall=summarize(total),
                errors=errors, results=rows)


def published_results(verify, root):
    source = root if verify else output_path(root)
    rows = {a: [] for a in KEYS}
    records = {}
    for agent in KEYS:
        for cid, payload, passed, ref in dataset(agent):
            path = (source/'cases' if verify else source/'cache'/agent)/(cid+'.json')
            entry = json.loads(path.read_bytes())
            if entry['model'] != MODEL:
                raise ValueError(f'{cid}: model mismatch')
            review = entry['review']
            prediction = final_answer.score(payload, review, code_pass=passed)
            row = evaluate(cid, prediction, ref)
            record = dict(case_id=cid, agent=agent, model=MODEL, review=review, score=row)
            if verify and entry != record:
                raise ValueError(f'{cid}: published record mismatch')
            rows[agent].append(row)
            records[cid] = record
    report = summary(rows, len(records), {})
    if verify and report != json.loads((source/'summary.json').read_bytes()):
        raise ValueError('Incomplete or inconsistent summary')
    if not verify:
        for cid, record in records.items():
            save(root/'cases'/(cid+'.json'), record)
        save(root/'summary.json', report)
    print('Verified' if verify else 'Exported', root, report['overall'])


async def main(args):
    agents = [args.agent] if args.agent else list(KEYS)
    groups = {a:dataset(a)[:args.limit] for a in agents}
    if args.dry_run:
        for a, items in groups.items():
            print(a, len(items), 'validated | AC positives', sum(i[3]['answer_correctness'] for i in items))
        return 0
    # Override only in this CLI process. Both workers call the original E2E Judge.
    e2e.ENV_FILE = ENV
    e2e.JUDGE_KEYS = KEYS
    if args.case and not any(cid == args.case for items in groups.values() for cid,*_ in items):
        raise ValueError('Unknown case ID')
    # A targeted retry may reuse local reviews if their private cache is absent.
    args.out = output_path(args.out)
    prior = {}
    if args.case:
        for path in (args.out/'cases').glob('*.json'):
            record = json.loads(path.read_bytes())
            prior[path.stem] = dict(model=record['model'],review=record['review'])
    out = output_path(args.out, suite=HERE, resume=args.resume or bool(args.case))
    rows = {a:[] for a in agents}
    errors = {}
    run_id = uuid4().hex
    if args.case:
        if (out/'summary.json').exists():
            errors.update(json.loads((out/'summary.json').read_bytes()).get('errors', {}))

    def publish():
        report = summary(rows, sum(map(len,groups.values())), errors)
        save(out/'summary.json',report)
        return report

    async def worker(agent):
        last = None
        for i,(cid,payload,passed,ref) in enumerate(groups[agent],1):
            path = out/'cache'/agent/(cid+'.json')
            cached = False
            try:
                other = args.case and args.case != cid
                if cid in prior and not path.exists():
                    save(path,prior[cid])
                if other and not path.is_file():
                    continue
                if (args.resume or other) and path.is_file():
                    entry = json.loads(path.read_bytes())
                    cached = entry['model']==MODEL and entry['review']['review_id']==payload['review_id']
                if other and not cached:
                    raise ValueError('Stale cached result')
                if cached:
                    review = entry['review']
                    prediction = final_answer.score(payload, review, code_pass=passed)
                else:
                    if last is not None:
                        await asyncio.sleep(max(0,args.gap-(monotonic()-last)))
                    last = monotonic()
                    def rejected(attempt, reason, response):
                        save(out/'cache'/'rejected'/agent/cid/f'{run_id}_{attempt}.json',
                             dict(case_id=cid, model=MODEL, review_id=payload['review_id'],
                                  attempt=attempt, reason=reason, response=response))
                    review,prediction = await e2e.grade_with_judge(
                        payload, passed, max_repairs=5, on_rejection=rejected)
                    save(path,dict(model=MODEL,review=review))
                row = evaluate(cid,prediction,ref)
                save(out/'cases'/(cid+'.json'), dict(case_id=cid, agent=agent, model=MODEL,
                                                    review=review, score=row))
                rows[agent].append(row)
                if errors.get(agent, {}).get('case_id') == cid:
                    del errors[agent]
                if other:
                    continue
                if not args.case:
                    publish()
                print(f"[{i}/{len(groups[agent])}] {cid} | AC {row['answer_correctness']}/{row['gold_ac']} "
                      f"| Ground {row['groundedness']:.3f}/{row['gold_groundedness']:.3f} "
                      f"| error {row['absolute_error']:.3f}"+(' | cached' if cached else ''),flush=True)
            except Exception as exc:
                status = getattr(exc,'status_code',None)
                errors[agent] = dict(case_id=cid,error=type(exc).__name__,http=status)
                print(f'{cid} | STOP {type(exc).__name__} HTTP {status or "-"} | --resume',flush=True)
                return

    print(f'{MODEL} | {out}',flush=True)
    await asyncio.gather(*(worker(a) for a in agents))
    report = publish()
    for name,stat in {**report['agents'],'overall':report['overall']}.items():
        print(name,stat)
    return int(bool(errors))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', help='Run only this ID and merge with the full cache')
    parser.add_argument('--out',type=Path,default=None)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--agent',choices=KEYS)
    parser.add_argument('--limit',type=int,default=50,metavar='N')
    parser.add_argument('--gap',type=float,default=7)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--export',action='store_true',help='Rebuild report and cases from the complete output cache')
    modes.add_argument('--verify',action='store_true',help='Recompute result/ offline without a cache')
    args = parser.parse_args()
    if args.out is None:
        args.out = HERE / ('result' if args.verify else 'result_local')
    if args.export or args.verify:
        if args.agent or args.case or args.limit != 50 or args.resume or args.dry_run:
            parser.error('Use --export or --verify alone for the complete benchmark')
        published_results(args.verify, args.out)
        sys.exit(0)
    if args.case and (args.agent or args.limit != 50):
        parser.error('--case uses the full run cache without --agent or --limit')
    if not 1<=args.limit<=50 or args.gap<0:
        parser.error('Expected limit 1..50 and nonnegative gap')
    if not args.dry_run:
        values = dotenv_values(ENV,interpolate=False)
        for a in ([args.agent] if args.agent else KEYS):
            if args.case and not args.case.startswith(a+'_'):
                continue
            if not (values.get(KEYS[a]) or '').strip():
                parser.error(f'Fill in {KEYS[a]} in {ENV}')
    sys.exit(e2e.run_cli(main,args))
