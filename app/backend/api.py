import asyncio
import hmac
from collections import deque
from contextlib import asynccontextmanager
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from app.common.logger import RUNS, log_run, stage, telemetry
from app.config.settings import MODELS, Settings
from app.core.ai_agent import run_agents
from app.core.cache import cache_key, read_answer, store_answer
from app.core.gateway import Gateway
from app.core.guardrails import RunError, check_input
from app.core.retrieval import KnowledgeBase

Message = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: Message


class RequestState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_name: str = MODELS[0]
    system_prompt: str = Field("", max_length=1000)
    messages: list[Message] = Field(min_length=1, max_length=5)
    history: list[Turn] = Field(default_factory=list, max_length=6)
    allow_search: bool = False
    use_knowledge: bool = False

    def cacheable(self) -> bool:
        return (
            self.use_knowledge
            and not self.history
            and not self.allow_search
            and len(self.messages) == 1
        )


def error(status: int, detail: str, run_id: str = ""):
    return JSONResponse({"detail": detail, "run_id": run_id}, status_code=status)


def create_app(settings: Settings):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.knowledge = None
        if settings.knowledge_dir:
            app.state.knowledge = await asyncio.to_thread(
                KnowledgeBase, settings.knowledge_dir, settings.model_cache
            )
        provider = telemetry(settings.otel_exporter_otlp_traces_endpoint)
        app.state.tracer = provider.get_tracer("multi-ai-agent")
        app.state.active = 0
        app.state.starts = deque()
        redis_url = settings.redis_url.get_secret_value()
        app.state.redis = (
            Redis.from_url(
                redis_url,
                socket_timeout=0.5,
                socket_connect_timeout=0.5,
                retry=Retry(NoBackoff(), 0),
            )
            if redis_url
            else None
        )
        try:
            async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
                app.state.client = client
                yield
        finally:
            if app.state.redis:
                await app.state.redis.aclose()
            provider.shutdown()

    app = FastAPI(
        title="Multi AI Agent",
        lifespan=lifespan,
        docs_url="/docs" if settings.environment == "local" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.environment == "local" else None,
    )

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.url.path in ("/healthz", "/readyz"):
            return await call_next(request)
        token = settings.api_token.get_secret_value()
        supplied = request.headers.get("authorization", "")
        if token and not hmac.compare_digest(
            supplied.encode(), f"Bearer {token}".encode()
        ):
            return error(401, "Valid bearer token required.")
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 6 or int(length) > 65536:
                return error(413, "Provide a request body of at most 64 KiB.")
            if (
                request.headers.get("content-type", "").split(";")[0].strip()
                != "application/json"
            ):
                return error(415, "Send application/json.")
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error(422, "Invalid request. Check message lengths, roles and options.")

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    @app.get("/readyz")
    async def ready():
        if not settings.groq_api_key.get_secret_value().strip():
            return error(503, "Groq credentials missing.")
        return {"status": "ready"}

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/capabilities")
    async def capabilities():
        return {
            "models": MODELS,
            "knowledge": bool(app.state.knowledge),
            "search": bool(settings.tavily_api_key.get_secret_value()),
        }

    @app.post("/chat")
    async def chat(request: RequestState):
        if request.model_name not in MODELS:
            return error(400, "Invalid model name.")
        if not settings.groq_api_key.get_secret_value().strip():
            return error(503, "Groq credentials missing.")
        if request.use_knowledge and not app.state.knowledge:
            return error(400, "Knowledge base is unavailable.")
        if request.allow_search and not settings.tavily_api_key.get_secret_value():
            return error(400, "Web search is unavailable.")
        if (
            sum(map(len, request.messages))
            + sum(len(t.content) for t in request.history)
            > 12000
        ):
            return error(422, "Message context exceeds 12000 characters.")
        now = monotonic()
        starts = app.state.starts
        while starts and starts[0] <= now - 60:
            starts.popleft()
        if (
            len(starts) >= settings.requests_per_minute
            or app.state.active >= settings.max_concurrent_runs
        ):
            return error(429, "Server busy. Retry later.")
        starts.append(now)
        app.state.active += 1
        run_id = uuid4().hex
        gateway = Gateway(
            settings, app.state.client, app.state.tracer, request.model_name
        )
        outcome = "internal"
        try:
            with stage(app.state.tracer, "chat") as span:
                span.set_attribute("run_id", run_id)
                span.set_attribute("model", request.model_name)
                async with asyncio.timeout(settings.run_timeout_seconds):
                    for text in [
                        *request.messages,
                        request.system_prompt,
                        *(turn.content for turn in request.history),
                    ]:
                        check_input(text)
                    key = None
                    redis = app.state.redis
                    if redis and request.cacheable():
                        key = cache_key(
                            request.model_dump_json(),
                            app.state.knowledge.version,
                            settings.groq_base_url,
                        )
                        cached = await read_answer(redis, key)
                        if cached:
                            outcome = "cache_hit"
                            span.set_attribute("cache_hit", True)
                            return {
                                **cached,
                                "run_id": run_id,
                                "tokens": 0,
                                "cache_hit": True,
                            }
                    result = await run_agents(
                        gateway,
                        request.messages,
                        request.system_prompt,
                        request.allow_search,
                        app.state.knowledge if request.use_knowledge else None,
                        [turn.model_dump() for turn in request.history],
                    )
                    if key:
                        await store_answer(
                            redis, key, result, settings.cache_ttl_seconds
                        )
            outcome = "ok"
            return {
                **result,
                "run_id": run_id,
                "tokens": gateway.tokens,
                "cache_hit": False,
            }
        except RunError as exc:
            outcome = exc.args[0]
            return error(exc.status, exc.detail, run_id)
        except TimeoutError:
            outcome = "timeout"
            return error(504, "Request timed out.", run_id)
        except Exception:  # noqa: BLE001 - keep provider errors and user data out of responses
            return error(500, "Unable to complete this request.", run_id)
        finally:
            app.state.active -= 1
            RUNS.labels(outcome).inc()
            log_run(run_id, outcome, monotonic() - now, gateway.tokens)

    return app


app = create_app(Settings())
