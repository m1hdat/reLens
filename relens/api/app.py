"""HTTP API for review analysis, search and grounded answers.

uvicorn --factory relens.api.app:create_app --host 127.0.0.1 --port 8000

RELENS_ROOT            project folder with models/ and data/ (default: this repository)
RELENS_API_KEY         when set, /v1 routes need the header X-API-Key
RELENS_ENABLE_CLAUDE   "1" allows generator=claude, which sends review excerpts to the API
"""
import hmac
import os
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field, StringConstraints

from relens.service import Service, Unavailable

Review = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Aspect = Literal["BATTERY", "CAMERA", "DESIGN", "FEATURES", "GENERAL", "PERFORMANCE", "PRICE", "SCREEN", "SER&ACC", "STORAGE"]
Sentiment = Literal["Positive", "Neutral", "Negative"]


class AnalyzeRequest(BaseModel):
    texts: list[Review] = Field(min_length=1, max_length=64)


class AskRequest(BaseModel):
    question: Question
    generator: Literal["extractive", "claude"] = "extractive"


def service_of(request: Request) -> Service:
    return request.app.state.service


def require_key(request: Request, x_api_key: Annotated[str | None, Header()] = None):
    expected = request.app.state.api_key
    if expected and not hmac.compare_digest((x_api_key or "").encode(), expected.encode()):
        raise HTTPException(401, "Missing or wrong X-API-Key.")


Loaded = Annotated[Service, Depends(service_of)]
v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_key)])


# Plain ``def`` routes: scoring is CPU work, so FastAPI runs it in a thread, not on the event loop.
@v1.get("/model")
def model(service: Loaded):
    return service.about()


@v1.post("/analyze")
def analyze(body: AnalyzeRequest, request: Request, service: Loaded):
    results = service.analyze(body.texts)
    for found in results:
        for item in found:
            request.app.state.predictions.labels(item["aspect"], item["sentiment"] or "none").inc()
    return {"model_id": service.manifest["model_id"], "results": [{"aspects": r} for r in results]}


@v1.get("/search")
def search(service: Loaded, q: Annotated[Question, Query()], k: Annotated[int, Query(ge=1, le=50)] = 10,
           aspect: Aspect | None = None, sentiment: Sentiment | None = None):
    return service.search(q, k, [aspect] if aspect else None, sentiment)


@v1.get("/statistics")
def statistics(service: Loaded, aspect: Aspect | None = None):
    return service.statistics([aspect] if aspect else None)


@v1.post("/ask")
def ask_reviews(body: AskRequest, request: Request, service: Loaded):
    result = service.ask(body.question, body.generator)
    state = request.app.state
    state.answers.labels(result["status"], result["generator"] or "none").inc()
    for kind in ["input_tokens", "output_tokens"]:
        state.tokens.labels(kind).inc(result["usage"].get(kind, 0))
    return result


def create_app(service: Service | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = service or Service.load()
        yield

    app = FastAPI(title="reLens", version="1.0.0", lifespan=lifespan)
    app.state.service = service
    app.state.api_key = os.environ.get("RELENS_API_KEY")
    registry = CollectorRegistry()          # per app, so tests do not share counters
    latency = Histogram("relens_request_seconds", "Request duration", ["route", "status"], registry=registry,
                        buckets=[.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 10, 60])
    app.state.predictions = Counter("relens_predictions", "Predicted aspects", ["aspect", "sentiment"], registry=registry)
    app.state.answers = Counter("relens_answers", "Answers by outcome", ["status", "generator"], registry=registry)
    app.state.tokens = Counter("relens_llm_tokens", "Language model tokens", ["kind"], registry=registry)

    @app.middleware("http")
    async def measure(request: Request, call_next):
        started, status = time.perf_counter(), 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            # The route template keeps label values bounded; raw paths would not.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            latency.labels(route, str(status)).observe(time.perf_counter() - started)

    @app.exception_handler(Unavailable)
    async def unavailable(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def ready(request: Request):
        loaded = request.app.state.service
        return {"model": loaded.manifest["model_id"], "search": loaded.index is not None,
                "detail": None if loaded.index else loaded.index_error}

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    app.include_router(v1)
    return app
