"""Network identifiers and labels; never change a station's network ID.

Synoptic Networks service: https://docs.synopticdata.com/services/networks
Response fields: https://docs.synopticdata.com/services/json-output-format
A small offline fallback is based on the provider directory at
https://providers.docs.synopticdata.com/. The full catalog takes precedence.
"""
import os
import re
import pandas as pd
import requests

NETWORKS_URL = 'https://api.synopticdata.com/v2/networks'
OFFLINE_NAMES = {
    '1': 'ASOS/AWOS', '2': 'RAWS', '14': 'Environment Canada', '25': 'SNOTEL',
    '65': 'CWOP', '73': 'COOPA', '74': 'COOPAB', '75': 'COOPABC',
    '76': 'COOPAC', '77': 'COOPB', '78': 'COOPBC', '79': 'COOPC',
    '80': 'UCOOP', '90': 'Alaska DOT', '258': 'HF-ASOS', '262': 'CoCoRaHS',
    '284': 'SYNOP', '286': 'NDBC', '332': 'Marine Exchange Alaska (MXAK)',
}


def normalize_network_id(value):
    if pd.isna(value):
        return None
    text = str(value).strip()
    return re.sub(r'^(\d+)\.0+$', r'\1', text) or None


def network_catalog(payload):
    """Parse the documented MNET response, ignoring incomplete entries."""
    if not isinstance(payload, dict) or str(payload.get('SUMMARY', {}).get('RESPONSE_CODE')) not in {'1', 'OK'}:
        return {}
    result = {}
    for row in payload.get('MNET') or []:
        if not isinstance(row, dict):
            continue
        network_id = normalize_network_id(row.get('ID'))
        short = str(row.get('SHORTNAME') or '').strip()
        long = str(row.get('LONGNAME') or '').strip()
        name = f'{short} — {long}' if short and long and short.casefold() != long.casefold() else short or long
        if network_id and name:
            result[network_id] = name
    return result


def fetch_network_catalog(token=None, timeout=6):
    """Optional server-side lookup. Never expose tokens in UI/errors."""
    token = token or os.getenv('SYNOPTIC_TOKEN')
    if not token:
        return {}
    try:
        response = requests.get(NETWORKS_URL, params={'token': token, 'output': 'json'}, timeout=timeout)
        response.raise_for_status()
        return network_catalog(response.json())
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return {}


def network_names(frame, catalog=None):
    """Prefer names supplied with station metadata, then full API, then fallback.

    Names are associated with IDs, so a missing name on one station can be
    filled from another station with the same ID. Conflicting names are not
    guessed; the catalog/fallback can resolve those IDs.
    """
    names = dict(OFFLINE_NAMES)
    names.update(catalog or {})
    if 'mnet_id' not in frame:
        return names
    ids = frame.mnet_id.map(normalize_network_id)
    for column in ('mnet_name', 'network_short_name', 'network_long_name', 'network_name'):
        if column not in frame:
            continue
        values = frame[column].astype('string').str.strip()
        good = ids.notna() & values.notna() & values.ne('') & ~values.str.lower().isin(['unknown', 'nan', 'none'])
        table = pd.DataFrame({'id': ids[good], 'name': values[good]}).drop_duplicates()
        unique = table.groupby('id').name.transform('nunique').eq(1)
        names.update(table.loc[unique].set_index('id').name.to_dict())
    return names


def enrich_network_names(frame, catalog=None):
    """Add readable names without changing identifiers or filtering behavior."""
    if 'mnet_id' not in frame:
        return frame
    result = frame.copy()
    result['network_name'] = result.mnet_id.map(normalize_network_id).map(network_names(frame, catalog))
    return result
