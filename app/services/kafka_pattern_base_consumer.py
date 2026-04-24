import json
import logging
import threading
from typing import Optional

from confluent_kafka import Consumer, KafkaError

from app.core.config import settings
from app.services.cache_service import clear_instrument_cache
from app.services.database_service import insert_detected_patterns_from_kafka_payload

logger = logging.getLogger(__name__)


class BasePatternConsumer:
    def __init__(self, topic: str, group_id: str, pattern_type: str):
        self.topic = topic
        self.group_id = group_id
        self.pattern_type = pattern_type
        self.consumer: Optional[Consumer] = None
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.messages_processed = 0
        self.messages_failed = 0

    def _create_consumer(self) -> Consumer:
        conf = {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": self.group_id,
            "auto.offset.reset": settings.kafka_auto_offset_reset,
            "enable.auto.commit": True,
            "auto.commit.interval.ms": 5000,
            "session.timeout.ms": 30000,
        }
        return Consumer(conf)

    def _process_message(self, msg_value: str) -> bool:
        try:
            payload = json.loads(msg_value)
            if not isinstance(payload, dict):
                logger.warning("[%s] Expected JSON object payload", self.pattern_type)
                return False

            # Default category/type from consumer if producer does not send it.
            payload.setdefault("pattern_type", self.pattern_type)
            inserted = insert_detected_patterns_from_kafka_payload(payload)
            if inserted <= 0:
                return False

            symbol = str(payload.get("stock_ticker") or payload.get("instrument") or "").strip().upper()
            if symbol:
                clear_instrument_cache(symbol)
            return True
        except json.JSONDecodeError as exc:
            logger.error(
                "[%s] Failed to parse JSON payload_preview=%s error=%s",
                self.pattern_type,
                msg_value[:500] if msg_value else "<empty>",
                exc,
            )
            return False
        except Exception as exc:
            logger.exception("[%s] Unexpected error processing message: %s", self.pattern_type, exc)
            return False

    def _consume_loop(self) -> None:
        if self.consumer is None:
            logger.error("[%s] Consumer not initialized", self.pattern_type)
            return

        try:
            self.consumer.subscribe([self.topic])
            logger.info("[%s] Subscribed to topic=%s", self.pattern_type, self.topic)

            while self.running:
                msg = self.consumer.poll(timeout=1.0)
                if msg is None:
                    continue

                if msg.error():
                    if msg.error().code() != KafkaError._PARTITION_EOF:
                        error_msg = f"Consumer error: {msg.error()}"
                        logger.error("[%s] %s", self.pattern_type, error_msg)
                        self.last_error = error_msg
                    continue

                raw_value = msg.value()
                if raw_value is None:
                    self.messages_failed += 1
                    continue

                try:
                    msg_value = raw_value.decode("utf-8")
                except UnicodeDecodeError as exc:
                    logger.error("[%s] utf-8 decode error=%s", self.pattern_type, exc)
                    self.messages_failed += 1
                    continue

                if self._process_message(msg_value):
                    self.messages_processed += 1
                else:
                    self.messages_failed += 1
        except Exception as exc:
            error_msg = f"Error in consumption loop: {exc}"
            logger.exception("[%s] %s", self.pattern_type, error_msg)
            self.last_error = error_msg
        finally:
            if self.consumer:
                self.consumer.close()

    def start(self) -> None:
        if self.running:
            return

        try:
            self.consumer = self._create_consumer()
            self.running = True
            self.messages_processed = 0
            self.messages_failed = 0
            self.last_error = None

            self.thread = threading.Thread(target=self._consume_loop, daemon=True)
            self.thread.start()
            logger.info("[%s] Consumer started", self.pattern_type)
        except Exception as exc:
            self.last_error = f"Failed to start consumer: {exc}"
            self.running = False
            logger.exception("[%s] %s", self.pattern_type, self.last_error)

    def stop(self) -> None:
        if not self.running:
            return

        self.running = False
        if self.thread:
            self.thread.join(timeout=5.0)

        logger.info(
            "[%s] Consumer stopped processed=%s failed=%s",
            self.pattern_type,
            self.messages_processed,
            self.messages_failed,
        )

    def status(self) -> dict:
        return {
            "pattern_type": self.pattern_type,
            "topic": self.topic,
            "group_id": self.group_id,
            "running": self.running,
            "messages_processed": self.messages_processed,
            "messages_failed": self.messages_failed,
            "last_error": self.last_error,
        }

