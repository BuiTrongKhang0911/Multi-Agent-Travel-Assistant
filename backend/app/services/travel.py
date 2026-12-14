"""Owner-scoped, bounded, in-process travel jobs for a single API worker."""
from __future__ import annotations

import copy
import json
import logging
import math
from sqlalchemy.exc import SQLAlchemyError
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from ..repositories.accounts import AccountError
from .travel_runtime import run_job
from .poi_payload import mobile_poi
from travel_agent.poi_identity import canonical_poi_id
from travel_agent.orchestrator.context.state import history as build_history
from travel_agent.orchestrator.context.manager import ContextManager

LOG = logging.getLogger(__name__)
ACTIVE = {'queued', 'running'}
MAX_QUERY = 8000
MAX_JOBS = 128
MAX_WAITING = 12
RETENTION_SECONDS = 24 * 3600

def _history(previous):
    # Keep conversational context bounded and local to the selected job's owner.
    days = []
    choices = []
    for task in previous['tasks']:
        choices.extend({'_id': mobile_poi(p)['_id'], 'name': p['name'], 'address': p.get('address')} for p in task.get('choices', []))
        if task.get('plan'):
            days.extend({'day': d['day'], 'visits': [e.get('name') for e in d['events']]}
                        for d in task['plan']['days'])
    return {'question': previous['query'], 'answer': previous['answer'][:2300],
            'tasks': [t.get('request', '')[:650] for t in previous['tasks']], 'days': days, 'choices': choices[:20]}


