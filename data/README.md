# Resilient Wireless Control: Curated Telemetry Dataset & Analysis Artifacts

This directory houses the purified empirical telemetry corpus, reproducible statistical analysis notebook, and generated manuscript artifacts for **Resilient Wireless Control: Hardening PID Loops against Network Jitter**.

## Directory Structure

```text
data/
├── README.md                                     # Dataset provenance & 28-column schema dictionary
├── resilient_wireless_control_analysis.ipynb     # Reproducible statistical & visual analytics notebook
├── standardized_master/
│   ├── master_telemetry.parquet                  # Canonical 28-column Snappy Parquet store (357 trials, 2.15M rows)
│   └── curation_manifest.csv                     # Per-trial audit provenance & curation metadata
└── analysis_results/
    ├── figures/                                  # Publication-grade PDF (vector) and 300-DPI PNG figures
    └── tables/                                   # Aggregated KPI CSVs, Markdown summaries, and IEEE LaTeX tables

```

> **Note on Monolithic CSVs:** `master_telemetry.parquet` is the canonical version-controlled store. If an external tool requires a flat CSV, regenerate it locally via:
> ```python
> import pandas as pd
> pd.read_parquet("data/standardized_master/master_telemetry.parquet").to_csv(
>     "data/standardized_master/master_telemetry.csv", index=False
> )
> 
> ```
> 
> 

---

## Corpus Summary & Six-Gate Curation Protocol

The master corpus was compiled from raw InfluxDB v2 trial exports via `scripts/analysis/curate_telemetry.py` and audited against six automated quality gates:

1. **Duration Uniformity:** Strict 300-second trial bounds ($299.27\text{--}302.41\text{ s}$, $\ge 5{,}000$ samples at $20\text{ Hz}$).
2. **Temporal Integrity:** Monotonic UTC ISO-8601 clock verification with relative $t = 0.0\text{ s}$ alignment.
3. **Pre-Settled Runway:** Verified hover equilibrium at trial onset ($PV_0 > 15\%$, $0\%$ cold-start trials).
4. **Signal Variance Guard:** Nonzero sensor (`pv`) and actuator (`u_out`) variance to exclude detached-sensor or lockup runs.
5. **Schema Completeness:** Full conformance across all 28 canonical columns and PyArrow dtypes.
6. **Numerical & Shaping Invariance:** Zero floating-point drift against raw CSVs ($\Delta < 10^{-6}$) and verification of `tc/netem` delay enforcement.

* **Purified Corpus:** **357 valid 300-second trials** (**2,146,666 rows** at $T_s = 50\text{ ms}$) across 3 execution environments (`hardware_rpi`, `proxmox_lxc`, `docker`), 3 control laws (`discrete`, `smith`, `resilient`), and 5 experimental stages (Stages 0–4), achieving **92.46% coverage** of the 252-cell matrix.
* **Excluded/Quarantined Runs:** Legacy cardboard-tube prototypes, sub-250 s truncated sweeps, cold-start stiction runs, detached-sensor flatlines, and two Stage 1 `tc/netem` bypass anomalies were quarantined prior to compilation and archived offline.

---

## 28-Column Canonical Schema Dictionary

### Temporal & Scheduling (3 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `timestamp` | `float64` | Monotonic relative trial time in seconds starting at `0.0`. |
| `iso_time` | `string` | Canonical UTC ISO-8601 timestamp (`YYYY-MM-DDTHH:MM:SS.ffffffZ`). |
| `dt_ms` | `float64` | Actual loop execution delta $\Delta t_k$ in milliseconds (target: `50.0` ms). |

### Identifiers & Experimental Context (7 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `trial_id` | `string` | Unique deterministic trial identifier (primary grouping key for Tier-2 KPIs). |
| `algorithm` | `string` | Active control law: `discrete`, `smith`, or `resilient`. |
| `environment` | `string` | Execution target: `hardware_rpi`, `proxmox_lxc`, or `docker`. |
| `stage` | `string` | Experimental stage (`stage0_quiet_baseline` through `stage4_cross_traffic`). |
| `impairment_category` | `string` | Stress category: `quiet_baseline`, `delay`, `jitter`, `loss`, or `crosstraffic`. |
| `impairment_label` | `string` | Human-readable treatment level label (e.g., `delay_80ms`, `loss_10pct`). |
| `distribution` | `string` | Stochastic jitter distribution profile: `none`, `gaussian`, or `pareto`. |

### Independent Treatment Factors (4 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `delay_ms` | `float64` | Injected deterministic round-trip dead-time $\theta$ (`0.0`–`100.0` ms). |
| `jitter_ms` | `float64` | Injected stochastic delay standard deviation $\sigma$ (`0.0`, `5.0`, `10.0`, `20.0` ms). |
| `loss_pct` | `float64` | Injected Gilbert-Elliott burst packet loss rate $p_{\text{loss}}$ (`0.0`–`20.0`%). |
| `adversary_rate_kbps` | `int64` | Offered `iperf3` UDP cross-traffic load (`0`, `200`, `400`, `600`, `800` kbps). |

### Physical Plant Geometry (4 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `tube_type` | `string` | Column material (`acrylic` for all canonical v2 trials). |
| `tube_length_cm` | `float64` | Calibrated vertical flight corridor height (`45.085` cm). |
| `tube_inner_dia_mm` | `float64` | Internal column bore diameter (`51.0` mm). |
| `tube_outer_dia_mm` | `float64` | External column outer diameter (`55.0` mm). |

### Closed-Loop Control Signals (4 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `setpoint` | `float64` | Target normalized ball elevation $SP_k \in [0, 100]\%$. |
| `pv` | `float64` | Measured normalized process variable $PV_k \in [0, 100]\%$. |
| `error` | `float64` | Instantaneous tracking error $e_k = SP_k - PV_k$ (%). |
| `u_out` | `float64` | Commanded fan PWM duty cycle $u_k \in [0, 100]\%$. |

### Physical Sensor Diagnostics & Network Transport (6 Columns)

| Column | Dtype | Description |
| --- | --- | --- |
| `raw_distance_cm` | `float64` | Raw HC-SR04 ultrasonic time-of-flight distance from top standoff (cm). |
| `height_cm` | `float64` | Derived ball elevation above bottom mesh (cm). |
| `fan_tach_rpm` | `float64` | EMC2101 tachometer reading (RPM; `-1.0` sentinel if invalid/unavailable). |
| `tach_valid` | `bool` | Validity flag for `fan_tach_rpm` telemetry. |
| `rtt_ms` | `float64` | Measured UDP control-loop round-trip time (ms). |
| `is_loss` | `bool` | Packet timeout/dropout indicator (`True` when frame deadline exceeded). |

---

## Reproducing the Analysis & Interactive Workbench

Install the analysis dependency group from the repository root:

```bash
pip install -e ".[analysis]"

```

* **Static Figures & Statistical Tables:** Open and run all cells in `data/resilient_wireless_control_analysis.ipynb`. Outputs write automatically to `data/analysis_results/figures/` and `data/analysis_results/tables/`.
* **Interactive Visual Analytics Workbench:** Launch the Plotly Dash application and open `http://127.0.0.1:8050/`:
```bash
python3 scripts/analysis/resilient_pid_dash_app.py

```
