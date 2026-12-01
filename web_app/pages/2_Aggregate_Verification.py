from chart_downloads import render_chart
from data_downloads import DataDownloads
downloads = DataDownloads('aggregate')
import streamlit as st
from feedback_form import show_feedback

from sidebar_controls import shared_sidebar_controls
from page_controls import PageControls
from station_selection import station_ids_input, parse_station_ids

ui = PageControls("aggregate")

from config import CATEGORY_CONFIG, get_element_config, is_probabilistic

from data_loader import fetch_data
from forecast_archive import probability_description
from probability import forecast_probability_details
from wind_verification import filter_observed_speed
from archive_files import gust_observation_coverage
from pairing import build_verification_pairs, add_category_columns
from metrics import compute_summary_metrics
from plots import (
    plot_forecast_bias_bar_chart,
    plot_confusion_matrix,
    plot_threshold_reliability,
    plot_quantile_rank_histogram,
)


st.title("Aggregate Verification")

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
minimum_observed_speed = controls["minimum_observed_speed"]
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
    "Station IDs for Aggregate Verification", default="EROWC, LIXA2, RIXA2, NKXA2")
station_list = parse_station_ids(station_ids_text)

st.caption(f"{len(station_list)} stations selected.")

# ---------------------------------------------------------------------
# Fetch and compute
# ---------------------------------------------------------------------

if st.button("Run Aggregate Verification", type="primary", disabled=not controls["can_run"]):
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
                storm_init_time=None,
                percentile_col_dict={},
                percentile=percentile,
                element=element,
                archive_root=archive_root,
                refs_root=controls['refs_root'],
                obs_time_tolerance=obs_time_tolerance,
            )

            if message:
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

            merged = build_verification_pairs(
                modeldf=modeldf,
                obdf=obdf,
                model=model,
                obs=obs,
                element=element,
                percentile=percentile,
                obs_time_tolerance=obs_time_tolerance,
            )

            before_minimum = len(merged)
            merged = filter_observed_speed(merged, minimum_observed_speed)
            if minimum_observed_speed is not None:
                st.caption(f'Observed gust ≥ {minimum_observed_speed:g} kt: {before_minimum-len(merged)} of {before_minimum} paired cases excluded.')
            if merged.empty:
                st.warning("No valid model/observation pairs were found.")
                downloads.stop()

            summary = compute_summary_metrics(
                merged=merged,
                threshold=threshold,
                threshold_operator=threshold_operator,
                element=element,
                probabilistic=model_is_probabilistic,
            )

            st.session_state['aggregate_minimum_counts'] = dict(before=before_minimum,
                excluded=before_minimum-len(merged))
            st.session_state['aggregate_gust_coverage'] = gust_observation_coverage(obdf) if element == 'gust' else None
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
                "minimum_observed_speed": minimum_observed_speed,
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
            "minimum_observed_speed": minimum_observed_speed,
        "category_set": category_set,
        "group_name": group_name,
        "station_list": station_list,
    }

    if result_context.get('element') == 'gust' and st.session_state.get('aggregate_gust_coverage'):
        st.caption(st.session_state['aggregate_gust_coverage'])
    if result_context.get('minimum_observed_speed') is not None:
        counts = st.session_state.get('aggregate_minimum_counts', {})
        st.caption(f"Observed gust ≥ {result_context['minimum_observed_speed']:g} kt; {counts.get('excluded', 0)} of {counts.get('before', 0)} paired cases excluded.")

    if result_context and result_context != current_context:
        st.info(
            "The displayed aggregate verification was computed with previous settings. "
            "Click **Run Aggregate Verification** to refresh with the current sidebar selections."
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

    c5, c6, c7 = st.columns(3)
    c5.metric("POD", f"{summary.get('pod', float('nan')):.2f}")
    c6.metric("FAR", f"{summary.get('far', float('nan')):.2f}")
    c7.metric("CSI", f"{summary.get('csi', float('nan')):.2f}")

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

    # -----------------------------------------------------------------
    # Categorical verification
    # -----------------------------------------------------------------

    if category_set is not None:
        category_cfg = CATEGORY_CONFIG[category_set]

        merged_cat = add_category_columns(
            pairs=merged,
            bins=category_cfg["bins"],
            label_values=list(category_cfg["labels"].keys()),
            model_category_col="model_category",
            obs_category_col="obs_category",
        )

        st.subheader(f"Categorical Verification: {category_set.title()}")

        col1, col2 = st.columns(2)

        with col1:
            fig_bias = plot_forecast_bias_bar_chart(
                merged_cat,
                "obs_category",
                "model_category",
                model,
                obs,
                group_name,
                start_date,
                end_date,
                forecast_projection,
                category_cfg["labels"],
                varname="model_value",
            )
            render_chart(fig_bias, 'category bias chart')

        with col2:
            fig_conf = plot_confusion_matrix(
                merged_cat,
                "obs_category",
                "model_category",
                model,
                obs,
                group_name,
                start_date,
                end_date,
                forecast_projection,
                category_cfg["labels"],
                varname="model_value",
            )
            render_chart(fig_conf, 'category confusion matrix')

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
                render_chart(fig_rel, 'threshold reliability plot')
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
                render_chart(fig_rank, 'quantile rank histogram')
            except Exception as e:
                downloads.issue(f"Rank histogram: {e}")
else:
    st.info(
        "Choose your settings and click **Run Aggregate Verification**. "
        "Station selections from the Map Explorer page will appear here automatically."
    )



downloads.render()
