"""APRFC station/window masks retain regular OBS values rather than substituting QC totals."""
from datetime import time
from pathlib import Path
import sys

import pandas as pd
import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).parents[1] / 'web_app'
sys.path.insert(0, str(ROOT))

from aprfc_mask import (MASK_SOURCE, STATION_MASK_SOURCE, apply_aprfc_mask,
                        apply_aprfc_station_mask, mask_summary)
from aprfc_observations import build_aprfc_24hr_observations
from archive_availability import coverage, preflight
from comparison import comparison_cases
from comparison_loader import load_comparison_data
from data_loader import fetch_data
from pairing import build_verification_pairs
from scorecard import valid_time_pairs
from station_crosswalk import apply_station_crosswalk
from storm_analysis import build_storm_cases

DAY = pd.Timestamp('2026-12-01')
INIT = DAY-pd.Timedelta(days=1)
END = DAY+pd.Timedelta(hours=12)
SITES = ['PAJN','PAGS','PAFA']


def obs_row(stid, end, hours, amount, offset=0):
    end = end+pd.Timedelta(minutes=offset)
    return dict(stid=stid, start_time=end-pd.Timedelta(hours=hours),
                end_time=end, precip_total=amount)


def qc_row(stid, end, hours, amount, eligible=True):
    return dict(**obs_row(stid,end,hours,99.),
                verification_precip_total=amount, verification_eligible=eligible,
                verification_qc_reason='synthetic test QC', precip_units='in')


def model_rows(hours, valid=END, sites=('PAJN',)):
    value = 'precip_accum_6hr' if hours==6 else 'precip_accum_24hr'
    return pd.DataFrame([dict(station_id=stid,init_time=INIT,valid_time=valid,
                              forecast_hour=(valid-INIT).total_seconds()/3600,**{value:.6})
                         for stid in sites])


@pytest.mark.parametrize('hours',[6,24])
def test_obs_values_and_actual_times_survive_mask(hours):
    element=f'precip{hours}hr'
    regular=pd.DataFrame([obs_row('PAJN',END,hours,.7,offset=-5),
                          obs_row('PAGS',END,hours,0.),
                          obs_row('PAFA',END,hours,.4),
                          obs_row('PANC',END,hours,.1)])
    reference=pd.DataFrame([qc_row('PAJN',END,hours,.1),
                            qc_row('PAGS',END,hours,2.),
                            qc_row('PAFA',END,hours,.4,False)])
    filtered,note=apply_aprfc_mask(regular,reference,element,'1h')
    assert sorted(filtered.precip_total)==[0.,.7]
    assert sorted(filtered.aprfc_mask_precip_total)==[.1,2.]
    assert 'retained 2 of 4' in note and '2 without eligible' in note
    forecasts=model_rows(hours,sites=('PAJN','PAGS','PAFA','PANC'))
    pairs=build_verification_pairs(forecasts,filtered,'nbm',MASK_SOURCE,element,obs_time_tolerance='1h')
    assert sorted(pairs.obs_value)==[0.,.7]
    assert pairs.verification_source.eq('obs').all()
    assert pairs.aprfc_mask_window_end.eq(pairs.model_window_end).all()
    assert pairs.aprfc_mask_window_start.eq(pairs.model_window_start).all()
    assert pairs.loc[pairs.station_id.eq('PAJN'),'obs_time_offset_minutes'].tolist()==[-5.]
    # No tolerance borrowing from neighboring targets, even if close.
    shifted=forecasts.assign(valid_time=END-pd.Timedelta(minutes=5))
    assert build_verification_pairs(shifted,filtered,'nbm',MASK_SOURCE,element,obs_time_tolerance='1h').empty
    # Ordinary OBS pairing is not affected by mask availability.
    assert len(build_verification_pairs(forecasts,regular.assign(valid_time=regular.end_time),
                                        'nbm','obs',element,obs_time_tolerance='1h'))==4


@pytest.mark.parametrize('change',[
    {'start_time':END-pd.Timedelta(hours=5)}, {'precip_units':'mm'},
    {'verification_eligible':'true'}, {'verification_eligible':None},
    {'verification_precip_total':np.nan}, {'verification_precip_total':-1.},
])
def test_invalid_reference_never_grants_eligibility(change):
    qc=pd.DataFrame([qc_row('PAJN',END,6,.1)]).assign(**change)
    regular=pd.DataFrame([obs_row('PAJN',END,6,.7)])
    assert apply_aprfc_mask(regular,qc,'precip6hr','1h')[0].empty


