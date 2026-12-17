#!/usr/bin/env python3
"""
src/resilient_pid/telemetry/influx_writer.py
Thread-safe, non-blocking asynchronous telemetry writer for InfluxDB v2.
Buffers control loop metrics in memory and flushes line-protocol batches
on a background worker thread to isolate database I/O from 20 Hz loop deadlines.
"""

import logging
import os
import queue
import threading
import time
from typing import Any

from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import ASYNCHRONOUS

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("InfluxTelemetry")


class InfluxWriter:
    """A high-frequency, thread-safe, non-blocking telemetry writer for InfluxDB v2."""

    def __init__(
        self,
        url: str = os.getenv("INFLUXDB_URL", "http://127.0.0.1:8086"),
        token: str = os.getenv("INFLUXDB_TOKEN", "testbed_secret_token_123"),
        org: str = os.getenv("INFLUXDB_ORG", "resilient_pid"),
        bucket: str = os.getenv("INFLUXDB_BUCKET", "wireless_pid_metrics"),
        batch_size: int = 100,
        flush_interval_sec: float = 0.5,
        max_queue_size: int = 10000,
        dry_run: bool = False,
    ):
        self.url = url
        self.token = token
        self.org = org
        self.bucket = bucket
        self.batch_size = batch_size
        self.flush_interval_sec = flush_interval_sec
        self.dry_run = dry_run

        self.environment: str = os.getenv("DCS_ENV", "hardware_rpi").lower()

        self._queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max_queue_size)
        self._active: bool = False
        self._worker_thread: threading.Thread | None = None
        self._client: InfluxDBClient | None = None
        self._write_api: Any | None = None

        if not self.dry_run:
            self._connect_client()
        else:
            logger.info("InfluxWriter initialized in DRY-RUN mode.")

    def _connect_client(self) -> None:
        """Establish connection with InfluxDB client."""
        try:
            self._client = InfluxDBClient(
                url=self.url,
                token=self.token,
                org=self.org,
                timeout=1000,
            )
            # Asynchronous write mode ensures worker loops never stall the pipeline
            self._write_api = self._client.write_api(write_options=ASYNCHRONOUS)
            logger.info(
                "Connected to InfluxDB at %s (Org: %s, Bucket: %s, Env: %s)",
                self.url,
                self.org,
                self.bucket,
                self.environment,
            )
        except Exception as e:
            logger.error("Failed to connect to InfluxDB at %s: %s", self.url, e)
            self.dry_run = True

    def start(self) -> None:
        """Start the background consumer worker thread."""
        if self._active:
            return
        self._active = True
        self._worker_thread = threading.Thread(
            target=self._worker_loop, name="InfluxWriterWorker", daemon=True
        )
        self._worker_thread.start()

    def stop(self) -> None:
        """Stop the background worker thread and flush remaining points."""
        if not self._active:
            return
        self._active = False
        if self._worker_thread:
            self._worker_thread.join(timeout=3.0)

        if self._client:
            try:
                self._client.close()
            except Exception as e:
                logger.error("Error closing InfluxDB client: %s", e)

    def log_control_metrics(
        self,
        trial_id: str,
        algorithm: str,
        setpoint: float,
        process_variable: float,
        control_signal: float,
        error: float,
        rtt_ms: float | None = None,
        dt_exec_ms: float | None = None,
        is_loss: bool = False,
        raw_distance_cm: float | None = None,
        height_cm: float | None = None,
        fan_tach_rpm: float | None = None,
        tach_valid: bool = False,
    ) -> None:
        """Push a control telemetry data point to the background queue."""
        now_ns = time.time_ns()
        metric_data: dict[str, Any] = {
            "measurement": "control_telemetry",
            "tags": {
                "trial_id": trial_id,
                "algorithm": algorithm,
                "environment": self.environment,
            },
            "fields": {
                "setpoint": float(setpoint),
                "process_variable": float(process_variable),
                "control_signal": float(control_signal),
                "error": float(error),
                "is_loss": 1.0 if is_loss else 0.0,
                "tach_valid": 1.0 if tach_valid else 0.0,
            },
            "timestamp": now_ns,
        }

        if rtt_ms is not None:
            metric_data["fields"]["rtt_ms"] = float(rtt_ms)
        if dt_exec_ms is not None:
            metric_data["fields"]["dt_exec_ms"] = float(dt_exec_ms)
        if raw_distance_cm is not None:
            metric_data["fields"]["raw_distance_cm"] = float(raw_distance_cm)
        if height_cm is not None:
            metric_data["fields"]["height_cm"] = float(height_cm)
        if fan_tach_rpm is not None and tach_valid:
            metric_data["fields"]["fan_tach_rpm"] = float(fan_tach_rpm)

        try:
            self._queue.put_nowait(metric_data)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(metric_data)
            except queue.Empty:
                pass

    def _worker_loop(self) -> None:
        """Background thread worker loop that processes and writes metrics."""
        buffered_points: list[Point] = []
        last_flush_time = time.time()

        while self._active or not self._queue.empty():
            try:
                metric_data = self._queue.get(timeout=0.1)
                point = Point(metric_data["measurement"])
                for k, v in metric_data["tags"].items():
                    point.tag(k, v)
                for k, v in metric_data["fields"].items():
                    point.field(k, v)
                point.time(metric_data["timestamp"], WritePrecision.NS)

                buffered_points.append(point)
                self._queue.task_done()
            except queue.Empty:
                pass

            current_time = time.time()
            if buffered_points and (
                len(buffered_points) >= self.batch_size
                or (current_time - last_flush_time) >= self.flush_interval_sec
                or not self._active
            ):
                self._flush_batch(buffered_points)
                buffered_points.clear()
                last_flush_time = current_time

    def _flush_batch(self, points: list[Point]) -> None:
        if self.dry_run:
            return
        if self._write_api is None:
            return
        try:
            self._write_api.write(bucket=self.bucket, org=self.org, record=points)
        except Exception as e:
            logger.error("Error writing batch to InfluxDB: %s", e)
