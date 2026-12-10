"""RRFS/REFS adapters, variable separation, membership and probability semantics."""
from datetime import date
from pathlib import Path
import json
import sys
import numpy as np
import pandas as pd
import pytest
import duckdb
sys.path.insert(0,str(Path(__file__).parents[1]/'web_app'))
from config import get_available_elements,is_probabilistic,get_percentile_columns
from data_loader import fetch_data
from comparison_loader import load_comparison_data
from comparison import comparison_cases,comparison_scores
from pairing import build_verification_pairs
from probability import forecast_probability_details,probability_scores
from forecast_archive import register_forecast_archive
from storm_analysis import build_storm_cases


def fixture(root,element='wind',custom=False):
    init=pd.Timestamp('2026-09-30 18:00')
    leads=[6,42,48,54,60]
    expected=[14,14,13,12,6]
    scalar={'wind':'wind_speed_kt','gust':'wind_gust_kt','rh':'rh','precip6hr':'precip_6h',
            'temp2m':'temp_2m_f'}[element]
    variable=scalar
    operator = '<' if element in ['rh', 'temp2m'] else '>'
    threshold = 32. if element == 'temp2m' else 25.
    point_value = -15. if element == 'temp2m' else 25.
    derived=root/'custom_derived' if custom else root/'derived/refs'
    model=root/'model'
    rows=[];det=[];obs=[]
    for station in ['A','B']:
        for lead,count in zip(leads,expected):
            valid=init+pd.Timedelta(hours=lead)
            row=dict(station_id=station,ensemble_init_time=init,ensemble_forecast_hour=lead,
                valid_time=valid,value_column=variable,n_expected=count,n_available=count,complete=True,
                mean=20.,spread=5.,probability_operator=operator,require_complete=True,
                statistics_config=json.dumps(dict(operator=operator,thresholds=[threshold])))
            row[f'prob_{"lt" if operator=="<" else "gt"}_{threshold:g}'] = (
                .875 if element == 'temp2m' else .125 if element == 'rh' else .375)
            row.update({f'p{p}':point_value + (p-50)/2 for p in [5,10,25,50,75,90,95]})
            # One genuine missing-member case; +60 with 6/6 remains valid.
            if station=='B' and lead==42:
                row.update(n_available=count-1,complete=False)
            rows.append(row)
            if element in ['wind','gust']:
                other=row.copy();other['value_column']='wind_gust_kt' if element=='wind' else 'wind_speed_kt'
                other.update({f'p{p}':999. for p in [5,10,25,50,75,90,95]})
                rows.append(other)
            det.append(dict(station_id=station,init_time=init,valid_time=valid,forecast_hour=lead,**{scalar:point_value},wind_dir_deg=180.))
            ob=dict(stid=station,valid_time=valid-pd.Timedelta(minutes=7))
            if element=='precip6hr':ob.update(end_time=ob['valid_time'],start_time=ob['valid_time']-pd.Timedelta(hours=6),precip_total=25.)
            else:ob[{'wind':'obs_wind_speed_kts','gust':'obs_wind_gust_kts','rh':'rh','temp2m':'temp_2m_f'}[element]]=point_value
            obs.append(ob)
    source='wind' if element=='gust' else element
    archives = [(derived/source, pd.DataFrame(rows), 'ensemble_init_time'),
                (model/'rrfs'/source, pd.DataFrame(det), 'init_time'),
                (model/'obs'/source, pd.DataFrame(obs), 'valid_time')]
    if element == 'temp2m':
        archives.append((model/'hrrr'/source, pd.DataFrame(det), 'init_time'))
    for folder,frame,times in archives:
        folder.mkdir(parents=True,exist_ok=True)
        for month,part in frame.groupby(frame[times].dt.strftime('%Y_%m')):
            part.to_parquet(folder/f'{month}_archive.parquet',index=False)
    # Gust observations are intentionally in wind/ and use the normal fallback.
    from test_storm_analysis import metadata
    meta=root/'metadata.parquet';metadata().to_parquet(meta,index=False)
    return model,derived,init,meta


