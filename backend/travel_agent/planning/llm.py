"""Minimal Gemini JSON client with retries and a call log. LLM is used only for language tasks:
parsing the request, grounding new labels, validating new labels and writing the narrative."""
from __future__ import annotations

from travel_agent.shared.gemini_pacing import wait_for_key

import asyncio
import json
import os
import re
import time
from pathlib import Path

import httpx

from travel_agent.planning import config


def _env(env_file=None):
    values = {}
    path = Path(env_file) if env_file is not None else config.PROJECT / '.env'
    if env_file is None and not path.exists():
        path = config.ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    if env_file is not None:
        return {**os.environ, **values}
    return {**values, **os.environ}


class LLMError(RuntimeError):
    pass


class Gemini:
    def __init__(self, model=None, *, timeout=120, cooldown=7.0, env_file=None, api_key_variable=None,
                 retry_backoff=True):
        env = _env(env_file)
        if api_key_variable:
            self.key = env.get(api_key_variable, '').strip()
            if not self.key:
                raise LLMError(f'Configure {api_key_variable}')
        else:
            self.key = (env.get('GEMINI_API_KEY_PLANNING')
                        or env.get('GEMINI_API_KEY_ORCHESTRATOR')
                        or env.get('GEMINI_API_KEY')
                        or env.get('GOOGLE_API_KEY') or '').strip()
        if not self.key:
            raise LLMError('Configure GEMINI_API_KEY_PLANNING or a shared Gemini key in the environment or .env')
        self.model = (model or env.get('PLANNINGV2_MODEL') or config.LLM_MODEL).removeprefix('models/')
        self.timeout, self.cooldown = timeout, cooldown
        self.retry_backoff = retry_backoff
        self.calls, self.seconds, self.log = 0, 0.0, []
        self._lock = asyncio.Lock()

    async def json(self, system, user, *, purpose='', temperature=0.1):
        """Return parsed JSON (dict or list). Retries transport errors, 429 and 5xx."""
        async with self._lock:
            started = time.monotonic()
            last = None
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                for attempt in range(5):
                    await wait_for_key(self.key)
                    self.calls += 1
                    try:
                        r = await client.post(
                            f'https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent',
                            headers={'x-goog-api-key': self.key},
                            json={'systemInstruction': {'parts': [{'text': system}]},
                                  'contents': [{'role': 'user', 'parts': [{'text': user}]}],
                                  'generationConfig': {'responseMimeType': 'application/json',
                                                       'temperature': temperature}})
                    except httpx.TransportError as exc:
                        last = f'transport {type(exc).__name__}'
                        if attempt < 4 and self.retry_backoff:
                            await asyncio.sleep(max(self.cooldown, 2 * (attempt + 1)))
                        continue
                    if r.status_code == 429 or r.status_code >= 500:
                        last = f'HTTP {r.status_code}'
                        if attempt < 4 and self.retry_backoff:
                            await asyncio.sleep(max(self.cooldown, min(60, 5 * 2 ** attempt)))
                        continue
                    if r.status_code != 200:
                        raise LLMError(f'Gemini HTTP {r.status_code}')
                    parts = ((r.json().get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
                    text = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
                    self.seconds += time.monotonic() - started
                    self.log.append({'purpose': purpose, 'attempts': attempt + 1,
                                     'seconds': round(time.monotonic() - started, 2)})
                    if self.cooldown:
                        await asyncio.sleep(self.cooldown)
                    return parse_json(text)
            raise LLMError(f'Gemini failed after retries ({last})')


class LLMFormatError(LLMError):
    """The API answered, but the text is not valid JSON (the caller may ask the model to repair it)."""

    def __init__(self, message, text=''):
        super().__init__(message)
        self.text = text


def parse_json(text):
    text = (text or '').strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as first:
        m = re.search(r'(\{.*\}|\[.*\])', text, re.S)
        if not m:
            raise LLMFormatError(f'LLM returned no JSON ({first.msg} at char {first.pos})', text) from None
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError as exc:
            raise LLMFormatError(f'invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}', text) from None
