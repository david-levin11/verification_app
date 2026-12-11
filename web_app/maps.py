import numpy as np
import pandas as pd
from station_map import station_metric_map
import streamlit as st


METRIC_COLOR_CONFIG = {
    'probability_bias_pp': {'scale':'diverging_zero','label':'Mean probability − observed event frequency'},
    'mean_probability_pct': {'scale':'sequential','label':'Mean forecast probability'},
    'prob_observed_frequency_pct': {'scale':'sequential','label':'Observed event frequency (probability cases)'},
    'zero_probability_events': {'scale':'sequential','label':'Observed events assigned zero probability'},
    'zero_probability_event_rate_pct': {'scale':'sequential','label':'Observed events assigned zero probability / all observed events'},
    "brier_score": {"scale": "sequential", "label": "Brier score (lower is better)",
                    "low_label": "Lower", "high_label": "Higher"},
    "reliability_error": {"scale": "sequential", "label": "Reliability error (lower is better)",
                          "low_label": "Lower", "high_label": "Higher"},
    # Error / continuous metrics
    "bias": {
        "scale": "diverging_zero",
        "label": "Bias",
        "low_label": "Negative",
        "mid_label": "0",
        "high_label": "Positive",
    },
    "mae": {
        "scale": "sequential",
        "label": "MAE",
        "low_label": "Lower",
        "high_label": "Higher",
    },
    "rmse": {
        "scale": "sequential",
        "label": "RMSE",
        "low_label": "Lower",
        "high_label": "Higher",
    },

    # Categorical verification metrics
    "pod": {
        "scale": "fixed_0_1",
        "label": "POD",
        "low_label": "0",
        "high_label": "1",
    },
    "far": {
        "scale": "fixed_0_1_reversed",
        "label": "FAR",
        "low_label": "0",
        "high_label": "1",
    },
    "csi": {
        "scale": "fixed_0_1",
        "label": "CSI",
        "low_label": "0",
        "high_label": "1",
    },

    "ets": {"scale": "sequential", "label": "Equitable threat score"},
    "frequency_bias": {"scale": "sequential", "label": "Frequency bias (1 = unbiased)"},

    # Event frequencies
    "event_freq_obs": {
        "scale": "fixed_0_1",
        "label": "Observed Event Frequency",
        "low_label": "0",
        "high_label": "1",
    },
    "event_freq_fcst": {
        "scale": "fixed_0_1",
        "label": "Forecast Event Frequency",
        "low_label": "0",
        "high_label": "1",
    },

    # Counts
    "n": {
        "scale": "sequential",
        "label": "Sample Size",
        "low_label": "Fewer",
        "high_label": "More",
    },
}


def _normalize(value, vmin, vmax):
    """Normalize value to 0-1."""
    if pd.isna(value):
        return np.nan

    if vmax == vmin:
        return 0.5

    return float(np.clip((value - vmin) / (vmax - vmin), 0, 1))


def _interp_color(c1, c2, t):
    """Linearly interpolate between two RGB colors."""
    t = float(np.clip(t, 0, 1))
    return [
        int(c1[i] + (c2[i] - c1[i]) * t)
        for i in range(3)
    ]


def _sequential_color(t):
    """
    Light-to-dark sequential scale.
    Low values are light, high values are dark.
    """
    low = [229, 245, 249]
    high = [44, 127, 184]
    return _interp_color(low, high, t) + [190]


def _diverging_color(t):
    """
    Blue-white-red diverging scale.
    t=0 is negative extreme, t=0.5 is near zero, t=1 is positive extreme.
    """
    blue = [49, 130, 189]
    white = [245, 245, 245]
    red = [203, 24, 29]

    if t <= 0.5:
        return _interp_color(blue, white, t / 0.5) + [210]
    else:
        return _interp_color(white, red, (t - 0.5) / 0.5) + [210]