@pytest.mark.parametrize('element',['wind','gust','rh','precip6hr','temp2m'])
@pytest.mark.parametrize('custom',[False,True])
def test_both_loaders_all_leads_shared_scores_and_actual_member_counts(tmp_path,element,custom):
    root,derived,init,_=fixture(tmp_path,element,custom)
    kwargs={'refs_root':derived} if custom else {}
    a,b,o,warnings=load_comparison_data(root,'refs','rrfs','obs',element,date(2026,10,1),date(2026,10,3),['A','B'],**kwargs)
    assert len(a)==10 and set(a.value_column)=={{'wind':'wind_speed_kt','gust':'wind_gust_kt','rh':'rh','precip6hr':'precip_6h','temp2m':'temp_2m_f'}[element]}
    assert a.ensemble_eligible.sum()==9
    assert a.loc[a.forecast_hour.eq(60),'n_available'].eq(6).all()
    assert a.loc[a.forecast_hour.eq(60),'complete'].all()
    assert get_percentile_columns(element)['50'] in a
    assert a.loc[~a.ensemble_eligible,get_percentile_columns(element)['50']].isna().all()
    cases,d=comparison_cases(a,b,o,'refs','rrfs',element,'50',None)
    assert len(cases)==9 and cases.a_forecast_hour.eq(60).sum()==2
    operator = '<' if element in ['rh', 'temp2m'] else '>'
    threshold = 32. if element == 'temp2m' else 25.
    table,sa,sb=comparison_scores(cases,element,threshold,operator,True,False)
    assert sa['n_prob']==9 and sa['mae']==0 and sb['mae']==0
    av=cases[[c for c in cases if c.startswith('a_')]].rename(columns=lambda c:c[2:])
    details=forecast_probability_details(av,element,threshold,operator)
    np.testing.assert_allclose(details.forecast_prob,.875 if element=='temp2m' else .125 if element=='rh' else .375)
    assert details.probability_source.eq('archived member probability').all()
    loaded,observations,message=fetch_data('Storm Specific Zoom','refs','obs',date(2026,10,1),date(2026,10,3),
        ['A','B'],[],init,{},'50',element=element,archive_root=root,**kwargs)
    storm=build_storm_cases(loaded,observations,'refs','obs',element,init,'50',threshold=threshold,operator=operator)
    if element == 'temp2m':
        assert 'temp2m' in get_available_elements('hrrr')
        assert storm.obs_time_offset_minutes.eq(-7).all()
        assert storm.obs_value.eq(-15.).all()
    assert len(storm)==9 and storm.forecast_hour.eq(60).sum()==2
    assert storm.probability_source.eq('archived member probability').all()
    assert '1 of 10' in message
    assert all(e in get_available_elements('refs') for e in ['wind','gust','rh','precip6hr'])
    assert is_probabilistic('refs',element) and not is_probabilistic('rrfs',element)


def test_probability_operator_recipe_nan_and_incomplete_rules(tmp_path):
    root,_,_,_=fixture(tmp_path)
    a,_,o,_=load_comparison_data(root,'refs','rrfs','obs','wind',date(2026,10,1),date(2026,10,3),['A','B'])
    assert forecast_probability_details(a,'wind',25,'>=').probability_source.eq('quantile approximation').sum()==9
    details=forecast_probability_details(a,'wind',25,'>')
    assert details.forecast_prob.notna().sum()==9
    a['prob_gt_25']=np.nan
    assert forecast_probability_details(a,'wind',25,'>').forecast_prob.isna().all()
    assert forecast_probability_details(a,'wind',26,'>').forecast_prob.notna().sum()==9
    a['prob_gt_25']=1.2
    assert forecast_probability_details(a,'wind',25,'>').forecast_prob.isna().all()
    # A column contributed by a different variable's recipe does not define this event.
    a['statistics_config']=json.dumps(dict(operator='>',thresholds=[34]))
    assert forecast_probability_details(a,'wind',25,'>').probability_source.eq('quantile approximation').sum()==9


def test_rrfs_legacy_precip_uses_exact_endpoints_before_date_or_lead_filters(tmp_path):
    init=pd.Timestamp('2026-09-30 18:00')
    hours=[3,6,9,12,18]
    frame=pd.DataFrame(dict(station_id='A',init_time=init,forecast_hour=hours,
        valid_time=[init+pd.Timedelta(hours=h) for h in hours],precip_accum=[.1,.3,.6,1.,1.8]))
    path=tmp_path/'totals.parquet';frame.to_parquet(path,index=False)
    with duckdb.connect() as con:
        register_forecast_archive(con,[str(path)],'rrfs','precip6hr')
        result=con.sql('SELECT * FROM forecast_archive ORDER BY forecast_hour').df()
    np.testing.assert_allclose(result.verification_precip_6h,[np.nan,.3,.5,.7,.8],equal_nan=True)
    frame=frame[~frame.forecast_hour.eq(6)]
    frame.to_parquet(path,index=False)
    with duckdb.connect() as con:
        register_forecast_archive(con,[str(path)],'rrfs','precip6hr')
        assert con.execute('SELECT verification_precip_6h FROM forecast_archive WHERE forecast_hour=12').fetchone()[0] is None
    # An existing interval column is authoritative, including missing values.
    frame['precip_6h']=np.nan;frame.to_parquet(path,index=False)
    with duckdb.connect() as con:
        register_forecast_archive(con,[str(path)],'rrfs','precip6hr')
        assert con.execute('SELECT count(verification_precip_6h) FROM forecast_archive').fetchone()[0]==0


