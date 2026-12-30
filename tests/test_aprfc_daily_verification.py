"""24-hour APRFC verification: native priority and strictly complete rolling windows."""
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from aprfc_observations import (APRFC_LABEL, COMPONENT_COLUMNS, NATIVE_24HR, ROLLING_24HR,
                                build_aprfc_24hr_observations,
                                prepare_aprfc_observations)
from archive_availability import coverage
from comparison import comparison_cases
from comparison_loader import load_comparison_data
from data_loader import fetch_data
from pairing import build_verification_pairs
from scorecard import valid_time_pairs
from storm_analysis import build_storm_cases

ELEMENT = 'precip24hr'
DAY = pd.Timestamp('2026-12-01')
INIT = pd.Timestamp('2026-11-30 00:00')
END = DAY + pd.Timedelta(hours=12)


def report(station, end, hours, amount, eligible=True, raw=None):
    return dict(stid=station, start_time=end-pd.Timedelta(hours=hours), end_time=end,
                precip_total=amount if raw is None else raw, verification_precip_total=amount,
                verification_eligible=eligible, precip_units='in', verification_qc_reason='test')


def components(station='PAJN', end=END, amounts=(.1,.2,.3,.4)):
    return pd.DataFrame([report(station, end-pd.Timedelta(hours=lag), 6, amount, raw=99.)
                         for lag,amount in zip([18,12,6,0], amounts)])


def native(station='PAJN', amount=1.02, end=END, eligible=True):
    return pd.DataFrame([report(station,end,24,amount,eligible,raw=5.)])


def make_total(native_rows, six, start=END, end=END):
    return build_aprfc_24hr_observations(native_rows,six,start,end)[0]


def test_native_priority_even_when_four_reports_disagree_or_are_missing():
    daily = native()
    for six in (components(), components().iloc[:2], pd.DataFrame()):
        total = make_total(daily,six)
        assert len(total) == 1
        assert total.aprfc_24hr_method.tolist() == [NATIVE_24HR]
        assert total.precip_total.tolist() == [1.02]
        assert total.aprfc_reported_precip_total.tolist() == [5.]
    assert make_total(native(amount=0), pd.DataFrame()).precip_total.tolist() == [0.]


@pytest.mark.parametrize('hour',[0,6,12,18])
def test_build_exact_complete_rolling_totals_for_every_synoptic_endpoint(hour):
    end = DAY + pd.Timedelta(hours=hour)
    six = components(end=end)
    # Native daily data for a different endpoint or absent; never retime it.
    total = make_total(pd.DataFrame(), six, end, end)
    assert total.end_time.tolist() == [end]
    assert total.start_time.tolist() == [end-pd.Timedelta(hours=24)]
    assert total.precip_total.tolist() == pytest.approx([1.])
    assert total.aprfc_24hr_method.tolist() == [ROLLING_24HR]
    assert total.aprfc_6hr_component_count.tolist() == [4]
    assert total[COMPONENT_COLUMNS].iloc[0].tolist() == [.1,.2,.3,.4]
    assert total.aprfc_reported_precip_total.isna().all()
    assert prepare_aprfc_observations(total, ELEMENT)[0].precip_total.tolist() == pytest.approx([1.])


@pytest.mark.parametrize('change',[
    {'verification_eligible':False}, {'verification_eligible':None},
    {'verification_eligible':'true'}, {'verification_precip_total':np.nan},
    {'verification_precip_total':-1.}, {'verification_precip_total':np.inf},
    {'precip_units':'mm'}, {'start_time':END-pd.Timedelta(hours=5)},
    {'stid':'PAGS'},
])
def test_invalid_or_different_station_component_prevents_rolling(change):
    rows = components()
    for key,value in change.items():
        if key == 'verification_eligible':
            rows[key] = rows[key].astype(object)
        rows.loc[3,key] = value
    assert make_total(pd.DataFrame(),rows).empty


