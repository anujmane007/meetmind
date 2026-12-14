"""Duration of WebM audio, which mutagen cannot read.

Browser recordings usually leave the header duration empty, so the last block
timestamp is used as well. Only element headers are read, never the audio data.
"""

import struct
from pathlib import Path
from typing import BinaryIO

_SEGMENT, _INFO, _CLUSTER, _BLOCK_GROUP = 0x18538067, 0x1549A966, 0x1F43B675, 0xA0
_CONTAINERS = {_SEGMENT, _INFO, _CLUSTER, _BLOCK_GROUP}
_EBML_HEADER = 0x1A45DFA3
_TIMESTAMP_SCALE, _DURATION, _CLUSTER_TIME = 0x2AD7B1, 0x4489, 0xE7
_SIMPLE_BLOCK, _BLOCK = 0xA3, 0xA1


def _read_vint(f: BinaryIO, keep_marker: bool) -> tuple[int, bool] | None:
    """Return (value, is_unknown_size), or None at the end of the file."""
    first = f.read(1)
    if not first:
        return None
    length = 9 - first[0].bit_length()
    if length > 8:
        raise ValueError("invalid EBML integer")
    rest = f.read(length - 1)
    if len(rest) < length - 1:
        return None
    value = int.from_bytes(first + rest, "big")
    payload = value & ((1 << (7 * length)) - 1)
    unknown = payload == (1 << (7 * length)) - 1
    return (value if keep_marker else payload), unknown


def webm_duration(path: Path) -> float | None:
    """Return the duration in seconds, or None if the file is not valid WebM."""
    scale, header_duration, cluster_time, last_time = 1_000_000, 0.0, 0, 0
    file_size = path.stat().st_size
    try:
        with path.open("rb") as f:
            if f.read(4) != _EBML_HEADER.to_bytes(4, "big"):
                return None
            f.seek(0)
            while (element := _read_vint(f, keep_marker=True)) is not None:
                size_field = _read_vint(f, keep_marker=False)
                if size_field is None:
                    break
                element_id, (size, unknown) = element[0], size_field
                if element_id in _CONTAINERS:
                    continue  # Walk straight into the children.
                if unknown:
                    raise ValueError("unknown size on a non-container element")
                end = f.tell() + size
                if element_id == _TIMESTAMP_SCALE:
                    scale = int.from_bytes(f.read(min(size, 8)), "big")
                elif element_id == _DURATION and size in (4, 8):
                    header_duration = struct.unpack(">f" if size == 4 else ">d", f.read(size))[0]
                elif element_id == _CLUSTER_TIME:
                    cluster_time = int.from_bytes(f.read(min(size, 8)), "big")
                elif element_id in (_SIMPLE_BLOCK, _BLOCK):
                    _read_vint(f, keep_marker=False)  # track number
                    offset = f.read(2)
                    if len(offset) == 2:
                        relative = int.from_bytes(offset, "big", signed=True)
                        last_time = max(last_time, cluster_time + relative)
                if end > file_size:
                    break  # Truncated recording: use what was read so far.
                f.seek(end)
    except (ValueError, struct.error):
        return None
    ticks = max(header_duration, last_time)
    return ticks * scale / 1e9 if ticks > 0 else None
