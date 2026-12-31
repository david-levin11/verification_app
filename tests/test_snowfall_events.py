from datetime import time
from io import BytesIO
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'web_app'))
from refs_members import REFS_MEMBERS
from snowfall_events import (ALL_SNOW, INTERVAL_SUM, MEMBER_TOTALS, describe_spread, event_products,
                             load_event_forecasts, match_event_reports, read_event, score_event_pairs)


def write_archive(root, model, element, records, month='2026_11'):
    path = root / model / element / f'{month}_archive.parquet'
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame.from_records(records).to_parquet(path)


def record(station, init, valid, **fields):
    return dict(station_id=station, init_time=init, valid_time=valid,
                forecast_hour=(valid-init).total_seconds()/3600, **fields)


def test_legacy_curated_reports_preserve_zero_and_leave_window_unknown():
    reports, dates = read_event(BytesIO(b'''stationname,Lat,Lon,snowfall,ObType,datetime
Palmer,61,-149,0,LSR,11/20/2026
offshore,60,-151,,LSR,
Palmer repeated,61,-149,0,LSR,
'''), 'SnowfallObs_20261119.csv')
    assert dates is None
    assert reports.observed_in.iloc[0] == 0
    assert reports.issue.tolist() == ['', 'Missing or invalid snowfall', 'Repeated coordinates and snowfall amount']
    assert reports.datetime.iloc[0] == '11/20/2026'


def test_full_event_and_shifted_runs_with_native_snow_and_qpf(tmp_path):
    end = pd.Timestamp('2026-12-01 00:00')
    init = end - pd.Timedelta(hours=48)
    other = init + pd.Timedelta(hours=6)
    write_archive(tmp_path, 'nbm', 'snow24hr', [
        record('A', init, end, snow_p50=8),
        record('A', other, end + pd.Timedelta(hours=1), snow_p50=9),
        record('B', init, end, snow_p50=2),
    ])
    write_archive(tmp_path, 'nbm', 'snow6hr', [
        record('A', init, end - pd.Timedelta(hours=shift), snow_p50=100) for shift in (0, 6, 12, 18)
    ])
    write_archive(tmp_path, 'rrfs', 'precip6hr', [
        record(station, init, end - pd.Timedelta(hours=shift), precip_6h=.2)
        for station, shifts in [('A', (0, 6, 12, 18)), ('B', (0, 6, 18))]
        for shift in shifts
    ])
    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                             pd.Timedelta(0), 10)
    assert not notes
    assert set(forecasts['product']) == {'NBM p50 snowfall', 'RRFS QPF × 10:1'}
    derived = forecasts.loc[forecasts.assumption.eq(ALL_SNOW)]
    assert derived.station_id.tolist() == ['A']
    assert derived.forecast_in.tolist() == [8]
    assert forecasts.loc[forecasts.assumption.eq('') & forecasts.station_id.eq('A'), 'forecast_in'].tolist() == [8]
    shifted, _ = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                       pd.Timedelta(hours=1), 10)
    assert shifted.loc[shifted.init_time.eq(other), 'offset_minutes'].tolist() == [60]
    assert shifted.loc[shifted.init_time.eq(other), 'actual_lead_hours'].tolist() == [43]

    reports, dates = read_event(BytesIO(b'''stationname,Lat,Lon,snowfall,ObType,event_start_utc,event_end_utc
Nearby report,61.01,179.99,7,LSR,2026-11-30T00:00Z,2026-12-01T00:00Z
B,63,160,3,COOP,2026-11-30T00:00Z,2026-12-01T00:00Z
Too far,62,145,0,LSR,2026-11-30T00:00Z,2026-12-01T00:00Z
'''), 'sample.csv')
    assert dates[-1] == end
    metadata = pd.DataFrame(dict(station_id=['A', 'B'], latitude=[61, 63], longitude=[-179.99, 160]))
    matched, pairs = match_event_reports(reports, shifted, metadata, 5)
    assert matched.forecast_station.iloc[0] == 'A'
    assert matched.forecast_station.iloc[1:].isna().all()
    assert matched.match_distance_km.iloc[0] < 2
    shared, scores = score_event_pairs(pairs, shared=True)
    assert shared.csv_row.unique().tolist() == [2]
    assert scores.reports.tolist() == [1, 1, 1]
    _, all_scores = score_event_pairs(pairs, shared=False)
    assert sorted(all_scores.reports) == [1, 1, 1]


