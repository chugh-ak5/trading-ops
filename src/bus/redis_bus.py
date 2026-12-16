import json
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Any
import redis
import structlog

from src.core.models import Tick, Order, Fill

logger = structlog.get_logger()

class EventBus:
    def __init__(self, redis_host: str = "localhost", redis_port: int = 6379):
        self.client = redis.Redis(host=redis_host, port=redis_port, decode_responses=True)

    def publish_tick(self, tick: Tick):
        stream_name = "ticks"
        data = tick.model_dump_json()
        self.client.xadd(stream_name, {"payload": data})
        logger.debug("Published tick to Redis", symbol=tick.symbol)

    def subscribe_to_ticks(self, consumer_group: str, consumer_name: str):
        stream_name = "ticks"
        try:
            self.client.xgroup_create(stream_name, consumer_group, id="0", mkstream=True)
        except redis.exceptions.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise e
        
        while True:
            messages = self.client.xreadgroup(consumer_group, consumer_name, {stream_name: ">"}, block=1000)
            for stream, msgs in messages:
                for msg_id, data in msgs:
                    tick = Tick.model_validate_json(data["payload"])
                    self.client.xack(stream_name, consumer_group, msg_id)
                    yield tick
