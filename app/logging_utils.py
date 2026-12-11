import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from app.config import settings


def setup_logger() -> logging.Logger:
    os.makedirs(os.path.dirname(settings.log_file_path), exist_ok=True)
    logger = logging.getLogger("kuber.journey")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        file_handler = logging.FileHandler(settings.log_file_path)
        stream_handler = logging.StreamHandler()
        logger.addHandler(file_handler)
        logger.addHandler(stream_handler)
    return logger


journey_logger = setup_logger()


def log_event(
    user_id: str,
    event_type: str,
    correlation_id: str,
    payload: dict[str, Any],
) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_id": user_id,
        "correlation_id": correlation_id,
        "event_type": event_type,
        "payload": payload,
    }
    journey_logger.info(json.dumps(record, default=str))