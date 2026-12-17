#!/usr/bin/env python3
"""
scripts/test/run_baselines.py
Empirical Dynamic Baseline Pipeline with Automated Pre-Flight Runway.
Executes unperturbed step-response sequences across target control algorithms.
Standardized for complete physical/network state export and deterministic naming.
"""

import argparse
import logging
import os
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import requests
from influxdb_client import InfluxDBClient

# Programmatic TrafficControl wrapper resolution
try:
    from resilient_pid.emulation.traffic_control import (
        AdversaryTrafficController,
        TrafficControlWrapper,
    )
except ImportError:
    try:
        from traffic_control import AdversaryTrafficController, TrafficControlWrapper
    except ImportError:
        AdversaryTrafficController = None
        TrafficControlWrapper = None

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("BaselineRunner")


@dataclass
class StepPhase:
    """Discrete setpoint phase within a multi-step dynamic trial."""

    setpoint: float
    duration_sec: float


@dataclass
class BaselineTrialConfig:
    """Execution manifest for an isolated dynamic baseline trial."""

    trial_id: str
    algorithm: str
    tube_type: str
    tube_length_cm: float
    tube_inner_dia_mm: float
    phases: list[StepPhase]
    export_filename: str
    adversary_rate_kbps: int


class BaselineOrchestrator:
    """Coordinates empirical baseline step-response trials."""

    def __init__(
        self,
        interface: str,
        adversary_rate_kbps: int = 0,
        c2_url: str = "http://127.0.0.1:5050",
        influx_url: str = os.getenv("INFLUXDB_URL", "http://127.0.0.1:8086"),
        influx_token: str = os.getenv("INFLUXDB_TOKEN", "testbed_secret_token_123"),
        influx_org: str = os.getenv("INFLUXDB_ORG", "resilient_pid"),
        influx_bucket: str = os.getenv("INFLUXDB_BUCKET", "wireless_pid_metrics"),
        data_export_dir: str = "/opt/resilient-wireless-pid/data_exports",
    ):
        if TrafficControlWrapper is not None:
            self.tc = TrafficControlWrapper(interface=interface)
        else:
            logger.warning("TrafficControlWrapper unavailable; executing unshaped.")
            self.tc = None

        if AdversaryTrafficController is not None:
            self.adversary = AdversaryTrafficController(rate_kbps=adversary_rate_kbps)
        else:
            self.adversary = None

        self.c2_url = c2_url.rstrip("/")
        self.influx_url = influx_url
        self.influx_token = influx_token
        self.influx_org = influx_org
        self.influx_bucket = influx_bucket
        self.data_export_dir = data_export_dir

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
        """Signals C2 REST API to halt and commands SP=0.0 to de-energize the fan driver."""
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
        """Failsafe routine to stop cross-traffic, unshape kernel egress, and de-energize actuators."""
        if self.adversary is not None:
            self.adversary.stop()
        self.stop_c2_actuation()
        if self.tc is not None:
            self.tc.clear_rules()

    def run_preflight_runway(
        self, initial_sp: float, max_runway_sec: float = 35.0
    ) -> None:
        """
        Dynamically monitors convergence to initial setpoint before commencing formal trial.
        Waits for steady-state hover (PV near SP with low variance) over a 4-second hold window.
        """
        logger.info(
            ">>> ENGAGING DYNAMIC PRE-FLIGHT RUNWAY | Target SP: %.1f%% (Max Budget: %.1fs) <<<",
            initial_sp,
            max_runway_sec,
        )
        if self.tc is not None:
            self.tc.clear_rules()

        # Engage blower
        self.set_c2_state(
            algorithm="discrete", setpoint=initial_sp, trial_id="runway_spoolup"
        )

        query_api = self.influx_client.query_api()
        t0 = time.perf_counter()
        required_samples = 20  # 4 continuous seconds at 5 Hz polling (0.2s dt)
        pv_buffer: list[float] = []

        while (time.perf_counter() - t0) < max_runway_sec:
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
                    pv_buffer.append(val)
                    if len(pv_buffer) > required_samples:
                        pv_buffer.pop(0)

                    if len(pv_buffer) == required_samples:
                        mean_pv = sum(pv_buffer) / len(pv_buffer)
                        variance = sum((x - mean_pv) ** 2 for x in pv_buffer) / len(
                            pv_buffer
                        )
                        error = abs(mean_pv - initial_sp)

                        # Validate that the ball is hovering within steady envelope
                        if error <= 6 and variance <= 25.0:
                            elapsed = time.perf_counter() - t0
                            logger.info(
                                ">>> PRE-FLIGHT CONVERGED: SP=%.1f%% achieved in %.2fs (Variance: %.2f). Launching trial. <<<",
                                initial_sp,
                                elapsed,
                                variance,
                            )
                            return
            except Exception as err:
                logger.debug("Telemetry polling error: %s", err)

            time.sleep(0.2)

        logger.warning(
            "[Pre-Flight Warning] Dynamic runway timed out after %.1fs. Proceeding with trial...",
            max_runway_sec,
        )

    def export_trial_csv(self, config: BaselineTrialConfig) -> None:
        """Queries InfluxDB for trial metrics and exports a populated CSV snapshot with standardized schema."""
        query_api = self.influx_client.query_api()
        flux_query = f"""
        from(bucket: "{self.influx_bucket}")
          |> range(start: -30m)
          |> filter(fn: (r) => r["_measurement"] == "control_telemetry")
          |> filter(fn: (r) => r["trial_id"] == "{config.trial_id}")
          |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> sort(columns: ["_time"])
        """
        try:
            df = query_api.query_data_frame(flux_query)
            if isinstance(df, list):
                df = pd.concat(df, ignore_index=True) if df else pd.DataFrame()

            target_path = os.path.join(self.data_export_dir, config.export_filename)
            if not df.empty:
                if "algorithm" in df.columns:
                    df["algorithm"] = df["algorithm"].replace({"baseline": "discrete"})
                else:
                    df["algorithm"] = config.algorithm

                # Assign physical and experimental treatment parameters
                df["tube_type"] = config.tube_type
                df["tube_length_cm"] = config.tube_length_cm
                df["tube_inner_dia_mm"] = config.tube_inner_dia_mm
                df["adversary_rate_kbps"] = config.adversary_rate_kbps

                # Standardized schema enforcing complete physical and network states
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
                        df[col] = np.nan

                extra_cols = [c for c in df.columns if c not in canonical_cols]
                export_df = df[canonical_cols + extra_cols]
                export_df.to_csv(target_path, index=False)
                logger.info(
                    "Exported %d samples for trial '%s' to %s",
                    len(export_df),
                    config.trial_id,
                    target_path,
                )
            else:
                logger.warning(
                    "Zero records for trial '%s'; CSV export skipped.", config.trial_id
                )
        except Exception as err:
            logger.error("InfluxDB query failure for '%s': %s", config.trial_id, err)

    def execute_dynamic_trial(
        self, config: BaselineTrialConfig, runway_duration: float = 35.0
    ) -> None:
        """Executes a dynamic step sequence with adaptive pre-flight stabilization."""
        try:
            if self.adversary is not None:
                self.adversary.stop()

            initial_sp = config.phases[0].setpoint
            self.run_preflight_runway(
                initial_sp=initial_sp, max_runway_sec=runway_duration
            )

            # Ignite Stage 4 cross-traffic AFTER pre-flight runway converges
            # (No-op in Docker where sidecar containers manage iperf3 externally)
            if self.adversary is not None and config.adversary_rate_kbps > 0:
                total_dur = sum(p.duration_sec for p in config.phases) + 15.0
                self.adversary.start(duration_sec=total_dur)

            logger.info(
                "=== Launching Dynamic Baseline: %s [Tube: %s | Algorithm: %s] ===",
                config.trial_id,
                config.tube_type,
                config.algorithm,
            )

            for idx, phase in enumerate(config.phases, start=1):
                logger.info(
                    "[Phase %d/%d] Step Target: %.1f%% | Duration: %.1fs",
                    idx,
                    len(config.phases),
                    phase.setpoint,
                    phase.duration_sec,
                )
                if not self.set_c2_state(
                    algorithm=config.algorithm,
                    setpoint=phase.setpoint,
                    trial_id=config.trial_id,
                ):
                    raise RuntimeError(f"C2 rejected step target {phase.setpoint}%")

                time.sleep(phase.duration_sec)

        finally:
            self.cleanup()

        time.sleep(2.0)
        self.export_trial_csv(config)
        if config.adversary_rate_kbps > 0:
            time.sleep(
                10.0
            )  # Allow wireless TX/RX socket buffers to drain before next runway


