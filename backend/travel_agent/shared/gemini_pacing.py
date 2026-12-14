"""Space request starts across agent threads and event loops within one backend process."""
import asyncio
import threading
import time

_lock = threading.Lock()
_last_request = {}


async def wait_for_key(key):
    while True:
        with _lock:
            now = time.monotonic()
            remaining = 7.0 - (now - _last_request.get(key, -float('inf')))
            if remaining <= 0:
                _last_request[key] = now
                return
        await asyncio.sleep(remaining)
