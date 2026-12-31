"""Scores across models using an explicit common verification sample."""

import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
import pandas as pd

from comparison import METRIC_LABELS, HIGHER_BETTER
from config import get_percentile_columns, is_probabilistic
from data_loader import fetch_data
from forecast_targets import forecast_target_time
from metrics import compute_summary_metrics
from pairing import build_verification_pairs
from probability import probability_cases, summarize_probability_cases
from refs_members import REFS_MEMBERS, model_label
from station_crosswalk import apply_station_crosswalk, resolve_station_crosswalk


CASE_KEY = ['station_id', 'target_time', 'obs_valid_time', 'obs_value']
SCORECARD_METRICS = ['mae', 'rmse', 'bias', 'pod', 'far', 'csi', 'ets', 'frequency_bias']


def valid_time_pairs(forecasts, observations, model, obs, element, percentile, tolerance):
    has_distribution = is_probabilistic(model, element)
    point_column = None
    pairing_column = None
    if has_distribution:
        quantiles = get_percentile_columns(element)
        point_column = quantiles[str(percentile or '50')]
        available = forecasts.columns.intersection(quantiles.values())
        if available.empty:
            return pd.DataFrame()
        # Pair each valid distribution even when the chosen point percentile is missing.
        values = forecasts[available].apply(pd.to_numeric, errors='coerce')
        values = values.where(np.isfinite(values))
        representative = values.bfill(axis=1).iloc[:, 0]
        if point_column in values:
            representative = values[point_column].fillna(representative)
        pairing_column = '_distribution_pairing_value'
        forecasts = forecasts.assign(**{pairing_column: representative})

    pairs = build_verification_pairs(forecasts, observations, model, obs, element, percentile,
                                     tolerance, pairing_value_column=pairing_column)
    if pairs.empty:
        return pairs
    if has_distribution:
        selected = pd.to_numeric(pairs.get(point_column, np.nan), errors='coerce')
        pairs['model_value'] = np.where(np.isfinite(selected), selected, np.nan)
        pairs = pairs.drop(columns=pairing_column)
    elapsed = (pairs.valid_time - pd.to_datetime(pairs.init_time)).dt.total_seconds() / 3600
    leads = pd.to_numeric(pairs.forecast_hour, errors='coerce').fillna(elapsed)
    valid = np.isfinite(pairs.obs_value) & np.isfinite(leads) & leads.ge(0)
    if not has_distribution:
        valid &= np.isfinite(pairs.model_value)
    pairs = pairs.loc[valid].copy()
    pairs['forecast_hour'] = leads.loc[pairs.index]
    pairs['target_time'] = forecast_target_time(pairs, model, element)
    return pairs.dropna(subset=['target_time']).drop_duplicates(
        ['station_id', 'target_time', 'forecast_hour'], keep='last'
    ).reset_index(drop=True)


def load_scorecard_cases(models, obs, element, start, end, stations, lead_range,
                         percentile, tolerance, archive_root, refs_root, metadata, include_lower_lead=True):
    data, messages = {}, {}
    for model in models:
        forecasts, observations, message = fetch_data(
            'Verification Scorecard', model, obs, start, end, stations, [], None, {},
            percentile, element=element, archive_root=archive_root, refs_root=refs_root,
            obs_time_tolerance=tolerance, forecast_lead_range=lead_range,
            include_lower_lead=include_lower_lead, include_station_aliases=True
        )
        if message:
            messages[model] = message
        if not forecasts.empty and not observations.empty:
            data[model] = (forecasts, observations)

    crosswalk = resolve_station_crosswalk(
        stations, metadata, *(frame for frames in data.values() for frame in frames)
    )
    cases = {}
    for model, (forecasts, observations) in data.items():
        try:
            pairs = valid_time_pairs(
                apply_station_crosswalk(forecasts, crosswalk, 'source_station_id'),
                apply_station_crosswalk(observations, crosswalk, 'obs_station_id'),
                model, obs, element, percentile, tolerance
            )
        except ValueError as exc:
            messages[model] = str(exc)
            continue
        if pairs.empty:
            messages[model] = f'No forecasts paired with observations. {messages.get(model, "")}'.strip()
        else:
            cases[model] = pairs
    return cases, messages


def common_sample(frames, case_key=CASE_KEY):
    if len(frames) < 2:
        return frames
    keys = {model: pd.MultiIndex.from_frame(frame[case_key]) for model, frame in frames.items()}
    indices = iter(keys.values())
    shared = next(indices).unique()
    for index in indices:
        shared = shared.intersection(index, sort=False)
    return {model: frame.loc[keys[model].isin(shared)] for model, frame in frames.items()}