def test_nbm_keeps_missing_native_percentile_leads_blank(tmp_path):
    end = pd.Timestamp('2026-11-19 18:00')
    native_init = end - pd.Timedelta(hours=83)
    interval_init = end - pd.Timedelta(hours=101)
    write_archive(tmp_path, 'nbm', 'snow24hr', [record('A', native_init, end, snow_p50=4)])
    write_archive(tmp_path, 'nbm', 'snow6hr', [
        record('A', interval_init, end - pd.Timedelta(hours=shift), snow_p50=2)
        for shift in (0, 6, 12, 18, 24)
    ])
    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                            pd.Timedelta(0), 10)
    assert not notes
    assert forecasts.actual_lead_hours.tolist() == [83]
    assert forecasts.amount_method.tolist() == ['Archived accumulation']
    assert forecasts.forecast_in.tolist() == [4]
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 30,
                                            pd.Timedelta(0), 10)
    assert forecasts.empty
    assert 'no native 30-hour forecasts' in notes[0]


def test_known_native_percentile_duration_requires_native_file(tmp_path):
    end = pd.Timestamp('2026-11-19 18:00')
    init = end - pd.Timedelta(hours=48)
    write_archive(tmp_path, 'nbmqmd', 'precip6hr', [
        record('A', init, end - pd.Timedelta(hours=shift), qpf_p50=0.25)
        for shift in range(0, 48, 6)
    ])
    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                            pd.Timedelta(0), 10)
    assert forecasts.empty
    assert 'no native 24-hour forecasts' in notes[0]

    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 48,
                                            pd.Timedelta(0), 10)
    assert not notes
    assert forecasts.amount_method.tolist() == [INTERVAL_SUM]
    assert forecasts.forecast_in.tolist() == [20]


def test_matching_skips_closer_model_specific_station(tmp_path):
    end = pd.Timestamp('2026-11-19 18:00')
    init = end - pd.Timedelta(hours=30)
    write_archive(tmp_path, 'nbm', 'snow24hr', [record('PAAQ', init, end, snow_p50=8)])
    write_archive(tmp_path, 'ndfd', 'snow6hr', [
        record(station, init, end-pd.Timedelta(hours=shift), snow6hr=2)
        for station in ('G8006', 'PAAQ') for shift in (0, 6, 12, 18)
    ])
    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24, pd.Timedelta(0), 10)
    assert not notes
    reports, _ = read_event(BytesIO(b'stationname,Lat,Lon,snowfall,ObType\nPalmer,61.57,-149.1,7.5,LSR\n'),
                            'Palmer.csv')
    metadata = pd.DataFrame(dict(station_id=['G8006', 'PAAQ'], latitude=[61.56983, 61.5951],
                                 longitude=[-149.10017, -149.0917]))
    matched, pairs = match_event_reports(reports, forecasts, metadata, 7, selected_products=products)
    assert matched.forecast_station.tolist() == ['PAAQ']
    assert set(pairs['product']) == {'NBM p50 snowfall', 'NDFD snowfall'}
    assert pairs.forecast_station.tolist() == ['PAAQ', 'PAAQ']

    matched, pairs = match_event_reports(reports, forecasts, metadata, 1, selected_products=products)
    assert matched.forecast_station.isna().all()
    assert pairs.empty

    ndfd = forecasts.loc[forecasts.product_source.eq('NDFD snowfall')]
    matched, _ = match_event_reports(reports, ndfd, metadata, 7)
    assert matched.forecast_station.tolist() == ['G8006']
    matched, pairs = match_event_reports(reports, ndfd, metadata, 7, selected_products=products)
    assert matched.forecast_station.isna().all()
    assert pairs.empty


