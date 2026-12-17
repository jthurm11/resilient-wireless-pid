#!/usr/bin/env python3
"""
scripts/test/run_sweeps.py
Automated network impairment parameter sweep orchestrator.
Coordinates kernel-level tc/netem shaping, C2 REST state transitions,
and synchronized InfluxDB telemetry extraction across Stages 1-3.
"""

import argparse
import atexit
import logging
import os
import signal
import sys
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import requests
from influxdb_client import InfluxDBClient

# Programmatic TrafficControl wrapper resolution
try:
    from resilient_pid.emulation.traffic_control import TrafficControlWrapper
except ImportError:
    try:
        from traffic_control import TrafficControlWrapper
    except ImportError:
        TrafficControlWrapper = None

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("SweepOrchestrator")


@dataclass(frozen=True)
class TrialConfig:
    """Deterministic configuration structure for an isolated parameter sweep trial."""

    trial_id: str
    algorithm: str
    setpoint: float
    delay_ms: float = 0.0
    jitter_ms: float = 0.0
    delay_correlation_pct: float = 0.0
    loss_pct: float = 0.0
    loss_correlation_pct: float = 0.0
    distribution: str = "normal"
    duration_sec: float = 30.0
    export_filename: str = ""


class SweepOrchestrator:
    """Coordinates empirical impairment sweeps across C2, TrafficControl, and InfluxDB."""

    def __init__(
        self,
        interface: str,
        c2_url: str = "http://127.0.0.1:5050",
        influx_url: str = os.getenv("INFLUXDB_URL", "http://127.0.0.1:8086"),
        influx_token: str = os.getenv("INFLUXDB_TOKEN", "testbed_secret_token_123"),
        influx_org: str = os.getenv("INFLUXDB_ORG", "resilient_pid"),
        influx_bucket: str = os.getenv("INFLUXDB_BUCKET", "wireless_pid_metrics"),
        data_export_dir: str = "/opt/resilient-wireless-pid/data_exports",
    ):
        self.interface = interface
        self.c2_url = c2_url.rstrip("/")
        self.influx_url = influx_url
        self.influx_token = influx_token
        self.influx_org = influx_org
        self.influx_bucket = influx_bucket
        self.data_export_dir = data_export_dir

        if TrafficControlWrapper is not None:
            self.tc = TrafficControlWrapper(interface=self.interface)
        else:
            logger.warning("TrafficControlWrapper unavailable; executing unshaped.")
            self.tc = None

        os.makedirs(self.data_export_dir, exist_ok=True)
        self.influx_client = InfluxDBClient(
            url=self.influx_url,
            token=self.influx_token,
            org=self.influx_org,
            timeout=30_000,
        )

    def set_c2_state(self, algorithm: str, setpoint: float, trial_id: str) -> bool:
        """Dispatch active control law, setpoint, and trial ID to C2 REST API."""
        endpoint = f"{self.c2_url}/api/control"
        payload = {
            "is_running": True,
            "algorithm": algorithm,
            "setpoint": float(setpoint),
            "trial_id": trial_id,
        }
        try:
            resp = requests.post(endpoint, json=payload, timeout=3.0)
            return resp.status_code == 200
        except requests.RequestException as e:
            logger.error("C2 POST /api/control request failed: %s", e)
            return False

    def stop_c2_actuation(self) -> None:
        """Signals C2 REST API to halt and commands SP=0.0 to actively de-energize the fan driver."""
        try:
            requests.post(
                f"{self.c2_url}/api/control",
                json={
                    "is_running": False,
                    "algorithm": "discrete",
                    "setpoint": 0.0,
                    "trial_id": "idle",
                },
                timeout=2.0,
            )
        except requests.RequestException:
            pass

        try:
            requests.post(f"{self.c2_url}/api/stop", timeout=3.0)
            logger.info("Plant blower safely de-energized (PWM zeroed).")
        except requests.RequestException:
            pass

    def cleanup(self) -> None:
        """Failsafe routine to unshape kernel egress and de-energize actuators."""
        self.stop_c2_actuation()
        if self.tc is not None:
            self.tc.clear_rules()

    def wait_for_settled_state(
        self, target_sp: float = 60.0, max_wait_sec: float = 25.0
    ) -> None:
        """Ensures plant has settled at target_sp prior to applying impairment injections."""
        query_api = self.influx_client.query_api()
        t0 = time.perf_counter()
        pv_buf: list[float] = []

        while (time.perf_counter() - t0) < max_wait_sec:
            flux_query = f"""
            from(bucket: "{self.influx_bucket}")
              |> range(start: -2s)
              |> filter(fn: (r) => r["_measurement"] == "control_telemetry")
              |> filter(fn: (r) => r["_field"] == "process_variable")
              |> last()
            """
            try:
                tables = query_api.query(flux_query)
                if tables and len(tables[0].records) > 0:
                    val = float(tables[0].records[0].get_value())
                    pv_buf.append(val)
                    if len(pv_buf) > 15:
                        pv_buf.pop(0)

                    if len(pv_buf) == 15:
                        mean_pv = sum(pv_buf) / 15.0
                        variance = sum((x - mean_pv) ** 2 for x in pv_buf) / 15.0
                        if abs(mean_pv - target_sp) <= 4.5 and variance < 3.5:
                            return
            except Exception:
                pass
            time.sleep(0.2)

    def export_trial_csv(self, trial_id: str, filename: str) -> None:
        """Extract synchronized trial time-series from InfluxDB and save as standardized CSV."""
        query_api = self.influx_client.query_api()
        flux_query = f"""
        from(bucket: "{self.influx_bucket}")
          |> range(start: -30m)
          |> filter(fn: (r) => r["_measurement"] == "control_telemetry")
          |> filter(fn: (r) => r["trial_id"] == "{trial_id}")
          |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> sort(columns: ["_time"])
        """
        try:
            df = query_api.query_data_frame(flux_query)
            if isinstance(df, list):
                df = pd.concat(df, ignore_index=True) if df else pd.DataFrame()

            target_path = os.path.join(self.data_export_dir, filename)
            if not df.empty:
                if "algorithm" in df.columns:
                    df["algorithm"] = df["algorithm"].replace({"baseline": "discrete"})

                # Populate calibrated acrylic column geometry and zero cross-traffic metadata
                df["tube_type"] = "acrylic"
                df["tube_length_cm"] = 45.085
                df["tube_inner_dia_mm"] = 51.0
                df["adversary_rate_kbps"] = 0

                canonical_cols = [
                    "_time",
                    "trial_id",
                    "algorithm",
                    "adversary_rate_kbps",
                    "tube_type",
                    "tube_length_cm",
                    "tube_inner_dia_mm",
                    "setpoint",
                    "process_variable",
                    "control_signal",
                    "error",
                    "raw_distance_cm",
                    "height_cm",
                    "fan_tach_rpm",
                    "tach_valid",
                    "rtt_ms",
                    "dt_exec_ms",
                    "is_loss",
                ]
                for col in canonical_cols:
                    if col not in df.columns:
                        df[col] = 0 if col == "adversary_rate_kbps" else np.nan

                extra_cols = [c for c in df.columns if c not in canonical_cols]
                export_df = df[canonical_cols + extra_cols]
                export_df.to_csv(target_path, index=False)
                logger.info("Exported %d records to %s", len(export_df), target_path)
            else:
                logger.warning(
                    "Empty result set for trial '%s'; skipping CSV export.", trial_id
                )
        except Exception as err:
            logger.error("Flux query failure for trial '%s': %s", trial_id, err)

    def run_trial(self, config: TrialConfig) -> None:
        """Execute an isolated step response trial under target network conditions."""
        try:
            # Clear link & stabilize at setpoint before applying impairment
            if self.tc is not None:
                self.tc.clear_rules()

            if not self.set_c2_state(
                config.algorithm, config.setpoint, f"pre_{config.trial_id}"
            ):
                raise RuntimeError("C2 rejected control initialization.")
            self.wait_for_settled_state(target_sp=config.setpoint, max_wait_sec=20.0)

            # Inject impairment via TrafficControlWrapper
            if self.tc is not None:
                self.tc.apply_rules(
                    delay_ms=config.delay_ms,
                    jitter_ms=config.jitter_ms,
                    delay_correlation_pct=config.delay_correlation_pct,
                    loss_pct=config.loss_pct,
                    loss_correlation_pct=config.loss_correlation_pct,
                    distribution=config.distribution,
                )

            # Commence formal evaluation window
            self.set_c2_state(config.algorithm, config.setpoint, config.trial_id)
            time.sleep(config.duration_sec)

        finally:
            if self.tc is not None:
                self.tc.clear_rules()

        time.sleep(1.5)
        self.export_trial_csv(config.trial_id, config.export_filename)

    def _generate_trial_matrix(
        self,
        v1_dur: float,
        v2_dur: float,
        v3_dur: float,
        vectors: list[int] | None = None,
        algos_override: list[str] | None = None,
        delay_values: list[int] | None = None,
        jitter_values: list[int] | None = None,
    ) -> list[TrialConfig]:
        trials: list[TrialConfig] = []
        batch_ts = time.strftime("%Y%m%d_%H%M%S")
        target_sp = 60.0  # Calibrated aerodynamic sweet spot for acrylic column
        tube = "acrylic"
        active_vectors = vectors or [1, 2, 3]
        all_algos = algos_override or ["discrete", "smith", "resilient"]
        delays = delay_values or list(range(10, 110, 10))
        jitters = jitter_values or [5, 10, 20]

        # Vector 1: Dead-time sweeps (discrete, smith, resilient -> 30 trials)
        if 1 in active_vectors:
            for rtt_ms in delays:
                one_way_delay = float(rtt_ms // 2)
                for algo in all_algos:
                    t_id = f"sweep_deadtime_{tube}_{algo}_RTT{rtt_ms}ms_{batch_ts}"
                    fname = f"{t_id}.csv"
                    trials.append(
                        TrialConfig(
                            trial_id=t_id,
                            algorithm=algo,
                            setpoint=target_sp,
                            delay_ms=one_way_delay,
                            duration_sec=v1_dur,
                            export_filename=fname,
                        )
                    )

        # Vector 2: Stochastic jitter distributions (discrete, smith, resilient -> 18 trials)
        if 2 in active_vectors:
            jitter_profiles = []
            for j_ms in jitters:
                jitter_profiles.append(
                    (f"gauss_40ms-j{j_ms}ms", 40.0, float(j_ms), "normal")
                )
                jitter_profiles.append(
                    (f"pareto_40ms-j{j_ms}ms", 40.0, float(j_ms), "pareto")
                )

            for name, delay, jitter, dist in jitter_profiles:
                for algo in all_algos:
                    t_id = f"sweep_jitter_{tube}_{algo}_{name}_{batch_ts}"
                    fname = f"{t_id}.csv"
                    trials.append(
                        TrialConfig(
                            trial_id=t_id,
                            algorithm=algo,
                            setpoint=target_sp,
                            delay_ms=delay,
                            jitter_ms=jitter,
                            distribution=dist,
                            duration_sec=v2_dur,
                            export_filename=fname,
                        )
                    )

        # Vector 3: Burst loss profiles (discrete, smith, resilient -> 15 trials)
        if 3 in active_vectors:
            for loss_pct in [2, 5, 10, 15, 20]:
                for algo in all_algos:
                    t_id = f"sweep_loss_{tube}_{algo}_burst{loss_pct}pct_{batch_ts}"
                    fname = f"{t_id}.csv"
                    trials.append(
                        TrialConfig(
                            trial_id=t_id,
                            algorithm=algo,
                            setpoint=target_sp,
                            delay_ms=40.0,
                            jitter_ms=10.0,
                            loss_pct=float(loss_pct),
                            loss_correlation_pct=25.0,
                            duration_sec=v3_dur,
                            export_filename=fname,
                        )
                    )

        return trials

    def execute_matrix(
        self,
        v1_dur: float,
        v2_dur: float,
        v3_dur: float,
        vectors: list[int] | None = None,
        algos_override: list[str] | None = None,
        delay_values: list[int] | None = None,
        jitter_values: list[int] | None = None,
    ) -> None:
        trials = self._generate_trial_matrix(
            v1_dur,
            v2_dur,
            v3_dur,
            vectors=vectors,
            algos_override=algos_override,
            delay_values=delay_values,
            jitter_values=jitter_values,
        )
        total_trials = len(trials)
        logger.info(
            "Generated empirical sweep matrix: %d total trials scheduled.", total_trials
        )

        start_time = time.time()
        for idx, config in enumerate(trials, start=1):
            if idx == 1:
                eta_seconds = (config.duration_sec + 5.0) * total_trials
            else:
                elapsed = time.time() - start_time
                avg_time_per_trial = elapsed / (idx - 1)
                eta_seconds = avg_time_per_trial * (total_trials - idx + 1)

            eta_str = time.strftime("%H:%M:%S", time.gmtime(eta_seconds))

            logger.info(
                "--- Launching Trial [%d/%d] | ETA: %s | ID: %s (%s) | Duration: %.1fs ---",
                idx,
                total_trials,
                eta_str,
                config.trial_id,
                config.algorithm,
                config.duration_sec,
            )
            self.run_trial(config)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automated Network Impairment Parameter Sweep Orchestrator"
    )
    parser.add_argument(
        "--interface",
        type=str,
        default=os.getenv("DCS_IFACE", "wlan0"),
        help="Target egress network interface for tc/netem injection",
    )
    parser.add_argument(
        "--c2-url",
        type=str,
        default=os.getenv("C2_URL", "http://127.0.0.1:5050"),
        help="Supervisory C2 REST API endpoint",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Global trial duration override in seconds across all vectors",
    )
    parser.add_argument(
        "--v1-duration",
        type=float,
        default=30.0,
        help="Duration for Vector 1 dead-time trials (default: 30.0s)",
    )
    parser.add_argument(
        "--v2-duration",
        type=float,
        default=35.0,
        help="Duration for Vector 2 jitter trials (default: 35.0s)",
    )
    parser.add_argument(
        "--v3-duration",
        type=float,
        default=35.0,
        help="Duration for Vector 3 burst loss trials (default: 35.0s)",
    )
    parser.add_argument(
        "--vector",
        type=int,
        nargs="+",
        choices=[1, 2, 3],
        default=None,
        help="Optional filter to execute only specific vector(s): e.g. --vector 1 3",
    )
    parser.add_argument(
        "--algorithm",
        type=str,
        nargs="+",
        choices=["discrete", "smith", "resilient"],
        default=None,
        help="Optional filter to execute only specific algorithm(s): e.g. --algorithm resilient",
    )
    parser.add_argument(
        "--delay",
        type=int,
        nargs="+",
        default=None,
        help="Optional filter for Vector 1 round-trip delay values (ms): e.g. --delay 90 100",
    )
    parser.add_argument(
        "--jitter",
        type=int,
        nargs="+",
        default=None,
        help="Optional filter for Vector 2 jitter sigma values (ms): e.g. --jitter 5 20",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    orchestrator = SweepOrchestrator(interface=args.interface, c2_url=args.c2_url)

    # Register POSIX and runtime teardown hooks
    def _sig_trap(signum, _frame):
        logger.warning(
            "Interrupted by signal %d; running emergency teardown...", signum
        )
        orchestrator.cleanup()
        sys.exit(128 + signum)

    atexit.register(orchestrator.cleanup)
    signal.signal(signal.SIGINT, _sig_trap)
    signal.signal(signal.SIGTERM, _sig_trap)

    if args.duration is not None:
        v1_dur = v2_dur = v3_dur = args.duration
        logger.info(
            "Global duration override active: All vectors configured for %.1f seconds.",
            args.duration,
        )
    else:
        v1_dur = args.v1_duration
        v2_dur = args.v2_duration
        v3_dur = args.v3_duration
        logger.info(
            "Per-vector durations active -> Vector 1: %.1fs | Vector 2: %.1fs | Vector 3: %.1fs",
            v1_dur,
            v2_dur,
            v3_dur,
        )

    logger.info("Starting automated parameter sweeps on interface %s", args.interface)
    try:
        orchestrator.execute_matrix(
            v1_dur=v1_dur,
            v2_dur=v2_dur,
            v3_dur=v3_dur,
            vectors=args.vector,
            algos_override=args.algorithm,
            delay_values=args.delay,
            jitter_values=args.jitter,
        )
    finally:
        logger.info(
            "Sweep batch concluded. Actuator de-energized. Data saved in %s",
            orchestrator.data_export_dir,
        )
        orchestrator.cleanup()


if __name__ == "__main__":
    main()
