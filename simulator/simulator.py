# Purpose: Post example compost sensor readings to the backend like an ESP32 would.
# Depends on: Python standard-library JSON, time, urllib, random, and logging modules.
# Called by: the simulator service in docker-compose.yml.

import json
import logging
import os
import random
import time
from datetime import datetime, timezone
import urllib.error
import urllib.request

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("food-waste-simulator")


def post_reading(endpoint: str, device_key: str, batch_code: str, temperature: float, moisture: float) -> None:
    # Send one JSON sensor reading to the authenticated API endpoint.
    # Inputs: endpoint URL, device key, batch code, temperature, and moisture. Return: None.
    # Errors: raises urllib.error.URLError when the server cannot accept the request.
    body = json.dumps(
        {
            "batch_code": batch_code,
            "temperature_c": temperature,
            "moisture_pct": moisture,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "X-Device-Key": device_key},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read()
        logger.info("Reading posted for %s (HTTP %s)", batch_code, response.status)


def run_simulator() -> None:
    # Post changing sample measurements at a configurable interval.
    # Inputs: SENSOR_ENDPOINT, DEVICE_KEY, and SIMULATOR_INTERVAL_SECONDS environment variables.
    # Return: never during normal service. Errors from a single post are logged and retried.
    endpoint = os.getenv("SENSOR_ENDPOINT", "http://localhost:8000/api/sensor/readings")
    device_key = os.getenv("DEVICE_KEY", "local-device-key")
    interval = int(os.getenv("SIMULATOR_INTERVAL_SECONDS", "30"))
    temperature = 42.0
    moisture = 45.0
    logger.info("Sending demo readings to %s", endpoint)
    while True:
        temperature += random.uniform(-1.5, 1.5)
        moisture += random.uniform(-1.0, 1.0)
        temperature = max(10.0, min(65.0, temperature))
        moisture = max(30.0, min(60.0, moisture))
        try:
            post_reading(endpoint, device_key, "COMPOST-001", temperature, moisture)
        except (urllib.error.URLError, TimeoutError, ValueError):
            logger.exception("Could not post a reading; will try again")
        time.sleep(interval)


if __name__ == "__main__":
    # Start the simulator when Docker runs this file as a script.
    run_simulator()