def test_mixed_old_and_new_precip_files_keep_schema_specific_missing_values(tmp_path):
    init=pd.Timestamp('2026-09-30 18:00')
    old=pd.DataFrame(dict(station_id='A',init_time=init,valid_time=[init+pd.Timedelta(hours=h) for h in [6,12]],
        forecast_hour=[6,12],precip_accum=[1.,3.]))
    new=old.copy();new['init_time']+=pd.Timedelta(days=1);new['valid_time']+=pd.Timedelta(days=1)
    new['precip_6h']=[.5,np.nan]
    paths=[tmp_path/'old.parquet',tmp_path/'new.parquet']
    for path,frame in zip(paths,[old,new]):frame.to_parquet(path,index=False)
    with duckdb.connect() as con:
        register_forecast_archive(con,list(map(str,paths)),'rrfs','precip6hr')
        result=con.sql('SELECT * FROM forecast_archive ORDER BY init_time,forecast_hour').df()
    np.testing.assert_allclose(result.verification_precip_6h,[1.,2.,.5,np.nan],equal_nan=True)


@pytest.mark.parametrize('model,element', [
    (model, element) for model in ['rrfs', 'refs']
    for element in ['wind', 'gust', 'rh', 'precip6hr', 'temp2m']
] + [('hrrr', 'temp2m')])
def test_models_run_all_four_pages(tmp_path,monkeypatch,element,model):
    from streamlit.testing.v1 import AppTest
    import storm_visuals
    root,derived,init,meta=fixture(tmp_path,element,custom=True)
    monkeypatch.setattr(storm_visuals,'_station_map',lambda **kwargs:None)
    app=AppTest.from_file(str(Path(__file__).parents[1]/'web_app/app.py'),default_timeout=20).run()
    for page,button,result in [('map','Build Station Metric Map','station_metrics'),
                              ('aggregate','Run Selected-Site Verification','aggregate_summary')]:
        app.switch_page('pages/1_Map_Explorer.py' if page=='map' else 'pages/2_Aggregate_Verification.py').run()
        if page=='map':app.secrets.setdefault('local',{})['metadata_path']=str(meta);app.run()
        else:app.text_input(key='aggregate_station_ids_input').set_value('A,B')
        app.secrets.setdefault('local',{})['archive_root']=str(root)
        app.selectbox(key=f'{page}_ui_model').set_value(model).run()
        app.selectbox(key=f'{page}_ui_element').set_value(element).run()
        if model=='refs':
            app.secrets.setdefault('local',{})['refs_root']=str(derived)
            app.selectbox(key=f'{page}_ui_percentile').set_value('50')
        app.date_input(key=f'{page}_ui_start_date').set_value(date(2026,10,1))
        app.date_input(key=f'{page}_ui_end_date').set_value(date(2026,10,3))
        app.checkbox(key=f'{page}_ui_use_all_forecast_hours').set_value(True).run()
        next(b for b in app.button if b.label==button).click().run(timeout=30)
        assert not app.exception and not app.error,[e.value for e in app.exception]+[e.value for e in app.error]
        score=app.session_state[result]
        assert (score.n.sum() if page=='map' else score['n'])==(9 if model=='refs' else 10)
    app.switch_page('pages/3_Storm_Zoom.py').run()
    app.secrets.setdefault('local',{})['archive_root']=str(root)
    app.secrets.setdefault('local',{})['metadata_path']=str(meta)
    app.selectbox(key='storm_Model').set_value(model).run()
    app.selectbox(key='storm_Element').set_value(element).run()
    app.checkbox(key='storm_compare_enabled').set_value(True).run()
    app.selectbox(key='storm_model_b').set_value('rrfs' if model=='refs' else 'refs').run()
    app.secrets.setdefault('local',{})['refs_root']=str(derived)
    if model=='refs':app.selectbox(key=f'storm_percentile_{element}').set_value('50')
    _selected_init=pd.Timestamp(str(init))
    app.date_input(key='storm_init_date').set_value(_selected_init.date())
    app.selectbox(key='storm_init_hour').set_value(_selected_init.hour)
    app.date_input(key='storm_Plot Start Date').set_value(date(2026,10,1))
    app.date_input(key='storm_Plot End Date').set_value(date(2026,10,3))
    next(b for b in app.button if b.label=='Generate Storm Timeseries').click().run(timeout=30)
    assert not app.exception and not app.error,[e.value for e in app.exception]+[e.value for e in app.error]
    assert len(app.session_state['storm_result']['shared'])==9
    assert app.session_state['storm_result']['shared'].a_forecast_hour.eq(60).sum()==2
    app.switch_page('pages/4_Model_Comparison.py').run()
    app.secrets.setdefault('local',{})['archive_root']=str(root)
    app.text_input(key='compare_stations').set_value('A,B')
    app.selectbox(key='compare_model_a').set_value('refs').run()
    app.selectbox(key='compare_model_b').set_value('rrfs').run()
    app.selectbox(key='compare_element').set_value(element).run()
    app.secrets.setdefault('local',{})['refs_root']=str(derived)
    app.selectbox(key=f'compare_pct_a_{element}').set_value('50')
    app.date_input(key='compare_start').set_value(date(2026,10,1))
    app.date_input(key='compare_end').set_value(date(2026,10,3))
    app.button(key='compare_run').click().run(timeout=30)
    assert not app.exception and not app.error,[e.value for e in app.exception]+[e.value for e in app.error]
    result=app.session_state['comparison_result']
    assert len(result['cases'])==9 and result['summary_a']['n_prob']==9
    if element == 'temp2m':
        assert app.radio(key='compare_condition').value == 'Valid hour (UTC)'
        assert not app.exception



