"""User-facing help, network labels, and session-wide archived lead selections."""
from pathlib import Path
import sys
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))
from forecast_lead_controls import LeadSelection, lead_mask, SHARED_KEY
from page_help import HELP, ETS_HELP, FSS_HELP, ETS_EXAMPLE, FSS_EXAMPLE, SKILL_INTERPRETATION
from synoptic_networks import network_catalog, network_names, fetch_network_catalog
from station_metadata import filter_station_metadata
from data_loader import fetch_data
from comparison import comparison_cases
from test_forecast_cadence import frame, write


def test_network_catalog_and_metadata_names(monkeypatch):
    payload = {'SUMMARY': {'RESPONSE_CODE': 1}, 'MNET': [
        {'ID': 1234, 'SHORTNAME': 'TEST', 'LONGNAME': 'Example weather network'},
        {'ID': 25, 'SHORTNAME': 'SNOTEL', 'LONGNAME': 'Snow Telemetry'},
        {'ID': 23}, {'LONGNAME': 'Missing ID'}]}
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return payload
    def get(url, **kwargs):
        assert url == 'https://api.synopticdata.com/v2/networks'
        assert kwargs['params']['token'] == 'test-token'
        return Response()
    monkeypatch.setattr('synoptic_networks.requests.get', get)
    catalog = fetch_network_catalog('test-token')
    assert catalog == network_catalog(payload)
    assert network_catalog({'SUMMARY': {'RESPONSE_CODE': 2}}) == {}
    metadata = pd.DataFrame({'station_id': ['A', 'B', 'C', 'D', 'E'],
        'mnet_id': [1234., 1234., 25., 332., 8888.],
        'network_name': ['Local metadata name', None, None, None, None]})
    names = network_names(metadata, catalog)
    assert names['1234'] == 'Local metadata name'
    assert names['25'] == 'SNOTEL — Snow Telemetry'
    assert names['332'] == 'Marine Exchange Alaska (MXAK)'
    assert '8888' not in names
    assert filter_station_metadata(metadata, ['1234']).station_id.tolist() == ['A', 'B']


