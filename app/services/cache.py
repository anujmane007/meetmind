import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, TypeVar

from fastapi import Depends
from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

TTL_SECONDS = 7 * 24 * 3600

_redis: Redis | None = None


def make_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url, decode_responses=True)


def get_redis() -> Redis:
    """API-wide client. The worker makes its own, one per event loop."""
    global _redis
    if _redis is None:
        _redis = make_redis()
    return _redis


RedisDep = Annotated[Redis, Depends(get_redis)]


def cache_key(node: str, content: str, model: str) -> str:
    return f"{node}:{hashlib.sha256((content + model).encode()).hexdigest()}"


async def cached(
    redis: Redis,
    node: str,
    content: str,
    model: str,
    schema: type[T],
    produce: Callable[[], Awaitable[T]],
) -> T:
    """Return the cached result for this exact input, or produce and store it.

    The cache only saves money, so a Redis outage degrades to calling Gemini.
    """
    key = cache_key(node, content, model)
    try:
        raw = await redis.get(key)
        if raw is not None:
            result = schema.model_validate_json(raw)
            logger.info("gemini_cache result=hit node=%s", node)
            return result
    except (RedisError, ValidationError) as exc:
        logger.warning("Cache read failed for %s: %s", key, exc)

    logger.info("gemini_cache result=miss node=%s", node)
    result = await produce()
    try:
        await redis.set(key, result.model_dump_json(), ex=TTL_SECONDS)
    except RedisError as exc:
        logger.warning("Cache write failed for %s: %s", key, exc)
    return result
