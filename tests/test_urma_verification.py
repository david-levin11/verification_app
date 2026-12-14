from pathlib import Path
import sys

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from archive_availability import coverage
from comparison import comparison_cases
from comparison_loader import load_comparison_data
from data_loader import fetch_data
from pairing import build_verification_pairs
from storm_comparison import compare_storm_runs


def write(root, model, element, month, frame):
    folder = root / model / element
    folder.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(folder / f'{month}_archive.parquet', index=False)


def load(root, model, reference, element, day):
    return fetch_data('Aggregate Verification', model, reference, day, day, ['PAJN'],
                      [], None, {}, None, element=element, archive_root=root)[:2]


@pytest.mark.parametrize(('element', 'column'), [('temp2m', 'temp_2m_f'), ('rh', 'rh')])
def test_hourly_urma_requires_exact_analysis_time_and_uses_synoptic_tolerance(tmp_path, element, column):
    valid = pd.Timestamp('2026-11-30 12:00')
    analysis = pd.DataFrame({
        'station_id': ['PAJN', 'PAJN'], 'valid_time': [valid, valid],
        'init_time': [valid, valid], 'forecast_hour': 0, column: [40., 41.],
    })
    forecast = analysis.assign(init_time=valid - pd.Timedelta(hours=6), forecast_hour=6, **{column: [42., 42.]})
    forecast.loc[1, 'valid_time'] = valid + pd.Timedelta(minutes=15)
    report = analysis.iloc[:1].rename(columns={'station_id': 'stid'}).assign(
        valid_time=valid - pd.Timedelta(minutes=7), **{column: 43.}
    )
    for name, frame in [('hrrr', forecast), ('urma', analysis), ('obs', report)]:
        write(tmp_path, name, element, '2026_11', frame)
    a, b = load(tmp_path, 'hrrr', 'urma', element, valid.date())
    paired = build_verification_pairs(a, b, 'hrrr', 'urma', element)
    assert paired.obs_value.tolist() == [41.]
    a, b = load(tmp_path, 'urma', 'obs', element, valid.date())
    paired = build_verification_pairs(a.iloc[-1:], b, 'urma', 'obs', element, obs_time_tolerance='15min')
    assert paired.model_value.tolist() == [41.]
    assert paired.obs_time_offset_minutes.tolist() == [-7.]
    assert paired.forecast_hour.tolist() == [0]


@pytest.fixture
def maxt_archive(tmp_path):
    day = pd.Timestamp('2026-11-30')
    start, end = day + pd.Timedelta(hours=12), day + pd.Timedelta(hours=30)
    urma = pd.DataFrame({
        'station_id': ['PAJN', 'PAJN'], 'date': day, 'valid_time': end, 'init_time': end,
        'forecast_hour': 0, 'window_start': start, 'window_end': end,
        'maxt': [38., 90.], 'coverage_ok': [True, False],
    })
    obs = urma.iloc[:1].rename(columns={'station_id': 'stid', 'maxt': 'tmax'}).assign(tmax=41.)
    nbm = urma.iloc[:1][['station_id', 'valid_time', 'maxt']].assign(
        maxt=40., init_time=day, forecast_hour=30
    )
    ndfd = nbm.assign(valid_time=day + pd.Timedelta(hours=18), forecast_hour=18, maxt=42.)
    for model, month, frame in [('urma', '2026_12', urma), ('obs', '2026_11', obs),
                                ('nbm', '2026_11', nbm), ('ndfd', '2026_11', ndfd)]:
        write(tmp_path, model, 'maxt', month, frame)
    meta = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': ['PAJN'], 'latitude': [58.35], 'longitude': [-134.57]}).to_csv(meta, index=False)
    return tmp_path, meta, day.date()


