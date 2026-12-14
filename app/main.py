import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.auth import SessionDep
from app.config import get_settings
from app.errors import ApiError
from app.routers import action_items, auth, meetings
from app.services.cache import RedisDep
from app.services.storage import file_too_large

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)
settings = get_settings()
if len(settings.jwt_secret.encode()) < 32:
    logger.warning("JWT_SECRET is shorter than 32 bytes; set a long random value")

MULTIPART_OVERHEAD = 1024 * 1024

app = FastAPI(title="MeetMind", description="Meeting recordings to action items")


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers)


@app.middleware("http")
async def reject_oversized_requests(request: Request, call_next):
    # Refuse before the multipart parser spools the body to disk. storage.py
    # still enforces the exact limit on the file itself.
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > settings.max_upload_bytes + MULTIPART_OVERHEAD:
        # Discard the body first. Replying early resets the connection, and the
        # client would see a network failure instead of this error.
        async for _ in request.stream():
            pass
        error = file_too_large()
        return error_response(error.status_code, error.code, error.message)
    return await call_next(request)


# Added last so CORS headers are also present on responses from the check above.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(ApiError)
async def handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.headers)


@app.exception_handler(HTTPException)
async def handle_http_error(_: Request, exc: HTTPException) -> JSONResponse:
    code = HTTPStatus(exc.status_code).name.lower()
    return error_response(exc.status_code, code, str(exc.detail), exc.headers)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    details = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}"
        for error in exc.errors()
    )
    return error_response(422, "validation_error", details)


@app.exception_handler(RedisError)
async def handle_redis_error(_: Request, exc: RedisError) -> JSONResponse:
    logger.error("Redis unavailable: %s", exc)
    return error_response(503, "service_unavailable", "A required service is unavailable")


@app.exception_handler(Exception)
async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    # The server logs the traceback after this response is sent.
    return error_response(500, "internal_error", "Something went wrong")


app.include_router(auth.router)
app.include_router(meetings.router)
app.include_router(action_items.router)


@app.get("/health", tags=["health"])
async def health(session: SessionDep, redis: RedisDep) -> JSONResponse:
    checks = {"api": "ok", "database": "ok", "redis": "ok"}
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        logger.error("Database health check failed: %s", exc)
        checks["database"] = "unavailable"
    try:
        await redis.ping()
    except (RedisError, OSError) as exc:
        logger.error("Redis health check failed: %s", exc)
        checks["redis"] = "unavailable"
    healthy = all(value == "ok" for value in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", **checks}, 200 if healthy else 503
    )