def test_ndfd_recovers_legacy_run_times_and_respects_explicit_times(tmp_path):
    end = pd.Timestamp('2026-12-02 00:00')
    old_init = end - pd.Timedelta(hours=48)
    new_init = end - pd.Timedelta(hours=24)
    for element, amount in [('snow6hr', 2), ('precip6hr', 0.2)]:
        older, newer = [], []
        for shift in (0, 6, 12, 18):
            valid = end - pd.Timedelta(hours=shift)
            legacy = record('A', old_init, valid, **{element: amount})
            del legacy['init_time']
            older.append(legacy)
            explicit = record('A', new_init, valid, **{element: amount * 1.5})
            explicit['forecast_hour'] += 6
            newer.append(explicit)
        write_archive(tmp_path, 'ndfd', element, older)
        write_archive(tmp_path, 'ndfd', element, newer, '2026_12')

    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, notes = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                            pd.Timedelta(0), 10)
    assert not notes
    assert set(forecasts['product']) == {'NDFD snowfall', 'NDFD QPF × 10:1'}
    for _, runs in forecasts.groupby('product'):
        runs = runs.sort_values('init_time')
        assert runs.init_time.tolist() == [old_init, new_init]
        assert runs.actual_lead_hours.tolist() == [48, 24]
        np.testing.assert_allclose(runs.forecast_in, [8, 12])


def test_old_cumulative_snow_uses_exact_endpoints(tmp_path):
    end = pd.Timestamp('2026-11-19 18:00')
    init = end - pd.Timedelta(hours=30)
    write_archive(tmp_path, 'hrrr', 'snow6hr', [
        record(station, init, init + pd.Timedelta(hours=lead), snow_accum=np.float64(lead / 6))
        for station, leads in [('A', (6, 12, 18, 24, 30)), ('B', (12, 18, 24, 30))]
        for lead in leads
    ])
    products = event_products(tmp_path, tmp_path / 'refs')
    forecasts, _ = load_event_forecasts(tmp_path, tmp_path / 'refs', products, end, 24,
                                        pd.Timedelta(0), 10)
    assert forecasts.station_id.tolist() == ['A']
    assert forecasts.forecast_in.tolist() == [4]


def test_refs_quantiles_use_complete_member_totals_and_mark_interval_sums(tmp_path):
    end = pd.Timestamp('2026-11-19 18:00')
    cycle = end - pd.Timedelta(hours=30)
    refs_root = tmp_path / 'derived'
    write_archive(refs_root.parent, refs_root.name, 'snow6hr', [
        dict(station_id=station, ensemble_init_time=cycle, valid_time=end - pd.Timedelta(hours=shift),
             ensemble_forecast_hour=30-shift, value_column='snow_6h', n_expected=14, n_available=14,
             complete=True, p10=0., p50=1., p90=2.)
        for station in ('A', 'B') for shift in (0, 6, 12, 18)
    ])
    # Every member reverses its high/low interval values, so their event totals
    # agree even though the per-interval percentile spread is wide.
    by_source = {}
    for member in REFS_MEMBERS.values():
        init = cycle - pd.Timedelta(hours=member.lag_hours)
        for station in ('A', 'B'):
            for index, shift in enumerate((0, 6, 12, 18)):
                if station == 'B' and member.source == 'hrrr' and member.lag_hours == 6 and shift == 6:
                    continue
                value = float((index + int(member.member_id.endswith('003'))) % 2) * 2
                by_source.setdefault(member.source, []).append(
                    record(station, init, end - pd.Timedelta(hours=shift),
                           member_id=member.member_id, snow_6h=value))
    for source, records in by_source.items():
        write_archive(tmp_path, source, 'snow6hr', records)
    products = {'REFS snowfall': ('refs', ('snow6hr',))}
    forecasts, notes = load_event_forecasts(tmp_path, refs_root, products, end, 24, pd.Timedelta(0), 10, '90')
    assert not notes
    forecasts = forecasts.sort_values('station_id')
    assert forecasts.amount_method.tolist() == [MEMBER_TOTALS, INTERVAL_SUM]
    assert forecasts.member_count.iloc[0] == 14
    assert forecasts.forecast_in.tolist() == [4, 8]
    spread = describe_spread(forecasts.assign(observed_in=[4, 7]))
    assert spread.spread_position.tolist() == ['p5–p95 (tied)', 'Within summed p10–p90 amounts']
    assert spread.rank_low.iloc[0] == 5
    assert pd.isna(spread.observed_percentile.iloc[1])


