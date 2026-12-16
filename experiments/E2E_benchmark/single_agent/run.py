"""Sequential E2E benchmark. Cache generation and final-answer judgments separately."""
import argparse
import os
from dotenv import dotenv_values
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys
import subprocess
from unittest.mock import patch
from uuid import UUID, uuid4

from pydantic import BaseModel, StrictBool, ValidationError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / 'backend'), str(HERE.parents[1])]
from benchmark_runtime import DATA, bind_snapshot, input_path, output_path

ENV_FILE = HERE.parent / '.env'
SNAPSHOT = bind_snapshot(ENV_FILE)

from app.repositories import typesense_search
from app.repositories.pois import MongoPoiRepository
from scripts.import_pois import restore, snapshot
from travel_agent.mongo import mongo_database
from travel_agent.orchestrator import execution
from travel_agent.orchestrator.orchestrator import GeminiApiError
from travel_agent.orchestrator.result_files import save_report
from travel_agent.shared.labels.repository import MongoLabelRepository
from metrics import orchestration, final_answer, planning, recommendation, single, tour_guide

JUDGE_KEYS = {
    'recommendation': 'GEMINI_LABEL_API_KEY_1',
    'tour_guide': 'GEMINI_LABEL_API_KEY_2',
}
AGENTS = (*JUDGE_KEYS, 'planning')
SUITES = {'single': ('.', single)}


def configure_environment(*required):
    # Standalone CLI only. Do not inherit provider or database keys from the shell.
    if not ENV_FILE.is_file():
        raise ValueError(f'Copy {ENV_FILE}.example to {ENV_FILE} and fill in the keys')
    values = dotenv_values(ENV_FILE, interpolate=False)
    missing = [name for name in required if not (values.get(name) or '').strip()]
    if missing:
        raise ValueError(f"Configure {', '.join(missing)} in {ENV_FILE}")


def compose_settings():
    """Read the same local endpoints as Docker, only when a live sandbox is needed."""
    compose = DATA.parent / 'compose.yaml'
    try:
        config = subprocess.check_output(
            ['docker', 'compose', '-f', str(compose), 'config', '--format', 'json'],
            env={**os.environ, 'COMPOSE_DISABLE_ENV_FILE': '1'}, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f'Cannot read {compose} with Docker Compose') from exc
    services = json.loads(config)['services']

    def endpoint(service):
        port, = services[service]['ports']
        if port['host_ip'] != '127.0.0.1':
            raise ValueError('Benchmark services must bind to localhost')
        return f"127.0.0.1:{int(port['published'])}"

    return {
        'MONGO_URI': f"mongodb://{endpoint('mongo')}/?directConnection=true",
        'TYPESENSE_URL': f"http://{endpoint('typesense')}",
        'TYPESENSE_API_KEY': services['typesense']['environment']['TYPESENSE_API_KEY'],
    }


def run_cli(main, args):
    # Limit the environment override to the standalone benchmark invocation.
    prefixes = ('GEMINI_', 'TYPESENSE_', 'MONGO_', 'PLANNINGV2_')
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(prefixes) and k != 'GOOGLE_API_KEY'}
    with patch.dict(os.environ, clean, clear=True):
        return asyncio.run(main(args))


def read(path):
    return json.loads(path.read_bytes())


