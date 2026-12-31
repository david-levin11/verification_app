from aprfc_mask import MASK_SOURCES, mask_caption, mask_summary
from aprfc_observations import aprfc_match_caption, aprfc_qc_summary
from chart_downloads import render_chart
from data_downloads import DataDownloads
downloads = DataDownloads('aggregate')
import pandas as pd
import streamlit as st
from feedback_form import show_feedback
from page_help import render_page_help

from sidebar_controls import shared_sidebar_controls
from page_controls import PageControls
from station_selection import station_ids_input, parse_station_ids

ui = PageControls("aggregate")

from config import get_element_config, is_probabilistic
from category_charts import render_category_charts

from data_loader import fetch_data
from archive_paths import configured_paths
from station_crosswalk import (apply_station_crosswalk, canonical_station_ids,
                               canonical_station_metadata, resolve_station_crosswalk)
from station_metadata import read_station_metadata
from precipitation_skill import PRECIPITATION_ELEMENTS
from refs_members import model_label
from verification_charts import render_precipitation_skill, render_time_scores
from forecast_archive import probability_description
from probability import forecast_probability_details
from wind_verification import compass_agreement
from wind_event_panel import apply_wind_subset, show_compass_agreement, show_wind_subset
from archive_files import gust_observation_coverage
from pairing import build_verification_pairs
from metrics import compute_summary_metrics
from plots import (
    plot_fixed_lead_temperature,
    plot_threshold_reliability,
    plot_quantile_rank_histogram,
)


def show_temperature_time_series(pairs, model, percentile):
    st.subheader("Single-site temperature time series")
    required = ['station_id', 'valid_time', 'obs_valid_time', 'forecast_hour', 'model_value', 'obs_value']
    if pairs.empty or not set(required).issubset(pairs):
        st.info("No matched temperature cases with forecast leads and report times are available.")
        return

    columns = required + ['source_station_id', 'obs_station_id', 'init_time', 'obs_time_offset_minutes']
    available = pairs.filter(items=columns)
    available['forecast_hour'] = pd.to_numeric(available.forecast_hour, errors='coerce')
    available = available.dropna(subset=required)
    available = available.loc[available.forecast_hour.between(0, float('inf'), inclusive='left')]
    if available.empty:
        st.info("No matched temperature cases with forecast leads and report times are available.")
        return

    site_control, lead_control = ui.columns(2)
    station = site_control.selectbox("Time series station", sorted(available.station_id.unique()),
                                     key='temp2m_series_station')
    site_pairs = available.loc[available.station_id.eq(station)]
    lead = lead_control.selectbox("Forecast lead for time series", sorted(site_pairs.forecast_hour.unique()),
                                   format_func=lambda hours: f'+{hours:g} h', key='temp2m_series_lead')
    selected = site_pairs.loc[site_pairs.forecast_hour.eq(lead)].sort_values('valid_time')
    st.caption(f"{len(selected):,} matched pairs across the selected dates. "
               "Forecasts are plotted at valid time and observations at their actual report times.")
    render_chart(plot_fixed_lead_temperature(selected, station, model, lead, percentile),
                 '2-meter temperature time series')
    downloads.add(selected.filter(items=['station_id', 'source_station_id', 'obs_station_id',
                  'init_time', 'forecast_hour', 'valid_time', 'model_value', 'obs_valid_time',
                  'obs_value', 'obs_time_offset_minutes']), name='Temperature time series pairs')


st.title("Selected-Site Verification")
render_page_help('aggregate')

# ---------------------------------------------------------------------
# Shared sidebar controls
# ---------------------------------------------------------------------

controls = shared_sidebar_controls(show_category_set=True, page_key="aggregate")
show_feedback("Aggregate Verification", controls)

archive_root = controls["archive_root"]
model = controls["model"]
element = controls["element"]
obs = controls["obs"]
element_cfg = controls["element_cfg"]
model_is_probabilistic = controls["model_is_probabilistic"]
percentile = controls["percentile"]
forecast_projection = controls["forecast_projection"]
forecast_hours = controls["forecast_hours"]
start_date = controls["start_date"]
end_date = controls["end_date"]
threshold = controls["threshold"]
threshold_operator = controls["threshold_operator"]
obs_time_tolerance = controls["obs_time_tolerance"]
wind_settings = {key: controls[key] for key in (
    'minimum_observed_speed', 'observed_sectors', 'verify_direction'
)}
category_set = controls["category_set"]

