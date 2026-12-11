from pathlib import Path
import sys

import duckdb
import pandas as pd
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from forecast_archive import register_forecast_archive
from refs_members import REFS_MEMBERS
from scorecard import build_scorecards


LAGGED = 'refs-rrfsens-m001-lag06'
CURRENT = 'refs-rrfsens-m002-lag00'
CYCLE = pd.Timestamp('2026-12-01 00:00')
TARGET = CYCLE + pd.Timedelta(hours=6)


def test_member_precip_preserves_source_timing_and_uses_its_own_endpoints(tmp_path):
    source = CYCLE - pd.Timedelta(hours=6)
    file = tmp_path / 'cumulative.parquet'
    rows = pd.DataFrame({
        'station_id': 'PAJN', 'init_time': source,
        'forecast_hour': [6, 12, 6, 12],
        'member_id': ['m001', 'm001', 'm002', 'm002'],
        'precip_accum': [.1, .4, 2., 4.],
    })
    rows['valid_time'] = source + pd.to_timedelta(rows.forecast_hour, unit='h')
    rows.to_parquet(file, index=False)
    with duckdb.connect() as connection:
        register_forecast_archive(connection, [str(file)], LAGGED, 'precip6hr')
        cases = connection.table('forecast_archive').df()
    assert len(REFS_MEMBERS) == 14
    assert cases.member_id.tolist() == ['m001']
    assert cases.forecast_hour.tolist() == [6]
    assert cases.source_forecast_hour.tolist() == [12]
    assert cases.init_time.tolist() == [CYCLE]
    assert cases.source_init_time.tolist() == [source]
    assert cases.verification_precip_6h.round(4).tolist() == [.3]


def test_shared_scorecard_uses_the_same_refs_cycle():
    frames = {}
    for model, leads in [(LAGGED, [6, 12]), (CURRENT, [6, 18])]:
        frames[model] = pd.DataFrame({
            'station_id': 'PAJN', 'target_time': TARGET, 'obs_valid_time': TARGET,
            'obs_value': 10., 'model_value': [12., 30.], 'forecast_hour': leads,
            'source_forecast_hour': [lead + REFS_MEMBERS[model].lag_hours for lead in leads],
            'init_time': TARGET - pd.to_timedelta(leads, unit='h'),
        })
    scores, probability = build_scorecards(frames, 'wind', 10, '>=', '50', shared=True)
    assert scores.n.tolist() == [1, 1]
    assert scores.mae.tolist() == [2., 2.]
    assert scores.source_minimum_lead.tolist() == [12, 6]
    assert probability.empty


def test_refs_member_choices_load_all_verification_pages(tmp_path):
    source = CYCLE - pd.Timedelta(hours=6)
    forecasts = pd.DataFrame({
        'station_id': 'PAJN', 'valid_time': TARGET,
        'member_id': ['m001', 'm002', 'm002'], 'forecast_hour': [12, 12, 6],
        'init_time': [source, source, CYCLE], 'wind_speed_kt': [15., 90., 20.],
    })
    obs = pd.DataFrame({'stid': ['PAJN'], 'valid_time': [TARGET], 'obs_wind_speed_kts': [17.]})
    for model, month, rows in [
        ('rrfsens', '2026_11', forecasts.iloc[:2]), ('rrfsens', '2026_12', forecasts.iloc[2:]),
        ('obs', '2026_12', obs),
    ]:
        folder = tmp_path / model / 'wind'
        folder.mkdir(parents=True, exist_ok=True)
        rows.to_parquet(folder / f'{month}_archive.parquet', index=False)
    metadata = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': ['PAJN'], 'latitude': [58.35], 'longitude': [-134.57]}).to_csv(
        metadata, index=False
    )
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    app.secrets['local'] = {'archive_root': str(tmp_path), 'metadata_path': str(metadata)}
    app.run()

    for page, scope, action, state in [
        ('1_Map_Explorer', 'map', 'Build Station Metric Map', 'map_chart_cases'),
        ('2_Aggregate_Verification', 'aggregate', 'Run Selected-Site Verification', 'aggregate_merged'),
    ]:
        app.switch_page(f'pages/{page}.py').run()
        app.selectbox(key=f'{scope}_ui_model').set_value(LAGGED).run()
        if scope == 'aggregate':
            app.text_input(key='aggregate_station_ids_input').set_value('PAJN')
        next(b for b in app.button if b.label == action).click().run()
        assert not app.exception and not app.error
        cases = app.session_state[state]
        assert cases.model_value.tolist() == [15.]
        assert cases.forecast_hour.tolist() == [6]
        assert cases.source_forecast_hour.tolist() == [12]

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value(LAGGED).run()
    app.selectbox(key='storm_init_hour').set_value(0)
    next(b for b in app.button if b.label == 'Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    assert app.session_state.storm_result['cases'].model_value.tolist() == [15.]
    app.radio(key='storm_view').set_value('By valid time').run()
    app.time_input(key='storm_valid_start_time').set_value(TARGET.time())
    next(b for b in app.button if b.label == 'Generate forecast lead trends').click().run()
    assert not app.exception and not app.error
    assert app.session_state.storm_lead_result[1].forecast_hour.tolist() == [6]

    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_model_a').set_value(LAGGED).run()
    app.selectbox(key='compare_model_b').set_value(CURRENT).run()
    app.button(key='compare_run').click().run()
    assert not app.exception and not app.error
    paired = app.session_state.comparison_result['cases']
    assert paired.a_init_time.tolist() == paired.b_init_time.tolist() == [CYCLE]
    assert paired.a_source_forecast_hour.tolist() == [12]
    assert paired.b_model_value.tolist() == [20.]

    app.switch_page('pages/5_Verification_Scorecard.py').run()
    next(c for c in app.checkbox if c.label == 'Include individual REFS members').set_value(True).run()
    app.multiselect(key='scorecard_models_wind').set_value([LAGGED, CURRENT])
    next(b for b in app.button if b.label == 'Build scorecard').click().run()
    assert not app.exception and not app.error
    assert set(app.session_state.scorecard_run[1]) == {LAGGED, CURRENT}
    assert 'Download Point forecast scorecard (PNG)' in [b.label for b in app.get('download_button')]
