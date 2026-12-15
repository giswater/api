"""
Copyright © 2026 by BGEO. All rights reserved.
The program is free software: you can redistribute it and/or modify it under the terms of the GNU
General Public License as published by the Free Software Foundation, either version 3 of the License,
or (at your option) any later version.
"""

from __future__ import annotations

import logging

from app.core.config import global_settings
from app.jobs.exceptions import UnknownJobTypeError
from app.jobs.registry import get_job_class

logger = logging.getLogger(__name__)


def parse_max_running_seconds(raw: str | None) -> dict[str, int]:
    """Parse ``job_type:seconds`` pairs. A bad pair is skipped."""
    parsed: dict[str, int] = {}
    for part in (raw or "").split(","):
        piece = part.strip()
        if not piece:
            continue
        name, sep, seconds = piece.partition(":")
        name = name.strip()
        if not sep or not name:
            logger.warning("ignoring job time limit %r", piece)
            continue
        try:
            parsed[name] = int(seconds.strip())
        except ValueError:
            logger.warning("ignoring job time limit %r", piece)
    return parsed


def stale_after_seconds_for(
    job_type: str,
    *,
    tenant_stale_after_seconds: int | None = None,
    tenant_max_running_seconds: str | None = None,
) -> int | None:
    """Return max running seconds before reconcile fails the job, or ``None`` to skip.

    A tenant list entry wins. Otherwise the job class limit wins. Otherwise the
    tenant default ceiling, then the process ``JOBS_STALE_AFTER_SECONDS``.
    ``0`` or less disables that ceiling.
    """
    overrides = parse_max_running_seconds(tenant_max_running_seconds)
    if job_type in overrides:
        return None if overrides[job_type] <= 0 else overrides[job_type]
    try:
        limit = getattr(get_job_class(job_type), "max_running_seconds", None)
    except UnknownJobTypeError:
        limit = None
    if limit is None:
        if tenant_stale_after_seconds is not None:
            return None if tenant_stale_after_seconds <= 0 else tenant_stale_after_seconds
        return global_settings.jobs_stale_after_seconds
    if limit <= 0:
        return None
    return limit