# ---------------------------------------------------------------------
# Aggregate-specific controls
# ---------------------------------------------------------------------

group_name = ui.sidebar.text_input(
    "Group Name",
    value=st.session_state.get("aggregate_group_name", "Custom Selection"),
    key="aggregate_group_name",
)

station_ids_text = station_ids_input("aggregate", "aggregate_station_ids_input",
    "Station IDs for Selected-Site Verification", default="EROWC, LIXA2, RIXA2, NKXA2")
station_list = parse_station_ids(station_ids_text)

selection_crosswalk = resolve_station_crosswalk(station_list)
st.caption(f"{len(canonical_station_ids(station_list, selection_crosswalk))} stations selected.")

# ---------------------------------------------------------------------
# Fetch and compute
# ---------------------------------------------------------------------

if st.button("Run Selected-Site Verification", type="primary", disabled=not controls["can_run"]):
    try:
        with st.spinner("Fetching and processing aggregate data..."):
            modeldf, obdf, message = fetch_data(
                analysis_mode="Aggregate Verification",
                model=model,
                obs=obs,
                start_date=start_date,
                end_date=end_date,
                station_list=station_list,
                forecast_hours=forecast_hours,
                forecast_lead_range=controls["forecast_lead_range"],
                include_lower_lead=controls["include_lower_lead"],
                storm_init_time=None,
                percentile_col_dict={},
                percentile=percentile,
                element=element,
                archive_root=archive_root,
                refs_root=controls['refs_root'],
                obs_time_tolerance=obs_time_tolerance,
                include_station_aliases=True,
            )

            if message:
                if obs in MASK_SOURCES and obdf.empty and (summary := mask_summary(message)):
                    st.caption(summary)
                if obs == "aprfc" and (qc_summary := aprfc_qc_summary(message)):
                    st.caption(qc_summary)
                fatal_markers = [
                    "Data Missing",
                    "Database error",
                    "Observation Database error",
                    "Observation schema error",
                    "No model data",
                    "No observation data",
                    "No NDFD data",
                    "No stations",
                ]

                if any(message.startswith(marker) for marker in fatal_markers):
                    downloads.issue(message, fatal=True)
                    downloads.stop()
                else:
                    downloads.issue(message)

            if modeldf.empty:
                downloads.issue("No model data returned.", fatal=True)
                downloads.stop()

            if obdf.empty:
                downloads.issue("No observation data returned.", fatal=True)
                downloads.stop()

            if element in PRECIPITATION_ELEMENTS:
                try:
                    metadata = read_station_metadata(configured_paths()['metadata_path'])
                except (OSError, ValueError) as exc:
                    downloads.add_json({'details': str(exc)}, name='Station metadata error')
                    metadata = pd.DataFrame()
                crosswalk = resolve_station_crosswalk(station_list, modeldf, obdf, metadata)
                st.session_state['aggregate_skill_metadata'] = canonical_station_metadata(metadata, crosswalk)
            else:
                crosswalk = resolve_station_crosswalk(station_list, modeldf, obdf)
            modeldf = apply_station_crosswalk(modeldf, crosswalk, 'source_station_id')
            obdf = apply_station_crosswalk(obdf, crosswalk, 'obs_station_id')
            merged = build_verification_pairs(
                modeldf=modeldf,
                obdf=obdf,
                model=model,
                obs=obs,
                element=element,
                percentile=percentile,
                obs_time_tolerance=obs_time_tolerance,
            )

            merged, wind_counts = apply_wind_subset(merged, dict(element=element, **wind_settings), downloads)

            summary = compute_summary_metrics(
                merged=merged,
                threshold=threshold,
                threshold_operator=threshold_operator,
                element=element,
                probabilistic=model_is_probabilistic,
            )

            st.session_state['aggregate_wind_counts'] = wind_counts
            st.session_state['aggregate_compass_agreement'] = (
                compass_agreement(merged) if wind_settings['verify_direction'] else None
            )
            st.session_state['aggregate_gust_coverage'] = gust_observation_coverage(obdf) if element == 'gust' else None
            st.session_state['aggregate_aprfc_mask_summary'] = mask_summary(message) if obs in MASK_SOURCES else None
            st.session_state["aggregate_merged"] = merged
            st.session_state["aggregate_summary"] = summary
            st.session_state["aggregate_context"] = {
                "model": model,
                "archive_root": archive_root,
                "refs_root": controls["refs_root"],
                "element": element,
                "obs": obs,
                "percentile": percentile,
                "forecast_projection": forecast_projection,
                "start_date": start_date,
                "end_date": end_date,
                "threshold": threshold,
                "threshold_operator": threshold_operator,
                "obs_time_tolerance": obs_time_tolerance,
                **wind_settings,
                "category_set": category_set,
                "group_name": group_name,
                "station_list": station_list,
            }
    except Exception as exc:
        downloads.issue(str(exc),fatal=True)

