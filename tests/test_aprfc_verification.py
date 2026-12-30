from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from aprfc_observations import APRFC_LABEL, prepare_aprfc_observations
from archive_availability import coverage
from comparison import comparison_cases
from comparison_loader import load_comparison_data
from config import get_available_obs_sources, ELEMENT_CONFIG
from data_loader import fetch_data
from pairing import build_verification_pairs
from scorecard import valid_time_pairs
from storm_analysis import build_storm_cases
from station_crosswalk import apply_station_crosswalk

END = pd.Timestamp('2026-12-01 12:00')
INIT = END - pd.Timedelta(hours=12)
ELEMENT = 'precip6hr'


def reports():
    return pd.DataFrame({
        'stid': ['PAJN', 'PAGS', 'PAFA', 'PANC'],
        'start_time': END - pd.Timedelta(hours=6), 'end_time': END,
        'precip_total': [5., 4., 2., 3.],
        'verification_precip_total': [0.25, 0., 1., 2.],
        'verification_eligible': pd.array([True, True, False, None], dtype='boolean'),
        'verification_qc_reason': ['accepted', 'accepted zero', 'failed', None],
        'precip_units': 'in',
    })


def forecasts():
    return pd.DataFrame({
        'station_id': reports().stid, 'init_time': INIT, 'valid_time': END,
        'forecast_hour': 12, 'precip_6h': [0.5, 0.1, 1., 2.],
    })


def write(root, model, frame, month='2026_12'):
    folder = root / model / ELEMENT
    folder.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(folder / f'{month}_archive.parquet', index=False)


def test_aprfc_source_only_for_six_and_24_hour_precip():
    assert get_available_obs_sources(ELEMENT) == ['obs', 'aprfc']
    assert get_available_obs_sources('precip24hr') == ['obs', 'aprfc']
    for element in ELEMENT_CONFIG:
        if element not in {ELEMENT, 'precip24hr'}:
            assert 'aprfc' not in get_available_obs_sources(element)


@pytest.mark.parametrize('changes', [
    {'verification_precip_total': None}, {'verification_precip_total': -0.1},
    {'verification_precip_total': np.inf}, {'verification_eligible': False},
    {'verification_eligible': None}, {'verification_eligible': 'true'},
    {'precip_units': 'mm'}, {'start_time': END - pd.Timedelta(hours=5)},
    {'start_time': END - pd.Timedelta(hours=5, minutes=30),
     'end_time': END + pd.Timedelta(minutes=30)},
])
def test_qc_gate_rejects_invalid_reports(changes):
    clean, note = prepare_aprfc_observations(reports().iloc[:1].assign(**changes), ELEMENT)
    assert clean.empty
    assert 'excluded 1' in note


def test_screened_values_and_exact_windows_in_all_pairing_paths():
    ref = reports()
    model = forecasts()
    shifted = model.iloc[:1].assign(valid_time=END + pd.Timedelta(minutes=30))
    model = pd.concat([model, shifted], ignore_index=True)
    clean, note = prepare_aprfc_observations(ref, ELEMENT)
    assert clean.precip_total.tolist() == [0.25, 0.]
    assert clean.aprfc_reported_precip_total.tolist() == [5., 4.]
    assert 'retained 2 of 4' in note
    pairs = build_verification_pairs(model, ref, 'rrfs', 'aprfc', ELEMENT, obs_time_tolerance='1h')
    assert pairs.obs_value.tolist() == [0.25, 0.]
    assert pairs.verification_source.eq('aprfc').all()
    assert pairs.verification_eligible.all()
    assert pairs.obs_time_offset_minutes.eq(0).all()
    assert pairs.obs_window_start.eq(pairs.model_window_start).all()
    assert pairs.obs_window_end.eq(pairs.model_window_end).all()
    assert pairs.aprfc_reported_precip_total.tolist() == [5., 4.]
    comparison, _ = comparison_cases(model, model, ref, 'rrfs', 'hrrr', ELEMENT, obs_source='aprfc')
    assert sorted(comparison.obs_value) == [0., 0.25]
    assert comparison.verification_source.eq('aprfc').all()
    storm = build_storm_cases(model, ref, 'rrfs', 'aprfc', ELEMENT, INIT)
    assert sorted(storm.obs_value.dropna()) == [0., 0.25]
    assert storm.obs_value.isna().sum() == 3
    assert storm.loc[storm.obs_value.notna(), 'verification_source'].eq('aprfc').all()
    trend = valid_time_pairs(model, ref, 'rrfs', 'aprfc', ELEMENT, None, '1h')
    assert sorted(trend.obs_value) == [0., .25]
    quantiles = model.assign(qpf_p10=.1, qpf_p50=.4, qpf_p90=.8)
    prob = valid_time_pairs(quantiles, ref, 'nbmqmd', 'aprfc', ELEMENT, '50', '1h')
    assert sorted(prob.obs_value) == [0., .25]


def test_legacy_schema_is_rejected_and_aliases_are_deduplicated(tmp_path):
    ref = reports()
    old = ref.drop(columns=['verification_eligible','verification_precip_total'])
    write(tmp_path, 'aprfc', old)
    assert not coverage(tmp_path, 'aprfc', ELEMENT).spans
    assert 'Rearchive' in coverage(tmp_path, 'aprfc', ELEMENT).issues[0]
    with pytest.raises(ValueError, match='required QC fields'):
        build_verification_pairs(forecasts(), old, 'rrfs', 'aprfc', ELEMENT)
    alias = ref.iloc[:1].assign(stid='NDBCPAJN', verification_precip_total=.9)
    aliased = apply_station_crosswalk(pd.concat([ref, alias], ignore_index=True), {'NDBCPAJN':'PAJN'}, 'obs_station_id')
    pairs = build_verification_pairs(forecasts(), aliased, 'rrfs', 'aprfc', ELEMENT)
    assert pairs.loc[pairs.station_id.eq('PAJN'), 'obs_value'].tolist() == [.25]