def build_scorecards(frames, element, threshold, operator, percentile, shared):
    point_frames = {model: frame.loc[frame.model_value.notna()] for model, frame in frames.items()}
    point_sample = point_frames
    if shared:
        comparable = {model: frame for model, frame in point_frames.items() if not frame.empty}
        members = {model: frame for model, frame in comparable.items() if model in REFS_MEMBERS}
        comparable.update(common_sample(members, [*CASE_KEY, 'init_time']))
        point_sample = common_sample(comparable)
    point_rows, probability_frames = [], {}
    for model, frame in frames.items():
        sample = point_sample.get(model, point_frames[model])
        is_distribution = is_probabilistic(model, element)
        scores = compute_summary_metrics(sample, threshold, threshold_operator=operator)
        point_rows.append({
            'model': model, 'forecast': f'{model_label(model)} p{percentile}' if is_distribution else model_label(model),
            'n': len(sample), 'targets': len(sample[CASE_KEY].drop_duplicates()),
            'minimum_lead': sample.forecast_hour.min(), 'maximum_lead': sample.forecast_hour.max(),
            **dict.fromkeys(SCORECARD_METRICS, np.nan), **scores,
        })
        if 'source_forecast_hour' in sample:
            point_rows[-1].update(source_minimum_lead=sample.source_forecast_hour.min(),
                                  source_maximum_lead=sample.source_forecast_hour.max())
        if is_distribution:
            # Use the probability-capable models' own common sample, independent of the point scorecard.
            probs = probability_cases(frame, element, threshold, operator)
            probability_frames[model] = frame.loc[probs.index, CASE_KEY].join(probs)
    probability_sample = common_sample(
        {model: sample for model, sample in probability_frames.items() if not sample.empty}
    ) if shared else probability_frames

    return pd.DataFrame(point_rows), pd.DataFrame([
        {
            'model': model, 'forecast': model.upper(),
            'targets': len(sample[CASE_KEY].drop_duplicates()),
            **summarize_probability_cases(sample),
        }
        for model in probability_frames
        for sample in [probability_sample.get(model, probability_frames[model])]
    ])


def plot_scorecard(table, metrics, title, count_column, subtitle):
    fig, ax = plt.subplots(figsize=(max(7, 1.35 * len(metrics) + 2), 2.1 + .48 * len(table)),
                           layout='constrained')
    values = table.reindex(columns=metrics).astype(float)
    loss = values.copy()
    for metric in metrics:
        if metric in HIGHER_BETTER:
            loss[metric] = -values[metric]
        elif metric in {'bias', 'probability_bias_pp', 'frequency_bias'}:
            loss[metric] = (values[metric] - (1 if metric == 'frequency_bias' else 0)).abs()
    extent = (loss.max() - loss.min()).where(lambda value: value.gt(1e-10))
    strength = (loss.max() - loss).div(extent).fillna(.5)
    colors = np.where(values.notna(), strength, np.nan)
    palette = LinearSegmentedColormap.from_list('relative skill', ['#8d4f28', '#f6f2ea', '#176779'])
    palette.set_bad('#e4e7ec')
    ax.imshow(colors, cmap=palette, vmin=0, vmax=1, aspect='auto')
    labels = {**METRIC_LABELS, 'probability_bias_pp': 'Probability\nbias (pp)',
              'frequency_bias': 'Frequency\nbias', 'reliability_error': 'Reliability\nerror'}
    ax.set_xticks(range(len(metrics)), [labels[m] for m in metrics])
    ax.xaxis.tick_top()
    row_labels = []
    for row in table.itertuples(index=False):
        label = f'{row.forecast}  ·  {getattr(row, count_column):,} pairs'
        if hasattr(row, 'minimum_lead') and pd.notna(row.minimum_lead):
            low, high = row.minimum_lead, row.maximum_lead
            lead_label = f'{low:g} h' if low == high else f'{low:g}–{high:g} h'
            label += f'  ·  {lead_label}'
        row_labels.append(label)
    ax.set_yticks(range(len(table)), row_labels)
    ax.tick_params(length=0, pad=8)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xticks(np.arange(.5, len(metrics), 1), minor=True)
    ax.set_yticks(np.arange(.5, len(table), 1), minor=True)
    ax.grid(which='minor', color='white', linewidth=2)
    ax.tick_params(which='minor', length=0)
    for row, my_values in enumerate(values.to_numpy()):
        for col, value in enumerate(my_values):
            precision = 3 if metrics[col] in {'brier_score', 'reliability_error'} else 2
            color = 'white' if colors[row, col] <= .14 or colors[row, col] >= .86 else '#182736'
            ax.text(col, row, f'{value:.{precision}f}' if np.isfinite(value) else '—',
                    ha='center', va='center', color=color, fontsize=10)
    ax.set_title(title + '\n' + subtitle, loc='left', fontsize=12, pad=12)
    ax.set_xlabel('Brown = weaker    ·    Teal = stronger    ·    Comparisons are within each column',
                  fontsize=9, labelpad=10)
    return fig