def test_duplicates_gaps_and_future_components_cannot_satisfy_window():
    rows = components()
    # Three unique endpoints and a duplicate are insufficient.
    assert make_total(pd.DataFrame(),pd.concat([rows.iloc[:3],rows.iloc[[2]]])).empty
    # A shifted future interval cannot replace the missing interior interval.
    future = components(end=END+pd.Timedelta(hours=6)).iloc[[-1]]
    assert make_total(pd.DataFrame(),pd.concat([rows.drop(index=1),future])).empty
    # Same amount duplicates collapse; conflicting amount duplicates fail closed.
    assert len(make_total(pd.DataFrame(),pd.concat([rows,rows.iloc[[2]]]))) == 1
    conflicting = rows.iloc[[2]].assign(verification_precip_total=.99)
    result, summary = build_aprfc_24hr_observations(pd.DataFrame(),pd.concat([rows,conflicting]),END,END)
    assert result.empty and 'conflicting duplicate' in summary
    assert make_total(pd.DataFrame(),components(amounts=(0,0,0,0))).precip_total.tolist() == [0.]


def test_invalid_24hr_native_and_tampered_rolling_rejected():
    bad_daily = native(end=DAY+pd.Timedelta(hours=6))
    assert make_total(bad_daily,pd.DataFrame(),DAY,END).empty
    assert make_total(native(eligible=False),pd.DataFrame()).empty
    # An unavailable/invalid native value does not block complete eligible component reports.
    assert make_total(native(eligible=False),components()).aprfc_24hr_method.tolist() == [ROLLING_24HR]
    total = make_total(pd.DataFrame(),components())
    for changes in ({'aprfc_6hr_component_count':3}, {COMPONENT_COLUMNS[0]:np.nan},
                    {'verification_precip_total':2.}):
        assert prepare_aprfc_observations(total.assign(**changes),ELEMENT)[0].empty


def write(root, source, element, frame, month):
    directory = root / source / element
    directory.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(directory / f'{month}_archive.parquet', index=False)


@pytest.fixture
def archive(tmp_path):
    # PAJN has continuous coverage across month boundary with native priority at 12Z.
    # PAGS has a native report but incomplete 6h coverage. PAFA has no usable report.
    endpoints = pd.date_range(DAY-pd.Timedelta(hours=18),DAY+pd.Timedelta(hours=18),freq='6h')
    six = pd.DataFrame([report('PAJN',end,6,.25,raw=99.) for end in endpoints] +
                       [report('PAGS',end,6,.2,eligible=(end != DAY)) for end in endpoints] +
                       [report('PAFA',end,6,.8,eligible=False) for end in endpoints])
    daily = pd.concat([native(),native('PAGS',0.),native('PAFA',2.,eligible=False)], ignore_index=True)
    for frame in (six,daily):
        for col in ('start_time','end_time'):
            frame[col] = frame[col].dt.tz_localize('UTC')
    for month, frame in six.groupby(six.end_time.dt.strftime('%Y_%m')):
        write(tmp_path,'aprfc','precip6hr',frame,month)
    write(tmp_path,'aprfc',ELEMENT,daily,'2026_12')
    forecasts = pd.DataFrame([dict(station_id=station,init_time=INIT,valid_time=t,
                                  forecast_hour=(t-INIT).total_seconds()/3600,precip_accum_24hr=.9)
                              for t in pd.date_range(DAY,DAY+pd.Timedelta(hours=18),freq='6h')
                              for station in ('PAJN','PAGS','PAFA')])
    write(tmp_path,'nbm',ELEMENT,forecasts,'2026_11')
    write(tmp_path,'nbmqmd',ELEMENT,forecasts.assign(qpf_p10=.1,qpf_p25=.2,qpf_p50=.8,qpf_p75=1.2,qpf_p90=1.4),'2026_11')
    metadata=tmp_path/'stations.csv'
    pd.DataFrame(dict(station_id=['PAJN','PAGS','PAFA'],latitude=[58.35,58.42,64.8],
                      longitude=[-134.57,-135.71,-147.7])).to_csv(metadata,index=False)
    return tmp_path, metadata


