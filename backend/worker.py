# Purpose: Read change messages from Redis and write them to the Activity table.
# Depends on: Redis, SQLModel database setup, and the Activity model.
# Called by: the worker service in docker-compose.yml.

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import redis
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from database import engine
from events import publish_event
from models import Activity, Alert, SensorReading, Settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("food-waste-worker")


def save_activity(event: dict) -> None:
    # Store one validated Redis event as an Activity row.
    # Input: a mapping containing username, action, and detail. Return: None.
    # Errors: raises KeyError, TypeError, or database errors for the caller to log.
    with Session(engine) as session:
        row = Activity(
            username=str(event["username"]),
            action=str(event["action"]),
            detail=str(event["detail"]),
        )
        session.add(row)
        session.commit()
    logger.info("Activity row saved: %s - %s", event["action"], event["detail"])


def check_sensor_offline() -> None:
    # Create one offline alert per batch outage and close it when readings resume.
    # Inputs: none; persisted settings define the outage interval. Return: None. Errors: database/Redis errors are raised.
    with Session(engine) as session:
        settings = {row.key: float(row.value) for row in session.exec(select(Settings)).all()}
        offline_minutes = settings.get("offline_interval_minutes", 10)
        readings = session.exec(select(SensorReading).order_by(SensorReading.recorded_at.desc())).all()
        latest_by_batch = {}
        for reading in readings:
            if reading.batch_code not in latest_by_batch:
                latest_by_batch[reading.batch_code] = reading
        now = datetime.now(timezone.utc)
        for batch_code, reading in latest_by_batch.items():
            offline_alert = session.exec(select(Alert).where(Alert.batch_code == batch_code, Alert.detail == "Sensor offline", Alert.acknowledged_at.is_(None))).first()
            reading_time = reading.recorded_at
            if reading_time.tzinfo is None:
                reading_time = reading_time.replace(tzinfo=timezone.utc)
            is_offline = now - reading_time > timedelta(minutes=offline_minutes)
            if is_offline and offline_alert is None:
                session.add(Alert(batch_code=batch_code, detail="Sensor offline"))
                session.commit()
                publish_event("sensor", "SensorOffline", f"{batch_code}: no readings for {offline_minutes:g} minutes.")
            elif not is_offline and offline_alert is not None:
                offline_alert.acknowledged_at = now
                session.add(offline_alert)
                session.commit()
                publish_event("sensor", "SensorRestored", f"{batch_code}: sensor readings resumed.")


def run_worker() -> None:
    # Wait for Redis list messages, persist Activity rows, and check sensor availability.
    # Inputs: none; REDIS_URL selects the Redis connection. Return: never during normal service.
    # Errors: Redis, database, and event errors are logged, and the loop retries after a short delay.
    client = redis.Redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True
    )
    logger.info("Worker waiting for events on food-waste-events")
    while True:
        try:
            message = client.blpop("food-waste-events", timeout=5)
            if message is None:
                check_sensor_offline()
                continue
            event = json.loads(message[1])
            save_activity(event)
        except (redis.RedisError, SQLAlchemyError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            logger.exception("Could not process an activity event; retrying")
            time.sleep(2)


if __name__ == "__main__":
    # Start the worker when Docker runs this module as a script.
    run_worker()