# ---------------------------------------------------------------------
# Display previous/current results
# ---------------------------------------------------------------------

if "aggregate_merged" in st.session_state and "aggregate_summary" in st.session_state:
    merged = st.session_state["aggregate_merged"]
    summary = st.session_state["aggregate_summary"]

    result_context = st.session_state.get("aggregate_context", {})
    current_context = {
        "model": model,
            "archive_root": archive_root,
            "refs_root": controls["refs_root"],
        "element": element,
        "obs": obs,
        "percentile": percentile,
        "forecast_projection": forecast_projection,
        "start_date": start_date,
        "end_date": end_date,
        "threshold": threshold,
            "threshold_operator": threshold_operator,
            "obs_time_tolerance": obs_time_tolerance,
            **wind_settings,
        "category_set": category_set,
        "group_name": group_name,
        "station_list": station_list,
    }

    if result_context.get('obs') == 'aprfc':
        st.caption(aprfc_match_caption(result_context.get('element', element)))
    elif result_context.get('obs') in MASK_SOURCES:
        st.caption(mask_caption(result_context.get('obs')))
        if st.session_state.get('aggregate_aprfc_mask_summary'):
            st.caption(st.session_state['aggregate_aprfc_mask_summary'])
    if result_context.get('element') == 'gust' and st.session_state.get('aggregate_gust_coverage'):
        st.caption(st.session_state['aggregate_gust_coverage'])
    show_wind_subset(result_context, st.session_state.get('aggregate_wind_counts'))

    if result_context and result_context != current_context:
        st.info(
            "The displayed aggregate verification was computed with previous settings. "
            "Click **Run Selected-Site Verification** to refresh with the current sidebar selections."
        )

    # Render saved results using the settings that produced them.
    model = result_context.get("model", model)
    element = result_context.get("element", element)
    obs = result_context.get("obs", obs)
    percentile = result_context.get("percentile", percentile)
    category_set = result_context.get("category_set", category_set)
    group_name = result_context.get("group_name", group_name)
    start_date = result_context.get("start_date", start_date)
    end_date = result_context.get("end_date", end_date)
    forecast_projection = result_context.get("forecast_projection", forecast_projection)
    element_cfg = get_element_config(element)
    model_is_probabilistic = is_probabilistic(model, element)

    st.subheader("Summary Metrics")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Pairs", f"{summary.get('n', 0):,.0f}")
    c2.metric("Bias", f"{summary.get('bias', float('nan')):.2f}")
    c3.metric("MAE", f"{summary.get('mae', float('nan')):.2f}")
    c4.metric("RMSE", f"{summary.get('rmse', float('nan')):.2f}")

    c5, c6, c7, c8, c9 = st.columns(5)
    c5.metric("POD", f"{summary.get('pod', float('nan')):.2f}")
    c6.metric("FAR", f"{summary.get('far', float('nan')):.2f}")
    c7.metric("CSI", f"{summary.get('csi', float('nan')):.2f}")
    c8.metric("ETS", f"{summary.get('ets', float('nan')):.2f}")
    c9.metric("Frequency bias", f"{summary.get('frequency_bias', float('nan')):.2f}")


    st.caption(f"Event: {element} {result_context.get('threshold_operator', '>=')} "
               f"{result_context.get('threshold', threshold)} {element_cfg['units']}")
    if "brier_score" in summary:
        p1, p2, p3 = st.columns(3)
        p1.metric("Probability cases", f"{summary.get('n_prob', 0):,}")
        p2.metric("Brier score", f"{summary['brier_score']:.4f}")
        p3.metric("Reliability error", f"{summary['reliability_error']:.4f}")
        st.caption("Lower is better for both scores. Reliability error is the weighted "
                   "squared calibration error in 10% probability bins. "
                   +probability_description(result_context.get('model')=='refs'))

    if result_context.get('model')=='refs':
        info=forecast_probability_details(merged,element,result_context['threshold'],result_context['threshold_operator'])
        merged=merged.assign(forecast_probability=info.forecast_prob,probability_source=info.probability_source)
        st.caption('Probability sources: '+', '.join(f'{name}: {count:,}' for name,count in info.probability_source.value_counts().items()))
    show_compass_agreement(result_context, st.session_state.get('aggregate_compass_agreement'), downloads)
    downloads.add(summary,name="Aggregate summary")

    preview_cols = [
        "station_id",
        "valid_time",
        "init_time",
        "forecast_hour",
        "model_value",
        "obs_value",
        "obs_valid_time",
        "obs_time_offset_minutes",
        "obs_window_start",
        "obs_window_end",
    ]

    preview_cols += ['n_available','n_expected','complete','statistics_config','forecast_probability','probability_source']
    available_preview_cols = [c for c in preview_cols if c in merged.columns]

    downloads.add(
        merged,
        use_container_width=True,
        hide_index=True, name='Paired cases')

    if element == 'temp2m':
        show_temperature_time_series(merged, model, percentile)

    label = f'{model_label(model)} p{percentile}' if model_is_probabilistic else model_label(model)
    labels = {'model_value': label}
    event_threshold = result_context.get('threshold', threshold)
    event_operator = result_context.get('threshold_operator', threshold_operator)
    render_time_scores(merged, element, event_threshold, event_operator, labels, ui, downloads)
    if element in PRECIPITATION_ELEMENTS:
        render_precipitation_skill(merged, element, event_operator, labels,
                                   st.session_state.get('aggregate_skill_metadata', pd.DataFrame()),
                                   ui, downloads)

    # -----------------------------------------------------------------
    # Categorical verification
    # -----------------------------------------------------------------

    if category_set is not None:
        render_category_charts(merged,dict(model=model,element=element,obs=obs,
            percentile=percentile,start_date=start_date,end_date=end_date,
            forecast_projection=forecast_projection),ui,downloads,group_name,category_set)

    # -----------------------------------------------------------------
    # Probabilistic verification
    # -----------------------------------------------------------------

    if model_is_probabilistic:
        st.markdown("---")
        st.subheader("Probabilistic Verification")

        st.caption(
            "Reliability and rank histograms use the full set of available forecast "
            "percentile columns for the selected element."
        )

        col3, col4 = st.columns(2)
        downloads.add_json({'element':element,'columns':merged.columns.tolist()},name='Probability diagnostics')
        with col3:
            try:
                fig_rel = plot_threshold_reliability(
                    merged_df=merged,
                    threshold=result_context.get("threshold", threshold),
                    model=model,
                    obs=obs,
                    station_id=group_name,
                    start_date=start_date,
                    end_date=end_date,
                    element=element,
                    obs_col="obs_value",
                    threshold_operator=result_context.get("threshold_operator", threshold_operator),
                )
                render_chart(fig_rel, 'selected-site reliability chart')
            except Exception as e:
                downloads.issue(f"Reliability plot: {e}")

        with col4:
            try:
                fig_rank = plot_quantile_rank_histogram(
                    merged_df=merged,
                    model=model,
                    station_id=group_name,
                    start_date=start_date,
                    end_date=end_date,
                    element=element,
                    obs_col="obs_value",
                )
                render_chart(fig_rank, 'selected-site rank histogram')
            except Exception as e:
                downloads.issue(f"Rank histogram: {e}")
else:
    st.info(
        "Choose your settings and click **Run Selected-Site Verification**. "
        "Station selections from the Verification Overview page will appear here automatically."
    )



downloads.render()
