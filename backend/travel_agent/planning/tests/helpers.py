"""Shared fixtures: an isolated runtime state directory, one knowledge base per process, a fake Gemini."""
from __future__ import annotations

import asyncio
import copy
import json
from tests.poi_fixture import MemoryLabelRepository
from travel_agent.planning.kb.store import Store

_STORE = None


def store():
    global _STORE
    if _STORE is None:
        _STORE = Store(label_repository=MemoryLabelRepository())
    return _STORE


def reset_runtime():
    s = store()
    s.label_repository.clear()
    s.reload_runtime()


class FakeLLM:
    """Answers label / check prompts with a rule: label(item) -> 'D' | 'S' | 'U' | None (None = skip the item).
    evidence(item) gives the quote returned for D. check(item) -> bool for the second pass."""

    def __init__(self, label, evidence=None, check=None, rooms=None, spec=None):
        self.label, self.evidence = label, evidence or (lambda item: item['name'])
        self.check = check or (lambda item: True)
        self.rooms = rooms or (lambda item: None)
        self.spec = spec
        self.calls = []

    async def json(self, system, user, *, purpose='', temperature=0.1):
        self.calls.append(purpose)
        payload = json.loads(user)
        if purpose.startswith('label_new_tag'):
            out = []
            for item in payload['places']:
                rel = self.label(item)
                if rel is None:
                    continue
                x = {'_id': item['_id'], 'relation': rel, 'evidence': self.evidence(item) if rel == 'D' else ''}
                rooms = self.rooms(item)
                if rooms is not None:
                    x['rooms'] = rooms
                out.append(x)
            return {'labels': out}
        if purpose.startswith('check_new_tag'):
            return {'checks': [{'_id': item['_id'], 'agree': bool(self.check(item))} for item in payload['places']]}
        if purpose == 'parse_spec':
            return copy.deepcopy(self.spec(payload) if callable(self.spec) else self.spec)
        raise AssertionError(f'unexpected purpose {purpose}')


def run(coro):
    return asyncio.run(coro)


def make_spec(days, requirements, **core):
    from travel_agent.planning.spec import model
    spec = model.empty_spec()
    spec['core'].update({'days': days, 'start_weekday': 'saturday',
                         'party': {'adults': 2, 'children': [], 'seniors': 0, 'students': 0}, **core})
    spec['requirements'] = [{'kind': 'hard', 'priority': 2, 'source_text': r.pop('source_text', r['id']), **r}
                            for r in copy.deepcopy(requirements)]
    return spec


def grounded(spec):
    from travel_agent.planning.grounding import ground
    return run(ground(spec, store(), None))
