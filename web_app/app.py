import streamlit as st
from feedback_form import show_feedback
from page_help import render_page_help


st.set_page_config(
    page_title="Alaska Point Verification Dashboard",
    page_icon="🌦️",
    layout="wide",
)


def home():
    st.title("Alaska Point Verification Dashboard")
    render_page_help("home")
    show_feedback("Home")
    st.markdown(
        """
        Verify archived Alaska forecasts against station observations.

        - **Verification Overview** scores all sites that match your filters.
          Review the all-sites charts and select stations on the map.
        - **Selected-Site Verification** scores the stations you select on the
          map or enter by ID. It picks up the model, element, and dates from
          Verification Overview.
        - **Storm Zoom** plots forecasts and observations for an event at
          individual stations.
        - **Model Comparison** scores two models on common forecast and
          observation cases.
        - **Verification Scorecard** compares available models across a selected
          forecast lead range.
        - **Snowfall Event Verification** compares QC-reviewed event snowfall with
          archived snowfall or QPF-derived estimates across forecast runs.
        """
    )
    st.caption("Each analysis page shows archive date coverage before you run. "
               "Tables and technical details are available from Downloads.")


st.navigation([
    st.Page(home, title="Home", default=True),
    st.Page("pages/1_Map_Explorer.py", title="Verification Overview", url_path="Map_Explorer"),
    st.Page("pages/2_Aggregate_Verification.py", title="Selected-Site Verification", url_path="Aggregate_Verification"),
    st.Page("pages/3_Storm_Zoom.py"),
    st.Page("pages/4_Model_Comparison.py"),
    st.Page("pages/5_Verification_Scorecard.py"),
    st.Page("pages/6_Snowfall_Verification.py", title="Snowfall Event Verification"),
]).run()
