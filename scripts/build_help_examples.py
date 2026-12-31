"""Regenerate the synthetic walkthrough illustrations from the repository root."""
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

DESTINATION = Path(__file__).resolve().parents[1] / 'web_app' / 'help_examples'
FORECAST = '#006e91'
OBSERVED = '#252f3b'
SECOND_MODEL = '#af4e00'
GRID = '#dfe8ef'


def save(fig, filename):
    DESTINATION.mkdir(parents=True, exist_ok=True)
    fig.savefig(DESTINATION / filename, dpi=145, facecolor='white')
    plt.close(fig)


def callout(ax, text, point, position):
    ax.annotate(text, xy=point, xytext=position, color=OBSERVED, fontsize=10,
                arrowprops={'arrowstyle': '->', 'color': OBSERVED},
                bbox={'boxstyle': 'round,pad=.35', 'fc': 'white', 'ec': GRID})


def storm_example():
    hours = np.arange(0, 24, 3)
    forecast = [21, 26, 34, 40, 35, 29, 24, 18]
    observed = [20, 23, 28, 35, 43, 47, 31, 22]
    fig, ax = plt.subplots(figsize=(9, 4), layout='constrained')
    ax.plot(hours, forecast, 'o-', color=FORECAST, linewidth=2, label='Forecast gust')
    ax.plot(hours, observed, 's--', color=OBSERVED, linewidth=2, label='Observed gust')
    ax.set(xlim=(-0.5, 21.8), ylim=(14, 62), ylabel='Gust speed (kt)',
           xlabel='Valid hour (UTC)', title='Storm Zoom · a forecast peak that was early and too low')
    ax.set_xticks(hours, [f'{hour:02d}Z' for hour in hours])
    ax.legend(loc='upper left', frameon=False)
    ax.grid(axis='y', color=GRID)
    callout(ax, 'Forecast peak · 40 kt at 09Z', (9, 40), (5.5, 48))
    callout(ax, 'Observed peak · 47 kt at 15Z', (15, 47), (12, 55.5))
    save(fig, 'storm-gust.png')


def bulk_example():
    days = np.arange(1, 4)
    counts = [80, 70, 50]
    fig, (error, sample) = plt.subplots(2, 1, sharex=True, figsize=(9, 5.6),
                                        height_ratios=[3, 2], layout='constrained')
    error.plot(days, [6.0, 7.5, 9.0], 'o-', color=FORECAST, linewidth=2, label='NDFD')
    error.plot(days, [5.0, 6.4, 8.8], 's--', color=SECOND_MODEL, linewidth=2, label='NBM')
    error.set(ylabel='Gust MAE (kt)', ylim=(3.5, 10.7),
              title='Model Comparison · read the error together with the sample')
    error.legend(loc='upper left', frameon=False)
    callout(error, 'Day 3 errors are close', (3, 9), (1.96, 10.02))
    bars = sample.bar(days, counts, color='#4c697e', width=.46)
    sample.bar_label(bars, padding=4, color=OBSERVED)
    sample.set(ylabel='Shared pairs', ylim=(0, 103), xlim=(.58, 3.45), xlabel='Forecast day')
    sample.set_xticks(days, ['Day 1', 'Day 2', 'Day 3'])
    callout(sample, 'Only 50 pairs on Day 3', (3, 50), (1.63, 88))
    for ax in (error, sample):
        ax.grid(axis='y', color=GRID)
        ax.set_axisbelow(True)
    save(fig, 'bulk-gust.png')


def snowfall_example():
    fig, ax = plt.subplots(figsize=(9, 3.05), layout='constrained')
    ax.broken_barh([(0, 24)], (1.05, .30), facecolors=OBSERVED)
    ax.broken_barh([(0, 24)], (.58, .30), facecolors=FORECAST)
    ax.broken_barh([(6, 24)], (.11, .30), facecolors=SECOND_MODEL)
    ax.axvline(24, linestyle='--', color=OBSERVED, linewidth=1)
    ax.set(xlim=(-.4, 31), ylim=(-.03, 1.78), title='Snowfall Event Verification · check the full UTC window',
           xlabel='UTC hours from the observed event start')
    ax.set_yticks([1.20, .73, .26], ['Observed total', 'Exact forecast window', 'Forecast shifted +6 h'])
    ax.set_xticks([0, 6, 12, 18, 24, 30])
    callout(ax, 'Observed window ends here', (24, 1.36), (15.5, 1.58))
    ax.grid(axis='x', color=GRID)
    ax.set_axisbelow(True)
    save(fig, 'snowfall-window.png')


if __name__ == '__main__':
    storm_example()
    bulk_example()
    snowfall_example()
