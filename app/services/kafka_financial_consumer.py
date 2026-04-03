import json
import logging
import threading
from datetime import datetime
from typing import Optional

from confluent_kafka import Consumer, KafkaError

from app.core.config import settings
from app.services.database_service import insert_financial_price
from app.services.cache_service import clear_instrument_cache

logger = logging.getLogger(__name__)


class FinancialPriceConsumer:
    def __init__(self):
        self.consumer: Optional[Consumer] = None
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.messages_processed = 0
        self.messages_failed = 0

    def _create_consumer(self) -> Consumer:
        conf = {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": settings.kafka_group_id,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": True,
            "auto.commit.interval.ms": 5000,
            "session.timeout.ms": 30000,
        }

        try:
            consumer = Consumer(conf)
            logger.info(
                f"Created Kafka consumer for topic {settings.kafka_topic} "
                f"with group {settings.kafka_group_id}"
            )
            return consumer
        except Exception as exc:
            logger.error(f"Failed to create Kafka consumer: {exc}")
            raise

    def _process_message(self, msg_value: str) -> bool:
        try:
            data = json.loads(msg_value)

            # Validate required fields (accept 'datetime' or 'timestamp')
            required_fields = {"symbol", "open", "high", "low", "close", "volume"}
            if not required_fields.issubset(data.keys()):
                logger.warning(f"Message missing required fields: {data}")
                return False
            if "timestamp" not in data and "datetime" not in data:
                logger.warning(f"Message missing timestamp/datetime field: {data}")
                return False

            # Parse timestamp — try both field names
            ts_raw = data.get("datetime") or data.get("timestamp")
            try:
                timestamp = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
            except (ValueError, TypeError) as exc:
                logger.warning(f"Invalid timestamp format: {ts_raw} - {exc}")
                return False

            stock_name = data.get("stock_name")
            if stock_name is not None:
                stock_name = str(stock_name).strip() or None

            # Insert into database
            insert_financial_price(
                symbol=data["symbol"].upper(),
                datetime_val=timestamp,
                open_price=float(data["open"]),
                high_price=float(data["high"]),
                low_price=float(data["low"]),
                close_price=float(data["close"]),
                volume=int(data["volume"]),
                stock_name=stock_name,
            )

            clear_instrument_cache(data["symbol"].upper())

            logger.debug(
                f"Processed financial price for {data['symbol']} at {data['timestamp']}"
            )
            return True

        except json.JSONDecodeError as exc:
            logger.error(f"Failed to parse JSON message: {exc}")
            return False
        except (ValueError, TypeError) as exc:
            logger.error(f"Invalid data in message: {exc}")
            return False
        except Exception as exc:
            logger.error(f"Unexpected error processing message: {exc}")
            return False

    def _consume_loop(self) -> None:
        if self.consumer is None:
            logger.error("Consumer not initialized")
            return

        try:
            self.consumer.subscribe([settings.kafka_topic])
            logger.info(f"Subscribed to topic: {settings.kafka_topic}")

            while self.running:
                msg = self.consumer.poll(timeout=1.0)

                if msg is None:
                    continue

                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        logger.debug("Reached end of partition")
                    else:
                        error_msg = f"Consumer error: {msg.error()}"
                        logger.error(error_msg)
                        self.last_error = error_msg
                    continue

                # Process message
                msg_value = msg.value().decode("utf-8")
                if self._process_message(msg_value):
                    self.messages_processed += 1
                else:
                    self.messages_failed += 1

        except Exception as exc:
            error_msg = f"Error in consumption loop: {exc}"
            logger.error(error_msg)
            self.last_error = error_msg
        finally:
            if self.consumer:
                self.consumer.close()

    def start(self) -> None:
        if self.running:
            logger.warning("Consumer is already running")
            return

        try:
            self.consumer = self._create_consumer()
            self.running = True
            self.messages_processed = 0
            self.messages_failed = 0
            self.last_error = None

            self.thread = threading.Thread(target=self._consume_loop, daemon=True)
            self.thread.start()
            logger.info("Financial price consumer started")
        except Exception as exc:
            error_msg = f"Failed to start consumer: {exc}"
            logger.error(error_msg)
            self.last_error = error_msg
            self.running = False

    def stop(self) -> None:
        if not self.running:
            logger.warning("Consumer is not running")
            return

        self.running = False

        if self.thread:
            self.thread.join(timeout=5.0)

        logger.info(
            f"Financial price consumer stopped. "
            f"Processed: {self.messages_processed}, Failed: {self.messages_failed}"
        )

    def status(self) -> dict:
        return {
            "running": self.running,
            "messages_processed": self.messages_processed,
            "messages_failed": self.messages_failed,
            "last_error": self.last_error,
        }


# Global consumer instance
financial_price_consumer = FinancialPriceConsumer()

