from datetime import time
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from pytest import approx
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from metrics import compute_station_metrics, compute_summary_metrics
from scorecard import build_scorecards, valid_time_pairs
from storm_trends import lead_scores


def test_frequency_bias_and_ets_pool_event_counts():
    cases = pd.DataFrame({
        'station_id': ['A'] * 4,
        'obs_value': [5, 5, 0, 0],
        'model_value': [5, 5, 5, 0],
    })
    summary = compute_summary_metrics(cases, 5)
    station = compute_station_metrics(cases, pd.DataFrame(), 5).iloc[0]
    assert summary['frequency_bias'] == station.frequency_bias == 1.5
    assert summary['ets'] == station.ets == approx(1 / 3)
    assert np.isnan(compute_summary_metrics(cases, 5.1)['frequency_bias'])


def test_common_scorecard_sample_and_probability_only_cases():
    valid = pd.Timestamp('2026-12-01 12:00')
    forecasts = pd.DataFrame({
        'station_id': ['A', 'A', 'B'], 'valid_time': valid,
        'init_time': valid - pd.to_timedelta([12, 24, 12], unit='h'),
        'forecast_hour': [12, 24, 12], 'wind_p10': [5., 7., 7.],
        'wind_p50': [10., 10., np.nan], 'wind_p90': [20., 20., 20.],
    })
    obs = pd.DataFrame({'stid': ['A', 'B'], 'valid_time': valid, 'obs_wind_speed_kts': [9., 15.]})
    qmd = valid_time_pairs(forecasts, obs, 'nbmqmd', 'obs', 'wind', '50', '0min')
    rrfs = valid_time_pairs(forecasts.assign(wind_speed_kt=[8., 11., 17.]), obs,
                            'rrfs', 'obs', 'wind', '50', '0min')
    rrfs = rrfs.loc[rrfs.forecast_hour.eq(12)]
    point, prob = build_scorecards({'rrfs': rrfs, 'nbmqmd': qmd}, 'wind', 10, '>=', '50', shared=True)
    assert point.n.tolist() == [1, 2]
    assert point.targets.tolist() == [1, 1]
    assert prob.n_prob.tolist() == [3]
    assert prob.targets.tolist() == [2]
    trend = lead_scores(qmd, 'wind', 10, '>=', True)
    assert trend.forecast_hour.tolist() == [24, 12]
    assert trend.n.tolist() == [1, 1]
    assert trend.n_prob.tolist() == [1, 2]
    point, prob = build_scorecards({'rrfs': rrfs, 'nbmqmd': qmd}, 'wind', 10, '>=', '50', shared=False)
    assert point.n.tolist() == [2, 2]
    assert prob.n_prob.tolist() == [3]
    qmd_p75 = valid_time_pairs(forecasts, obs, 'nbmqmd', 'obs', 'wind', '75', '0min')
    point, prob_p75 = build_scorecards({'nbmqmd': qmd_p75}, 'wind', 10, '>=', '75', shared=True)
    assert point.n.tolist() == [0]
    assert prob_p75.n_prob.tolist() == prob.n_prob.tolist()
    assert prob_p75.brier_score.tolist() == prob.brier_score.tolist()