def coordinates(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Vị trí không hợp lệ.')
    point = {}
    for key, limit in (('latitude', 90), ('longitude', 180)):
        number = value.get(key)
        if type(number) not in (int, float) or not math.isfinite(number) or abs(number) > limit:
            raise ValueError('Vị trí không hợp lệ.')
        point[key] = number
    return point


class TravelJobs:
    def __init__(self, runner=run_job, conversations=None):
        self.runner = runner
        self.conversations = conversations
        if conversations is not None:
            conversations.interrupt_pending()
        # The Planning stack has process-level route caches. Serialize requests,
        # while its built-in orchestrator still executes independent tasks concurrently.
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='travel')
        self.lock = threading.RLock()
        self.jobs = {}
        self.owners = {}
        self.expiry = {}
        self.histories = {}
        self.parents = {}

    def _remove(self, job_id):
        del self.jobs[job_id], self.owners[job_id], self.expiry[job_id], self.histories[job_id]
        del self.parents[job_id]

    def _expire(self):
        now = time.monotonic()
        for job_id, expires in list(self.expiry.items()):
            if expires <= now:
                self._remove(job_id)

    def get(self, owner, job_id):
        with self.lock:
            self._expire()
            live = self.jobs.get(job_id) if self.owners.get(job_id) == owner else None
            if live is not None and not live.get('conversation_id'):
                return copy.deepcopy(live)
            if self.conversations is not None and owner.startswith('user:'):
                stored = self.conversations.find_turn(owner[5:], job_id)
                if stored is not None:
                    if live is not None and stored['status'] in ACTIVE:
                        if live['status'] not in ACTIVE:
                            self.conversations.finish_turn(live)
                        return copy.deepcopy(live)
                    return stored
            raise KeyError(job_id)

    def save_conversation(self, owner, job_id):
        with self.lock:
            last = self.get(owner, job_id)
            if last['status'] in ACTIVE:
                raise AccountError(409, 'Hãy đợi trợ lý trả lời xong rồi lưu cuộc chat.')
            if last.get('conversation_id'):
                return self.conversations.read(owner[5:], last['conversation_id'])
            turns = [last]
            while previous_id := self.parents.get(turns[-1]['id']):
                try:
                    turns.append(self.get(owner, previous_id))
                except KeyError:
                    break
            conversation = self.conversations.save(owner[5:], turns[::-1])
            for turn in conversation['turns']:
                if self.owners.get(turn['id']) == owner:
                    self.jobs[turn['id']]['conversation_id'] = conversation['id']
            return conversation

    def submit(self, owner, query, *, parent_id=None, selected_place_id=None, clarification_id=None, location=None,
               conversation_id=None):
        if not isinstance(owner, str) or not owner:
            raise ValueError('Phiên truy cập không hợp lệ.')
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY:
            raise ValueError('Câu hỏi cần từ 1 đến 8.000 ký tự.')
        query = query.strip()
        context = {}
        if (point := coordinates(location)) is not None:
            context['current_location'] = point
        router_context = {}
        with self.lock:
            self._expire()
            history, turns = [], []
            previous = self.get(owner, parent_id) if parent_id and not conversation_id else None
            conversation_id = conversation_id or (previous or {}).get('conversation_id')
            if conversation_id:
                if self.conversations is None or not owner.startswith('user:'):
                    raise AccountError(401, 'Đăng nhập để mở cuộc chat đã lưu.')
                turns = self.conversations.context_turns(owner[5:], conversation_id)
                if not turns or turns[-1]['id'] != parent_id or turns[-1]['status'] in ACTIVE:
                    raise AccountError(409, 'Cuộc chat đã có lượt mới. Hãy mở lại từ Lịch sử chat để hỏi tiếp.')
                history = [turn['query'] for turn in turns[-4:]]
                previous = next((turn for turn in reversed(turns) if turn['status'] != 'failed'), turns[-1])
            elif previous is not None:
                if previous['status'] in ACTIVE:
                    raise ValueError('Hãy đợi yêu cầu trước hoàn tất.')
                cursor = parent_id
                while cursor and self.owners.get(cursor)==owner:
                    turns.append(self.jobs[cursor])
                    cursor = self.parents.get(cursor)
                turns.reverse()
                history = [*self.histories[parent_id], previous['query']][-4:]
            memory = build_history(turns)
            if clarification_id and not selected_place_id:
                raise ValueError('Cần chọn một địa điểm.')
            if previous is not None and self.runner is not run_job:
                earlier = _history(previous)
                earlier['user_turns'] = history
                router_context['previous_turn'] = json.dumps(earlier, ensure_ascii=False)[:8000]
            if selected_place_id:
                manager = ContextManager(memory)
                selected = manager.selection(canonical_poi_id(selected_place_id), clarification_id).tasks[0]
                memory['selected_issue'] = selected.clarification_id
                available = manager.pending[selected.clarification_id]['candidates']
                chosen = next((p for p in available if mobile_poi(p).get('_id') == canonical_poi_id(selected_place_id)), None)
                if not chosen:
                    raise ValueError('Địa điểm này không thuộc những lựa chọn của lượt trước.')
                context['selected_place_name'] = chosen['name'][:300]
                context['selected_place_id'] = mobile_poi(chosen)['_id']
                # Legacy callers only. Production uses the selected issue and scoped ID.
                # Put the resolved branch first so long histories cannot truncate it.
                selection = 'Địa điểm người dùng đã chọn: ' + json.dumps(
                    {'_id': mobile_poi(chosen)['_id'], 'name': chosen['name'], 'address': chosen.get('address')}, ensure_ascii=False)
                if router_context:
                    router_context['previous_turn'] = (selection + '\n' + router_context['previous_turn'])[:8000]

            active = [key for key, job in self.jobs.items() if job['status'] in ACTIVE]
            if len(active) >= MAX_WAITING or sum(self.owners[key] == owner for key in active) >= 2:
                raise RuntimeError('Đang có nhiều yêu cầu. Vui lòng thử lại sau.')
            if len(self.jobs) >= MAX_JOBS:
                self._remove(min(self.expiry, key=self.expiry.get))
            job_id = uuid4().hex
            job = {'id': job_id, 'query': query, 'status': 'queued', 'stage': 'Đang chờ',
                   'tasks': [], 'answer': '', 'error': None}
            if conversation_id:
                job['conversation_id'] = conversation_id
                self.conversations.start_turn(owner[5:], conversation_id, parent_id, job)
            self.jobs[job_id], self.owners[job_id] = job, owner
            self.parents[job_id] = parent_id
            self.histories[job_id], self.expiry[job_id] = history, float('inf')
            case = {'query': query, 'case_id': job_id, 'context': context, 'router_context': router_context, 'memory':memory}
            self.pool.submit(self._run, job_id, case)
            return copy.deepcopy(job)

    def _run(self, job_id, case):
        def update(**values):
            with self.lock:
                self.jobs[job_id].update(copy.deepcopy(values))
        update(status='running', stage='Đang hiểu yêu cầu')
        try:
            result = self.runner(case, update)
        except Exception as error:
            # Keep user text, private data, provider keys and response bodies out of logs.
            LOG.warning('Travel job ended with %s', type(error).__name__)
            message = ('Máy chủ thiếu thư viện chạy pipeline.' if isinstance(error, ImportError)
                       else 'Máy chủ chưa hoàn tất yêu cầu. Bạn có thể thử lại.')
            with self.lock:
                completed = any(t.get('status') == 'completed' for t in self.jobs[job_id]['tasks'])
            result = {'status': 'partial' if completed else 'failed', 'error': message}
        with self.lock:
            job = self.jobs[job_id]
            job.update(stage='Hoàn tất')
            job.update(result)
            # Keep earlier unanswered choices reachable after an unrelated follow-up.
            if memory := job.get('_memory'):
                prior = case['memory']
                rows = {**prior['records'], **{r['id']:r for r in memory['records']}}
                manager = ContextManager({**prior,'records':rows,'closed':prior['closed']+memory['closed']})
                job['pending_choices'] = [
                    dict(target=c['target'],id=c['id'], choices=[{**p,'clarification_id':c['id']}
                        for p in c['candidates']])
                    for c in manager.pending.values() if c['task'] in prior['records'] and c['candidates']
                ]
            self.expiry[job_id] = time.monotonic() + RETENTION_SECONDS
            if job.get('conversation_id'):
                try:
                    self.conversations.finish_turn(job)
                except SQLAlchemyError as error:
                    LOG.warning('Could not persist a chat turn: %s', type(error).__name__)

    def close(self):
        self.pool.shutdown(wait=True)
