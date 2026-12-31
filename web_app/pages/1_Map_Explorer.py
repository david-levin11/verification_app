from aprfc_mask import MASK_SOURCES, mask_caption, mask_columns, mask_summary
from aprfc_observations import APRFC_PROVENANCE_COLUMNS, aprfc_match_caption, aprfc_qc_summary
from data_downloads import DataDownloads
downloads = DataDownloads('map')
from archive_paths import configured_paths
import streamlit as st
from feedback_form import show_feedback
from page_help import render_page_help, ETS_HELP
import pandas as pd

from sidebar_controls import shared_sidebar_controls
from page_controls import PageControls
from station_selection import selected_station_ids, set_map_station_ids, show_selected_stations
from station_metadata import read_station_metadata, network_elevation_controls, station_context_table

ui = PageControls("map")

from config import (
    get_map_metrics,
)

from data_loader import fetch_data
from station_crosswalk import (apply_station_crosswalk, canonical_station_ids,
                               canonical_station_metadata, resolve_station_crosswalk)
from wind_verification import compass_agreement
from wind_event_panel import apply_wind_subset, show_compass_agreement, show_wind_subset
from archive_files import gust_observation_coverage
from pairing import build_verification_pairs
from metrics import compute_station_metrics
from maps import plot_station_metric_map, METRIC_COLOR_CONFIG
from probability_overview import (build_probability_overview, render_probability_overview,
    probability_map_rows, PROBABILITY_MAP_METRICS, EXPLANATIONS)
from config import is_probabilistic
from category_charts import render_category_charts
from color_scales import scale_controls, scale_units, clipping_caption


from precipitation_skill import PRECIPITATION_ELEMENTS
from refs_members import REFS_MEMBERS, REFS_MEMBER_COLUMNS, model_label
from verification_charts import render_precipitation_skill, render_time_scores


load_station_metadata = st.cache_data(read_station_metadata)


st.title("Verification Overview")
render_page_help('map')

def show_coverage_diagnostics(candidate_stations,modeldf,obdf,merged,station_metrics):
    candidate=set(map(str,candidate_stations))
    model_sites=set(modeldf.get('station_id',[]))
    obs_sites=set(obdf.get('station_id',obdf.get('stid',[])))
    paired=set(merged.get('station_id',[]))
    table=pd.DataFrame({'station_id':sorted(candidate)})
    table['has_model']=table.station_id.isin(model_sites)
    table['has_observation']=table.station_id.isin(obs_sites)
    table['has_matched_cases']=table.station_id.isin(paired)
    counts=pd.DataFrame({'dataset':['Forecasts','Observations','Matched cases','Station metrics'],
        'rows':[len(modeldf),len(obdf),len(merged),len(station_metrics)]})
    return table,counts

# ---------------------------------------------------------------------
# Shared sidebar controls
# ---------------------------------------------------------------------

controls = shared_sidebar_controls(show_category_set=False, page_key="map")
show_feedback("Map Explorer", controls)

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

# ---------------------------------------------------------------------
# Map-specific sidebar controls
# ---------------------------------------------------------------------

metadata_path = configured_paths()['metadata_path']

station_meta = load_station_metadata(metadata_path)

if station_meta.empty:
    downloads.issue("Station metadata file not found or empty.", fatal=True)
    downloads.stop()

st.markdown(
    "Use metadata filters to choose candidate stations, then compute site-level verification metrics."
)

# ---------------------------------------------------------------------
# Metadata filters
# ---------------------------------------------------------------------

f1, f2, f3 = ui.columns(3)

context_options = ["All"]
if "station_context" in station_meta.columns:
    context_options += sorted(station_meta["station_context"].dropna().unique().tolist())

selected_context = f1.selectbox(
    "Station Context",
    context_options,
    key="map_station_context",
)

wfo_options = ["All"]
if "wfo_best" in station_meta.columns:
    wfo_options += sorted(station_meta["wfo_best"].dropna().unique().tolist())

selected_wfo = f2.selectbox(
    "WFO",
    wfo_options,
    key="map_wfo",
)

zone_type = f3.selectbox(
    "Zone Filter Type",
    ["None", "Public Zone", "Coastal Marine Zone", "Offshore Zone"],
    key="map_zone_type",
)

filtered_meta = station_meta.copy()

