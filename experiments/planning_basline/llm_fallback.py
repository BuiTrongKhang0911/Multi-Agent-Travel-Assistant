"""Gemini client for the baselines: one primary model, one fallback, and a rule for each kind of failure.

    call the primary model
      error that may pass (503 and other 5xx, network)   -> call the fallback model
      the fallback fails too                             -> wait `pause` seconds, then the primary again
      429 = the daily quota of that model is used up     -> that model is not called any more in this process;
                                                            only the other one is used
      429 for both models                                -> QuotaExhausted: the run stops (nothing is saved for
                                                            the case in progress; run again with --resume)
      any other HTTP error (bad key, bad request)        -> LLMError at once

A 429 that names a per-minute limit is a rate limit, not the end of the quota: it is treated like a 503 and waits
`rate_wait` seconds. Retries stop after `rounds` rounds and raise LLMError('... (HTTP <last code>)'), which
compare.py retries on the next --resume like any 429 or 503.
"""
from __future__ import annotations

import asyncio
import time
from collections import Counter

import httpx

from travel_agent.planning.llm import LLMError, _env, parse_json


class QuotaExhausted(RuntimeError):
    """Both models answered 429: the daily quota is used up."""


class FallbackGemini:
    def __init__(self, primary, fallback, *, env_file, api_key_variable, timeout=120, cooldown=5.0, rounds=4, pause=5.0, rate_wait=20.0):
        self.key = _env(env_file).get(api_key_variable, '').strip()
        if not self.key:
            raise LLMError(f'Configure {api_key_variable}')
        self.attempts = []
        self.models = [m.removeprefix('models/') for m in (primary, fallback) if m]
        self.models = list(dict.fromkeys(self.models))
        if not self.models:
            raise LLMError('A primary model is required')
        self.timeout, self.cooldown, self.rounds, self.pause, self.rate_wait = timeout, cooldown, rounds, pause, rate_wait
        self.calls, self.seconds, self.log = 0, 0.0, []
        self.calls_by_model, self.answered, self.exhausted = Counter(), Counter(), set()
        self._lock = asyncio.Lock()
        self._sleep = asyncio.sleep

    @property
    def model(self):
        """Models that actually answered, for the report."""
        return '+'.join(m for m in self.models if self.answered[m]) or self.models[0]

    async def _post(self, model, system, user, temperature):
        """(HTTP status, JSON body or None, response text). Status 0 stands for a network failure."""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                r = await client.post(
                    f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
                    headers={'x-goog-api-key': self.key},
                    json={'systemInstruction': {'parts': [{'text': system}]},
                          'contents': [{'role': 'user', 'parts': [{'text': user}]}],
                          'generationConfig': {'responseMimeType': 'application/json', 'temperature': temperature}})
            except httpx.TransportError:
                return 0, None, 'network'
        try:
            body = r.json()
        except ValueError:
            body = None
        return r.status_code, body, r.text

    @staticmethod
    def per_minute(text):
        t = (text or '').lower().replace('-', '')
        return 'perminute' in t.replace(' ', '').replace('_', '') and 'perday' not in t.replace(' ', '').replace('_', '')

    async def json(self, system, user, *, purpose='', temperature=0.1):
        async with self._lock:
            started, last = time.monotonic(), 'network'
            for round_ in range(self.rounds):
                live = [m for m in self.models if m not in self.exhausted]
                if not live:
                    raise QuotaExhausted(f'429 from {" and ".join(self.models)}: daily quota used up')
                for model in live:
                    self.calls += 1
                    self.calls_by_model[model] += 1
                    status, body, text = await self._post(model, system, user, temperature)
                    self.attempts.append(dict(model=model, status=status, purpose=purpose))
                    if status == 200:
                        parts = (((body or {}).get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
                        answer = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
                        self.answered[model] += 1
                        self.seconds += time.monotonic() - started
                        self.log.append({'purpose': purpose, 'model': model, 'round': round_ + 1,
                                         'seconds': round(time.monotonic() - started, 2)})
                        await self._sleep(self.cooldown)
                        return parse_json(answer)
                    if status == 429 and not self.per_minute(text):
                        self.exhausted.add(model)
                        if all(m in self.exhausted for m in self.models):
                            raise QuotaExhausted(f'429 from {" and ".join(self.models)}: daily quota used up')
                        last = 'HTTP 429'
                        continue
                    if status in (0, 429) or status >= 500:
                        last = 'network' if status == 0 else f'HTTP {status}'
                        if status == 429:
                            await self._sleep(self.rate_wait)          # per-minute limit: let the minute pass
                        continue
                    raise LLMError(f'Gemini HTTP {status}')
                if round_ < self.rounds - 1:
                    await self._sleep(self.pause)
            raise LLMError(f'Gemini failed after retries ({last})')
