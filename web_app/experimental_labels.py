"""Display the archived NDFD_EXP extrema consistently across verification pages."""
from config import DAILY_EXTREMA, EXPERIMENTAL_NATIVE_ELEMENTS, NDFD_EXP, NDFD_EXP_NATIVE
from refs_members import model_label, model_option_label


DERIVED_MODEL_LABEL = 'NDFD_EXP (12 h extrema from hourly grids)'
NATIVE_MODEL_LABEL = 'NDFD_EXP (native extrema from export)'
DERIVED_METHODS = {
    'maxt': '12 h maximum of hourly temperature',
    'mint': '12 h minimum of hourly temperature',
    'minrh': '12 h minimum of hourly RH',
}


def forecast_model_option_label(model, *, native_fields=False):
    if model == NDFD_EXP_NATIVE:
        return NATIVE_MODEL_LABEL
    if model == NDFD_EXP:
        return 'NDFD_EXP (native extrema and 12 h derived extrema)' if native_fields else DERIVED_MODEL_LABEL
    return model_option_label(model)


def extrema_model_label(model, element):
    if model == NDFD_EXP_NATIVE or (model == NDFD_EXP and element in EXPERIMENTAL_NATIVE_ELEMENTS):
        return NATIVE_MODEL_LABEL
    if model == NDFD_EXP and element in DAILY_EXTREMA:
        return DERIVED_MODEL_LABEL
    return model_label(model)


def extrema_element_label(label, element, models):
    methods = []
    if element in DAILY_EXTREMA and NDFD_EXP in models:
        methods.append(f'NDFD_EXP: {DERIVED_METHODS[element]}')
    if ((element in DAILY_EXTREMA and NDFD_EXP_NATIVE in models)
            or element in EXPERIMENTAL_NATIVE_ELEMENTS):
        methods.append('native extremum from export')
    return ' · '.join([label, *methods])