def get_step_profile(tube_type: str, total_duration: float) -> list[StepPhase]:
    """
    Returns dynamically scaled step-response profile bounded strictly within
    the calibrated linear aerodynamic envelope (45% to 70% for acrylic) to
    prevent aerodynamic floor stall (SP < 35%) and ultrasonic ceiling ringing (SP > 75%).
    """
    if tube_type == "cardboard":
        setpoints = [72.0, 80.0, 88.0, 75.0, 85.0]
    else:
        # Calibrated safe flight corridor centered around the 65% stability sweet spot
        setpoints = [60.0, 65.0, 70.0, 48.0, 65.0, 55.0]

    phase_len = total_duration / len(setpoints)
    return [StepPhase(setpoint=sp, duration_sec=phase_len) for sp in setpoints]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Dynamic Multi-Step Baseline Performance Evaluation"
    )
    parser.add_argument(
        "--algorithm",
        type=str,
        choices=["all", "discrete", "smith", "resilient"],
        default="all",
        help="Target control algorithm (default: all)",
    )
    parser.add_argument(
        "--tube-type",
        type=str,
        choices=["acrylic", "cardboard"],
        default="acrylic",
        help="Plant column type (default: acrylic)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=300.0,
        help="Trial duration in seconds per algorithm (default: 300.0s)",
    )
    parser.add_argument(
        "--runway",
        type=float,
        default=35.0,
        help="Pre-flight stabilization runway budget in seconds (default: 35.0s)",
    )
    parser.add_argument(
        "--interface",
        type=str,
        default=os.getenv("DCS_IFACE", "wlan0"),
        help="Target network device interface",
    )
    parser.add_argument(
        "--c2-url",
        type=str,
        default=os.getenv("C2_URL", "http://127.0.0.1:5050"),
        help="Supervisory C2 REST API endpoint",
    )
    parser.add_argument(
        "--adversary-rate",
        type=int,
        default=0,
        help="Offered synthetic cross-traffic load in Kbps (default: 0 = unperturbed)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    orchestrator = BaselineOrchestrator(
        interface=args.interface,
        adversary_rate_kbps=args.adversary_rate,
        c2_url=args.c2_url,
    )

    target_algos = (
        ["discrete", "smith", "resilient"]
        if args.algorithm == "all"
        else [args.algorithm]
    )

    if args.tube_type == "cardboard":
        tube_length_cm, tube_inner_dia_mm = 78.0, 50.8
    else:
        tube_length_cm, tube_inner_dia_mm = 45.085, 51.0

    phases = get_step_profile(tube_type=args.tube_type, total_duration=args.duration)
    session_ts = time.strftime("%Y%m%d_%H%M%S")

    try:
        for algo in target_algos:
            # Descriptive naming indexing algorithm, rate, and timestamp
            prefix = (
                "baseline"
                if args.adversary_rate == 0
                else f"crosstraffic_{args.adversary_rate}k"
            )
            trial_id = f"{prefix}_{args.tube_type}_{algo}_SP50-70_{session_ts}"
            export_filename = f"{trial_id}.csv"

            config = BaselineTrialConfig(
                trial_id=trial_id,
                algorithm=algo,
                tube_type=args.tube_type,
                tube_length_cm=tube_length_cm,
                tube_inner_dia_mm=tube_inner_dia_mm,
                phases=phases,
                export_filename=export_filename,
                adversary_rate_kbps=args.adversary_rate,
            )
            orchestrator.execute_dynamic_trial(config, runway_duration=args.runway)

    except KeyboardInterrupt:
        logger.warning("Operator interrupt detected. Shutting down...")
        orchestrator.cleanup()
    except Exception as err:
        logger.error("Execution aborted: %s", err)
        orchestrator.cleanup()
    finally:
        logger.info("Sweep batch concluded. Actuator de-energized.")
        orchestrator.cleanup()


if __name__ == "__main__":
    main()
