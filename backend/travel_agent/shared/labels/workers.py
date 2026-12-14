"""Gemini workers dedicated to runtime labelling when configured."""

import asyncio
import os

from dotenv import dotenv_values

from travel_agent.paths import env_path


class LabelWorkers:
    def __init__(self, callers):
        self.concurrency = len(callers)
        self.available = asyncio.Queue()
        for caller in callers:
            self.available.put_nowait(caller)

    async def json(self, *args, **kwargs):
        caller = await self.available.get()
        try:
            return await caller.json(*args, **kwargs)
        finally:
            self.available.put_nowait(caller)


def label_workers(fallback, *, env_file=None):
    from travel_agent.planning.llm import Gemini

    path = env_file or env_path()
    settings = {**os.environ, **{k: v for k, v in dotenv_values(path).items() if v is not None}}
    keys = [f'GEMINI_LABEL_API_KEY_{index}' for index in range(1, 6)]
    configured = [name for name in keys if (settings.get(name) or '').strip()]
    if not configured:
        return fallback
    return LabelWorkers([
        Gemini(env_file=path if path.is_file() else None, api_key_variable=name)
        for name in configured
    ])