def test_nearest_observation_duration_tolerance_and_midpoint():
    qc=pd.DataFrame([qc_row('PAJN',END,6,.1),qc_row('PAJN',END+pd.Timedelta(hours=6),6,.2)])
    regular=pd.DataFrame([obs_row('PAJN',END,6,.7,-10),obs_row('PAJN',END,6,.8,5),
                          obs_row('PAJN',END,6,.9,180),obs_row('PAJN',END,6,1.1,61),
                          obs_row('PAJN',END,5,1.4)])
    filtered,note=apply_aprfc_mask(regular,qc,'precip6hr','1h')
    assert sorted(filtered.precip_total)==[.7,.8]
    assert 'excluded 3' in note
    pairs=build_verification_pairs(model_rows(6),filtered,'nbm',MASK_SOURCE,'precip6hr',obs_time_tolerance='1h')
    assert pairs.obs_value.tolist()==[.8]
    assert pairs.obs_time_offset_minutes.tolist()==[5.]
    # Exactly halfway between six-hour windows cannot identify one window,
    # even at the maximum UI tolerance.
    assert apply_aprfc_mask(regular.iloc[[2]],qc,'precip6hr','3h')[0].empty
    assert apply_aprfc_mask(regular.iloc[[0]],qc,'precip6hr','0min')[0].empty


def test_alias_and_missing_reference_fail_closed():
    regular=pd.DataFrame([obs_row('RIXA2',END,6,.7),obs_row('NDBCRIXA2',END,6,.8)])
    qc=pd.DataFrame([qc_row('NDBCRIXA2',END,6,.2)])
    refs,note=apply_aprfc_mask(regular,qc,'precip6hr','1h')
    assert len(refs)==2 and refs.aprfc_mask_station_id.eq('NDBCRIXA2').all()
    mapped=apply_station_crosswalk(refs,{'RIXA2':'NDBCRIXA2'},'obs_station_id')
    pairs=build_verification_pairs(model_rows(6,sites=('NDBCRIXA2',)),mapped,'nbm',MASK_SOURCE,'precip6hr')
    assert pairs.obs_value.tolist()==[.8]
    assert apply_aprfc_mask(regular,pd.DataFrame(),'precip6hr','1h')[0].empty
    with pytest.raises(ValueError,match='eligible APRFC'):
        build_verification_pairs(model_rows(6,sites=('RIXA2',)),
                                 regular.assign(valid_time=regular.end_time),'nbm',MASK_SOURCE,'precip6hr')


def write(root, source, element, frame, timecol):
    directory=root/source/element
    directory.mkdir(parents=True,exist_ok=True)
    for month,part in frame.groupby(frame[timecol].dt.strftime('%Y_%m')):
        part.to_parquet(directory/f'{month}_archive.parquet',index=False)


@pytest.fixture
def archive(tmp_path):
    ends=pd.date_range(DAY-pd.Timedelta(hours=18),DAY+pd.Timedelta(hours=18),freq='6h')
    six=pd.DataFrame([qc_row('PAJN',t,6,.25,eligible=(t!=DAY+pd.Timedelta(hours=6))) for t in ends]+
                     [qc_row('PAGS',END,6,.2),qc_row('PAFA',END,6,.4,False)])
    daily=pd.DataFrame([qc_row('PAJN',END,24,1.02),qc_row('PAGS',END,24,2.),
                        qc_row('PAFA',END,24,.4,False)])
    for frame in (six,daily):
        for col in ('start_time','end_time'):
            frame[col]=frame[col].dt.tz_localize('UTC')
    write(tmp_path,'aprfc','precip6hr',six,'end_time')
    write(tmp_path,'aprfc','precip24hr',daily,'end_time')
    for hours in (6,24):
        element=f'precip{hours}hr'
        regular=pd.DataFrame([obs_row(site,t,hours,amount if site=='PAJN' else 0. if site=='PAGS' else 3.,
                                      offset=-5 if i==0 else 5 if i==3 else 0)
                              for i,(t,amount) in enumerate(zip(ends[-4:],[.4,.5,.7,.8]))
                              for site in SITES])
        for col in ('start_time','end_time'):
            regular[col]=regular[col].dt.tz_localize('UTC')
        write(tmp_path,'obs',element,regular,'end_time')
        model=pd.concat([model_rows(hours,t,SITES) for t in ends[-4:]],ignore_index=True)
        write(tmp_path,'nbm',element,model,'init_time')
        write(tmp_path,'nbmqmd',element,model.assign(qpf_p10=.1,qpf_p25=.2,qpf_p50=.6,qpf_p75=1.2,qpf_p90=1.4),'init_time')
    meta=tmp_path/'stations.csv'
    pd.DataFrame(dict(station_id=SITES,latitude=[58.35,58.42,64.8],longitude=[-134.57,-135.71,-147.7])).to_csv(meta,index=False)
    return tmp_path,meta


