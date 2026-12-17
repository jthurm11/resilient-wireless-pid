#!/usr/bin/env python3
"""
scripts/analysis/resilient_pid_dash_app.py
Interactive Plotly Dash visual analytics workbench for Resilient Wireless Control.

Run from repository root:
    python3 scripts/analysis/resilient_pid_dash_app.py
Then open http://127.0.0.1:8050/ in a browser.
"""

from pathlib import Path

import dash
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Input, Output, State, ctx, dcc, html
from plotly.subplots import make_subplots
from scipy import stats
from scipy.cluster.hierarchy import fcluster, leaves_list, linkage

REPO_ROOT = Path(__file__).resolve().parents[2]

# Semantic palette and constants (colorblind-safe redundant encoding)
ALG_COLORS = {
    "discrete": "#D62728",  # Firebrick Red
    "smith": "#1F77B4",  # Cobalt Blue
    "resilient": "#2CA02C",  # Forest Green
}
ALG_SYMBOLS = {
    "discrete": "circle",
    "smith": "square",
    "resilient": "triangle-up",
}
ALG_ORDER = ["discrete", "smith", "resilient"]

STAGE_LABELS = {
    "stage0_quiet_baseline": "Stage 0: Quiet Baseline",
    "stage1_deadtime": "Stage 1: Dead-Time Delay (10–100 ms)",
    "stage2_jitter": "Stage 2: Stochastic Jitter (5–20 ms)",
    "stage3_burst_loss": "Stage 3: Burst Packet Loss (2–20%)",
    "stage4_cross_traffic": "Stage 4: Cross-Traffic (200–800 kbps)",
}

STAGE_TREATMENT_COL = {
    "stage0_quiet_baseline": ("delay_ms", "Injected Delay (ms)"),
    "stage1_deadtime": ("delay_ms", "Round-Trip Dead-Time θ (ms)"),
    "stage2_jitter": ("jitter_ms", "Stochastic Jitter σ (ms)"),
    "stage3_burst_loss": ("loss_pct", "Burst Packet Loss p_loss (%)"),
    "stage4_cross_traffic": (
        "adversary_rate_kbps",
        "Adversary Cross-Traffic Rate (kbps)",
    ),
}

ENV_LABELS = {
    "hardware_rpi": "Bare-Metal Raspberry Pi (hardware_rpi)",
    "proxmox_lxc": "Proxmox LXC Twin (proxmox_lxc)",
    "docker": "Docker Twin (docker)",
}


def locate_data_file(filename: str) -> Path | None:
    """Resolve a dataset artifact relative to repo root or current working directory."""
    search_dirs = [
        REPO_ROOT / "data" / "standardized_master",
        REPO_ROOT / "data" / "analysis_results" / "tables",
        Path.cwd() / "data" / "standardized_master",
        Path.cwd() / "standardized_master",
        Path.cwd(),
        REPO_ROOT / "data_exports" / "standardized_master",
    ]
    for directory in search_dirs:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def compute_trial_kpis(df: pd.DataFrame) -> pd.DataFrame:
    """Collapse Tier-1 20 Hz telemetry into Tier-2 independent trial KPIs."""
    records = []
    for trial_id, grp in df.groupby("trial_id", sort=False):
        grp = grp.sort_values("timestamp")
        e = grp["error"].to_numpy(dtype=float)
        u = grp["u_out"].to_numpy(dtype=float)
        t = grp["timestamp"].to_numpy(dtype=float)
        dt = np.diff(t, prepend=t[0])
        if len(dt) > 1:
            dt[0] = np.median(dt[1:])
        dt = np.where((dt > 0) & (dt <= 0.5), dt, 0.05)

        rmse = float(np.sqrt(np.mean(e**2))) if len(e) else np.nan
        iae = float(np.sum(np.abs(e) * dt)) if len(e) else np.nan
        itae = float(np.sum(t * np.abs(e) * dt)) if len(e) else np.nan
        u_var = float(np.var(u, ddof=1)) if len(u) > 1 else 0.0
        u_delta_rms = float(np.sqrt(np.mean(np.diff(u) ** 2))) if len(u) > 1 else 0.0

        rtt = (
            grp["rtt_ms"].dropna().to_numpy(dtype=float)
            if "rtt_ms" in grp
            else np.array([])
        )
        mean_rtt = float(np.mean(rtt)) if len(rtt) else 0.0
        jitter_var = float(np.var(rtt, ddof=1)) if len(rtt) > 1 else 0.0

        emp_loss = float(grp["is_loss"].mean() * 100.0) if "is_loss" in grp else 0.0
        cfg_loss = float(grp["loss_pct"].iloc[0]) if "loss_pct" in grp else emp_loss

        records.append(
            {
                "trial_id": trial_id,
                "algorithm": str(grp["algorithm"].iloc[0]),
                "environment": str(grp["environment"].iloc[0]),
                "stage": str(grp["stage"].iloc[0]),
                "distribution": (
                    str(grp["distribution"].iloc[0])
                    if "distribution" in grp
                    else "none"
                ),
                "impairment_label": (
                    str(grp["impairment_label"].iloc[0])
                    if "impairment_label" in grp
                    else ""
                ),
                "delay_ms": float(grp["delay_ms"].iloc[0])
                if "delay_ms" in grp
                else 0.0,
                "jitter_ms": (
                    float(grp["jitter_ms"].iloc[0]) if "jitter_ms" in grp else 0.0
                ),
                "loss_pct": cfg_loss,
                "emp_loss_pct": emp_loss,
                "adversary_rate_kbps": (
                    float(grp["adversary_rate_kbps"].iloc[0])
                    if "adversary_rate_kbps" in grp
                    else 0.0
                ),
                "rmse": rmse,
                "iae": iae,
                "itae": itae,
                "u_variance": u_var,
                "u_delta_rms": u_delta_rms,
                "mean_rtt": mean_rtt,
                "jitter_var": jitter_var,
                "rows": len(grp),
            }
        )
    return pd.DataFrame(records)


