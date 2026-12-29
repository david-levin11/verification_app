"""Whole-hour UTC inputs and concise labels for archived times."""
from datetime import time

import pandas as pd


def hour_select(ui, label, default=time(), *, key):
    """Offer exactly 24 UTC times; no minute-specific input is possible."""
    return ui.selectbox(label, [time(hour) for hour in range(24)],
                        index=default.hour, format_func=lambda value: f'{value.hour:02d}Z',
                        key=key)


def archive_time_label(value, date_format='%Y-%m-%d'):
    """Omit redundant minutes, but identify real off-hour archive records accurately."""
    stamp = pd.Timestamp(value)
    if stamp.second or stamp.microsecond or stamp.nanosecond:
        clock = '%H:%M:%S'
    elif stamp.minute:
        clock = '%H:%M'
    else:
        clock = '%H'
    return stamp.strftime(f'{date_format} {clock}Z')