def load(root,element,source=MASK_SOURCE):
    return fetch_data('Aggregate Verification','nbm',source,DAY.date(),DAY.date(),SITES,
                      [],None,{},None,element=element,archive_root=root)


@pytest.mark.parametrize('element,expected',[('precip6hr',[0.,.4,.7,.8]),('precip24hr',[0.,.4,.7])])
def test_loaders_scores_and_storm_match_mask(archive,element,expected):
    root,_=archive
    assert coverage(root,MASK_SOURCE,element).spans
    m,ref,note=load(root,element)
    assert sorted(ref.precip_total)==expected
    assert f'retained {len(expected)} of 12' in note
    assert mask_summary(note)
    m0,o0,_=load(root,element,'obs')
    assert len(o0)==12
    assert 'aprfc_mask_eligible' not in o0
    direct=build_verification_pairs(m,ref,'nbm',MASK_SOURCE,element)
    assert sorted(direct.obs_value)==expected
    a,b,obs,notes=load_comparison_data(root,'nbm','nbmqmd',MASK_SOURCE,element,DAY.date(),DAY.date(),SITES)
    shared,_=comparison_cases(a,b,obs,'nbm','nbmqmd',element,None,'50',obs_source=MASK_SOURCE)
    assert sorted(shared.obs_value)==expected
    assert shared.aprfc_mask_eligible.all()
    storm=build_storm_cases(a,obs,'nbm',MASK_SOURCE,element,INIT)
    assert sorted(storm.obs_value.dropna())==expected
    assert storm.loc[storm.obs_value.notna(),'aprfc_mask_method'].notna().all()
    probability=valid_time_pairs(b,obs,'nbmqmd',MASK_SOURCE,element,'50','1h')
    assert sorted(probability.obs_value)==expected
    assert probability.aprfc_mask_eligible.all()
    if element=='precip24hr':
        assert set(direct.aprfc_mask_method)=={'native_12z','sum_4x6hr'}
        assert direct.loc[direct.valid_time.eq(DAY),'aprfc_mask_precip_total'].tolist()==[1.]


def test_missing_and_legacy_aprfc_no_unfiltered_fallback(archive):
    root,_=archive
    directory=root/'aprfc'/'precip6hr'
    for path in directory.glob('*.parquet'):
        path.unlink()
    assert not coverage(root,MASK_SOURCE,'precip6hr').spans
    _,ref,note=load(root,'precip6hr')
    assert ref.empty and 'retained 0 of 12' in note
    assert len(load(root,'precip6hr','obs')[1])==12
    old=pd.DataFrame([qc_row('PAJN',END,6,.1)]).drop(columns=['verification_eligible','verification_precip_total'])
    write(root,'aprfc','precip6hr',old,'end_time')
    _,ref,note=load(root,'precip6hr')
    assert ref.empty and 'Rearchive' in note
    assert not coverage(root,MASK_SOURCE,'precip6hr').spans


