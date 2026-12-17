"""
tests/telemetry_validation_test.py
Deterministic smoke and performance validation test for InfluxWriter telemetry.
Verifies asynchronous, non-blocking ingestion using the canonical 'discrete' schema.
"""

import logging
import time
import unittest

try:
    from influx_writer import InfluxWriter
except ImportError:
    from resilient_pid.telemetry.influx_writer import InfluxWriter

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("TelemetryValidation")


class TestTelemetryValidation(unittest.TestCase):
    """End-to-end integration and smoke test for InfluxWriter telemetry pipeline."""

    def test_run_telemetry_validation(self):
        """Executes a 100-cycle (50 Hz) synthetic control loop validation test against InfluxWriter."""
        logger.info("Starting End-to-End Telemetry Pipeline & Metadata Validation Test")

        writer = InfluxWriter(
            url="http://127.0.0.1:8086",
            token="testbed_secret_token_123",
            org="resilient_pid",
            bucket="wireless_pid_metrics",
            batch_size=20,
            flush_interval_sec=0.2,
            dry_run=True,
        )
        writer.start()

        trial_id: str = "test_validation_trial_20260918_01"
        algorithm: str = "discrete"
        dt: float = 0.02  # 50 Hz execution period
        total_samples: int = 100

        logger.info(
            "Simulating 50 Hz control loop streaming metrics for trial '%s' (%d samples)...",
            trial_id,
            total_samples,
        )

        start_time: float = time.perf_counter()
        pacing_errors: int = 0

        for seq in range(1, total_samples + 1):
            t_cycle_start = time.perf_counter()

            sp: float = 50.0
            pv: float = 48.5 + (seq * 0.03)
            u_t: float = (sp - pv) * 1.5
            err: float = sp - pv
            rtt_ms: float = 1.05 + (seq % 3) * 0.1

            writer.log_control_metrics(
                trial_id=trial_id,
                algorithm=algorithm,
                setpoint=sp,
                process_variable=pv,
                control_signal=u_t,
                error=err,
                rtt_ms=rtt_ms,
                dt_exec_ms=dt * 1000.0,
                is_loss=False,
            )

            elapsed: float = time.perf_counter() - t_cycle_start
            sleep_time: float = max(0.0, dt - elapsed)

            if sleep_time == 0.0 and seq > 1:
                pacing_errors += 1

            time.sleep(sleep_time)

        total_duration: float = time.perf_counter() - start_time
        logger.info(
            "Completed %d control cycles in %.3f s (Expected ~2.00 s)",
            total_samples,
            total_duration,
        )

        time.sleep(0.5)
        writer.stop()

        self.assertLessEqual(
            pacing_errors,
            2,
            f"Pacing errors exceeded threshold: {pacing_errors} loop overruns",
        )
        self.assertLess(
            total_duration,
            3.0,
            f"Total execution time exceeded threshold: {total_duration:.3f} s",
        )


if __name__ == "__main__":
    unittest.main()
