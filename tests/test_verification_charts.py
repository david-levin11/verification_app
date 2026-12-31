from pathlib import Path
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from pytest import approx
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from precipitation_skill import threshold_skill
from verification_charts import plot_time_scores, score_groups
from page_help import ETS_HELP, FSS_HELP, ETS_EXAMPLE, FSS_EXAMPLE, SKILL_INTERPRETATION


def test_exact_leads_and_valid_hours_keep_shared_comparison_cases():
    cases = pd.DataFrame({
        'station_id': ['A', 'B', 'A'],
        'a_forecast_hour': [5, 5, 22],
        'b_forecast_hour': [11, 11, 28],
        'a_valid_time': ['2026-11-01T18:00:00-09:00', '2026-11-02T03:00Z', '2026-11-02T20:00Z'],
        'a_model_value': [5., 11., 12.],
        'b_model_value': [7., 10., 8.],
        'obs_value': [4., 9., 10.],
    })
    leads = score_groups(cases, 'a_forecast_hour', 'forecast_lead_hours', 'temp2m',
                         32, '>=', 'bias', comparison=True)
    hours = score_groups(cases, 'a_valid_time', 'valid_hour_utc', 'temp2m',
                         32, '>=', 'bias', comparison=True)
    assert leads.forecast_lead_hours.tolist() == [5, 22]
    assert hours.valid_hour_utc.tolist() == [3, 20]
    for table in (leads, hours):
        assert table.n.tolist() == [2, 1]
        assert table.a.tolist() == [1.5, 2]
        assert table.b.tolist() == [2, -2]
    single = cases.rename(columns={'a_forecast_hour': 'forecast_hour', 'a_model_value': 'model_value'})
    table = score_groups(single, 'forecast_hour', 'forecast_lead_hours', 'temp2m', 32, '>=', 'bias')
    assert table.model_value.tolist() == [1.5, 2]


def test_precip_skill_uses_shared_spatial_neighborhoods_and_point_ets():
    stations = pd.DataFrame({
        'station_id': ['wet', 'dry', 'far'],
        'latitude': [55., 55., 61.],
        'longitude': [179.9, -179.9, -150.],
    })
    cases = pd.DataFrame({
        'station_id': ['wet', 'dry', 'far', 'wet', 'dry'],
        'init_time': [0, 0, 0, 0, 6],
        'valid_time': [12, 12, 12, 18, 18],
        'obs_value': [1., 0., 0., 0., 0.],
        'a': [1., 0., 0., 0., 0.],
        'b': [0., 1., 0., 0., 0.],
    })
    args = (cases, ('a', 'b'), ('init_time', 'valid_time'), stations, [.5, 2], '>=')
    table = threshold_skill(*args, 25)
    assert table.neighborhoods.tolist() == [2] * 4
    assert table.pairs.tolist() == [5] * 4
    assert table.ets.iloc[0] == 1
    assert table.ets.iloc[2] == approx(-1 / 9)
    assert table.fss.iloc[[0, 2]].tolist() == [1., 1.]
    assert table.iloc[[1, 3]][['ets', 'fss']].isna().all().all()
    close = threshold_skill(*args, 5)
    assert close.neighborhoods.eq(0).all()
    assert close.fss.isna().all()
    assert np.allclose(close.ets, table.ets, equal_nan=True)
    all_wet = cases.assign(b=[1., 1., 0., 0., 0.])
    partial = threshold_skill(all_wet, ('b',), ('init_time', 'valid_time'), stations, [.5], '>=', 25)
    assert partial.fss.iloc[0] == approx(0.8)


def test_probability_count_panel_uses_valid_probability_pairs_and_keeps_empty_hours():
    table = pd.DataFrame({
        'valid_hour_utc': [0, 2], 'a': [.1, .2], 'b': [.2, .3],
        'n': [120, 25], 'n_prob': [30, 5],
    })
    fig = plot_time_scores(table, 'valid_hour_utc', 'UTC', 'Scores by UTC valid hour',
                           'brier_score', 'Brier score', {'a': 'A', 'b': 'B'})
    try:
        score, counts = fig.axes
        assert counts.get_ylabel() == 'Probability pairs'
        assert [bar.get_height() for bar in counts.patches[:3]] == [30, 0, 5]
        assert np.isnan(score.lines[0].get_ydata()[1])
        assert counts.get_shared_x_axes().joined(score, counts)
    finally:
        plt.close(fig)