def test_scorecard_and_storm_valid_time_run_from_archives(tmp_path):
    target = pd.Timestamp('2026-12-01 12:00')
    rrfs = pd.DataFrame({
        'station_id': ['PAJN', 'PAGS'] * 3, 'valid_time': target,
        'forecast_hour': [72, 72, 12, 12, 6, 6],
        'wind_speed_kt': [18., 23., 24., 26., 28., 31.],
    })
    rrfs['init_time'] = target - pd.to_timedelta(rrfs.forecast_hour, unit='h')
    qmd = rrfs.iloc[2:4].drop(columns='forecast_hour').assign(
        wind_p10=[6., 9.], wind_p50=[24., 26.], wind_p90=[33., 36.]
    )
    obs = pd.DataFrame({'stid': ['PAJN', 'PAGS'], 'valid_time': target, 'obs_wind_speed_kts': [25., 30.]})
    for model, frame in [('rrfs', rrfs), ('nbmqmd', qmd), ('obs', obs)]:
        folder = tmp_path / model / 'wind'
        folder.mkdir(parents=True)
        for month, rows in frame.groupby(frame.get('init_time', frame.valid_time).dt.strftime('%Y_%m')):
            rows.to_parquet(folder / f'{month}_archive.parquet', index=False)
    metadata = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': ['PAJN', 'PAGS'], 'latitude': [58.35, 58.42],
                  'longitude': [-134.57, -135.71]}).to_csv(metadata, index=False)
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    app.secrets['local'] = {'archive_root': str(tmp_path), 'metadata_path': str(metadata)}
    app.run()
    app.switch_page('pages/5_Verification_Scorecard.py').run()
    app.checkbox(key='scorecard_use_all_forecast_hours').set_value(False).run()
    app.selectbox(key='scorecard_lead_selection_mode').set_value('custom').run()
    app.number_input(key='scorecard_lead_min').set_value(12)
    app.number_input(key='scorecard_lead_max').set_value(12)
    next(button for button in app.button if button.label == 'Build scorecard').click().run()
    assert not app.exception and not app.error
    labels = {button.label for button in app.get('download_button')}
    assert 'Download Point forecast scorecard (PNG)' in labels
    assert 'Download Event probability scorecard (PNG)' in labels
    _, models, _ = app.session_state.scorecard_run
    assert set(models) == {'rrfs', 'nbmqmd'}
    assert all(cases.forecast_hour.tolist() == [12, 12] for cases in models.values())

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value('rrfs').run()
    app.radio(key='storm_station_scope').set_value('Choose specific sites').run()
    assert next(b for b in app.button if b.label == 'Generate Storm Timeseries').disabled
    app.multiselect(key='storm_specific_sites').set_value(['PAJN']).run()
    app.date_input(key='storm_init_date').set_value(target.date())
    app.selectbox(key='storm_init_hour').set_value(0)
    next(b for b in app.button if b.label == 'Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    assert set(app.session_state.storm_result['cases'].station_id) == {'PAJN'}

    assert app.number_input(key='storm_lead_min').value == 12
    assert app.number_input(key='storm_lead_max').value == 12
    app.radio(key='storm_view').set_value('By valid time').run()
    app.multiselect(key='storm_specific_sites').set_value([])
    app.text_input(key='storm_specific_station_ids').set_value('pags, PAGS').run()
    assert app.selectbox(key='storm_valid_start_time').value == time(12)
    assert app.selectbox(key='storm_valid_start_time').options == [f'{hour:02d}Z' for hour in range(24)]
    assert not app.time_input
    next(button for button in app.button if button.label == 'Generate forecast lead trends').click().run()
    assert not app.exception and not app.error
    request, cases, _ = app.session_state.storm_lead_result
    assert request['stations'] == ['PAGS']
    assert set(cases.station_id) == {'PAGS'}
    assert sorted(cases.forecast_hour.unique()) == [12]
    app.checkbox(key='storm_use_all_forecast_hours').set_value(True).run()
    next(button for button in app.button if button.label == 'Generate forecast lead trends').click().run()
    assert not app.exception and not app.error
    request, cases, _ = app.session_state.storm_lead_result
    assert sorted(cases.forecast_hour.unique()) == [6, 12, 72]
    assert cases.target_time.nunique() == 1
    labels = {button.label for button in app.get('download_button')}
    assert 'Download Verification by forecast lead (PNG)' in labels
    assert 'Download Station forecast trend (PNG)' in labels

    app.selectbox(key='storm_Model').set_value('nbmqmd').run()
    app.radio(key='storm_valid_period').set_value('Valid-time window').run()
    assert app.selectbox(key='storm_valid_end_time').value == time(23)
    assert app.selectbox(key='storm_valid_end_time').options == [f'{hour:02d}Z' for hour in range(24)]
    next(button for button in app.button if button.label == 'Generate forecast lead trends').click().run()
    assert not app.exception and not app.error
    app.selectbox(key='storm_lead_metric').set_value('brier_score').run()
    assert not app.exception
    labels = {button.label for button in app.get('download_button')}
    assert 'Download Station event probability trend (PNG)' in labels
    assert 'Download Station event probability trend (CSV)' in labels
