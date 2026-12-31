"""One session-wide forecast projection selection, with page-local widgets.

Calendar verification dates and initialization times remain page-specific.
Day intervals use continuous leads: Day 1 [0,24], later days (low,high].
Custom hour limits are inclusive on both edges.
"""
from dataclasses import dataclass
import streamlit as st
from config import FORECAST_PROJECTION_GROUPS, get_projection_lead_bounds
from page_controls import set_page_value

DAYS = [name for name in FORECAST_PROJECTION_GROUPS if name != 'All']
SHARED_KEY = '_shared_forecast_lead_selection'


@dataclass(frozen=True)
class LeadSelection:
    all_hours: bool = False
    mode: str = 'days'
    start: str = 'Day 1'
    end: str = 'Day 3'
    minimum: int = 0
    maximum: int = 72

    @property
    def bounds(self):
        if self.all_hours:
            return None
        return ((self.minimum, self.maximum) if self.mode == 'custom'
                else get_projection_lead_bounds(self.start, self.end))

    @property
    def include_lower(self):
        return self.mode == 'custom' or self.bounds is None or self.bounds[0] == 0

    @property
    def valid(self):
        return self.bounds is None or self.bounds[0] <= self.bounds[1]

    @property
    def label(self):
        if self.all_hours:
            return 'All'
        if self.mode == 'custom':
            return f'{self.minimum}–{self.maximum} h'
        first, last = sorted([self.start, self.end], key=DAYS.index)
        return f'{first} through {last}'


def lead_mask(leads, bounds, include_lower=True):
    """Filter actual archived lead hours, not an assumed cadence."""
    if bounds is None:
        return leads.ge(0)
    low, high = bounds
    return (leads.ge(low) if include_lower else leads.gt(low)) & leads.le(high)


def shared_lead_controls(ui, page, *, analysis_only=False):
    """Inherit other pages' latest selection without overwriting local edits.

    Match legacy widget keys on the overview, selected sites and comparison.
    Each page's selected forecast model and calendar dates stay independent.
    """
    if analysis_only:
        ui.caption('URMA analyses have zero forecast lead. The shared forecast range is saved for other pages.')
        return LeadSelection(all_hours=True)
    default = (LeadSelection(mode='custom', maximum=168) if page == 'compare'
               else LeadSelection(all_hours=page not in {'map', 'aggregate'}))
    shared = st.session_state.get(SHARED_KEY, default)
    prefix = 'ui_' if page in {'map', 'aggregate'} else ''
    keys = {
        'all_hours': f'{page}_{prefix}use_all_forecast_hours',
        'mode': f'{page}_{prefix}lead_selection_mode',
        'start': f'{page}_{prefix}forecast_projection_start',
        'end': f'{page}_{prefix}forecast_projection_end',
        'minimum': f'{page}_lead_min',
        'maximum': f'{page}_lead_max',
    }
    seen_key = f'_forecast_leads_seen_{page}'
    if st.session_state.get(seen_key) != shared:
        # Apply the global value before creating the local widgets. Only do
        # this for a new page or a changed shared value, not on a widget rerun.
        for field, key in keys.items():
            set_page_value(page, key, getattr(shared, field))
    ui.markdown('### Forecast Projection')
    all_hours = ui.checkbox('Use all forecast hours', key=keys['all_hours'])
    mode, start, end = shared.mode, shared.start, shared.end
    low, high = shared.minimum, shared.maximum
    if not all_hours:
        mode = ui.selectbox('Forecast range type', ['days', 'custom'],
                            format_func={'days': 'Forecast days', 'custom': 'Exact forecast hours'}.__getitem__,
                            key=keys['mode'])
        if mode == 'days':
            start = ui.selectbox('Start projection', DAYS, key=keys['start'])
            end = ui.selectbox('End projection', DAYS, key=keys['end'])
        else:
            left, right = ui.columns(2)
            low = left.number_input('Minimum lead (h)', min_value=0, step=1, key=keys['minimum'])
            high = right.number_input('Maximum lead (h)', min_value=0, step=1, key=keys['maximum'])
    selected = LeadSelection(all_hours, mode, start, end, low, high)
    # When hidden controls become visible their durable values may differ
    # from the current shared presets. Mirror all fields, including hidden ones.
    st.session_state[SHARED_KEY] = selected
    st.session_state[seen_key] = selected
    if not selected.valid:
        ui.error('Maximum forecast lead must be at least the minimum.')
    elif selected.bounds is None:
        ui.caption('Use every available archived forecast lead; missing steps are not filled.')
    else:
        lower, upper = selected.bounds
        ui.caption(f'Use leads {"≥" if selected.include_lower else ">"}{lower} through {upper} h.')
    ui.caption('This forecast lead selection carries across verification pages; calendar dates remain separate.')
    return selected