@pytest.mark.parametrize('source,element,expected',[
    (MASK_SOURCE,'precip6hr',[0.,.4,.7,.8]),(MASK_SOURCE,'precip24hr',[0.,.4,.7]),
    (STATION_MASK_SOURCE,'precip6hr',[0.,0.,0.,0.,.4,.5,.7,.8]),
    (STATION_MASK_SOURCE,'precip24hr',[0.,0.,0.,0.,.4,.5,.7,.8]),
])
def test_mask_controls_and_results_on_all_pages(archive,source,element,expected):
    root,meta=archive
    app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=40)
    app.secrets['local']={'archive_root':str(root),'metadata_path':str(meta)}
    app.run()
    def enable_mask(prefix):
        app.checkbox(key=f'{prefix}_aprfc_mask').set_value(True).run()
        assert app.selectbox(key=f'{prefix}_aprfc_mask_mode').value==MASK_SOURCE
        if source==STATION_MASK_SOURCE:
            app.selectbox(key=f'{prefix}_aprfc_mask_mode').set_value(source).run()
    for page,prefix in [('1_Map_Explorer','map'),('2_Aggregate_Verification','aggregate')]:
        app.switch_page(f'pages/{page}.py').run()
        app.selectbox(key=f'{prefix}_ui_model').set_value('nbm').run()
        app.selectbox(key=f'{prefix}_ui_element').set_value(element).run()
        assert app.selectbox(key=f'{prefix}_ui_obs').value=='obs'
        assert not app.checkbox(key=f'{prefix}_aprfc_mask').value
        enable_mask(prefix)
        assert any('Observation time tolerance' in w.label for w in app.number_input)
        app.checkbox(key=f'{prefix}_ui_use_all_forecast_hours').set_value(True).run()
        if prefix=='aggregate':
            app.text_input(key='aggregate_station_ids_input').set_value(','.join(SITES))
        label='Build Station Metric Map' if prefix=='map' else 'Run Selected-Site Verification'
        next(b for b in app.button if b.label==label).click().run()
        assert not app.exception and not app.error, [e.value for e in app.error]
        cases=app.session_state.map_chart_cases if prefix=='map' else app.session_state.aggregate_merged
        assert sorted(cases.obs_value)==expected
        if source==MASK_SOURCE:
            assert cases.aprfc_mask_eligible.all()
        else:
            assert cases.aprfc_station_filter_eligible.all()
            assert 'aprfc_mask_eligible' not in cases
            assert cases.loc[cases.station_id.eq('PAGS'),'aprfc_station_qc_window_count'].eq(1).all()
        if prefix=='map':
            assert any('APRFC-masked OBS paired cases' in b.label for b in app.get('download_button'))
    # Turn the mask off and compare the actual unfiltered sample.
    app.checkbox(key='aggregate_aprfc_mask').set_value(False).run()
    next(b for b in app.button if b.label=='Run Selected-Site Verification').click().run()
    assert len(app.session_state.aggregate_merged)==12
    assert 'aprfc_mask_eligible' not in app.session_state.aggregate_merged
    assert 'aprfc_station_filter_eligible' not in app.session_state.aggregate_merged

    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.selectbox(key='storm_Model').set_value('nbm').run()
    app.selectbox(key='storm_Element').set_value(element).run()
    enable_mask('storm')
    next(b for b in app.button if b.label=='Generate Storm Timeseries').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.storm_result['cases'].obs_value.dropna())==expected
    app.radio(key='storm_view').set_value('By valid time').run()
    app.radio(key='storm_valid_period').set_value('Valid-time window').run()
    app.selectbox(key='storm_valid_start_time').set_value(time(0))
    app.selectbox(key='storm_valid_end_time').set_value(time(18)).run()
    next(b for b in app.button if b.label=='Generate forecast lead trends').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.storm_lead_result[1].obs_value)==expected

    app.switch_page('pages/4_Model_Comparison.py').run()
    app.selectbox(key='compare_model_a').set_value('nbm').run()
    app.selectbox(key='compare_model_b').set_value('nbmqmd').run()
    app.selectbox(key='compare_element').set_value(element).run()
    enable_mask('compare')
    app.checkbox(key='compare_filtered_stations').set_value(True).run()
    app.button(key='compare_run').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.comparison_result['cases'].obs_value)==expected

    app.switch_page('pages/5_Verification_Scorecard.py').run()
    app.selectbox(key='scorecard_Element').set_value(element).run()
    enable_mask('scorecard')
    next(b for b in app.button if b.label=='Build scorecard').click().run()
    assert not app.exception and not app.error
    assert sorted(app.session_state.scorecard_run[1]['nbm'].obs_value)==expected

    # The control is hidden for direct APRFC; it must not restrict that source.
    app.selectbox(key='scorecard_Verification source').set_value('aprfc').run()
    assert not any(w.key=='scorecard_aprfc_mask' for w in app.checkbox)
    assert not any(w.key=='scorecard_aprfc_mask_mode' for w in app.selectbox)
    app.selectbox(key='scorecard_Element').set_value('wind').run()
    assert not any(w.key=='scorecard_aprfc_mask' for w in app.checkbox)
    assert not any(w.key=='scorecard_aprfc_mask_mode' for w in app.selectbox)