def test_all_page_help_and_bidirectional_shared_lead_range(tmp_path, monkeypatch):
    def check_walkthrough(image_count, skill_examples=()):
        assert not app.exception, [e.value for e in app.exception]
        help_panel = next(e for e in app.expander if e.label == 'Help: using this page')
        assert any(e.value == '**Worked walkthrough**' for e in help_panel.markdown)
        images = help_panel.get('imgs')
        assert len(images) == image_count
        for element in images:
            assert element.proto.imgs[0].caption.startswith('Synthetic example.')
        actual_examples = {element.value for element in help_panel.markdown}
        assert actual_examples & {ETS_EXAMPLE, FSS_EXAMPLE, SKILL_INTERPRETATION} == set(skill_examples)
        return help_panel

    monkeypatch.delenv('SYNOPTIC_TOKEN', raising=False)
    metadata = tmp_path / 'stations.csv'
    pd.DataFrame({'station_id': ['A', 'B', 'C'], 'latitude': [58., 59., 60.],
        'longitude': [-134., -135., -136.], 'mnet_id': [25, 332, 8888],
        'network_name': ['Snow Telemetry', None, None]}).to_csv(metadata, index=False)
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30)
    app.secrets['local'] = {'archive_root': str(tmp_path), 'metadata_path': str(metadata)}
    app.run()
    home_help = check_walkthrough(2)
    assert [tab.label for tab in home_help.tabs] == [
        'Case-specific verification', 'Bulk verification', 'Practice and share']
    app.switch_page('pages/1_Map_Explorer.py').run()
    all_skill_examples = (ETS_EXAMPLE, FSS_EXAMPLE, SKILL_INTERPRETATION)
    check_walkthrough(1, all_skill_examples)
    assert app.multiselect(key='map_networks').options == [
        '25 — Snow Telemetry', '332 — Marine Exchange Alaska (MXAK)', '8888 — Name unavailable']
    app.multiselect(key='map_networks').set_value(['332']).run()
    app.selectbox(key='map_ui_forecast_projection_start').set_value('Day 2')
    app.selectbox(key='map_ui_forecast_projection_end').set_value('Day 3').run()
    assert app.session_state[SHARED_KEY].bounds == (24, 72)
    examples = {
        'aggregate_ui': all_skill_examples, 'compare': all_skill_examples,
        'scorecard': (ETS_EXAMPLE,), 'storm': (ETS_EXAMPLE,),
    }
    for file, key in [('2_Aggregate_Verification', 'aggregate_ui'),
                      ('4_Model_Comparison', 'compare'),
                      ('5_Verification_Scorecard', 'scorecard'),
                      ('3_Storm_Zoom', 'storm'),
                      ('6_Snowfall_Verification', 'snowfall')]:
        app.switch_page(f'pages/{file}.py').run()
        check_walkthrough(1, examples.get(key, ()))
        assert app.selectbox(key=f'{key}_forecast_projection_start').value == 'Day 2'
        assert app.selectbox(key=f'{key}_forecast_projection_end').value == 'Day 3'
        assert app.session_state[SHARED_KEY].include_lower is False
    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_lead_selection_mode').set_value('custom').run()
    app.number_input(key='compare_lead_min').set_value(24)
    app.number_input(key='compare_lead_max').set_value(60).run()
    app.switch_page('pages/1_Map_Explorer.py').run()
    assert not app.exception
    assert app.selectbox(key='map_ui_lead_selection_mode').value == 'custom'
    assert app.number_input(key='map_lead_min').value == 24
    assert app.number_input(key='map_lead_max').value == 60
    assert app.multiselect(key='map_networks').value == ['332']
    assert app.session_state[SHARED_KEY].include_lower
    app.checkbox(key='map_ui_use_all_forecast_hours').set_value(True).run()
    app.switch_page('pages/5_Verification_Scorecard.py').run()
    assert app.checkbox(key='scorecard_use_all_forecast_hours').value
    assert app.session_state[SHARED_KEY].bounds is None
    app.checkbox(key='scorecard_use_all_forecast_hours').set_value(False).run()
    assert app.number_input(key='scorecard_lead_max').value == 60
    assert app.number_input(key='scorecard_lead_min').value == 24


def test_day_ranges_filter_actual_leads_across_loaders(tmp_path):
    m = frame([24., 24.5, 48., 48.5])
    write(tmp_path, 'nbm', m)
    obs = pd.DataFrame({'stid': ['A'] * len(m), 'valid_time': m.valid_time,
                        'obs_wind_speed_kts': m.wind_speed_kt})
    write(tmp_path, 'obs', obs)
    selected = LeadSelection(start='Day 2', end='Day 2')
    assert selected.bounds == (24, 48)
    assert m.loc[lead_mask(m.forecast_hour, selected.bounds, selected.include_lower)].forecast_hour.tolist() == [24.5, 48.]
    for mode in ['Aggregate Verification', 'Storm Specific Zoom']:
        loaded, _, _ = fetch_data(mode, 'nbm', 'obs', m.valid_time.min().date(),
            m.valid_time.max().date(), ['A'], None, m.init_time.iloc[0], {}, None,
            'wind', tmp_path, forecast_lead_range=selected.bounds,
            include_lower_lead=selected.include_lower)
        assert sorted(loaded.forecast_hour.tolist()) == [24.5, 48.]
    for include, expected in [(False, [24.5, 48.]), (True, [24., 24.5, 48.])]:
        cases, _ = comparison_cases(m, m, obs, 'nbm', 'nbm', 'wind',
            lead_min=24, lead_max=48, include_lower_lead=include)
        assert sorted(cases.a_forecast_hour.tolist()) == expected


def test_help_content_is_specific_and_explains_score_limitations():
    assert set(HELP) == {'home', 'map', 'aggregate', 'storm', 'compare', 'scorecard', 'snowfall'}
    assert len({value[0] for value in HELP.values()}) == 7
    assert 'chance' in ETS_HELP and 'negative' in ETS_HELP
    assert 'station-based' in FSS_HELP and 'undefined' in FSS_HELP and 'radius' in FSS_HELP