if selected_context != "All" and "station_context" in filtered_meta.columns:
    filtered_meta = filtered_meta[filtered_meta["station_context"] == selected_context]

if selected_wfo != "All" and "wfo_best" in filtered_meta.columns:
    filtered_meta = filtered_meta[filtered_meta["wfo_best"] == selected_wfo]

if zone_type == "Public Zone" and "public_zone_id" in filtered_meta.columns:
    zone_options = ["All"] + sorted(
        filtered_meta["public_zone_id"].dropna().unique().tolist()
    )
    selected_zone = ui.selectbox(
        "Public Zone",
        zone_options,
        key="map_public_zone",
    )
    if selected_zone != "All":
        filtered_meta = filtered_meta[filtered_meta["public_zone_id"] == selected_zone]

elif zone_type == "Coastal Marine Zone" and "coastal_marine_zone_id" in filtered_meta.columns:
    zone_options = ["All"] + sorted(
        filtered_meta["coastal_marine_zone_id"].dropna().unique().tolist()
    )
    selected_zone = ui.selectbox(
        "Coastal Marine Zone",
        zone_options,
        key="map_coastal_marine_zone",
    )
    if selected_zone != "All":
        filtered_meta = filtered_meta[
            filtered_meta["coastal_marine_zone_id"] == selected_zone
        ]

elif zone_type == "Offshore Zone" and "offshore_zone_id" in filtered_meta.columns:
    zone_options = ["All"] + sorted(
        filtered_meta["offshore_zone_id"].dropna().unique().tolist()
    )
    selected_zone = ui.selectbox(
        "Offshore Zone",
        zone_options,
        key="map_offshore_zone",
    )
    if selected_zone != "All":
        filtered_meta = filtered_meta[
            filtered_meta["offshore_zone_id"] == selected_zone
        ]

filtered_meta = network_elevation_controls(filtered_meta, ui, 'map')
candidate_stations = sorted(filtered_meta["station_id"].dropna().unique().tolist())

candidate_crosswalk = resolve_station_crosswalk(candidate_stations, station_meta)
site_candidates = canonical_station_ids(candidate_stations, candidate_crosswalk)
st.caption(f"{len(site_candidates)} candidate stations from metadata filters.")
downloads.add(station_context_table(canonical_station_metadata(filtered_meta, candidate_crosswalk)),
              name='Matching stations')


metric_options = get_map_metrics(model, element)

# If model/element changes and previous metric is invalid, reset safely.
current_metric = st.session_state.get("map_selected_metric", metric_options[0])
if current_metric not in metric_options:
    current_metric = metric_options[0]
    st.session_state["map_selected_metric"] = current_metric

selected_metric = ui.selectbox(
    "Map Metric",
    metric_options,
    index=metric_options.index(current_metric),
    key="map_selected_metric",
    format_func=lambda metric: METRIC_COLOR_CONFIG.get(metric,{}).get("label",metric) if metric in (*PROBABILITY_MAP_METRICS, 'ets', 'frequency_bias') else metric,
)

# ---------------------------------------------------------------------
# Fetch and compute
# ---------------------------------------------------------------------