def test_three_pages_offer_precip_skill_and_time_chart_downloads(tmp_path, monkeypatch):
    import verification_charts

    rendered = {}
    render_chart = verification_charts.render_chart

    def capture_counts(fig, name):
        if name == 'Precipitation skill by threshold':
            rendered[name] = [ax.get_title().splitlines()[-1] for ax in fig.axes]
        elif name == 'Scores by UTC valid hour':
            rendered[name] = sum(bar.get_height() for bar in fig.axes[1].patches)
        else:
            rendered[name] = fig.axes[1].lines[0].get_ydata().sum()
        return render_chart(fig, name)

    monkeypatch.setattr(verification_charts, 'render_chart', capture_counts)
    stations = ['PAJN', 'PAGS']
    times = pd.to_datetime(['2026-06-02 06:00', '2026-06-02 12:00'])
    rows = pd.DataFrame({
        'station_id': stations * 2, 'valid_time': times.repeat(2),
        'forecast_hour': [30, 30, 36, 36], 'precip6hr': [.6, .1, .8, .2],
    })
    other = rows.assign(init_time=pd.Timestamp('2026-05-31 18:00'),
                        qpf_p50=[.4, .3, .1, .7])
    obs = rows.rename(columns={'station_id': 'stid', 'precip6hr': 'precip_total'})
    obs['end_time'] = obs.valid_time
    obs['start_time'] = obs.valid_time - pd.Timedelta(hours=6)
    for source, frame in [('ndfd', rows), ('nbmqmd', other), ('obs', obs)]:
        folder = tmp_path / source / 'precip6hr'
        folder.mkdir(parents=True)
        frame.to_parquet(folder / '2026_06_archive.parquet', index=False)
    metadata = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': stations, 'latitude': [58.35, 58.42],
                  'longitude': [-134.57, -135.71]}).to_csv(metadata, index=False)
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    app.secrets['local'] = {'archive_root': str(tmp_path), 'metadata_path': str(metadata)}
    app.run()
    pages = [
        ('1_Map_Explorer', 'map', 'Build Station Metric Map'),
        ('2_Aggregate_Verification', 'aggregate', 'Run Selected-Site Verification'),
        ('4_Model_Comparison', 'compare', 'Run Model Comparison'),
    ]
    for page, key, run_label in pages:
        rendered.clear()
        app.switch_page(f'pages/{page}.py').run()
        if key == 'compare':
            app.selectbox(key='compare_model_b').set_value('nbmqmd').run()
            app.selectbox(key='compare_element').set_value('precip6hr').run()
            app.checkbox(key='compare_use_offset').set_value(True).run()
            app.number_input(key='compare_offset').set_value(-6.)
            app.text_input(key='compare_stations').set_value(', '.join(stations))
        else:
            app.selectbox(key=f'{key}_ui_model').set_value('ndfd').run()
            app.selectbox(key=f'{key}_ui_element').set_value('precip6hr').run()
            if key == 'aggregate':
                app.text_input(key='aggregate_station_ids_input').set_value(', '.join(stations))
        next(button for button in app.button if button.label == run_label).click().run()
        assert not app.exception and not app.error
        labels = {button.label for button in app.get('download_button')}
        for chart in ('Scores by forecast lead', 'Scores by UTC valid hour', 'Precipitation skill by threshold'):
            assert f'Download {chart} (PNG)' in labels, (key, labels)
            assert f'Download {chart} (CSV)' in labels, (key, labels)
        assert rendered == {
            'Scores by forecast lead': 4, 'Scores by UTC valid hour': 4,
            'Precipitation skill by threshold': ['4 matched pairs', '4 eligible neighborhoods'],
        }
        assert not any('FSS needs at least two' in info.value for info in app.info)
        # Help is useful before running, but the explanations must also be
        # visible alongside the precipitation skill graphics.
        assert sum(item.value == ETS_HELP for item in app.markdown) >= 2
        assert sum(item.value == FSS_HELP for item in app.markdown) >= 2
        skill_help = next(panel for panel in app.expander if panel.label == 'How ETS and FSS work')
        assert [item.value for item in skill_help.markdown] == [
            ETS_EXAMPLE, FSS_EXAMPLE, SKILL_INTERPRETATION,
        ]
