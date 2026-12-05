"""Background job dispatch.

- With CODEFORGE_REDIS_URL set, jobs are sent to Celery workers (production).
- Without it, jobs run in a small in-process thread pool (local development).
- With CODEFORGE_JOBS_INLINE=1, jobs run synchronously (tests), so results are deterministic.
"""

import logging
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from app.common.config import get_settings

logger = logging.getLogger("codeforge.jobs")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="codeforge-job")

# name -> callable(int) ; populated by app.workers.registry
JOB_REGISTRY: dict[str, Callable[[int], None]] = {}


def register(name: str) -> Callable[[Callable[[int], None]], Callable[[int], None]]:
    def decorator(fn: Callable[[int], None]) -> Callable[[int], None]:
        JOB_REGISTRY[name] = fn
        return fn

    return decorator


def _safe_run(name: str, object_id: int) -> None:
    try:
        JOB_REGISTRY[name](object_id)
    except Exception:  # noqa: BLE001 - job functions record their own failure state; log anything else
        logger.exception("job %s(%s) crashed", name, object_id)


def dispatch(name: str, object_id: int) -> str:
    """Schedule job ``name`` for ``object_id``. Returns the execution mode used."""
    if name not in JOB_REGISTRY:
        raise KeyError(f"Unknown job {name}")
    if os.environ.get("CODEFORGE_JOBS_INLINE") == "1":
        _safe_run(name, object_id)
        return "inline"
    if get_settings().redis_url:
        from app.workers.celery_app import celery_app

        celery_app.send_task("codeforge.run_job", args=[name, object_id])
        return "celery"
    _pool.submit(_safe_run, name, object_id)
    return "thread"
