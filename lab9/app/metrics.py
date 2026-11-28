"""Collects request metrics in memory and publishes them to CloudWatch via PutMetricData."""

import threading
import time
from datetime import UTC, datetime

import boto3

NAMESPACE = "Lab10/App"


class MetricsPublisher:
    def __init__(self, instance_id: str, interval: float = 5.0):
        self.instance_id = instance_id
        self.interval = interval
        self._lock = threading.Lock()
        self._durations: list[float] = []
        self._errors = 0
        self._stop = threading.Event()
        self._client = boto3.client("cloudwatch")

    def record(self, duration_ms: float, status: int) -> None:
        with self._lock:
            self._durations.append(duration_ms)
            if status >= 500:
                self._errors += 1

    def _drain(self) -> tuple[list[float], int]:
        with self._lock:
            durations, errors = self._durations, self._errors
            self._durations, self._errors = [], 0
        return durations, errors

    def flush(self) -> None:
        durations, errors = self._drain()
        if not durations:
            return
        now = datetime.now(UTC)
        data = []
        # one series per instance and one aggregated series (no dimensions) for alarms
        for dims in ([{"Name": "InstanceId", "Value": self.instance_id}], []):
            data += self._points(dims, now, durations, errors)
        try:
            self._client.put_metric_data(Namespace=NAMESPACE, MetricData=data)
        except Exception as exc:  # metrics must never break request handling
            print(f"put_metric_data failed: {exc}", flush=True)

    @staticmethod
    def _points(dims, now, durations, errors) -> list[dict]:
        return [
            {
                "MetricName": "Requests",
                "Dimensions": dims,
                "Timestamp": now,
                "Value": len(durations),
                "Unit": "Count",
            },
            {
                "MetricName": "Errors",
                "Dimensions": dims,
                "Timestamp": now,
                "Value": errors,
                "Unit": "Count",
            },
            {
                "MetricName": "Latency",
                "Dimensions": dims,
                "Timestamp": now,
                "Unit": "Milliseconds",
                "StatisticValues": {
                    "SampleCount": len(durations),
                    "Sum": sum(durations),
                    "Minimum": min(durations),
                    "Maximum": max(durations),
                },
            },
        ]

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.flush()

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.flush()


def now_ms() -> float:
    return time.perf_counter() * 1000
