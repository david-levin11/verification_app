"""Shared station metadata controls and sortable station context."""
import math
import os
from pathlib import Path
import numpy as np
import pandas as pd

if __package__:
    from .synoptic_networks import network_names, fetch_network_catalog, enrich_network_names
else:
    from synoptic_networks import network_names, fetch_network_catalog, enrich_network_names


def read_station_metadata(path):
    path = Path(path)
    if not path.is_file():
        return pd.DataFrame()
    data = pd.read_parquet(path) if path.suffix.lower() == '.parquet' else pd.read_csv(path)
    return normalize_station_metadata(data)


def normalize_station_metadata(frame):
    result = frame.copy()
    if 'station_id' not in result and 'stid' in result:
        result = result.rename(columns={'stid': 'station_id'})
    if 'station_id' in result:
        result['station_id'] = result.station_id.astype('string').str.strip()
    if 'mnet_id' in result:
        result['mnet_id'] = (result.mnet_id.astype('string').str.strip()
                             .str.replace(r'^(\d+)\.0+$', r'\1', regex=True))
        result['mnet_id'] = result.mnet_id.replace('', pd.NA)
    if 'elevation_ft' in result:
        result['elevation_ft'] = pd.to_numeric(result.elevation_ft, errors='coerce').replace(
            [float('inf'), -float('inf')], float('nan'))
    return fill_station_wfo(result)


def fill_station_wfo(frame):
    """Fill absent WFOs from explicit metadata, then coordinate-checked NDBC aliases.

    This assigns filter context only; station IDs and observation series remain separate.
    It never guesses a WFO from a nearby unrelated station.
    """
    result=frame.copy()
    candidates=['wfo_best','public_zone_wfo','coastal_marine_zone_wfo','offshore_zone_wfo','cwa_synoptic','CWA']
    if not any(column in result for column in candidates):return result
    def codes(values):
        values=values.astype('string').str.strip().str.upper()
        return values.where(values.str.fullmatch(r'[A-Z]{3}',na=False) & ~values.isin(['NAN','UNK','ALL']))
    assignment=pd.Series(pd.NA,index=result.index,dtype='string')
    source=pd.Series(pd.NA,index=result.index,dtype='string')
    for column in candidates:
        if column not in result:continue
        values=codes(result[column]);take=assignment.isna() & values.notna()
        assignment=assignment.mask(take,values)
        source=source.mask(take,column)
        if column=='wfo_best' and 'wfo_assignment_source' in result:
            source=source.mask(take & result.wfo_assignment_source.notna(),result.wfo_assignment_source)
    if {'station_id','latitude','longitude'}.issubset(result):
        ids=result.station_id.astype('string').str.upper()
        latitude=pd.to_numeric(result.latitude,errors='coerce')
        longitude=pd.to_numeric(result.longitude,errors='coerce')
        for position in np.flatnonzero((assignment.isna() & ids.str.startswith('NDBC',na=False)).to_numpy(dtype=bool)):
            base=ids.iloc[position][4:]
            matches=np.flatnonzero((ids.eq(base).fillna(False) & assignment.notna()).to_numpy(dtype=bool))
            nearby=[]
            for other in matches:
                lat1,lat2,lon1,lon2=latitude.iloc[position],latitude.iloc[other],longitude.iloc[position],longitude.iloc[other]
                if not np.isfinite([lat1,lat2,lon1,lon2]).all() or not(-90<=lat1<=90 and -90<=lat2<=90 and -180<=lon1<=180 and -180<=lon2<=180):continue
                delta_lat=np.radians(lat2-lat1);delta_lon=np.radians(lon2-lon1)
                hav=np.sin(delta_lat/2)**2+np.cos(np.radians(lat1))*np.cos(np.radians(lat2))*np.sin(delta_lon/2)**2
                distance=6371*2*np.arcsin(np.sqrt(np.clip(hav,0,1)))
                if distance<=1:nearby.append(assignment.iloc[other])
            if len(set(nearby))==1:
                assignment.iloc[position]=nearby[0];source.iloc[position]='coordinate-checked alias:'+base
    result['wfo_best']=assignment
    result['wfo_assignment_source']=source
    return result


