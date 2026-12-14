import time
import uuid

from app.auth import CurrentUser
from app.config import get_settings
from app.errors import ApiError
from app.services.cache import RedisDep

WINDOW_MS = 60_000

# Runs atomically, so parallel requests cannot slip past the limit. Returns 0
# when allowed, otherwise the milliseconds until the oldest request expires.
_SLIDING_WINDOW = """
local now, window, limit = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
if redis.call('ZCARD', KEYS[1]) < limit then
  redis.call('ZADD', KEYS[1], now, ARGV[4])
  redis.call('PEXPIRE', KEYS[1], window)
  return 0
end
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
if not oldest[2] then return window end
return math.max(1, tonumber(oldest[2]) + window - now)
"""


async def limit_uploads(user: CurrentUser, redis: RedisDep) -> None:
    limit = get_settings().rate_limit_per_minute
    retry_ms = await redis.eval(
        _SLIDING_WINDOW,
        1,
        f"ratelimit:meetings:{user.id}",
        int(time.time() * 1000),
        WINDOW_MS,
        limit,
        uuid.uuid4().hex,
    )
    if retry_ms:
        raise ApiError(
            429,
            "rate_limited",
            f"Limit of {limit} uploads per minute reached",
            {"Retry-After": str(-(-int(retry_ms) // 1000))},
        )