def test_maximum_temperature_pairs_window_start_date_and_checks_known_bounds(maxt_archive):
    root, _, day = maxt_archive
    assert coverage(root, 'urma', 'maxt').spans == [(pd.Timestamp(day), pd.Timestamp(day))]
    forecast, reference = load(root, 'nbm', 'urma', 'maxt', day)
    paired = build_verification_pairs(forecast, reference, 'nbm', 'urma', 'maxt')
    assert paired.pair_date.tolist() == [day]
    assert paired.obs_value.tolist() == [38.]
    assert paired.obs_window_end.tolist() == [pd.Timestamp('2026-12-01 06:00')]
    analysis, obs = load(root, 'urma', 'obs', 'maxt', day)
    assert build_verification_pairs(analysis, obs, 'urma', 'obs', 'maxt').model_value.tolist() == [38.]
    wrong = obs.assign(window_start=obs.window_start - pd.Timedelta(hours=1))
    assert build_verification_pairs(analysis, wrong, 'urma', 'obs', 'maxt').empty

    a, b, ref, _ = load_comparison_data(root, 'nbm', 'ndfd', 'urma', 'maxt', day, day, ['PAJN'])
    assert comparison_cases(a, b, ref, 'nbm', 'ndfd', 'maxt', obs_source='urma')[0].obs_value.tolist() == [38.]
    for left, right, ma, mb in [(a, analysis, 'nbm', 'urma'), (analysis, a, 'urma', 'nbm')]:
        cases, _ = comparison_cases(left, right, obs, ma, mb, 'maxt', lead_min=30, lead_max=30)
        assert cases.obs_value.tolist() == [41.]
        assert cases.lead_day.tolist() == [2]
    shared, _ = compare_storm_runs(a, analysis, obs, 'nbm', 'urma', 'maxt', pd.Timestamp(day))
    assert shared.b_model_value.tolist() == [38.]


def test_mint_pairs_18z_window_on_the_same_day(tmp_path):
    day = pd.Timestamp('2026-11-30')
    end = day + pd.Timedelta(hours=18)
    analysis = pd.DataFrame({
        'station_id': ['PAJN'], 'date': day, 'valid_time': end, 'init_time': end,
        'forecast_hour': 0, 'window_start': day, 'window_end': end,
        'mint': 10., 'coverage_ok': True,
    })
    forecast = analysis.drop(columns=['date', 'window_start', 'window_end']).assign(
        init_time=day, forecast_hour=18, mint=12.
    )
    for model, cases in [('urma', analysis), ('nbm', forecast)]:
        write(tmp_path, model, 'mint', '2026_11', cases)
    a, b = load(tmp_path, 'nbm', 'urma', 'mint', day.date())
    paired = build_verification_pairs(a, b, 'nbm', 'urma', 'mint')
    assert paired.obs_value.tolist() == [10.]
    assert paired.pair_date.tolist() == [day.date()]


def test_urma_options_on_all_pages(maxt_archive):
    root, meta, _ = maxt_archive
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    app.secrets['local'] = {'archive_root': str(root), 'metadata_path': str(meta)}
    app.run()
    app.switch_page('pages/1_Map_Explorer.py').run()
    app.selectbox(key='map_ui_model').set_value('nbm').run()
    app.selectbox(key='map_ui_element').set_value('maxt').run()
    app.selectbox(key='map_ui_obs').set_value('urma').run()
    next(b for b in app.button if b.label == 'Build Station Metric Map').click().run()
    assert not app.exception and not app.error
    assert app.session_state.map_chart_cases.obs_value.tolist() == [38.]

    app.switch_page('pages/2_Aggregate_Verification.py').run()
    app.selectbox(key='aggregate_ui_model').set_value('urma').run()
    app.selectbox(key='aggregate_ui_element').set_value('maxt').run()
    assert app.selectbox(key='aggregate_ui_obs').options == ['obs']
    app.text_input(key='aggregate_station_ids_input').set_value('PAJN')
    next(b for b in app.button if b.label == 'Run Selected-Site Verification').click().run()
    assert not app.exception and not app.error
    assert app.session_state.aggregate_merged.obs_value.tolist() == [41.]

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value('urma').run()
    app.selectbox(key='storm_Element').set_value('maxt').run()
    assert app.selectbox(key='storm_init_hour').value == 6
    next(b for b in app.button if b.label == 'Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    assert app.session_state.storm_result['cases'].model_value.tolist() == [38.]

    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_model_b').set_value('urma').run()
    app.selectbox(key='compare_element').set_value('maxt').run()
    app.button(key='compare_run').click().run()
    assert not app.exception and not app.error
    assert app.session_state.comparison_result['cases'].b_model_value.tolist() == [38.]

    app.switch_page('pages/5_Verification_Scorecard.py').run()
    app.selectbox(key='scorecard_Element').set_value('maxt').run()
    app.selectbox(key='scorecard_Verification source').set_value('urma').run()
    assert 'URMA' not in app.multiselect(key='scorecard_models_maxt').options
    next(b for b in app.button if b.label == 'Build scorecard').click().run()
    assert not app.exception and not app.error
    assert app.session_state.scorecard_run[1]['nbm'].obs_value.tolist() == [38.]