def filter_station_metadata(frame, networks=None, minimum=None, maximum=None,
                            include_unknown_elevation=False):
    result = normalize_station_metadata(frame)
    if networks and 'mnet_id' in result:
        result = result[result.mnet_id.isin(networks)]
    if minimum is not None or maximum is not None:
        elevation = result.get('elevation_ft', pd.Series(float('nan'), index=result.index))
        keep = elevation.notna()
        if minimum is not None:
            keep &= elevation.ge(minimum)
        if maximum is not None:
            keep &= elevation.le(maximum)
        if include_unknown_elevation:
            keep |= elevation.isna()
        result = result[keep]
    return result


def _network_catalog_for_ui():
    import streamlit as st
    token = os.getenv('SYNOPTIC_TOKEN')
    if not token:
        return {}
    return st.cache_data(ttl=24*3600, show_spinner=False)(fetch_network_catalog)(token)


def network_elevation_controls(frame, ui, prefix):
    """No active filters means every station is retained, including unknowns."""
    frame = normalize_station_metadata(frame)
    networks = []
    if 'mnet_id' in frame:
        options = sorted(frame.mnet_id.dropna().unique().tolist(),
                         key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else value))
        # A token is optional; use the official API once per day if present.
        # Otherwise metadata and the bundled known IDs remain usable offline.
        names = network_names(frame)
        if options and ('network_name' not in frame or frame.network_name.isna().any()
                        or any(network not in names for network in options)):
            names = network_names(frame, _network_catalog_for_ui())
        frame = enrich_network_names(frame, names)
        networks = ui.multiselect('Synoptic Network', options, key=f'{prefix}_networks',
                                  format_func=lambda network: f'{network} — {names[network]}' if network in names else f'{network} — Name unavailable',
                                  help='Filter by network ID or name. Leave empty to include all networks, including stations with no network ID.')
    minimum = maximum = None
    unknown = False
    if 'elevation_ft' in frame:
        enabled = ui.checkbox('Filter by elevation', key=f'{prefix}_filter_elevation')
        if enabled:
            available = frame.elevation_ft.dropna()
            low = float(math.floor(available.min())) if not available.empty else 0.
            high = float(math.ceil(available.max())) if not available.empty else 10000.
            left, right = ui.columns(2)
            minimum = left.number_input('Minimum elevation (ft)', value=low, step=100., key=f'{prefix}_elevation_min')
            maximum = right.number_input('Maximum elevation (ft)', value=high, step=100., key=f'{prefix}_elevation_max')
            unknown = ui.checkbox('Include stations with unknown elevation', value=False,
                                  key=f'{prefix}_unknown_elevation')
            if minimum > maximum:
                ui.error('Minimum elevation must not exceed maximum elevation.')
                return frame.iloc[:0]
    return filter_station_metadata(frame, networks, minimum, maximum, unknown)


def station_context_table(frame):
    """Keep numeric elevation for sorting in Streamlit tables."""
    frame = enrich_network_names(frame)
    columns = ['station_id', 'name', 'mnet_id', 'network_name', 'elevation_ft', 'wfo_best', 'wfo_assignment_source', 'station_context']
    table = normalize_station_metadata(frame)[[c for c in columns if c in frame]].copy()
    if 'mnet_id' in table:
        numeric = pd.to_numeric(table.mnet_id, errors='coerce')
        if numeric.notna().sum() == table.mnet_id.notna().sum():
            table['mnet_id'] = numeric.astype('Int64')
    return table.rename(columns={
        'mnet_id': 'Synoptic Network ID', 'network_name': 'Synoptic Network Name', 'elevation_ft': 'Elevation (ft)'})