def _metric_bounds(df, metric):
    """
    Return vmin/vmax based on the metric type.
    """
    cfg = METRIC_COLOR_CONFIG.get(metric, {"scale": "sequential"})
    scale = cfg["scale"]

    values = pd.to_numeric(df[metric], errors="coerce").replace([np.inf, -np.inf], np.nan)

    if scale == "fixed_0_1" or scale == "fixed_0_1_reversed":
        return 0.0, 1.0

    if scale == "diverging_zero":
        max_abs = values.abs().quantile(0.95)

        if pd.isna(max_abs) or max_abs == 0:
            max_abs = values.abs().max()

        if pd.isna(max_abs) or max_abs == 0:
            max_abs = 1.0

        return -float(max_abs), float(max_abs)

    # Sequential fallback.
    vmin = values.quantile(0.05)
    vmax = values.quantile(0.95)

    if pd.isna(vmin) or pd.isna(vmax) or vmin == vmax:
        vmin = values.min()
        vmax = values.max()

    if pd.isna(vmin) or pd.isna(vmax) or vmin == vmax:
        vmin, vmax = 0.0, 1.0

    return float(vmin), float(vmax)


def add_map_style_columns(df, metric, limits=None, element=None):
    """
    Add color and radius columns used by the pydeck layer.
    """
    out = df.copy()

    cfg = METRIC_COLOR_CONFIG.get(metric, {"scale": "sequential"})
    scale = cfg["scale"]

    vmin, vmax = limits if limits is not None else _metric_bounds(out, metric)

    from color_scales import color_mapping, temperature_boundaries
    palette = ['#e5f5f9', '#2c7fb8']
    if scale == 'fixed_0_1_reversed': palette = palette[::-1]
    cmap, norm = color_mapping((vmin, vmax), palette, stepped=True, boundaries=temperature_boundaries(element,metric,(vmin,vmax)))
    colors = []

    for value in pd.to_numeric(out[metric], errors="coerce"):
        if pd.isna(value):
            colors.append([160, 160, 160, 80])
            continue

        if scale == "diverging_zero":
            t = _normalize(value, vmin, vmax)
            colors.append(_diverging_color(t))

        else:
            colors.append([*list((np.asarray(cmap(norm(value)))[:3]*255).astype(int)),190])

    out["fill_color"] = colors

    # Pixel radius. This keeps points from growing huge when zooming in.
    # You can tune these values.
    if "n" in out.columns:
        n_values = pd.to_numeric(out["n"], errors="coerce").fillna(0)
        n_norm = n_values.rank(pct=True).fillna(0.5)
        out["point_radius"] = 4 + (n_norm * 5)
    else:
        out["point_radius"] = 6

    out["metric_value"] = pd.to_numeric(out[metric], errors="coerce")

    return out, vmin, vmax


def map_legend(station_metrics, selected_metric, limits, units='', element=None):
    """Build the colorbar using the same bounds and colors as the station markers."""
    from color_scales import colorbar, temperature_boundaries
    cfg = METRIC_COLOR_CONFIG.get(selected_metric, {'scale': 'sequential'})
    colors = ['#3182bd', '#f5f5f5', '#cb181d'] if cfg['scale']=='diverging_zero' else ['#e5f5f9', '#2c7fb8']
    if cfg['scale']=='fixed_0_1_reversed': colors = colors[::-1]
    label = cfg.get('label', selected_metric) + (f' ({units})' if units else '')
    return colorbar(limits, label, colors, station_metrics[selected_metric],
                    stepped=cfg['scale']!='diverging_zero',
                    boundaries=temperature_boundaries(element, selected_metric, limits),
                    integer_ticks=selected_metric in {'n', 'n_prob', 'zero_probability_events'})


def plot_station_metric_map(station_metrics, selected_metric, limits=None, element=None, *, units=''):
    """
    Plot station-level metrics using metric-aware colors and pixel-sized points.
    """

    if station_metrics.empty:
        st.warning("No station metrics available for mapping.")
        return

    required_cols = ["latitude", "longitude", selected_metric]

    missing_cols = [
        col for col in required_cols
        if col not in station_metrics.columns
    ]

    if missing_cols:
        st.warning(f"Cannot plot map. Missing columns: {missing_cols}")
        return

    map_df = station_metrics.dropna(
        subset=["latitude", "longitude", selected_metric]
    ).copy()

    if map_df.empty:
        st.warning("No stations with valid latitude, longitude, and selected metric.")
        return

    map_df, vmin, vmax = add_map_style_columns(map_df, selected_metric, limits, element)

    from chart_downloads import figure_png
    from color_scales import render_colorbar

    legend = figure_png(map_legend(map_df, selected_metric, (vmin, vmax), units, element))
    station_metric_map(map_df, selected_metric, colorbar_png=legend)
    render_colorbar(legend, 'station metric color scale')