def dataset(suite):
    folder = HERE / SUITES[suite][0]
    manifest = read(folder / 'manifest.json')
    for filename, digest in manifest['sha256'].items():
        if sha256(input_path(filename).read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            raise ValueError(f'Snapshot mismatch: {filename}')
    def rows(name):
        return [json.loads(line) for line in (folder / name).read_bytes().splitlines()]
    cases, refs = rows('cases.jsonl'), rows('gold.jsonl')
    gold = {r['case_id']: r for r in refs}
    if len(cases) != len(refs) or len(gold) != len(cases) or {c['case_id'] for c in cases} != gold.keys():
        raise ValueError('Missing or duplicate case IDs')
    return manifest, cases, gold


class Claim(BaseModel):
    quote: str
    supported: StrictBool
    evidence_id: str | None = None


class Judgment(BaseModel):
    answer_correct: StrictBool
    reason: str
    claims: list[Claim]


async def judge(payload, *, feedback=None):
    instructions = payload['rubric'].replace('Trả review_id,', 'Trả')
    instructions += (
        '\nVới mỗi claim, quote phải là một đoạn ngắn, liên tục, sao chép chính xác từ '
        'final_answer, kể cả dấu câu, chữ hoa và cú pháp Markdown trong đoạn đã chọn. '
        'Ưu tiên đoạn nằm trên một dòng. Không diễn đạt lại, không ghép các đoạn rời. '
        'evidence_id của claim có căn cứ phải là một khóa nguyên văn trong evidence.'
    )
    if feedback:
        instructions += '\nPhản hồi trước bị từ chối: ' + feedback + '. Trả lại toàn bộ phiếu đã sửa.'
    key_name = JUDGE_KEYS[payload['agent']]
    configure_environment(key_name)
    caller = execution.SdkCaller(provider='gemini', model=execution.AGENT_GEMINI_MODEL,
                                 api_key_variable=key_name,
                                 env_file=ENV_FILE, output_type=Judgment, max_output_tokens=32768)
    data = {k: v for k, v in payload.items() if k not in ('review_id', 'rubric')}
    reply = await caller(instructions, json.dumps(data, ensure_ascii=False))
    return dict(reply.model_dump(), review_id=payload['review_id'])


def judge_error_reason(error):
    if isinstance(error, ValidationError):
        fields = ', '.join('.'.join(map(str, issue['loc'])) + ' (' + issue['type'] + ')'
                           for issue in error.errors(include_input=False, include_context=False, include_url=False)[:8])
        return 'Invalid Judge schema: ' + fields
    if type(error) is ValueError:
        return str(error)
    return type(error).__name__


async def grade_with_judge(payload, code_pass, *, max_repairs=2, on_rejection=None):
    feedback = None
    repairs = retries = 0
    while True:
        judgment = None
        try:
            judgment = await judge(payload, feedback=feedback)
            return judgment, final_answer.score(payload, judgment, code_pass=code_pass)
        except GeminiApiError as error:
            if error.status_code != 503 or retries >= 3:
                raise
            retries += 1
            print(f'| Judge HTTP 503 retry {retries}/3 in 7s', end=' ', flush=True)
            await asyncio.sleep(7)
        except ValueError as error:
            feedback = judge_error_reason(error)
            if on_rejection is not None:
                on_rejection(repairs + 1, feedback, judgment or getattr(error, 'model_output_text', None))
            if repairs >= max_repairs:
                raise
            repairs += 1
            print(f'| Judge retry {repairs}/{max_repairs} ({feedback})', end=' ', flush=True)


def evidence_for(result, store, agent):
    from metrics.evidence import project
    return project(result, store, agent)


class Pipeline:
    def __init__(self, cache):
        self.cache = cache
        self.repo = None

    def prepare(self):
        # One private Mongo database and search alias per benchmark run.
        configure_environment(*execution.AGENT_GEMINI_KEYS.values())
        os.environ.update(compose_settings())
        marker = self.cache / 'sandbox.json'
        state = read(marker) if marker.exists() else {}
        run_id = UUID(state['id']).hex if state else uuid4().hex
        name = 'travel_e2e_' + run_id
        db = mongo_database().client[name]
        self.repo = MongoPoiRepository(db)
        self.labels = MongoLabelRepository(db)
        self.alias = name
        if not state:
            print('| Initializing benchmark MongoDB + Typesense ...', flush=True)
            restore(db, snapshot(DATA))
            save_report(marker, {'id': run_id})
        self.repo.exists()
        with patch.object(typesense_search, 'ALIAS', name):
            if not state.get('indexed') or typesense_search.client().get('/aliases/' + name).status_code == 404:
                typesense_search.rebuild(self.repo)
                save_report(marker, dict(read(marker), indexed=True))

    async def __call__(self, case, now, *, memory=None):
        cid = case['case_id']
        folder = self.cache / cid
        if execution.reusable_case(folder):
            return read(folder / 'result.json')['result']
        if self.repo is None:
            self.prepare()
        args = execution.parser().parse_args(['--query', case['query'], '--mongo', '--quiet',
                                              '--gemini-agent-keys', '--env-file', str(ENV_FILE), '--out', str(self.cache)])
        request = dict(case_id=cid, query=case['query'], context={'current_time': now})
        if memory is not None:
            request['memory'] = memory
        errors = []
        def observe(stage, data):
            if stage.endswith('.error') or stage in ('case.failed', 'planning.summary', 'task.finished'):
                if data.get('error_type') or data.get('http_status'):
                    errors.append((stage, data.get('error_type'), data.get('http_status')))
        async def finished(_):
            pass
        # Isolate data providers and keep the production task scheduler.
        with patch.object(typesense_search, 'ALIAS', self.alias), \
                patch.object(execution, 'mongo_label_repository', lambda: self.labels):
            await execution.execute(args, [], [request], self.cache, poi_repository=self.repo,
                                    after_case=finished, observer=observe)
        record = read(folder / 'result.json')
        if record['status'] != 'completed':
            print(cid, 'pipeline error', errors, flush=True)
            http = next((code for _, _, code in reversed(errors) if code), None)
            if http:
                raise GeminiApiError(http)
            raise RuntimeError('Incomplete pipeline')
        return record['result']


def review_variant(payload, evidence):
    if not payload:
        return 'code'
    if any('eligible_rooms' in p or 'eligible_ticket_options' in p for p in evidence.values()):
        return 'v8_price_options'
    return 'v8'


def case_record(folder, case, result, row, *, single_case=False):
    filenames = ('agent1_output.json', 'place_lookup_input.json', 'place_lookup_output.json',
                 'spec.json', 'grounding.json', 'candidates.json', 'check.json', 'feasibility.json')
    artifacts = {}
    for task in result['task_results']:
        path = folder / 'tasks' / task['id']
        artifacts[task['id']] = {f: read(path / f) for f in filenames if (path / f).exists()}
    record = dict(case=case, routing=result['routing'], task_results=result['task_results'],
                  artifacts=artifacts, score=row, orchestration_trace=orchestration.capture(folder, result))
    if single_case:
        path = folder / 'judgment.json'
        record['judgment'] = read(path) if path.exists() else None
    else:
        record['judgment'] = {a: read(folder / f'{a}_judgment.json') for a in JUDGE_KEYS
                              if (folder / f'{a}_judgment.json').exists()}
    return record


def summarize(rows):
    def average(key, agent):
        values = [row['final'][key] for row in rows if row['agent'] == agent and row.get('final', {}).get(key) is not None]
        return dict(count=len(values), mean=mean(values) if values else None)
    def reports(agent):
        return [row['branch'] for row in rows if row['agent'] == agent and 'branch' in row]
    def judged(agent, metrics):
        return dict(metrics, answer_correctness=average('answer_correctness', agent),
                    groundedness=average('groundedness', agent))
    plans = reports('planning')
    code_statuses = Counter('passed' if row['final']['code_pass'] else 'failed'
                            for row in rows if 'code_pass' in row.get('final', {}))
    return dict(cases=len(rows), code_statuses=dict(code_statuses), statuses=dict(Counter(row['status'] for row in rows)),
                recommendation=judged('recommendation', recommendation.aggregate(reports('recommendation'))),
                tour_guide=judged('tour_guide', tour_guide.aggregate(reports('tour_guide'))),
                planning=planning.aggregate([p for p in plans if 'final_pass' in p]),
                conflicts=dict(Counter(str(p['conflict_detected']) for p in plans if 'conflict_detected' in p)))


def single_summary(rows, total_cases, manifest):
    stats = summarize(rows)
    return dict(cases=stats['cases'], code_statuses=stats['code_statuses'], statuses=stats['statuses'],
                orchestration=orchestration.aggregate(r['orchestration'] for r in rows if 'orchestration' in r),
                **{key: stats[key] for key in (*AGENTS, 'conflicts')},
                total_cases=total_cases, manifest=manifest, model=execution.AGENT_GEMINI_MODEL, results=rows)


async def run(args):
    manifest, cases, refs = dataset(args.suite)
    if args.case:
        unknown = set(args.case) - refs.keys()
        if unknown:
            raise ValueError(f'Unknown cases: {sorted(unknown)}')
        cases = [case for case in cases if case['case_id'] in args.case]
    cases = cases[:args.limit]
    if args.dry_run:
        print(f'{len(cases)} cases | {manifest["current_time"]} | no API calls')
        return 0
    args.out = output_path(args.out, suite=HERE, resume=args.resume)
    cache = args.out / 'cache' / args.suite
    cache.mkdir(parents=True, exist_ok=True)
    marker = cache / 'manifest.json'
    summary = args.out / 'summary.json'
    config = dict(dataset=manifest, snapshot=SNAPSHOT, model=execution.AGENT_GEMINI_MODEL)
    if marker.exists():
        if not args.resume or read(marker) != config:
            raise ValueError('Existing cache. Use --resume for the same dataset or select another --out.')
    elif summary.exists():
        raise ValueError('Report exists without cache. Choose another --out.')
    else:
        save_report(marker, config)
    pipeline = Pipeline(cache)
    store = recommendation.catalogue()
    scorer = SUITES[args.suite][1]
    now = manifest['current_time']
    rows = {}
    for path in cache.glob('*/score.json'):
        row = read(path)
        if row.get('grounding_version') == final_answer.GROUNDING_VERSION:
            rows[row['case_id']] = row

    def publish():
        ordered = [rows[k] for k in sorted(rows)]
        save_report(summary, single_summary(ordered, len(refs), manifest))
    for index, case in enumerate(cases, 1):
        cid = case['case_id']
        folder = cache / cid
        ref = refs[cid]
        stage = 'pipeline'
        try:
            prefix = f'[{index}/{len(cases)}] {cid} | {case["agent"]}'
            print(prefix, end=' ', flush=True)
            result = await pipeline(case, now)
            stage = 'metrics'
            branch = await scorer.grade(case, ref, result, store, now)
            agent = case['agent']
            evidence = evidence_for(result, store, agent) if agent in JUDGE_KEYS else {}
            payload, final = scorer.review(case, ref, result, evidence, branch)
            stage = 'judge'
            path = folder / 'judgment.json'
            if payload and payload['final_answer'].strip():
                cached = read(path) if path.exists() else None
                if cached and cached.get('review_id') == payload['review_id']:
                    final = final_answer.score(payload, cached, code_pass=final['code_pass'])
                elif not args.no_judge:
                    judgment, final = await grade_with_judge(payload, final['code_pass'])
                    save_report(path, judgment)
            status = 'passed' if final['code_pass'] else 'failed'
            if payload and final['judge_pass'] is None and final['answer_correctness'] is None:
                status = 'pending'
            row = dict(case_id=cid, agent=case['agent'], difficulty=case['difficulty'],
                       branch=branch, final=final, status=status,
                       grounding_version=final_answer.GROUNDING_VERSION)
            stage = 'save'
            record = case_record(folder, case, result, row, single_case=True)
            row['orchestration'] = orchestration.score(ref['orchestration'], [record])
            save_report(folder / 'score.json', row)
            record['review_variant'] = review_variant(payload, evidence)
            save_report(args.out / 'cases' / f'{cid}.json', record)
            rows[cid] = row
            publish()
            (folder / 'last_error.json').unlink(missing_ok=True)
            verdict = 'PASS' if final['code_pass'] else 'FAIL'
            line = f'| {verdict}'
            if payload:
                ac = final['answer_correctness']
                groundedness = final['groundedness']
                line += f' | AC {ac} | Groundedness {groundedness}' if ac is not None else ' | Judge pending'
            print(line, flush=True)
        except Exception as exc:
            info = execution.model_error_details(exc)
            deferred = isinstance(exc, GeminiApiError) and exc.status_code != 429
            action = 'PENDING' if deferred else 'STOP'
            print(f'| {action} {stage} {info["error_type"]} HTTP {info.get("http_status", "-")} | --resume', flush=True)
            if isinstance(exc, (KeyError, FileNotFoundError)) or str(exc).startswith('Configure GEMINI_'):
                print(str(exc), flush=True)
            if stage == 'judge' and isinstance(exc, ValueError):
                info['reason'] = judge_error_reason(exc)
                print(info['reason'], flush=True)
            save_report(folder / 'last_error.json', dict(stage=stage, **info))
            if deferred:
                row = dict(case_id=cid, agent=case['agent'], difficulty=case['difficulty'],
                           status='pending', error=info, stage=stage,
                           grounding_version=final_answer.GROUNDING_VERSION)
                if stage == 'judge':
                    row.update(branch=branch, final=final)
                save_report(folder / 'score.json', row)
                rows[cid] = row
                publish()
                continue
            publish()
            return 1
    print(summary)
    return 0


def parse_args(description=__doc__):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--suite', choices=SUITES, default='single')
    parser.add_argument('--out', type=Path, default=HERE / 'result_local')
    parser.add_argument('--case', nargs='+')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--no-judge', action='store_true', help='Skip new Judge API calls')
    parser.add_argument('--dry-run', action='store_true', help='Verify inputs without DB or API calls')
    options = parser.parse_args()
    if options.limit is not None and options.limit < 1:
        parser.error('--limit must be positive')
    return options


if __name__ == '__main__':
    try:
        sys.exit(run_cli(run, parse_args()))
    except KeyboardInterrupt:
        sys.exit('Interrupted. Continue with --resume.')