if st.button("Build Station Metric Map", type="primary", disabled=not controls["can_run"]):
    try:
        with st.spinner("Fetching data and computing station-level verification metrics..."):
            modeldf, obdf, message = fetch_data(
                analysis_mode="Aggregate Verification",
                model=model,
                obs=obs,
                start_date=start_date,
                end_date=end_date,
                station_list=candidate_stations,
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

            crosswalk = resolve_station_crosswalk(candidate_stations, modeldf, obdf, station_meta)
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

            result_metadata = canonical_station_metadata(station_meta, crosswalk)
            station_metrics = compute_station_metrics(
                merged=merged,
                station_meta=result_metadata,
                threshold=threshold,
                threshold_operator=threshold_operator,
                element=element,
                probabilistic=model_is_probabilistic,
            )


            if station_metrics.empty:
                st.warning("Pairs were created, but no station metrics were produced.")
                downloads.add(merged,name="Unscored paired cases")
                downloads.stop()

            st.session_state['station_coverage_tables']=show_coverage_diagnostics(
                canonical_station_ids(candidate_stations, crosswalk),modeldf,obdf,merged,station_metrics)
            st.session_state['map_station_crosswalk'] = crosswalk
            selected = selected_station_ids()
            if any(station in crosswalk for station in selected):
                set_map_station_ids(canonical_station_ids(selected, crosswalk))

            st.session_state['station_wind_counts'] = wind_counts
            st.session_state['station_compass_agreement'] = (
                compass_agreement(merged) if wind_settings['verify_direction'] else None
            )
            st.session_state['station_gust_coverage'] = gust_observation_coverage(obdf) if element == 'gust' else None
            st.session_state['map_probability_cases'] = (build_probability_overview(
                merged,element,threshold,threshold_operator) if model_is_probabilistic else None)
            # Only retain chart inputs, not another copy of the full forecast archive.
            chart_columns=[c for c in ['station_id','model_value','obs_value','init_time','valid_time','forecast_hour',
                                        *REFS_MEMBER_COLUMNS] if c in merged]
            if obs == 'aprfc' and element == 'precip24hr':
                chart_columns.extend(c for c in ['obs_window_start', 'obs_window_end', 'obs_station_id',
                                                 *APRFC_PROVENANCE_COLUMNS] if c in merged)
            elif obs in MASK_SOURCES:
                chart_columns.extend(c for c in ['obs_valid_time', 'obs_window_start', 'obs_window_end', 'obs_station_id',
                                                 *mask_columns(obs)] if c in merged)
            st.session_state['map_aprfc_mask_summary'] = mask_summary(message) if obs in MASK_SOURCES else None
            st.session_state['map_chart_cases']=merged[chart_columns].copy()
            st.session_state["station_metrics"] = station_metrics
            st.session_state["station_metrics_context"] = {
                "model": model,
                "archive_root": archive_root,
                "refs_root": controls["refs_root"],
                "element": element,
                "obs": obs,
                "percentile": percentile,
                "forecast_projection": forecast_projection,
                "forecast_hours": forecast_hours,
                "forecast_lead_range": controls["forecast_lead_range"],
                "include_lower_lead": controls["include_lower_lead"],
                "start_date": start_date,
                "end_date": end_date,
                "threshold": threshold,
                "threshold_operator": threshold_operator,
                "obs_time_tolerance": obs_time_tolerance,
                **wind_settings,
                "candidate_stations": candidate_stations,
            }
    except Exception as exc:
        downloads.issue(str(exc),fatal=True)




# ---------------------------------------------------------------------
# Display previous/current results
# ---------------------------------------------------------------------

if "station_metrics" in st.session_state:
    station_metrics = st.session_state["station_metrics"]
    for table,name in zip(st.session_state.get('station_coverage_tables',[]),['Station coverage','Coverage counts']):
        downloads.add(table,name=name)

    # Warn if the displayed map was computed with different settings.
    result_context = st.session_state.get("station_metrics_context", {})
    current_context = {
            "model": model,
            "archive_root": archive_root,
            "refs_root": controls["refs_root"],
            "element": element,
            "obs": obs,
            "percentile": percentile,
            "forecast_projection": forecast_projection,
            "forecast_hours": forecast_hours,
            "forecast_lead_range": controls["forecast_lead_range"],
                "include_lower_lead": controls["include_lower_lead"],
            "start_date": start_date,
            "end_date": end_date,
            "threshold": threshold,
            "threshold_operator": threshold_operator,
            "obs_time_tolerance": obs_time_tolerance,
            **wind_settings,
            "candidate_stations": candidate_stations,
        }

    if result_context.get('obs') == 'aprfc':
        st.caption(aprfc_match_caption(result_context.get('element', element)))
    elif result_context.get('obs') in MASK_SOURCES:
        st.caption(mask_caption(result_context.get('obs')))
        if st.session_state.get('map_aprfc_mask_summary'):
            st.caption(st.session_state['map_aprfc_mask_summary'])
    if result_context.get('element') == 'gust' and st.session_state.get('station_gust_coverage'):
        st.caption(st.session_state['station_gust_coverage'])
    show_wind_subset(result_context, st.session_state.get('station_wind_counts'))

    if result_context and result_context != current_context:
        st.info(
            "The displayed station metrics were computed with previous settings. "
            "Click **Build Station Metric Map** to refresh with the current sidebar selections."
        )

    map_tab,overview_tab=st.tabs(['Station Map','All-Sites Overview'])
    display_element = result_context.get('element', element)
    with map_tab:
        st.subheader('Station Metric Map')
        limits = None
        display_metrics=station_metrics
        if selected_metric == 'ets':
            st.markdown(ETS_HELP)
        if selected_metric in PROBABILITY_MAP_METRICS:
            st.caption(EXPLANATIONS[selected_metric])
            minimum=ui.number_input('Minimum probability cases per mapped station',min_value=1,value=1,step=1,
                                    key='map_probability_minimum')
            if 'n_prob' in station_metrics:
                display_metrics=probability_map_rows(station_metrics,selected_metric,minimum)
                st.caption(f'{len(station_metrics)-len(display_metrics):,} stations excluded by the probability sample minimum. '
                           'This changes the map only; downloads and the all-sites overview retain all cases.')
        if not display_metrics.empty and selected_metric in display_metrics:
            plotted_metrics = display_metrics.dropna(subset=[c for c in ['latitude','longitude',selected_metric] if c in station_metrics])
            limits = scale_controls(ui, plotted_metrics[selected_metric], display_element, selected_metric)
        st.caption("Click a station to select it; click again to deselect. Selected stations have a gold outline.")
        plot_station_metric_map(display_metrics, selected_metric, limits, display_element,
                                units=scale_units(display_element, selected_metric))
        if limits is not None:
            clipping_caption(plotted_metrics[selected_metric], limits)
        show_selected_stations(canonical_station_metadata(
            station_meta, st.session_state.get('map_station_crosswalk', {})
        ))
    with overview_tab:
        show_compass_agreement(result_context, st.session_state.get('station_compass_agreement'), downloads)
        st.caption('All-Sites Overview uses every matched case from the completed Verification Overview run, including stations without coordinates. '
                   'Station selections and map display filters do not change these charts. Use Selected-Site Verification for selected stations.')
        chart_cases=st.session_state.get('map_chart_cases')
        if chart_cases is None or not result_context:
            st.info('Rebuild the map to generate the all-sites category charts for this run.')
        else:
            display_model = result_context['model']
            label = model_label(display_model)
            if display_model in REFS_MEMBERS:
                downloads.add(chart_cases, name='REFS member paired cases')
            if result_context.get('obs') == 'aprfc' and display_element == 'precip24hr':
                downloads.add(chart_cases, name='APRFC 24-hour paired cases')
            elif result_context.get('obs') in MASK_SOURCES:
                downloads.add(chart_cases, name='APRFC-masked OBS paired cases')
            if is_probabilistic(display_model, display_element):
                label += f" p{result_context['percentile']}"
            labels = {'model_value': label}
            event_threshold = result_context.get('threshold', threshold)
            event_operator = result_context.get('threshold_operator', threshold_operator)
            render_time_scores(chart_cases, display_element, event_threshold, event_operator,
                               labels, ui, downloads)
            if display_element in PRECIPITATION_ELEMENTS:
                chart_metadata = canonical_station_metadata(
                    station_meta, st.session_state.get('map_station_crosswalk', {})
                )
                render_precipitation_skill(chart_cases, display_element,
                                           event_operator, labels, chart_metadata, ui, downloads)
            render_category_charts(chart_cases,result_context,ui,downloads,'All sites in map run')
        if result_context and is_probabilistic(result_context['model'],display_element):
            probability_data=st.session_state.get('map_probability_cases')
            if probability_data is None:
                st.info('Rebuild the map to generate the probability overview for this run.')
            else:
                render_probability_overview(probability_data,result_context,downloads)


    if station_metrics.empty:
        st.warning(
            "No station metrics were produced. Check whether model/obs pairs were created."
        )
        downloads.stop()

    if selected_metric not in station_metrics.columns:
        st.warning(
            f"Selected metric '{selected_metric}' is not available. "
            f"Available columns: {station_metrics.columns.tolist()}"
        )
        downloads.add(station_metrics, use_container_width=True, hide_index=True, name='Station metrics')
        downloads.stop()

    downloads.add(
        station_metrics.sort_values(selected_metric, ascending=False),
        use_container_width=True,
        hide_index=True,
        column_config={'mnet_id': 'Synoptic Network ID', 'elevation_ft': 'Elevation (ft)'}, name='Station metrics')




downloads.render()
