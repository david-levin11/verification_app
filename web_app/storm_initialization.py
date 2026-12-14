"""Storm run controls reflecting the archiver's source-model cycle settings."""
import pandas as pd
import streamlit as st
from refs_members import REFS_MEMBERS

# The daily launcher sets the first cycle, and HERBIE_CYCLES sets its stride.
# NBM deterministic intervals use the QMD source schedule.
# alaska_verification revision: 97599e436d956e3663ebb78b0dfb9ed27099adc3.
QMD_NBM_ELEMENTS={'maxt','mint','minrh','precip6hr','precip24hr'}


def initialization_hours(model,element):
    source='nbmqmd' if model=='nbm' and element in QMD_NBM_ELEMENTS else model
    if source in ['nbm','nbm_exp']:return [1,7,13,19]
    if source=='nbmqmd':return [0,12]
    # Experimental QMD is run separately and can start on either 12-hour sequence.
    if source in REFS_MEMBERS or source in ['nbmqmd_exp','hrrr','rrfs','refs']:return [0,6,12,18]
    if source == 'urma':
        return {'maxt': [6], 'mint': [18]}.get(element, list(range(24)))
    # NDFD references can occur at any hour; do not invent a four-cycle schedule.
    return list(range(24))


def initialization_controls(ui,model,element,default=None):
    legacy=st.session_state.get('storm_Model Init Time (YYYY-MM-DD HH:MM:SS)',
        st.session_state.get('_page_settings_storm',{}).get('storm_Model Init Time (YYYY-MM-DD HH:MM:SS)'))
    default=pd.Timestamp(default) if default is not None else pd.Timestamp.now(tz='UTC').tz_localize(None).normalize()
    if legacy:
        parsed=pd.to_datetime(legacy,utc=True,errors='coerce')
        if not pd.isna(parsed):default=parsed.tz_convert(None)
    hours=initialization_hours(model,element)
    left,right=ui.columns(2)
    label = 'Analysis' if model == 'urma' else 'Model Init'
    day=left.date_input(f'{label} Date',default.date(),key='storm_init_date')
    hour=right.selectbox(f'{label} Hour (UTC)',hours,
        index=hours.index(default.hour) if default.hour in hours else 0,
        format_func=lambda value:f'{value:02d}Z',key='storm_init_hour')
    if model=='nbm' and element in QMD_NBM_ELEMENTS:
        st.caption('This NBM element uses the daily QMD archive cycles at 00Z and 12Z.')
    return pd.Timestamp(day)+pd.Timedelta(hours=hour)
