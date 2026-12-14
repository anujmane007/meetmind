import logging

from celery import Celery
from celery.signals import after_setup_logger

from app.config import get_settings

settings = get_settings()

celery_app = Celery("meetmind", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_ignore_result=True,  # The meeting row is the result.
    task_time_limit=15 * 60,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600, "socket_connect_timeout": 5},
    # Publishing happens during an API request, so give up quickly.
    task_publish_retry_policy={"max_retries": 2, "interval_start": 0, "interval_step": 0.5},
)


@after_setup_logger.connect
def quiet_http_logs(**_: object) -> None:
    # httpx logs full request URLs at INFO, including the Slack webhook secret.
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