def test_midnight_only_mask_coverage_in_previous_obs_month(tmp_path):
    element='precip6hr'
    regular=pd.DataFrame([obs_row('PAJN',DAY,6,.7,offset=-5)])
    ref=pd.DataFrame([qc_row('PAJN',DAY,6,.1)])
    write(tmp_path,'obs',element,regular,'end_time')
    write(tmp_path,'aprfc',element,ref,'end_time')
    write(tmp_path,'nbm',element,model_rows(6,DAY),'init_time')
    assert coverage(tmp_path,MASK_SOURCE,element).spans==[(DAY,DAY)]
    m,obs,note=load(tmp_path,element)
    assert len(obs)==1 and obs.precip_total.tolist()==[.7]
    paired=build_verification_pairs(m,obs,'nbm',MASK_SOURCE,element)
    assert paired.obs_value.tolist()==[.7]
    assert paired.obs_time_offset_minutes.tolist()==[-5.]


@pytest.mark.parametrize('hours',[6,24])
def test_station_filter_retains_reports_without_exact_qc_window(hours):
    element=f'precip{hours}hr'
    # Nonstandard OBS times and invalid duration are not checked by the
    # station filter itself: ordinary pairing still governs their use.
    shifted=END+pd.Timedelta(hours=1)
    regular=pd.DataFrame([obs_row('PAJN',shifted,hours,.7,offset=5),
                          obs_row('PAJN',DAY,hours,0.),
                          obs_row('PAJN',shifted,hours-1,8.),
                          obs_row('PAGS',END,hours,.1),
                          obs_row('PAFA',END,hours,.2),
                          obs_row('PANC',END,hours,.4)])
    reference=pd.DataFrame([qc_row('PAJN',END,hours,0.),
                            qc_row('PAGS',END,hours,.1,False),
                            qc_row('PAFA',END-pd.Timedelta(days=1),hours,.3),
                            qc_row('PANC',END,hours,-1.)])
    regular['valid_time']=regular.end_time
    filtered,note=apply_aprfc_station_mask(regular,reference,element,DAY,shifted)
    assert sorted(filtered.precip_total)==[0.,.7,8.]
    assert 'retained 1 of 4 stations' in note and '3 of 6 loaded OBS reports' in note
    assert filtered.aprfc_station_qc_window_count.eq(1).all()
    assert filtered.aprfc_station_qc_first_end.eq(END).all()
    assert filtered.aprfc_station_qc_last_end.eq(END).all()
    assert filtered.aprfc_station_filter_start.eq(DAY).all()
    assert filtered.aprfc_station_filter_end.eq(shifted).all()
    assert 'aprfc_mask_eligible' not in filtered
    forecasts=pd.concat([model_rows(hours,shifted),model_rows(hours,DAY)])
    pairs=build_verification_pairs(forecasts,filtered,'nbm',STATION_MASK_SOURCE,element)
    assert sorted(pairs.obs_value)==[0.,.7]
    assert pairs.loc[pairs.valid_time.eq(shifted),'obs_time_offset_minutes'].tolist()==[5.]
    assert pairs.verification_source.eq('obs').all()
    with pytest.raises(ValueError,match='station eligibility metadata'):
        build_verification_pairs(forecasts,regular,'nbm',STATION_MASK_SOURCE,element)


def test_station_filter_alias_distinct_eligible_endpoints():
    obs=pd.DataFrame([obs_row('RIXA2',END,6,.7),obs_row('NDBCRIXA2',END,6,.8),
                      obs_row('PAJN',END,6,.2)])
    qc=pd.DataFrame([qc_row('RIXA2',DAY,6,.25),qc_row('NDBCRIXA2',DAY,6,.25),
                     qc_row('NDBCRIXA2',END,6,0.),qc_row('NDBCRIXA2',END,6,0.),
                     qc_row('NDBCRIXA2',END+pd.Timedelta(hours=6),6,.1)])
    filtered,note=apply_aprfc_station_mask(obs,qc,'precip6hr',DAY,END)
    assert len(filtered)==2 and 'retained 1 of 2 stations' in note
    assert filtered.aprfc_station_qc_window_count.eq(2).all()
    assert filtered.aprfc_station_qc_first_end.eq(DAY).all()
    assert filtered.aprfc_station_qc_last_end.eq(END).all()
    assert apply_aprfc_station_mask(obs,pd.DataFrame(),'precip6hr',DAY,END)[0].empty


@pytest.mark.parametrize('element,counts',[('precip6hr',{'PAJN':3,'PAGS':1}),
                                         ('precip24hr',{'PAJN':2,'PAGS':1})])
