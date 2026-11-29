# Purpose: Publish small change events to the Redis list for the activity worker.
# Depends on: json, os, and the redis Python package.
# Called by: main.py after a database change has committed.

import json
import os

import redis


def publish_event(username: str, action: str, detail: str) -> None:
    # Append one activity event to the Redis list for the worker to process.
    # Inputs: acting username, action name, and a short detail string. Return: None.
    # Errors: Redis connection or encoding errors are raised to the route caller.
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    event = {"username": username, "action": action, "detail": detail}
    client.rpush("food-waste-events", json.dumps(event))
