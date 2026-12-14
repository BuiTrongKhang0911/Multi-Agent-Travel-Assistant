"""One MongoDB connection pool for the live backend."""

import os
from functools import lru_cache

from dotenv import dotenv_values
from pymongo import MongoClient

from travel_agent.paths import env_path


@lru_cache(maxsize=1)
def mongo_database():
    settings = {**dotenv_values(env_path()), **os.environ}
    uri = settings.get('MONGO_URI') or f"mongodb://127.0.0.1:{settings.get('MONGO_PORT') or 27017}"
    return MongoClient(uri, serverSelectionTimeoutMS=3000, timeoutMS=15000)['travel_assistant']