def load_datasets() -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Load Tier-1 telemetry store and Tier-2 trial KPIs from disk."""
    parquet_path = locate_data_file("master_telemetry.parquet")
    csv_path = locate_data_file("master_telemetry.csv")
    summary_path = locate_data_file("aggregated_metrics_summary.csv")

    if parquet_path:
        cols = [
            "timestamp",
            "trial_id",
            "algorithm",
            "environment",
            "stage",
            "impairment_label",
            "distribution",
            "delay_ms",
            "jitter_ms",
            "loss_pct",
            "adversary_rate_kbps",
            "setpoint",
            "pv",
            "error",
            "u_out",
            "rtt_ms",
            "is_loss",
        ]
        df_raw = pd.read_parquet(parquet_path)
        df_raw = df_raw[[c for c in cols if c in df_raw.columns]]
        source_msg = f"Loaded {len(df_raw):,} telemetry rows from {parquet_path}"
    elif csv_path:
        df_raw = pd.read_csv(csv_path)
        source_msg = f"Loaded {len(df_raw):,} telemetry rows from {csv_path}"
    else:
        raise FileNotFoundError(
            "Could not find master_telemetry.parquet or master_telemetry.csv "
            "in data/standardized_master/."
        )

    if summary_path:
        df_trials = pd.read_csv(summary_path)
        if "u_var" in df_trials.columns and "u_variance" not in df_trials.columns:
            df_trials["u_variance"] = df_trials["u_var"]
        if "u_delta_rms" not in df_trials.columns:
            df_trials = compute_trial_kpis(df_raw)
        source_msg += f" | Summary KPIs: {len(df_trials)} trials"
    else:
        df_trials = compute_trial_kpis(df_raw)
        source_msg += f" | Aggregated {len(df_trials)} independent trials"

    return df_raw, df_trials, source_msg


# Load data at startup
DATA_STATUS = ""
try:
    DF_RAW, DF_TRIALS, DATA_STATUS = load_datasets()
except FileNotFoundError as exc:
    DATA_STATUS = f"Waiting for dataset: {exc}"
    DF_RAW = pd.DataFrame(
        columns=[
            "timestamp",
            "trial_id",
            "algorithm",
            "environment",
            "stage",
            "impairment_label",
            "distribution",
            "delay_ms",
            "jitter_ms",
            "loss_pct",
            "adversary_rate_kbps",
            "setpoint",
            "pv",
            "error",
            "u_out",
            "rtt_ms",
            "is_loss",
        ]
    )
    DF_TRIALS = pd.DataFrame(
        columns=[
            "trial_id",
            "algorithm",
            "environment",
            "stage",
            "distribution",
            "impairment_label",
            "delay_ms",
            "jitter_ms",
            "loss_pct",
            "adversary_rate_kbps",
            "rmse",
            "iae",
            "itae",
            "u_variance",
            "u_delta_rms",
            "mean_rtt",
            "jitter_var",
            "rows",
        ]
    )

AVAILABLE_ENVS = sorted(DF_TRIALS["environment"].dropna().unique().tolist())
AVAILABLE_STAGES = sorted(DF_TRIALS["stage"].dropna().unique().tolist())

# Dash application layout (Deep Slate & Technical Blue aesthetic)
app = dash.Dash(
    __name__, title="Resilient Wireless Control | Visual Analytics Workbench"
)

CARD_STYLE = {
    "backgroundColor": "#FFFFFF",
    "borderRadius": "8px",
    "border": "1px solid #CBD5E1",
    "padding": "16px",
    "marginBottom": "18px",
    "boxShadow": "0 1px 3px rgba(15, 23, 42, 0.08)",
}

HEADER_STYLE = {
    "backgroundColor": "#0F172A",
    "color": "#F8FAFC",
    "padding": "20px 28px",
    "borderBottom": "4px solid #2563EB",
    "marginBottom": "20px",
}

app.layout = html.Div(
    style={
        "fontFamily": "Inter, Arial, sans-serif",
        "backgroundColor": "#F1F5F9",
        "minHeight": "100vh",
        "paddingBottom": "40px",
    },
    children=[
        html.Div(
            style=HEADER_STYLE,
            children=[
                html.H1(
                    "Resilient Wireless Control: Cyber-Physical Visual Analytics Workbench",
                    style={
                        "margin": "0 0 6px 0",
                        "fontSize": "24px",
                        "fontWeight": "700",
                    },
                ),
                html.P(
                    "Interactive Visual Analytics | 357-Trial 300s Corpus (2.15M Samples @ 20 Hz)",
                    style={
                        "margin": "0 0 6px 0",
                        "color": "#94A3B8",
                        "fontSize": "14px",
                    },
                ),
                html.Div(
                    DATA_STATUS,
                    style={
                        "fontSize": "12px",
                        "color": "#38BDF8",
                        "fontFamily": "monospace",
                    },
                ),
            ],
        ),
        html.Div(
            style={"maxWidth": "1440px", "margin": "0 auto", "padding": "0 20px"},
            children=[
                # Global context filter bar
                html.Div(
                    style=CARD_STYLE,
                    children=[
                        html.H3(
                            "Global Context Filter Bar",
                            style={
                                "marginTop": "0",
                                "color": "#0F172A",
                                "fontSize": "16px",
                            },
                        ),
                        html.Div(
                            style={
                                "display": "grid",
                                "gridTemplateColumns": "1fr 1.3fr 1.2fr 1.5fr",
                                "gap": "16px",
                            },
                            children=[
                                html.Div(
                                    [
                                        html.Label(
                                            "Execution Environment",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                                "color": "#334155",
                                            },
                                        ),
                                        dcc.Dropdown(
                                            id="env-dropdown",
                                            options=[
                                                {
                                                    "label": ENV_LABELS.get(e, e),
                                                    "value": e,
                                                }
                                                for e in AVAILABLE_ENVS
                                            ],
                                            value=(
                                                "hardware_rpi"
                                                if "hardware_rpi" in AVAILABLE_ENVS
                                                else (
                                                    AVAILABLE_ENVS[0]
                                                    if AVAILABLE_ENVS
                                                    else None
                                                )
                                            ),
                                            clearable=False,
                                        ),
                                    ]
                                ),
                                html.Div(
                                    [
                                        html.Label(
                                            "Impairment Stage (OFAT Protocol)",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                                "color": "#334155",
                                            },
                                        ),
                                        dcc.Dropdown(
                                            id="stage-dropdown",
                                            options=[
                                                {
                                                    "label": STAGE_LABELS.get(s, s),
                                                    "value": s,
                                                }
                                                for s in AVAILABLE_STAGES
                                            ],
                                            value=(
                                                "stage1_deadtime"
                                                if "stage1_deadtime" in AVAILABLE_STAGES
                                                else (
                                                    AVAILABLE_STAGES[0]
                                                    if AVAILABLE_STAGES
                                                    else None
                                                )
                                            ),
                                            clearable=False,
                                        ),
                                    ]
                                ),
                                html.Div(
                                    [
                                        html.Label(
                                            "Control Algorithms",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                                "color": "#334155",
                                            },
                                        ),
                                        dcc.Checklist(
                                            id="alg-checklist",
                                            options=[
                                                {
                                                    "label": " Discrete PID",
                                                    "value": "discrete",
                                                },
                                                {
                                                    "label": " Smith Predictor",
                                                    "value": "smith",
                                                },
                                                {
                                                    "label": " Resilient Observer",
                                                    "value": "resilient",
                                                },
                                            ],
                                            value=ALG_ORDER,
                                            inline=True,
                                            style={
                                                "marginTop": "8px",
                                                "fontSize": "13px",
                                            },
                                            inputStyle={
                                                "marginRight": "4px",
                                                "marginLeft": "10px",
                                            },
                                        ),
                                    ]
                                ),
                                html.Div(
                                    [
                                        html.Label(
                                            "Inspect Individual 20 Hz Trial Run",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                                "color": "#334155",
                                            },
                                        ),
                                        dcc.Dropdown(
                                            id="trial-dropdown",
                                            placeholder="Select or click a point in Phase-Space...",
                                        ),
                                    ]
                                ),
                            ],
                        ),
                    ],
                ),
                # Panel 1: Stability Boundary & Trajectory Inspector
                html.Div(
                    style=CARD_STYLE,
                    children=[
                        html.H3(
                            "1. Stability Boundary Curves & 20 Hz Trajectory Inspector",
                            style={
                                "marginTop": "0",
                                "color": "#0F172A",
                                "fontSize": "17px",
                            },
                        ),
                        html.Div(
                            style={
                                "display": "grid",
                                "gridTemplateColumns": "1fr 1fr",
                                "gap": "18px",
                            },
                            children=[
                                dcc.Graph(id="stability-boundary-graph"),
                                dcc.Graph(id="trajectory-inspector-graph"),
                            ],
                        ),
                    ],
                ),
                # Panel 2: Distributional KDE & Nonparametric Hypothesis Viewport
                html.Div(
                    style=CARD_STYLE,
                    children=[
                        html.H3(
                            "2. Distributional KDE Viewport & Stratified Nonparametric Inference",
                            style={
                                "marginTop": "0",
                                "color": "#0F172A",
                                "fontSize": "17px",
                            },
                        ),
                        html.Div(
                            style={
                                "display": "grid",
                                "gridTemplateColumns": "280px 1fr 1fr",
                                "gap": "18px",
                                "alignItems": "start",
                            },
                            children=[
                                html.Div(
                                    style={
                                        "backgroundColor": "#F8FAFC",
                                        "padding": "14px",
                                        "borderRadius": "6px",
                                        "border": "1px solid #E2E8F0",
                                    },
                                    children=[
                                        html.Label(
                                            "Target Metric",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                            },
                                        ),
                                        dcc.RadioItems(
                                            id="kde-metric-radio",
                                            options=[
                                                {
                                                    "label": " Trial RMSE (%)",
                                                    "value": "rmse",
                                                },
                                                {
                                                    "label": " Trial Var(u) (%²)",
                                                    "value": "u_variance",
                                                },
                                                {
                                                    "label": " Trial Mean RTT (ms)",
                                                    "value": "mean_rtt",
                                                },
                                            ],
                                            value="rmse",
                                            style={
                                                "marginTop": "6px",
                                                "marginBottom": "14px",
                                                "fontSize": "13px",
                                            },
                                            labelStyle={
                                                "display": "block",
                                                "marginBottom": "4px",
                                            },
                                        ),
                                        html.Label(
                                            "KDE Bandwidth Estimator",
                                            style={
                                                "fontWeight": "600",
                                                "fontSize": "13px",
                                            },
                                        ),
                                        dcc.RadioItems(
                                            id="kde-bw-radio",
                                            options=[
                                                {
                                                    "label": " Recommended 1: Scott's Rule",
                                                    "value": "scott",
                                                },
                                                {
                                                    "label": " Recommended 2: Silverman's Rule",
                                                    "value": "silverman",
                                                },
                                                {
                                                    "label": " Fine Detail (bw = 0.15)",
                                                    "value": "0.15",
                                                },
                                                {
                                                    "label": " Over-Smoothed (bw = 0.60)",
                                                    "value": "0.60",
                                                },
                                            ],
                                            value="scott",
                                            style={
                                                "marginTop": "6px",
                                                "marginBottom": "14px",
                                                "fontSize": "13px",
                                            },
                                            labelStyle={
                                                "display": "block",
                                                "marginBottom": "4px",
                                            },
                                        ),
                                        html.Div(
                                            id="stats-readout-box",
                                            style={
                                                "fontSize": "12px",
                                                "color": "#1E293B",
                                                "borderTop": "1px solid #CBD5E1",
                                                "paddingTop": "10px",
                                            },
                                        ),
                                    ],
                                ),
                                dcc.Graph(id="kde-graph"),
                                dcc.Graph(id="violin-graph"),
                            ],
                        ),
                    ],
                ),
                # Panel 3: Multivariate Correlation Audit & Dependency Topology
                html.Div(
                    style=CARD_STYLE,
                    children=[
                        html.Div(
                            style={
                                "display": "flex",
                                "justifyContent": "space-between",
                                "alignItems": "center",
                                "marginBottom": "10px",
                            },
                            children=[
                                html.H3(
                                    "3. Multivariate Correlation Audit & Unilateral Dependency Topology (|r| ≥ 0.40)",
                                    style={
                                        "margin": "0",
                                        "color": "#0F172A",
                                        "fontSize": "17px",
                                    },
                                ),
                                dcc.RadioItems(
                                    id="corr-scope-radio",
                                    options=[
                                        {
                                            "label": " Within Selected Stage (Resolves OFAT Confound)",
                                            "value": "stage",
                                        },
                                        {
                                            "label": " Pooled Across Environment",
                                            "value": "env",
                                        },
                                    ],
                                    value="stage",
                                    inline=True,
                                    style={"fontSize": "13px", "fontWeight": "600"},
                                    inputStyle={
                                        "marginLeft": "12px",
                                        "marginRight": "4px",
                                    },
                                ),
                            ],
                        ),
                        html.Div(
                            style={
                                "display": "grid",
                                "gridTemplateColumns": "1.1fr 0.9fr",
                                "gap": "18px",
                            },
                            children=[
                                dcc.Graph(id="corr-heatmap-graph"),
                                dcc.Graph(id="network-topology-graph"),
                            ],
                        ),
                    ],
                ),
                # Panel 4: Ward Hierarchical Clustering & Phase-Space Explorer
                html.Div(
                    style=CARD_STYLE,
                    children=[
                        html.H3(
                            "4. Unsupervised Ward Linkage Clustering & KPI Phase-Space Explorer",
                            style={
                                "marginTop": "0",
                                "color": "#0F172A",
                                "fontSize": "17px",
                            },
                        ),
                        html.Div(
                            style={
                                "display": "grid",
                                "gridTemplateColumns": "1.15fr 0.85fr",
                                "gap": "18px",
                            },
                            children=[
                                dcc.Graph(id="ward-clustermap-graph"),
                                dcc.Graph(id="phase-space-graph"),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    ],
)


@app.callback(
    [Output("trial-dropdown", "options"), Output("trial-dropdown", "value")],
    [
        Input("env-dropdown", "value"),
        Input("stage-dropdown", "value"),
        Input("alg-checklist", "value"),
        Input("phase-space-graph", "clickData"),
    ],
    [State("trial-dropdown", "value")],
)
def sync_trial_selector(env_val, stage_val, algs, click_data, current_trial):
    if DF_TRIALS.empty or not env_val or not stage_val or not algs:
        return [], None

    sub = DF_TRIALS[
        (DF_TRIALS["environment"] == env_val)
        & (DF_TRIALS["stage"] == stage_val)
        & (DF_TRIALS["algorithm"].isin(algs))
    ].sort_values(
        ["algorithm", "delay_ms", "jitter_ms", "loss_pct", "adversary_rate_kbps"]
    )

    options = [
        {
            "label": f"[{r['algorithm']}] {r['trial_id']} (RMSE={r['rmse']:.2f}%)",
            "value": r["trial_id"],
        }
        for _, r in sub.iterrows()
    ]

    try:
        trig_id = ctx.triggered_id
    except Exception:
        trig_id = None
    if trig_id == "phase-space-graph" and click_data:
        clicked_id = click_data["points"][0].get("customdata")
        if clicked_id and any(o["value"] == clicked_id for o in options):
            return options, clicked_id

    if current_trial and any(o["value"] == current_trial for o in options):
        return options, current_trial

    default_val = options[0]["value"] if options else None
    return options, default_val


@app.callback(
    [
        Output("stability-boundary-graph", "figure"),
        Output("trajectory-inspector-graph", "figure"),
    ],
    [
        Input("env-dropdown", "value"),
        Input("stage-dropdown", "value"),
        Input("alg-checklist", "value"),
        Input("trial-dropdown", "value"),
    ],
)
def update_panel_1(env_val, stage_val, algs, selected_trial):
    # Stability boundary curve
    fig_bound = go.Figure()
    if not DF_TRIALS.empty and env_val and stage_val and algs:
        sub = DF_TRIALS[
            (DF_TRIALS["environment"] == env_val)
            & (DF_TRIALS["stage"] == stage_val)
            & (DF_TRIALS["algorithm"].isin(algs))
        ]
        x_col, x_label = STAGE_TREATMENT_COL.get(
            stage_val, ("delay_ms", "Treatment Level")
        )

        for alg in [a for a in ALG_ORDER if a in algs]:
            alg_df = sub[sub["algorithm"] == alg]
            if alg_df.empty:
                continue
            grp = (
                alg_df.groupby(x_col)["rmse"]
                .agg(["mean", "count", "std"])
                .reset_index()
                .sort_values(x_col)
            )
            grp["ci95"] = np.where(
                grp["count"] > 1, 1.96 * grp["std"] / np.sqrt(grp["count"]), 0.0
            )
            color = ALG_COLORS[alg]

            if grp["ci95"].sum() > 0:
                fig_bound.add_trace(
                    go.Scatter(
                        x=pd.concat([grp[x_col], grp[x_col][::-1]]),
                        y=pd.concat(
                            [
                                grp["mean"] + grp["ci95"],
                                (grp["mean"] - grp["ci95"]).clip(lower=0)[::-1],
                            ]
                        ),
                        fill="toself",
                        fillcolor=color,
                        opacity=0.15,
                        line=dict(color="rgba(255,255,255,0)"),
                        hoverinfo="skip",
                        showlegend=False,
                    )
                )

            fig_bound.add_trace(
                go.Scatter(
                    x=grp[x_col],
                    y=grp["mean"],
                    mode="lines+markers",
                    name=f"{alg} (N={len(alg_df)})",
                    line=dict(color=color, width=2.5),
                    marker=dict(symbol=ALG_SYMBOLS[alg], size=8),
                    hovertemplate=(
                        f"<b>{alg}</b><br>{x_label}: %{{x}}<br>"
                        "Mean RMSE: %{y:.2f}%<extra></extra>"
                    ),
                )
            )

        fig_bound.add_hline(
            y=15.0,
            line_dash="dash",
            line_color="#475569",
            annotation_text="15% RMSE Instability Threshold",
            annotation_position="top left",
        )
        fig_bound.update_layout(
            title=f"Stability Boundary: {STAGE_LABELS.get(stage_val, stage_val)}",
            xaxis_title=x_label,
            yaxis_title="Tracking RMSE (%)",
            template="plotly_white",
            legend=dict(
                orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1
            ),
            margin=dict(l=50, r=20, t=60, b=45),
        )
    else:
        fig_bound.update_layout(title="No matching trials", template="plotly_white")

    # 20 Hz trajectory inspector
    fig_traj = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        row_heights=[0.65, 0.35],
        subplot_titles=(
            "Closed-Loop Tracking (PV vs. Setpoint)",
            "Actuator Effort u_out (%)",
        ),
    )
    if not DF_RAW.empty and selected_trial:
        tdf = DF_RAW[DF_RAW["trial_id"] == selected_trial].sort_values("timestamp")
        alg_name = str(tdf["algorithm"].iloc[0]) if not tdf.empty else "discrete"
        color = ALG_COLORS.get(alg_name, "#1F77B4")

        fig_traj.add_trace(
            go.Scatter(
                x=tdf["timestamp"],
                y=tdf["setpoint"],
                mode="lines",
                name="Setpoint (SP)",
                line=dict(color="#0F172A", width=1.8, dash="dash"),
            ),
            row=1,
            col=1,
        )
        fig_traj.add_trace(
            go.Scatter(
                x=tdf["timestamp"],
                y=tdf["pv"],
                mode="lines",
                name=f"Process Variable ({alg_name})",
                line=dict(color=color, width=2.0),
            ),
            row=1,
            col=1,
        )
        fig_traj.add_trace(
            go.Scatter(
                x=tdf["timestamp"],
                y=tdf["u_out"],
                mode="lines",
                name="PWM Effort (u_out)",
                line=dict(color="#64748B", width=1.5),
            ),
            row=2,
            col=1,
        )

        fig_traj.update_xaxes(
            title_text="Trial Time (s)",
            rangeslider=dict(visible=True, thickness=0.06),
            row=2,
            col=1,
        )
        fig_traj.update_yaxes(title_text="Corridor (%)", row=1, col=1)
        fig_traj.update_yaxes(title_text="Duty (%)", row=2, col=1)
        fig_traj.update_layout(
            title=f"20 Hz Trajectory: {selected_trial}",
            template="plotly_white",
            height=420,
            margin=dict(l=50, r=20, t=60, b=40),
            legend=dict(
                orientation="h", yanchor="bottom", y=1.04, xanchor="right", x=1
            ),
        )
    else:
        fig_traj.update_layout(
            title="Select a trial to inspect 20 Hz dynamics",
            template="plotly_white",
            height=420,
        )

    return fig_bound, fig_traj


@app.callback(
    [
        Output("kde-graph", "figure"),
        Output("violin-graph", "figure"),
        Output("stats-readout-box", "children"),
    ],
    [
        Input("env-dropdown", "value"),
        Input("stage-dropdown", "value"),
        Input("alg-checklist", "value"),
        Input("kde-metric-radio", "value"),
        Input("kde-bw-radio", "value"),
    ],
)
def update_panel_2(env_val, stage_val, algs, metric_col, bw_choice):
    fig_kde = go.Figure()
    fig_vio = go.Figure()
    stats_children = [
        html.P("Select at least 2 algorithms to run nonparametric tests.")
    ]

    if DF_TRIALS.empty or not env_val or not stage_val or not algs:
        return fig_kde, fig_vio, stats_children

    sub = DF_TRIALS[
        (DF_TRIALS["environment"] == env_val)
        & (DF_TRIALS["stage"] == stage_val)
        & (DF_TRIALS["algorithm"].isin(algs))
    ]
    all_vals = sub[metric_col].dropna().to_numpy(dtype=float)
    if len(all_vals) == 0:
        return fig_kde, fig_vio, stats_children

    x_min, x_max = float(all_vals.min()), float(all_vals.max())
    pad = max(0.5, 0.12 * (x_max - x_min))
    x_grid = np.linspace(max(0.0, x_min - pad), x_max + pad, 400)

    groups_for_test = {}
    for alg in [a for a in ALG_ORDER if a in algs]:
        vals = sub[sub["algorithm"] == alg][metric_col].dropna().to_numpy(dtype=float)
        if len(vals) == 0:
            continue
        groups_for_test[alg] = vals
        color = ALG_COLORS[alg]

        fig_vio.add_trace(
            go.Violin(
                y=vals,
                x=[alg] * len(vals),
                name=alg,
                box_visible=True,
                meanline_visible=True,
                points="all",
                jitter=0.25,
                line_color=color,
                fillcolor=color,
                opacity=0.45,
            )
        )

        # SciPy Gaussian KDE evaluated on common grid
        if len(vals) >= 2 and np.std(vals) > 1e-9:
            bw_arg = (
                bw_choice if bw_choice in ("scott", "silverman") else float(bw_choice)
            )
            kde = stats.gaussian_kde(vals, bw_method=bw_arg)
            y_dens = kde.evaluate(x_grid)
            fig_kde.add_trace(
                go.Scatter(
                    x=x_grid,
                    y=y_dens,
                    mode="lines",
                    name=f"{alg} (N={len(vals)})",
                    line=dict(color=color, width=2.5),
                    fill="tozeroy",
                    opacity=0.25,
                )
            )

    fig_kde.update_layout(
        title=f"Gaussian KDE ({bw_choice}) — {metric_col}",
        xaxis_title=metric_col,
        yaxis_title="Probability Density",
        template="plotly_white",
        margin=dict(l=45, r=15, t=50, b=40),
    )
    fig_vio.update_layout(
        title=f"Distribution & Quartiles — {metric_col}",
        xaxis_title="Algorithm",
        yaxis_title=metric_col,
        template="plotly_white",
        showlegend=False,
        margin=dict(l=45, r=15, t=50, b=40),
    )

    # Stratified Kruskal-Wallis and Mann-Whitney U readout
    if len(groups_for_test) >= 2:
        try:
            h_stat, p_kw = stats.kruskal(*groups_for_test.values())
            lines = [
                html.B("Nonparametric Inference:"),
                html.Div(f"Kruskal-Wallis H = {h_stat:.3f}, p = {p_kw:.4f}"),
            ]
            if "resilient" in groups_for_test and "discrete" in groups_for_test:
                _, p_rd = stats.mannwhitneyu(
                    groups_for_test["resilient"],
                    groups_for_test["discrete"],
                    alternative="two-sided",
                )
                lines.append(html.Div(f"Mann-Whitney (R vs D): p = {p_rd:.4f}"))
            if "resilient" in groups_for_test and "smith" in groups_for_test:
                _, p_rs = stats.mannwhitneyu(
                    groups_for_test["resilient"],
                    groups_for_test["smith"],
                    alternative="two-sided",
                )
                lines.append(html.Div(f"Mann-Whitney (R vs S): p = {p_rs:.4f}"))
            stats_children = lines
        except ValueError:
            stats_children = [html.Div("Insufficient variance for rank test.")]

    return fig_kde, fig_vio, stats_children


@app.callback(
    [
        Output("corr-heatmap-graph", "figure"),
        Output("network-topology-graph", "figure"),
    ],
    [
        Input("env-dropdown", "value"),
        Input("stage-dropdown", "value"),
        Input("alg-checklist", "value"),
        Input("corr-scope-radio", "value"),
    ],
)
def update_panel_3(env_val, stage_val, algs, corr_scope):
    corr_cols = [
        "delay_ms",
        "jitter_ms",
        "loss_pct",
        "adversary_rate_kbps",
        "rmse",
        "u_variance",
        "u_delta_rms",
    ]
    fig_hm = go.Figure()
    fig_net = go.Figure()

    if DF_TRIALS.empty or not env_val or not algs:
        return fig_hm, fig_net

    if corr_scope == "stage" and stage_val:
        sub = DF_TRIALS[
            (DF_TRIALS["environment"] == env_val)
            & (DF_TRIALS["stage"] == stage_val)
            & (DF_TRIALS["algorithm"].isin(algs))
        ]
        scope_title = f"Within-Stage ({stage_val})"
    else:
        sub = DF_TRIALS[
            (DF_TRIALS["environment"] == env_val) & (DF_TRIALS["algorithm"].isin(algs))
        ]
        scope_title = f"Pooled ({env_val})"

    avail_cols = [c for c in corr_cols if c in sub.columns and sub[c].nunique() > 1]
    if len(avail_cols) < 2 or len(sub) < 3:
        fig_hm.update_layout(
            title="Insufficient variance for correlation matrix",
            template="plotly_white",
        )
        fig_net.update_layout(
            title="Topology requires ≥ 2 varying metrics", template="plotly_white"
        )
        return fig_hm, fig_net

    cmat = sub[avail_cols].corr(method="pearson").fillna(0.0)
    z_vals = cmat.to_numpy()
    text_vals = np.round(z_vals, 2).astype(str)

    fig_hm.add_trace(
        go.Heatmap(
            z=z_vals,
            x=avail_cols,
            y=avail_cols,
            text=text_vals,
            texttemplate="%{text}",
            colorscale="RdBu_r",
            zmin=-1,
            zmax=1,
            colorbar=dict(title="Pearson r"),
        )
    )
    fig_hm.update_layout(
        title=f"Pearson Correlation Matrix — {scope_title} (N={len(sub)})",
        template="plotly_white",
        height=430,
        margin=dict(l=90, r=20, t=50, b=80),
    )

    # Circular dependency topology graph
    n_nodes = len(avail_cols)
    angles = np.linspace(0, 2 * np.pi, n_nodes, endpoint=False)
    node_x = np.cos(angles)
    node_y = np.sin(angles)

    threshold = 0.40
    for i in range(n_nodes):
        for j in range(i + 1, n_nodes):
            r_val = float(cmat.iloc[i, j])
            if abs(r_val) >= threshold:
                e_color = "#16A34A" if r_val > 0 else "#DC2626"
                fig_net.add_trace(
                    go.Scatter(
                        x=[node_x[i], node_x[j]],
                        y=[node_y[i], node_y[j]],
                        mode="lines",
                        line=dict(color=e_color, width=max(1.5, abs(r_val) * 6.0)),
                        hoverinfo="text",
                        text=f"{avail_cols[i]} ↔ {avail_cols[j]}: r = {r_val:+.2f}",
                        showlegend=False,
                    )
                )

    fig_net.add_trace(
        go.Scatter(
            x=node_x,
            y=node_y,
            mode="markers+text",
            text=avail_cols,
            textposition="top center",
            marker=dict(size=22, color="#E2E8F0", line=dict(color="#0F172A", width=2)),
            hoverinfo="text",
            showlegend=False,
        )
    )
    fig_net.update_layout(
        title=f"Unilateral Dependency Topology (|r| ≥ {threshold:.2f}) [Green=+, Red=−]",
        xaxis=dict(
            showgrid=False, zeroline=False, showticklabels=False, range=[-1.4, 1.4]
        ),
        yaxis=dict(
            showgrid=False, zeroline=False, showticklabels=False, range=[-1.35, 1.45]
        ),
        template="plotly_white",
        height=430,
        margin=dict(l=20, r=20, t=50, b=20),
    )

    return fig_hm, fig_net


@app.callback(
    [
        Output("ward-clustermap-graph", "figure"),
        Output("phase-space-graph", "figure"),
    ],
    [Input("env-dropdown", "value"), Input("alg-checklist", "value")],
)
def update_panel_4(env_val, algs):
    fig_clust = go.Figure()
    fig_phase = go.Figure()

    if DF_TRIALS.empty or not env_val or not algs:
        return fig_clust, fig_phase

    sub = DF_TRIALS[
        (DF_TRIALS["environment"] == env_val) & (DF_TRIALS["algorithm"].isin(algs))
    ].copy()
    feat_cols = [
        c
        for c in [
            "rmse",
            "iae",
            "u_variance",
            "u_delta_rms",
            "mean_rtt",
            "jitter_var",
            "loss_pct",
        ]
        if c in sub.columns
    ]

    if len(sub) < 4 or len(feat_cols) < 2:
        return fig_clust, fig_phase

    # Z-score standardization prior to Ward minimum-variance linkage
    X = sub[feat_cols].fillna(0.0).to_numpy(dtype=float)
    means = X.mean(axis=0)
    stds = np.where(X.std(axis=0) > 1e-9, X.std(axis=0), 1.0)
    X_z = (X - means) / stds

    Z_rows = linkage(X_z, method="ward", metric="euclidean")
    row_order = leaves_list(Z_rows)
    clusters = fcluster(Z_rows, t=3, criterion="maxclust")
    sub["ward_cluster"] = [f"Regime {c}" for c in clusters]

    X_ordered = X_z[row_order].T
    ordered_trials = sub.iloc[row_order]["trial_id"].tolist()

    fig_clust.add_trace(
        go.Heatmap(
            z=np.clip(X_ordered, -2.5, 2.5),
            x=ordered_trials,
            y=feat_cols,
            colorscale="RdBu_r",
            zmin=-2.5,
            zmax=2.5,
            colorbar=dict(title="Z-Score"),
        )
    )
    fig_clust.update_layout(
        title=f"Ward Linkage Standardized Telemetry Matrix ({env_val}, N={len(sub)})",
        xaxis=dict(title="Clustered Trials (Ward Leaf Order)", showticklabels=False),
        yaxis=dict(title="Standardized KPIs"),
        template="plotly_white",
        height=420,
        margin=dict(l=95, r=20, t=50, b=45),
    )

    # 2D KPI phase-space explorer (click any point to load in Trajectory Inspector)
    for alg in [a for a in ALG_ORDER if a in algs]:
        adf = sub[sub["algorithm"] == alg]
        if adf.empty:
            continue
        fig_phase.add_trace(
            go.Scatter(
                x=adf["rmse"],
                y=adf["u_variance"],
                mode="markers",
                name=alg,
                marker=dict(
                    color=ALG_COLORS[alg],
                    symbol=ALG_SYMBOLS[alg],
                    size=9,
                    opacity=0.8,
                ),
                customdata=adf["trial_id"],
                text=[
                    f"Trial: {r['trial_id']}<br>Stage: {r['stage']}<br>Regime: {r['ward_cluster']}"
                    for _, r in adf.iterrows()
                ],
                hovertemplate="%{text}<br>RMSE: %{x:.2f}%<br>Var(u): %{y:.2f}%²<extra></extra>",
            )
        )

    fig_phase.update_layout(
        title="KPI Phase-Space Explorer (Click Point to Inspect 20 Hz Trace)",
        xaxis_title="Tracking RMSE (%)",
        yaxis_title="Actuator Effort Variance Var(u) (%²)",
        template="plotly_white",
        height=420,
        margin=dict(l=60, r=20, t=50, b=45),
    )

    return fig_clust, fig_phase


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8050, debug=False)