@pytest.fixture
def archive(tmp_path):
    ref = reports()
    # True timestamp-with-timezone values, including an exact midnight report.
    midnight = ref.iloc[:1].assign(end_time=INIT, start_time=INIT-pd.Timedelta(hours=6))
    outside = midnight.assign(end_time=INIT-pd.Timedelta(hours=6), start_time=INIT-pd.Timedelta(hours=12))
    ref = pd.concat([ref, midnight], ignore_index=True)
    for col in ['start_time', 'end_time']:
        ref[col] = ref[col].dt.tz_localize('UTC')
        outside[col] = outside[col].dt.tz_localize('UTC')
    write(tmp_path, 'aprfc', ref)
    # Legacy month should not enter result, even when unioned with current schema.
    write(tmp_path, 'aprfc', outside.drop(columns=['verification_eligible','verification_precip_total']), '2026_11')
    write(tmp_path, 'rrfs', forecasts())
    write(tmp_path, 'hrrr', forecasts().assign(precip_6h=.3))
    meta = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': reports().stid, 'latitude': [58.35,58.42,64.8,61.2],
                  'longitude': [-134.57,-135.71,-147.7,-149.9]}).to_csv(meta, index=False)
    return tmp_path, meta


def test_archive_loaders_use_qc_values_and_no_time_padding(archive):
    root, _ = archive
    day = END.date()
    m, ref, note = fetch_data('Aggregate Verification', 'rrfs', 'aprfc', day, day, list(reports().stid),
                              [], None, {}, None, element=ELEMENT, archive_root=root)
    assert sorted(ref.precip_total) == [0., .25, .25]
    assert ref.end_time.min() == INIT
    assert 'excluded 2' in note
    assert len(build_verification_pairs(m, ref, 'rrfs', 'aprfc', ELEMENT)) == 2
    a,b,ref,notes = load_comparison_data(root, 'rrfs', 'hrrr', 'aprfc', ELEMENT,
                                         pd.Timestamp('2026-11-30'), END, list(reports().stid))
    assert sorted(ref.precip_total) == [0., .25, .25]
    assert any('excluded 3' in note for note in notes)
    assert len(comparison_cases(a,b,ref,'rrfs','hrrr',ELEMENT,obs_source='aprfc')[0]) == 2
    _, ref, note = fetch_data('Aggregate Verification', 'rrfs', 'aprfc', day, day, ['PAFA'],
                               [], None, {}, None, element=ELEMENT, archive_root=root)
    assert ref.empty and 'retained 0 of 1' in note


def test_aprfc_options_and_results_on_all_pages(archive):
    root, meta = archive
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=40)
    app.secrets['local'] = {'archive_root': str(root), 'metadata_path': str(meta)}
    app.run()
    for page, prefix in [('1_Map_Explorer','map'), ('2_Aggregate_Verification','aggregate')]:
        app.switch_page(f'pages/{page}.py').run()
        app.selectbox(key=f'{prefix}_ui_model').set_value('rrfs').run()
        app.selectbox(key=f'{prefix}_ui_element').set_value(ELEMENT).run()
        assert APRFC_LABEL in app.selectbox(key=f'{prefix}_ui_obs').options
        app.selectbox(key=f'{prefix}_ui_obs').set_value('aprfc').run()
        assert not any('Observation time tolerance' in x.label for x in app.number_input)
        if prefix == 'aggregate':
            app.text_input(key='aggregate_station_ids_input').set_value('PAJN,PAGS,PAFA')
        label = 'Build Station Metric Map' if prefix == 'map' else 'Run Selected-Site Verification'
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not app.error
        cases = app.session_state.map_chart_cases if prefix=='map' else app.session_state.aggregate_merged
        assert sorted(cases.obs_value) == [0., .25]

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value('rrfs').run()
    app.selectbox(key='storm_Element').set_value(ELEMENT).run()
    app.selectbox(key='storm_Verification Source').set_value('aprfc').run()
    next(b for b in app.button if b.label == 'Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    cases = app.session_state.storm_result['cases']
    assert sorted(cases.obs_value.dropna()) == [0., .25]

    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_model_a').set_value('rrfs').run()
    app.selectbox(key='compare_model_b').set_value('hrrr').run()
    app.selectbox(key='compare_element').set_value(ELEMENT).run()
    app.selectbox(key=f'compare_obs_{ELEMENT}').set_value('aprfc').run()
    app.checkbox(key='compare_filtered_stations').set_value(True).run()
    app.button(key='compare_run').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.comparison_result['cases'].obs_value) == [0., .25]

    app.switch_page('pages/5_Verification_Scorecard.py').run()
    app.selectbox(key='scorecard_Element').set_value(ELEMENT).run()
    app.selectbox(key='scorecard_Verification source').set_value('aprfc').run()
    next(b for b in app.button if b.label == 'Build scorecard').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.scorecard_run[1]['rrfs'].obs_value) == [0., .25]
