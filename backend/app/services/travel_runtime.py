"""Adapt the existing multi-agent runner and its checkpoints for the mobile API."""
from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from travel_agent.paths import env_path

from ..repositories.pois import PoiCatalogueUnavailable, poi_repository
from .poi_payload import mobile_plan, mobile_poi

STAGES = {
    'recommendation': 'Đang tìm địa điểm',
    'tour_guide': 'Đang tra cứu địa điểm',
    'planning': 'Đang lập lịch trình',
}
TASK_ERRORS = {
    'skipped_dependency': 'Cần làm rõ kết quả trước để tiếp tục phần này.',
    'failed': 'Phần yêu cầu này chưa xử lý được. Bạn có thể thử lại.',
    'unavailable': 'Chức năng này tạm thời chưa sẵn sàng.',
}


def _read(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else default


def _place(record, lookup):
    poi_id = mobile_poi(record).get('_id')
    poi = {**lookup.get(poi_id, {}), **record}
    point = {'_id': poi_id, 'name': poi.get('canonical_name') or poi.get('name') or '',
             'address': poi.get('address') or poi.get('street_address')}
    for key in ('latitude', 'longitude', 'category', 'description', 'opening_hours', 'matched_price', 'rating'):
        if poi.get(key) is not None:
            point[key] = poi[key]
    return point


def present_task(task, folder=None, *, lookup=None):
    data = task.get('result') or {}
    if lookup is None:
        records = list(data.get('pois') or ())
        records.extend(poi for outcome in data.get('places', []) for poi in outcome.get('matches', ()))
        plan = data.get('plan') or {}
        records.extend(event for day in plan.get('days', ()) for event in day.get('events', ()))
        if plan.get('hotel'):
            records.append(plan['hotel'])
        ids = {mobile_poi(p).get('_id') for p in records}
        lookup = ({row['poi']['_id']: row['poi'] for row in poi_repository().by_ids(ids)} if ids else {})
    status = task.get('status', 'queued')
    output = {
        'id': task['id'], 'agent': task['agent'], 'status': status,
        'request': task.get('request', ''), 'answer': data.get('answer') or task.get('user_message') or TASK_ERRORS.get(status, ''),
        'places': [_place(p, lookup) for p in data.get('pois', [])], 'choices': [],
    }
    for found in data.get('places', []):
        if found.get('status') == 'ambiguous':
            output['choices'].extend(_place(p, lookup) for p in found.get('matches', []))
    if 'search_results' in data:
        output['groups'] = [
            {**{k: group.get(k) for k in ('target', 'requested_count', 'count_explicit', 'status', 'limitations')},
             'place_ids': [mobile_poi(p)['_id'] for p in group.get('pois', [])]}
            for group in data['search_results']
        ]
    if data.get('planning_status'):
        output['planning_status'] = data['planning_status']
    if data.get('plan'):
        plan = copy.deepcopy(data['plan'])
        checks = _read(folder / 'check.json', {}) if folder else {}
        grounding = _read(folder / 'grounding.json', {}) if folder else {}
        windows = {day['index']: day['end'] for day in grounding.get('days', [])}
        plan['check'] = checks
        if 'travelers' in grounding:
            plan['travelers'] = grounding['travelers']
        spec = _read(folder / 'spec.json', {}).get('spec') if folder else None
        if spec and grounding.get('people') and grounding.get('days'):
            plan['revision_context'] = {key: grounding[key] for key in ('days', 'people', 'resolved')}
            plan['revision_context']['spec'] = spec
        output['checks'] = checks
        plan = mobile_plan(plan)
        entries = []
        if plan.get('hotel'):
            entries.append(plan['hotel'])
        for day in plan.get('days', []):
            day['window_end'] = windows.get(day['day'])
            entries.extend(day.get('events', []))
        for event in entries:
            poi = lookup.get(event.get('_id'))
            if poi:
                event.update(latitude=poi['latitude'], longitude=poi['longitude'], address=poi.get('address'))
        output['plan'] = plan
    return output


def _partial_task(metadata, folder):
    """Trace writes each task's output before announcing completion."""
    agent = metadata['agent']
    if metadata['status'] != 'completed':
        return present_task(metadata, folder)
    if agent == 'planning':
        summary = _read(folder / 'summary.json', {})
        response = folder / 'response.md'
        result = {'answer': response.read_text(encoding='utf-8').strip() if response.is_file() else '',
                  'plan': _read(folder / 'output.json', {}).get('plan'),
                  'planning_status': summary.get('status')}
    else:
        artifact = ('recommendation_label_results.json' if agent == 'recommendation' else 'tour_guide_output.json')
        result = _read(folder / artifact, {})
    return present_task({**metadata, 'result': result}, folder)


def _public_error(summary):
    code = summary.get('http_status')
    if code in (401, 403):
        return 'Nhà cung cấp AI từ chối thông tin xác thực của máy chủ.'
    if code == 429:
        return 'Dịch vụ AI đã đạt giới hạn sử dụng. Hãy thử lại sau.'
    return 'Dịch vụ lập kế hoạch tạm thời chưa phản hồi. Bạn có thể thử lại.'


def run_job(case, update):
    """Run on the job worker thread; only structured mobile data leaves its private directory."""
    from dotenv import dotenv_values
    from travel_agent.orchestrator import execution

    env_file = env_path()
    config = dict(os.environ)
    if env_file.is_file():
        config.update({k: v for k, v in dotenv_values(env_file).items() if v})
    if not any(config.get(name) for name in (
        execution.AGENT_GEMINI_KEYS['orchestrator'], 'GEMINI_API_KEY', 'GOOGLE_API_KEY',
    )):
        return {'status': 'failed', 'error': 'Máy chủ cần cấu hình khóa Gemini để trả lời câu hỏi.'}
    try:
        repository = poi_repository()
        repository.exists()
    except PoiCatalogueUnavailable as error:
        return {'status': 'failed', 'error': str(error)}
    args = execution.parser().parse_args(['--query', case['query'], '--quiet'])
    args.env_file = env_file if env_file.is_file() else None
    args.gemini_agent_keys = all(config.get(key) for key in execution.AGENT_GEMINI_KEYS.values())

    with TemporaryDirectory(prefix='travel-job-') as temp:
        out = Path(temp)
        folder = out / case['case_id']
        progress = {}

        def observe(stage, value):
            if stage == 'orchestrator.routing':
                for task in value['tasks']:
                    progress[task['id']] = present_task({**task, 'status': 'queued'})
            elif stage in ('task.started', 'task.finished'):
                if stage == 'task.started':
                    progress[value['id']] = present_task({**value, 'status': 'running'})
                else:
                    progress[value['id']] = _partial_task(value, folder / 'tasks' / value['id'])
            else:
                return
            active = [task['agent'] for task in progress.values() if task['status'] == 'running']
            message = ' · '.join(dict.fromkeys(STAGES[agent] for agent in active))
            update(stage=message or ('Đang chuẩn bị' if stage == 'orchestrator.routing' else 'Đang tổng hợp'), tasks=list(progress.values()))

        async def finish(_):
            pass

        asyncio.run(execution.execute(args, [], [case], out, observer=observe, after_case=finish,
                                      poi_repository=repository))
        checkpoint = _read(folder / 'result.json', {})
        result = checkpoint.get('result') or {}
        if not result:
            return {'status': 'partial' if any(t['status'] == 'completed' for t in progress.values()) else 'failed',
                    'error': _public_error(checkpoint.get('summary', {}))}
        tasks = [present_task(task, folder / 'tasks' / task['id']) for task in result.get('task_results', [])]
        memory = result.get('_memory')
        if memory:
            for task, record in zip(tasks, memory['records']):
                task['choices'] = [{**p, 'clarification_id':issue['id']}
                                   for issue in record['issues'] for p in issue['candidates']]
        problems = [t for t in tasks if t['status'] in TASK_ERRORS]
        status = 'partial' if problems else 'completed'
        if problems and len(problems) == len(tasks) and all(t['status'] == 'failed' for t in problems):
            status = 'failed'
        return {'status': status, '_memory':memory, 'tasks': tasks, 'answer': result.get('answer') or '',
                'stage': result.get('stage') or 'Hoàn tất',
                **({'error': _public_error({})} if status == 'failed' else {})}