def test_temperature_time_series_keeps_one_station_and_lead_across_runs(tmp_path, monkeypatch):
    import matplotlib.dates as mdates
    import plots
    from streamlit.testing.v1 import AppTest

    init_times = pd.to_datetime(['2026-10-01 00:00', '2026-10-16 00:00'])
    forecasts = pd.DataFrame([
        (station, init, lead, init + pd.Timedelta(hours=lead), temperature + i)
        for station, lead, temperature in [('A', 6, 10.), ('A', 12, 20.), ('B', 18, 30.)]
        for i, init in enumerate(init_times)
    ], columns=['station_id', 'init_time', 'forecast_hour', 'valid_time', 'temp_2m_f'])
    obs = forecasts[['station_id', 'valid_time', 'temp_2m_f']].rename(columns={'station_id': 'stid'})
    obs['valid_time'] -= pd.Timedelta(minutes=7)
    obs['temp_2m_f'] -= 2
    for source, frame in [('rrfs', forecasts), ('obs', obs)]:
        folder = tmp_path / source / 'temp2m'
        folder.mkdir(parents=True)
        frame.to_parquet(folder / '2026_10_archive.parquet', index=False)

    plot = plots.plot_fixed_lead_temperature
    captured = {}

    def capture(pairs, station, model, lead, percentile):
        figure = plot(pairs, station, model, lead, percentile)
        captured.update(pairs=pairs.copy(), offsets=[
            collection.get_offsets().copy() for collection in figure.axes[0].collections
        ])
        return figure

    monkeypatch.setattr(plots, 'plot_fixed_lead_temperature', capture)
    page = Path(__file__).parents[1] / 'web_app/pages/2_Aggregate_Verification.py'
    app = AppTest.from_file(str(page), default_timeout=20)
    app.secrets['local'] = {'archive_root': str(tmp_path)}
    app.run()
    app.selectbox(key='aggregate_ui_model').set_value('rrfs').run()
    app.selectbox(key='aggregate_ui_element').set_value('temp2m').run()
    app.text_input(key='aggregate_station_ids_input').set_value('A,B')
    next(button for button in app.button if button.label == 'Run Selected-Site Verification').click().run()
    assert not app.exception and not app.error
    assert app.selectbox(key='aggregate_temp2m_series_lead').options == ['+6 h', '+12 h']
    app.selectbox(key='aggregate_temp2m_series_lead').set_value(12).run()
    assert not app.exception
    assert captured['pairs'].station_id.tolist() == ['A', 'A']
    assert captured['pairs'].forecast_hour.tolist() == [12, 12]
    assert captured['pairs'].init_time.tolist() == list(init_times)
    forecast_times = init_times + pd.Timedelta(hours=12)
    report_times = forecast_times - pd.Timedelta(minutes=7)
    np.testing.assert_allclose(captured['offsets'][0],
                               np.column_stack([mdates.date2num(forecast_times), [20, 21]]), rtol=0, atol=1e-9)
    np.testing.assert_allclose(captured['offsets'][1],
                               np.column_stack([mdates.date2num(report_times), [18, 19]]), rtol=0, atol=1e-9)
    labels = {button.proto.label for button in app.get('download_button')}
    assert {'Download 2-meter temperature time series (PNG)', 'Download Temperature time series pairs (CSV)'} <= labels

    app.selectbox(key='aggregate_temp2m_series_station').set_value('B').run()
    assert not app.exception
    assert app.selectbox(key='aggregate_temp2m_series_lead').options == ['+18 h']
    assert captured['pairs'].station_id.tolist() == ['B', 'B']
    assert captured['pairs'].forecast_hour.tolist() == [18, 18]