def test_station_filter_loaders_and_matching(archive,element,counts):
    root,_=archive
    expected=[0.,0.,0.,0.,.4,.5,.7,.8]
    assert coverage(root,STATION_MASK_SOURCE,element).spans
    m,ref,note=load(root,element,STATION_MASK_SOURCE)
    assert sorted(ref.precip_total)==expected
    assert 'retained 2 of 3 stations' in note and '8 of 12 loaded OBS reports' in note
    assert mask_summary(note)
    assert ref.groupby('stid').aprfc_station_qc_window_count.first().to_dict()==counts
    direct=build_verification_pairs(m,ref,'nbm',STATION_MASK_SOURCE,element)
    assert sorted(direct.obs_value)==expected
    a,b,obs,_=load_comparison_data(root,'nbm','nbmqmd',STATION_MASK_SOURCE,element,
                                 DAY.date(),DAY.date(),SITES)
    shared,_=comparison_cases(a,b,obs,'nbm','nbmqmd',element,None,'50',obs_source=STATION_MASK_SOURCE)
    assert sorted(shared.obs_value)==expected
    assert shared.aprfc_station_filter_eligible.all()
    storm=build_storm_cases(a,obs,'nbm',STATION_MASK_SOURCE,element,INIT)
    assert sorted(storm.obs_value.dropna())==expected
    assert storm.loc[storm.obs_value.notna(),'aprfc_station_filter_eligible'].all()
    probability=valid_time_pairs(b,obs,'nbmqmd',STATION_MASK_SOURCE,element,'50','1h')
    assert sorted(probability.obs_value)==expected
    assert probability.aprfc_station_filter_eligible.all()


def test_station_filter_24hr_needs_complete_qc_window(archive):
    root,_=archive
    # Remove daily archive: PAGS has one eligible 6-hour report but cannot
    # qualify for a 24-hour station filter. PAJN can form a complete total.
    for path in (root/'aprfc'/'precip24hr').glob('*.parquet'):
        path.unlink()
    _,obs,_=load(root,'precip24hr',STATION_MASK_SOURCE)
    assert obs.stid.unique().tolist()==['PAJN']
    assert len(obs)==4 and obs.aprfc_station_qc_window_count.eq(1).all()


@pytest.mark.parametrize('legacy',[False,True])
def test_station_filter_missing_or_unscreened_fail_closed(archive,legacy):
    root,_=archive
    for path in (root/'aprfc'/'precip6hr').glob('*.parquet'):
        path.unlink()
    if legacy:
        old=pd.DataFrame([qc_row('PAJN',END,6,.1)]).drop(columns=['verification_eligible','verification_precip_total'])
        write(root,'aprfc','precip6hr',old,'end_time')
    assert not coverage(root,STATION_MASK_SOURCE,'precip6hr').spans
    _,obs,note=load(root,'precip6hr',STATION_MASK_SOURCE)
    assert obs.empty and 'retained 0 of 3 stations' in note
    assert len(load(root,'precip6hr','obs')[1])==12
    if legacy:
        assert 'Rearchive' in note


def test_station_filter_period_not_same_day_and_utc_bounds(tmp_path):
    element='precip6hr'
    target=DAY+pd.Timedelta(days=3)
    regular=pd.DataFrame([obs_row('PAJN',target,6,.7,offset=-5)])
    reference=pd.DataFrame([qc_row('PAJN',DAY,6,.1)])
    write(tmp_path,'obs',element,regular,'end_time')
    write(tmp_path,'aprfc',element,reference,'end_time')
    write(tmp_path,'nbm',element,model_rows(6,target),'init_time')
    model=coverage(tmp_path,'nbm',element)
    qc=coverage(tmp_path,STATION_MASK_SOURCE,element)
    assert not coverage(tmp_path,MASK_SOURCE,element).spans
    assert qc.qc_spans==[(DAY,DAY)]
    class Messages:
        def warning(self,text): pass
        def caption(self,text): pass
        def error(self,text): pass
    assert preflight([model,qc],DAY.date(),target.date(),Messages())
    assert not preflight([model,qc],target.date(),target.date(),Messages())
    def read(start):
        return fetch_data('Aggregate Verification','nbm',STATION_MASK_SOURCE,start,target,
                          ['PAJN'],[],None,{},None,element=element,archive_root=tmp_path)
    m,obs,note=read(DAY)
    assert len(obs)==1 and obs.precip_total.tolist()==[.7]
    assert len(build_verification_pairs(m,obs,'nbm',STATION_MASK_SOURCE,element))==1
    # A QC window only five minutes outside the forecast bounds cannot qualify
    # a station, even though the OBS loader uses a padded time range.
    _,obs,note=read(DAY+pd.Timedelta(minutes=5))
    assert obs.empty and 'retained 0 of 1 stations' in note
