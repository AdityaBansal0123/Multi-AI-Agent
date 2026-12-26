import json
from hashlib import sha256

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.common.logger import CACHE
from app.core.guardrails import RunError, check_output


def cache_key(request_json: str, corpus_version: str, model_endpoint: str) -> str:
    # Bump the version when changing prompts, review rules or retrieval behavior.
    key = json.dumps([request_json, corpus_version, model_endpoint])
    return "agent:v1:" + sha256(key.encode()).hexdigest()


async def read_answer(redis: Redis, key: str) -> dict | None:
    try:
        data = await redis.get(key)
        if data is None:
            CACHE.labels("miss").inc()
            return None
        result = json.loads(data)
        if not isinstance(result["response"], str) or not isinstance(
            result["sources"], list
        ):
            raise TypeError
        check_output(result["response"])
        CACHE.labels("hit").inc()
        return {
            "response": result["response"],
            "sources": result["sources"],
            "stages": [],
            "revised": False,
        }
    except (RedisError, ValueError, TypeError, KeyError, RunError):
        CACHE.labels("error").inc()
        return None


async def store_answer(redis: Redis, key: str, result: dict, ttl: int):
    try:
        await redis.set(
            key,
            json.dumps({"response": result["response"], "sources": result["sources"]}),
            ex=ttl,
        )
    except RedisError:
        CACHE.labels("error").inc()