def test_snowfall_page_loads_archived_event_and_displays_run(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    end = pd.Timestamp('2026-11-19 18:00')
    init = end - pd.Timedelta(hours=30)
    write_archive(tmp_path, 'nbm', 'snow24hr', [record('A', init, end, snow_p10=4, snow_p50=8, snow_p90=12)])
    write_archive(tmp_path, 'ndfd', 'snow6hr', [
        record('A', init - pd.Timedelta(hours=6), end - pd.Timedelta(hours=shift), snow6hr=2)
        for shift in (0, 6, 12, 18)
    ])
    import chart_downloads
    import station_map
    import storm_visuals

    map_calls, legend_limits = [], []
    original_map = station_map._station_map
    original_colorbar = storm_visuals.map_colorbar

    def capture_map(**kwargs):
        map_calls.append(kwargs)
        return original_map(**kwargs)

    def capture_legend(metric, limits, *args, **kwargs):
        fig = original_colorbar(metric, limits, *args, **kwargs)
        legend_limits.append(fig.axes[0].get_xlim())
        return fig

    monkeypatch.setattr(station_map, '_station_map', capture_map)
    monkeypatch.setattr(storm_visuals, 'map_colorbar', capture_legend)
    spread_panels, trend_counts = [], []
    render_chart = chart_downloads.render_chart

    def capture_spread(fig, name):
        if name == 'snowfall-forecast-trends':
            score, counts = fig.axes
            assert counts.get_ylabel() == 'Reports'
            assert counts.get_shared_x_axes().joined(score, counts)
            trend_counts[:] = [line.get_ydata().tolist() for line in counts.lines]
        if name == 'snowfall-spread-by-lead':
            spread_panels[:] = [(ax.get_title(loc='left'), [line.get_label() for line in ax.lines])
                                for ax in fig.axes]
            assert all(fig.axes[0].get_shared_x_axes().joined(fig.axes[0], ax) for ax in fig.axes[1:])
            assert all(fig.axes[0].get_shared_y_axes().joined(fig.axes[0], ax) for ax in fig.axes[1:])
        return render_chart(fig, name)

    monkeypatch.setattr(chart_downloads, 'render_chart', capture_spread)
    events = tmp_path / 'events'
    events.mkdir()
    (events / 'Anchorage_Snowfall_Valid_202611181730_202611191800.csv').write_text(
        'stationname,Lat,Lon,snowfall,ObType\nAnchorage report,61.0,-149.0,7,LSR\n'
        'Unmatched report,64.0,-149.0,2,LSR\n')
    metadata = tmp_path / 'stations.csv'
    metadata.write_text('station_id,latitude,longitude\nA,61,-149\n')
    entrypoint = Path(__file__).resolve().parents[1] / 'web_app' / 'app.py'
    app = AppTest.from_file(str(entrypoint), default_timeout=20)
    app.secrets['local'] = dict(archive_root=str(tmp_path), metadata_path=str(metadata),
                                snowfall_events_root=str(events))
    app.run()
    app.switch_page('pages/6_Snowfall_Verification.py').run()
    assert not app.exception
    exact = next(box for box in app.checkbox if box.label == 'Use exact CSV event window')
    assert exact.value
    exact.set_value(False).run()
    times = {field.label: field for field in app.selectbox}
    for label in ('Start time (UTC)', 'End time (UTC)'):
        assert times[label].options == [f'{hour:02d}Z' for hour in range(24)]
    assert times['Start time (UTC)'].value == time(17)
    assert times['End time (UTC)'].value == time(18)
    times['Start time (UTC)'].set_value(time(18)).run()
    next(box for box in app.checkbox if box.label == 'Use exact CSV event window').set_value(True).run()
    assert not app.time_input
    next(box for box in app.selectbox if box.label == 'Forecast percentile for scores').set_value('90').run()
    run = next(button for button in app.button if button.label == 'Run snowfall verification')
    run.click().run()
    assert not app.exception
    assert any(item.value == 'Forecast trends' for item in app.subheader)
    scores = next(item.value for item in app.dataframe if 'bias_in' in item.value.columns)
    assert scores.bias_in.tolist() == [5, 1]
    assert trend_counts == [[1], [1]]
    assert scores.observed_start_utc.iloc[0] == pd.Timestamp('2026-11-18 17:30')
    assert scores.observed_end_utc.iloc[0] == end
    spread = next(item.value for item in app.dataframe if 'spread_position' in item.value.columns)
    assert spread.spread_position.tolist() == ['p40.0 (interpolated)']
    assert any(item.value == 'Forecast spread by lead time' for item in app.subheader)
    assert scores.actual_lead_hours.tolist() == [30, 36]
    assert app.get('component_instance')
    assert spread_panels == [
        ('NBM snowfall', ['Observed (7 in)', 'p10', 'p50', 'p90']),
        ('NDFD snowfall', ['Observed (7 in)', 'Forecast']),
    ]
    assert legend_limits[-1] == (-8., 8.)
    original_records = map_calls[-1]['records']
    assert len(original_records) == 2
    assert original_records[1]['fill_color'] == [130, 140, 150, 220]
    assert map_calls[-1]['colorbar_png']
    mode = next(box for box in app.selectbox if box.label == 'Color scale')
    mode.set_value('Fit to data').run()
    assert not app.exception
    assert legend_limits[-1] == (-5., 5.)
    next(box for box in app.selectbox if box.label == 'Color scale').set_value('Custom').run()
    next(field for field in app.number_input if field.label == 'Color limit ± (in)').set_value(2.).run()
    assert not app.exception
    assert legend_limits[-1] == (-2., 2.)
    custom_records = map_calls[-1]['records']
    assert custom_records[0]['fill_color'] != original_records[0]['fill_color']
    assert custom_records[0]['tooltip_lines'] == original_records[0]['tooltip_lines']
    assert custom_records[1] == original_records[1]
    assert any('above the color limits' in item.value for item in app.caption)
    assert next(item.value for item in app.dataframe if 'bias_in' in item.value.columns).equals(scores)
    run_picker = next(box for box in app.selectbox if box.label == 'Forecast run')
    assert all(':00' not in option for option in run_picker.options)
    run_picker.set_value(1).run()
    assert not app.exception
    assert legend_limits[-1] == (-2., 2.)
    assert len(spread_panels) == 2
    assert any(item.value == 'Forecast spread by lead time' for item in app.subheader)

    # A shared exact ending lead constrains complete totals, not the four
    # smaller interval leads that make up an NDFD accumulation.
    app.checkbox(key='snowfall_use_all_forecast_hours').set_value(False).run()
    app.selectbox(key='snowfall_lead_selection_mode').set_value('custom').run()
    app.number_input(key='snowfall_lead_min').set_value(36)
    app.number_input(key='snowfall_lead_max').set_value(36).run()
    next(button for button in app.button if button.label == 'Run snowfall verification').click().run()
    assert not app.exception
    assert any('NBM snowfall: no complete snowfall forecasts' in warning.value for warning in app.warning)
    next(box for box in app.multiselect if box.label == 'Forecast products').set_value(['NDFD snowfall']).run()
    next(button for button in app.button if button.label == 'Run snowfall verification').click().run()
    assert not app.exception
    later_scores = next(item.value for item in app.dataframe if 'bias_in' in item.value.columns)
    assert later_scores.actual_lead_hours.tolist() == [36]
    assert later_scores.bias_in.tolist() == [1]
