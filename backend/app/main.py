"""FastAPI entry point for the Android travel assistant."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .api import accounts, chat, route_edits, routes
from .database import create_pool
from .repositories.accounts import AccountError, AccountStore
from .repositories.conversations import ConversationStore
from .repositories.pois import PoiCatalogueUnavailable
from .services.travel import TravelJobs
from .services.travel_runtime import run_job


def create_app(*, engine=None, runner=run_job) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        pool = engine if engine is not None else create_pool()
        try:
            application.state.accounts = AccountStore(pool)
            application.state.conversations = ConversationStore(application.state.accounts)
            jobs = TravelJobs(runner, conversations=application.state.conversations)
            application.state.jobs = jobs
            try:
                yield
            finally:
                await run_in_threadpool(jobs.close)
        finally:
            if engine is None:
                pool.dispose()

    application = FastAPI(title="Dạo Sài Gòn", lifespan=lifespan)
    application.include_router(routes.router)
    application.include_router(route_edits.router)
    application.include_router(chat.router)
    application.include_router(accounts.router)

    @application.middleware("http")
    async def private_response(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @application.exception_handler(AccountError)
    async def account_error(_request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": exc.message})

    @application.exception_handler(PoiCatalogueUnavailable)
    async def poi_catalogue_error(_request, exc):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @application.get("/health")
    def health():
        return {"status": "ok"}

    return application


app = create_app()
