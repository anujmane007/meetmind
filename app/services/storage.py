import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

import mutagen
from fastapi import UploadFile

from app.config import get_settings
from app.errors import ApiError
from app.services.webm import webm_duration

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".webm", ".flac"}
CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class StoredAudio:
    path: Path
    sha256: str
    duration_seconds: float


async def save_upload(file: UploadFile) -> StoredAudio:
    """Validate and store an upload. Nothing is left on disk if it is rejected."""
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(e.lstrip(".") for e in ALLOWED_EXTENSIONS))
        raise ApiError(415, "unsupported_file_type", f"Audio must be one of: {allowed}")

    # The client's filename is never used as a path.
    path = get_settings().upload_dir / f"{uuid.uuid4()}{extension}"
    try:
        sha256 = await _write(file, path)
        duration = await asyncio.to_thread(read_duration, path)
        _check_duration(duration)
    except BaseException:
        await delete_audio(path)
        raise
    return StoredAudio(path=path, sha256=sha256, duration_seconds=duration)


async def _write(file: UploadFile, path: Path) -> str:
    max_bytes = get_settings().max_upload_bytes
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    with path.open("wb") as target:
        while chunk := await file.read(CHUNK_BYTES):
            written += len(chunk)
            if written > max_bytes:
                raise file_too_large()
            digest.update(chunk)
            await asyncio.to_thread(target.write, chunk)
    return digest.hexdigest()


def file_too_large() -> ApiError:
    limit = get_settings().max_upload_mb
    return ApiError(413, "file_too_large", f"The file is larger than {limit} MB")


def read_duration(path: Path) -> float | None:
    if path.suffix == ".webm":
        return webm_duration(path)
    try:
        audio = mutagen.File(path)
    except mutagen.MutagenError:
        return None
    return getattr(audio.info, "length", None) if audio is not None else None


def _check_duration(duration: float | None) -> None:
    if not duration:
        raise ApiError(422, "invalid_audio", "The file is empty or is not readable audio")
    limit = get_settings().max_audio_minutes
    if duration > limit * 60:
        raise ApiError(422, "audio_too_long", f"Audio must be at most {limit} minutes long")


async def delete_audio(path: str | Path) -> None:
    try:
        await asyncio.to_thread(Path(path).unlink, missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete %s: %s", path, exc)
