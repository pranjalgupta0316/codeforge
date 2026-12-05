"""Celery application for background jobs (used when CODEFORGE_REDIS_URL is set).

Run a worker with:  celery -A app.workers.celery_app:celery_app worker --loglevel=info --concurrency=2
"""

from celery import Celery

from app.common.config import get_settings

settings = get_settings()
celery_app = Celery("codeforge", broker=settings.redis_url, backend=None)
celery_app.conf.update(
    task_acks_late=True,  # a crashed worker's job is redelivered
    worker_prefetch_multiplier=1,
    task_time_limit=30 * 60,
    task_soft_time_limit=25 * 60,
    broker_connection_retry_on_startup=True,
)


@celery_app.task(name="codeforge.run_job")
def run_job(name: str, object_id: int) -> None:
    from app.common.jobs import JOB_REGISTRY
    from app.workers import registry  # noqa: F401 - populates JOB_REGISTRY

    JOB_REGISTRY[name](object_id)


@celery_app.task(name="codeforge.ping")
def ping() -> str:
    return "pong"
