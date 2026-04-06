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

        logger.info("Initialized FinancialPriceConsumer")

    def _message_metadata(self, msg) -> str:
        try:
            topic = msg.topic() if msg is not None else None
            partition = msg.partition() if msg is not None else None
            offset = msg.offset() if msg is not None else None
            key = msg.key() if msg is not None else None
            if isinstance(key, bytes):
                key = key.decode("utf-8", errors="replace")
            elif key is not None:
                key = str(key)
            return f"topic={topic}, partition={partition}, offset={offset}, key={key}"
        except Exception:
            return "topic=<unknown>, partition=<unknown>, offset=<unknown>, key=<unknown>"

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
            logger.info(
                "Creating Kafka consumer with bootstrap_servers=%s, group_id=%s, topic=%s",
                settings.kafka_bootstrap_servers,
                settings.kafka_group_id,
                settings.kafka_topic,
            )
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
            logger.debug(
                "Starting message payload processing; payload_size=%s",
                len(msg_value) if msg_value is not None else 0,
            )
            data = json.loads(msg_value)
            logger.debug("Decoded JSON payload keys=%s", sorted(data.keys()))

            if "timestamp" not in data and "datetime" in data:
                data["timestamp"] = data["datetime"]
            logger.debug(
                "Mapped datetime field to timestamp; symbol=%s, timestamp=%s",
                data.get("symbol"),
                data.get("timestamp"),
            )

            # Validate required fields (accept 'datetime' or 'timestamp')
            required_fields = {"symbol", "open", "high", "low", "close", "volume"}
            if not required_fields.issubset(data.keys()):
                missing_fields = sorted(required_fields.difference(data.keys()))
                logger.warning(
                    "Message missing required fields=%s; available_keys=%s",
                    missing_fields,
                    sorted(data.keys()),
                )
                return False
            if "timestamp" not in data and "datetime" not in data:
                logger.warning(f"Message missing timestamp/datetime field: {data}")
                return False

            # Parse timestamp — try both field names
            try:
                timestamp = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
            except (ValueError, KeyError) as exc:
                logger.warning(
                    "Invalid timestamp format for symbol=%s timestamp=%s error=%s",
                    data.get("symbol"),
                    data.get("timestamp"),
                    exc,
                )
                return False

            stock_name = data.get("stock_name")
            if stock_name is not None:
                stock_name = str(stock_name).strip() or None

            stock_exchange = data.get("stock_exchange")
            if stock_exchange is not None:
                stock_exchange = str(stock_exchange).strip() or None

            logger.debug(
                "Validated message fields for symbol=%s at timestamp=%s; stock_name_present=%s stock_exchange_present=%s",
                data["symbol"],
                timestamp.isoformat(),
                stock_name is not None,
                stock_exchange is not None,
            )

            # Insert into database
            logger.debug(
                "Writing financial price to database for symbol=%s, open=%s, high=%s, low=%s, close=%s, volume=%s",
                data["symbol"],
                data["open"],
                data["high"],
                data["low"],
                data["close"],
                data["volume"],
            )
            insert_financial_price(
                symbol=data["symbol"].upper(),
                datetime_val=timestamp,
                open_price=float(data["open"]),
                high_price=float(data["high"]),
                low_price=float(data["low"]),
                close_price=float(data["close"]),
                volume=int(data["volume"]),
                stock_name=stock_name,
                stock_exchange=stock_exchange,
            )

            clear_instrument_cache(data["symbol"].upper())

            logger.debug(
                "Processed financial price for symbol=%s at timestamp=%s",
                data["symbol"],
                data["timestamp"],
            )
            return True

        except json.JSONDecodeError as exc:
            logger.error(
                "Failed to parse JSON message; payload_preview=%s error=%s",
                msg_value[:500] if msg_value else "<empty>",
                exc,
            )
            return False
        except (ValueError, TypeError) as exc:
            logger.error("Invalid data in message; error=%s", exc)
            return False
        except Exception as exc:
            logger.exception("Unexpected error processing message: %s", exc)
            return False

    def _consume_loop(self) -> None:
        if self.consumer is None:
            logger.error("Consumer not initialized")
            return

        try:
            logger.info(
                "Starting consumer loop on topic=%s with group_id=%s",
                settings.kafka_topic,
                settings.kafka_group_id,
            )
            self.consumer.subscribe([settings.kafka_topic])
            logger.info(f"Subscribed to topic: {settings.kafka_topic}")

            while self.running:
                msg = self.consumer.poll(timeout=1.0)

                if msg is None:
                    logger.debug("Kafka poll returned no message")
                    continue

                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        logger.debug(
                            "Reached end of partition; %s",
                            self._message_metadata(msg),
                        )
                    else:
                        error_msg = f"Consumer error: {msg.error()}"
                        logger.error("%s; %s", error_msg, self._message_metadata(msg))
                        self.last_error = error_msg
                    continue

                # Process message
                logger.debug("Received Kafka message; %s", self._message_metadata(msg))

                raw_value = msg.value()
                if raw_value is None:
                    logger.warning(
                        "Kafka message has empty value; %s",
                        self._message_metadata(msg),
                    )
                    self.messages_failed += 1
                    continue

                try:
                    msg_value = raw_value.decode("utf-8")
                except UnicodeDecodeError as exc:
                    logger.error(
                        "Failed to decode Kafka message as utf-8; %s error=%s",
                        self._message_metadata(msg),
                        exc,
                    )
                    self.messages_failed += 1
                    continue

                if self._process_message(msg_value):
                    self.messages_processed += 1
                    logger.info(
                        "Successfully processed Kafka message; %s processed=%s failed=%s",
                        self._message_metadata(msg),
                        self.messages_processed,
                        self.messages_failed,
                    )
                else:
                    self.messages_failed += 1
                    logger.warning(
                        "Failed to process Kafka message; %s processed=%s failed=%s",
                        self._message_metadata(msg),
                        self.messages_processed,
                        self.messages_failed,
                    )

                total = self.messages_processed + self.messages_failed
                if total and total % 100 == 0:
                    logger.info(
                        "Consumer progress checkpoint: total=%s processed=%s failed=%s last_error=%s",
                        total,
                        self.messages_processed,
                        self.messages_failed,
                        self.last_error,
                    )

        except Exception as exc:
            error_msg = f"Error in consumption loop: {exc}"
            logger.exception(error_msg)
            self.last_error = error_msg
        finally:
            logger.info(
                "Exiting consumer loop; processed=%s failed=%s last_error=%s",
                self.messages_processed,
                self.messages_failed,
                self.last_error,
            )
            if self.consumer:
                logger.info("Closing Kafka consumer")
                self.consumer.close()

    def start(self) -> None:
        if self.running:
            logger.warning("Consumer is already running")
            return

        try:
            logger.info(
                "Starting FinancialPriceConsumer for topic=%s group_id=%s",
                settings.kafka_topic,
                settings.kafka_group_id,
            )
            self.consumer = self._create_consumer()
            self.running = True
            self.messages_processed = 0
            self.messages_failed = 0
            self.last_error = None

            self.thread = threading.Thread(target=self._consume_loop, daemon=True)
            self.thread.start()
            logger.info(
                "Financial price consumer started; thread_name=%s alive=%s",
                self.thread.name,
                self.thread.is_alive(),
            )
        except Exception as exc:
            error_msg = f"Failed to start consumer: {exc}"
            logger.exception(error_msg)
            self.last_error = error_msg
            self.running = False

    def stop(self) -> None:
        if not self.running:
            logger.warning("Consumer is not running")
            return

        logger.info(
            "Stopping FinancialPriceConsumer; processed=%s failed=%s last_error=%s",
            self.messages_processed,
            self.messages_failed,
            self.last_error,
        )
        self.running = False

        if self.thread:
            logger.info("Waiting for consumer thread to stop; thread_name=%s", self.thread.name)
            self.thread.join(timeout=5.0)
            logger.info(
                "Consumer thread join completed; thread_name=%s alive=%s",
                self.thread.name,
                self.thread.is_alive(),
            )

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

