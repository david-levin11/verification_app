"""Shared verification dates for Alaska daily temperature forecast archives.

Corrected NBM MaxT ends at next-day 06Z. Observations label that 12Z–06Z
window by its starting date. Legacy MaxT at 12Z already carries that date.
NDFD retains its calendar-date convention. URMA supplies the window start
date explicitly.
No initialization times or lead hours are rewritten here.
"""
import pandas as pd
from config import NDFD_EXP_NATIVE, experimental_temperature, get_model_pair_date_column, get_pairing_method

NBM_MODELS = {'nbm', 'nbm_exp', 'nbmqmd', 'nbmqmd_exp'}


def forecast_target_time(frame, model, element, align_by_date=False):
    column = forecast_target_column(model, element)
    if column not in frame and column in {'window_start', 'window_end'}:
        column = f'model_{column}'
    time = pd.to_datetime(frame[column], errors='coerce', utc=True).dt.tz_convert(None).astype('datetime64[ns]')
    if not align_by_date and get_pairing_method(element) != 'date':
        return time
    target = time.dt.normalize()
    if element == 'maxt' and model in NBM_MODELS:
        # Explicit endpoint convention, not an inference about the run cycle.
        endpoint = time.eq(time.dt.normalize() + pd.Timedelta(hours=6))
        target = target.where(~endpoint, target - pd.Timedelta(days=1))
    return target


def forecast_target_sql(model, element, align_by_date=False):
    """DuckDB equivalent, so date filters and Python pairing cannot diverge."""
    if not align_by_date and get_pairing_method(element) != 'date':
        return 'valid_time'
    column = forecast_target_column(model, element)
    day = f"date_trunc('day', {column})"
    if element == 'maxt' and model in NBM_MODELS:
        return (f"CASE WHEN {column} = {day} + INTERVAL '6 hours' "
                f"THEN {day} - INTERVAL '1 day' ELSE {day} END")
    return day


def matching_known_windows(frame, left, right):
    """Keep matching window bounds wherever both products document them."""
    matches = pd.Series(True, index=frame.index)
    for edge in ('start', 'end'):
        a, b = f'{left}{edge}', f'{right}{edge}'
        if {a, b}.issubset(frame):
            first = pd.to_datetime(frame[a], utc=True, errors='coerce')
            second = pd.to_datetime(frame[b], utc=True, errors='coerce')
            matches &= first.isna() | second.isna() | first.eq(second)
    return matches
def forecast_target_column(model, element):
    if model == 'urma' and get_pairing_method(element) == 'date':
        return 'date'
    if model == NDFD_EXP_NATIVE:
        return 'window_start' if element == 'maxt' else 'window_end'
    if experimental_temperature(model, element):
        return 'window_start'
    return get_model_pair_date_column(element) if get_pairing_method(element) == 'date' else 'valid_time'
