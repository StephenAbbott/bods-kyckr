"""Read saved Kyckr BO profiles (``BOProfile_v2``) from disk."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

PAYLOAD_TYPE = "BOProfile_v2"


def is_bo_profile(data: Any) -> bool:
    """Whether ``data`` is a BO profile, judged by its ``_payloadType``."""
    return isinstance(data, dict) and data.get("_payloadType") == PAYLOAD_TYPE


def _unwrap(data: Any) -> dict:
    """Return the profile, accepting a ``{"data": profile}`` wrapper too.

    The download endpoint returns the profile itself; a caller that saved the
    whole HTTP envelope gets the same result.
    """
    if is_bo_profile(data):
        return data
    if isinstance(data, dict) and is_bo_profile(data.get("data")):
        return data["data"]
    raise ValueError(
        "Not a Kyckr BO profile: expected _payloadType "
        f"{PAYLOAD_TYPE!r}, got {data.get('_payloadType') if isinstance(data, dict) else type(data).__name__!r}"
    )


def read_bo_profiles(filepath: Path | str) -> Iterator[dict]:
    """Yield BO profiles from a JSON file.

    Supports a single profile, an array of profiles, and a ``.jsonl`` file
    with one profile per line.
    """
    filepath = Path(filepath)

    if filepath.suffix == ".jsonl":
        with open(filepath, encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    yield _unwrap(json.loads(line))
                except (json.JSONDecodeError, ValueError) as e:
                    logger.warning("Skipping line %d: %s", line_num, e)
        return

    with open(filepath, encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        for item in data:
            yield _unwrap(item)
    else:
        yield _unwrap(data)
