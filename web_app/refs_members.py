"""Deterministic views of the default Alaska REFS member recipe."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RefsMember:
    source: str
    member_id: str
    lag_hours: int
    max_source_lead: int

    @property
    def key(self):
        return f'refs-{self.source}-{self.member_id}-lag{self.lag_hours:02d}'

    @property
    def label(self):
        name = {'rrfs': 'RRFS control', 'rrfsens': f'RRFS {self.member_id}', 'hrrr': 'HRRR'}[self.source]
        return f'REFS · {name} · {self.lag_hours} h lag'


REFS_MEMBERS = {
    member.key: member
    for lag in (0, 6)
    for member in (
        RefsMember('rrfs', 'control', lag, 60),
        *(RefsMember('rrfsens', f'm{number:03d}', lag, 60) for number in range(1, 6)),
        RefsMember('hrrr', 'control', lag, 48),
    )
}
REFS_MEMBER_COLUMNS = ('refs_member_id', 'source_init_time', 'source_forecast_hour', 'member_lag_hours')
MEMBER_CYCLE_CAPTION = 'REFS member leads and runs are relative to the REFS cycle.'
MEMBER_TIMING_CAPTION = (MEMBER_CYCLE_CAPTION
                         + ' Paired-case downloads include the original source initialization and lead.')


def model_label(model):
    member = REFS_MEMBERS.get(model)
    return member.label if member else model.upper()


def model_option_label(model):
    return model_label(model) if model in REFS_MEMBERS else model