def load(root, start=DAY.date(), end=DAY.date(), stations=('PAJN','PAGS','PAFA')):
    return fetch_data('Aggregate Verification','nbm','aprfc',start,end,list(stations),[],None,{},None,
                      element=ELEMENT,archive_root=root,obs_time_tolerance='6h')


def test_loaders_month_boundary_native_priority_and_exact_pairing(archive):
    root,_ = archive
    assert coverage(root,'aprfc',ELEMENT).spans
    model, obs, note = load(root)
    assert '2 eligible native 12Z totals' in note and '3 totals built' in note
    assert len(obs) == 5
    assert obs.end_time.min() == DAY
    assert obs.end_time.max() == DAY+pd.Timedelta(hours=18)
    assert obs.loc[obs.aprfc_24hr_method.eq(ROLLING_24HR),'precip_total'].eq(1.).all()
    assert obs.loc[obs.aprfc_24hr_method.eq(NATIVE_24HR),'precip_total'].tolist() == [1.02,0.]
    shifted = model.iloc[:1].assign(valid_time=DAY+pd.Timedelta(minutes=30))
    pairs = build_verification_pairs(pd.concat([model,shifted]),obs,'nbm','aprfc',ELEMENT,obs_time_tolerance='6h')
    assert len(pairs) == 5
    assert pairs.obs_time_offset_minutes.eq(0).all()
    assert pairs.obs_window_start.eq(pairs.model_window_start).all()
    assert pairs.obs_window_end.eq(pairs.model_window_end).all()
    assert sorted(pairs.obs_value) == [0.,1.,1.,1.,1.02]
    a,b,ref,notes = load_comparison_data(root,'nbm','nbmqmd','aprfc',ELEMENT,DAY.date(),DAY.date(),
                                        ['PAJN','PAGS','PAFA'],obs_time_tolerance='6h')
    assert any('3 totals built' in msg for msg in notes)
    shared,_ = comparison_cases(a,b,ref,'nbm','nbmqmd',ELEMENT,None,'50',obs_source='aprfc')
    assert len(shared) == 5 and 'aprfc_24hr_method' in shared
    storm=build_storm_cases(a,ref,'nbm','aprfc',ELEMENT,INIT)
    assert storm.obs_value.notna().sum() == 5 and len(storm)==12
    assert storm.loc[storm.obs_value.notna(),'aprfc_24hr_method'].notna().all()
    probability = valid_time_pairs(b,ref,'nbmqmd','aprfc',ELEMENT,'50','6h')
    assert len(probability)==5 and 'aprfc_24hr_method' in probability


def test_native_only_and_rolling_only_archive_coverage(archive):
    root,_ = archive
    native_file = root/'aprfc'/ELEMENT/'2026_12_archive.parquet'
    native_file.unlink()
    assert coverage(root,'aprfc',ELEMENT).spans
    _,obs,note = load(root)
    assert len(obs)==4 and obs.aprfc_24hr_method.eq(ROLLING_24HR).all()
    assert '0 eligible native' in note
    # Remove prior-month input, losing the early rolling windows. Native remains valid.
    (root/'aprfc'/'precip6hr'/'2026_11_archive.parquet').unlink()
    _,obs,_=load(root)
    assert obs.end_time.tolist() == [DAY+pd.Timedelta(hours=18)]
    write(root,'aprfc',ELEMENT,native(), '2026_12')
    (root/'aprfc'/'precip6hr'/'2026_12_archive.parquet').unlink()
    assert coverage(root,'aprfc',ELEMENT).spans
    _,obs,_=load(root)
    assert len(obs)==1 and obs.aprfc_24hr_method.eq(NATIVE_24HR).all()


def test_legacy_daily_archive_does_not_block_rolling(archive):
    root,_ = archive
    daily = native().drop(columns=['verification_eligible','verification_precip_total'])
    write(root,'aprfc',ELEMENT,daily,'2026_12')
    assert any('QC fields' in issue for issue in coverage(root,'aprfc',ELEMENT).issues)
    _,obs,note=load(root)
    assert len(obs)==4 and obs.aprfc_24hr_method.eq(ROLLING_24HR).all()
    assert 'Rearchive' in note


def test_aprfc_24hr_all_five_pages(archive):
    root,meta=archive
    app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=40)
    app.secrets['local']={'archive_root':str(root),'metadata_path':str(meta)}
    app.run()
    for page,prefix in [('1_Map_Explorer','map'),('2_Aggregate_Verification','aggregate')]:
        app.switch_page(f'pages/{page}.py').run()
        app.selectbox(key=f'{prefix}_ui_model').set_value('nbm').run()
        app.selectbox(key=f'{prefix}_ui_element').set_value(ELEMENT).run()
        assert APRFC_LABEL in app.selectbox(key=f'{prefix}_ui_obs').options
        app.selectbox(key=f'{prefix}_ui_obs').set_value('aprfc').run()
        assert not any('Observation time tolerance' in x.label for x in app.number_input)
        app.checkbox(key=f'{prefix}_ui_use_all_forecast_hours').set_value(True).run()
        if prefix=='aggregate':
            app.text_input(key='aggregate_station_ids_input').set_value('PAJN,PAGS,PAFA')
        label='Build Station Metric Map' if prefix=='map' else 'Run Selected-Site Verification'
        next(b for b in app.button if b.label==label).click().run()
        assert not app.exception and not app.error
        cases=app.session_state.map_chart_cases if prefix=='map' else app.session_state.aggregate_merged
        assert sorted(cases.obs_value)==[0.,1.,1.,1.,1.02]

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value('nbm').run()
    app.selectbox(key='storm_Element').set_value(ELEMENT).run()
    app.selectbox(key='storm_Verification Source').set_value('aprfc').run()
    next(b for b in app.button if b.label=='Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.storm_result['cases'].obs_value.dropna())==[0.,1.,1.,1.,1.02]

    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_model_a').set_value('nbm').run()
    app.selectbox(key='compare_model_b').set_value('nbmqmd').run()
    app.selectbox(key='compare_element').set_value(ELEMENT).run()
    app.selectbox(key=f'compare_obs_{ELEMENT}').set_value('aprfc').run()
    app.checkbox(key='compare_filtered_stations').set_value(True).run()
    app.button(key='compare_run').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.comparison_result['cases'].obs_value)==[0.,1.,1.,1.,1.02]

    app.switch_page('pages/5_Verification_Scorecard.py').run()
    app.selectbox(key='scorecard_Element').set_value(ELEMENT).run()
    app.selectbox(key='scorecard_Verification source').set_value('aprfc').run()
    next(b for b in app.button if b.label=='Build scorecard').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.scorecard_run[1]['nbm'].obs_value)==[0.,1.,1.,1.,1.02]


def test_native_priority_on_known_alias_without_mixing_components():
    from station_crosswalk import apply_station_crosswalk

    native_rows = native('PAJN')
    six = components('NDBCPAJN')
    combined = make_total(native_rows,six)
    assert len(combined) == 2
    mapped = apply_station_crosswalk(combined,{'PAJN':'NDBCPAJN'},'obs_station_id')
    assert len(mapped) == 1
    assert mapped.aprfc_24hr_method.tolist() == [NATIVE_24HR]
    assert mapped.obs_station_id.tolist() == ['PAJN']
    assert mapped.precip_total.tolist() == [1.02]
    # Separate station IDs cannot each contribute half of a constructed total.
    split = components('PAJN')
    split.loc[2:,'stid'] = 'NDBCPAJN'
    assert make_total(pd.DataFrame(),split).empty
