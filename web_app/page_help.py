"""Plain-language, page-specific guidance; no archive reads or state changes."""
import streamlit as st

from help_walkthrough import render_walkthrough

ETS_HELP = (
    "**Equitable Threat Score (ETS):** How well did the forecast place the event at the correct "
    "station and time, after discounting hits that could happen by chance? It combines hits, misses "
    "and false alarms, adjusting for the event frequency. **1 is perfect; 0 is chance-level; negative "
    "values are worse than chance** (the theoretical minimum is −1/3). Higher is better. "
    "ETS is useful for comparing threshold-event detection on the same cases, but rare events or "
    "small samples can give unstable scores. It does not tell you how far off the rainfall amount "
    "was or distinguish a near miss from a distant miss."
)
FSS_HELP = (
    "**Fractions Skill Score (FSS):** Did the forecast put roughly the right proportion of "
    "stations meeting the selected threshold in the same neighborhood? For example, if 3 of 5 nearby stations reach the threshold "
    "in both the forecast and observations, their neighborhood fractions match even if different "
    "stations met the threshold. **1 is perfect fraction agreement; 0 is no fraction overlap**. Higher is "
    "better, but there is no universal pass/fail value. This app pools matched station neighborhoods "
    "for the same forecast run and valid time, including only centers with at least two matched "
    "stations within the selected radius. Larger radii are more forgiving of displacement and may "
    "hide local errors. This is a station-based approximation, not an area-weighted gridded FSS. "
    "Uneven station spacing, missing observations, thresholds and radius affect the result. "
    "If neither forecast nor observation contains an event in eligible neighborhoods, FSS is undefined."
)

POINT_GUIDE = """
| Metric | How to read it | Strength / caution |
| --- | --- | --- |
| Bias | Forecast minus observation, averaged; 0 is best. | Shows systematic over/underforecasting; opposite errors can cancel. |
| MAE | Mean absolute error; smaller is better, in the element's units. | Typical error size; does not indicate its direction. |
| RMSE | Root mean square error; smaller is better, in the element's units. | Highlights large errors; sensitive to outliers. |
| POD | Fraction of observed events correctly forecast; 1 is best. | Measures detection; ignores false alarms. |
| FAR | Fraction of forecast events that did not occur; 0 is best. | Measures false alarms; ignores missed events. |
| CSI | Hits divided by hits + misses + false alarms; 1 is best. | Combines detection and false alarms; does not adjust for chance. |
| Frequency bias | Forecast event count divided by observed event count; 1 is best. | Shows too many/few events; does not indicate whether they occurred at the right time or site. |
"""

PROB_GUIDE = """
- **Brier score:** mean squared error of an event probability against its 0/1 outcome; 0 is perfect.
  It reflects calibration and the ability to distinguish events from non-events; compare for the same
  threshold and sample, since event frequency affects it.
- **Reliability diagram / reliability error:** a 60% forecast should verify about 60% of the time.
  The diagonal is ideal, smaller reliability error is better. Sparse probability bins are noisy;
  calibration alone does not establish forecast usefulness.
- **Rank or percentile histogram:** for a calibrated continuous distribution, observed percentile
  ranks should be broadly uniform. Excess extremes can suggest too little spread; excessive middle
  ranks can suggest too much spread; skew can indicate bias. Ties, zero precipitation, missing
  quantiles, and small samples complicate interpretation.
"""

COMMON_SAMPLE = """
**Before interpreting any score:** verify the dates, reference source, event threshold/operator, lead
range and matched-case count. A pair is one forecast and its matching observation, not necessarily
an independent observation or a unique station. Missing values are not zeros. Sparse stations,
uneven reporting, terrain and observation error can affect results; changing the verifying sample
can change scores even when the forecast does not change. Undefined scores are not zero skill.
"""

HELP = {
    'home': (
        'Choose a page for the question you want to answer.',
        """- Start with Verification Overview to find spatial patterns in forecast performance.
- Use Selected-Site Verification to investigate the stations found on the map.
- Use Storm Zoom for an individual event, Model Comparison for a controlled two-model experiment,
  and Verification Scorecard for a broad comparison of multiple models.
- Use Snowfall Event Verification for manually reviewed storm-total snowfall observations.

**Questions to ask:** Where are errors largest? Which model performs better on identical cases?
How did predictions evolve for a particular storm? These are different questions and use different samples.

The sidebar forecast projection range is shared across verification pages; forecast initialization
and calendar verification dates serve different purposes. Each page displays archive coverage and
downloads paired data or diagnostics when available.""",
        'point'),
    'map': (
        'Find where a model performs well or poorly across a region, network, or elevation band.',
        """**How to get the most out of it**

1. Choose a model, element, reference, date range and forecast lead range in the sidebar.
2. Filter candidate sites by WFO, station context, network and elevation. Build the metric map.
3. Choose a metric, inspect case counts, adjust the color scale if needed, and select stations
   on the map to investigate in Selected-Site Verification. Check the All-Sites Overview charts
   and downloads; map display filters and point selections do not recalculate the all-sites sample.

**Questions this page can answer:** Where does a forecast systematically overpredict wind?
How does skill vary by terrain or network? Are there clusters of large precipitation errors?

**Read the map:** positive signed bias means high forecasts, negative means low. Compare only the
same metric and units/color limits. Stations with few pairs may look extreme by chance.
Station metrics describe point locations and reporting practices, not an area-weighted regional score.""",
        'all'),
    'aggregate': (
        'Investigate strengths and weaknesses at a chosen station or group of stations.',
        """**How to get the most out of it**

1. Carry station selections from the Overview or enter station IDs directly. Set the verifying
   source, date range, lead range and threshold. Run Selected-Site Verification.
2. Start with pair counts and summary scores. Then inspect category distributions, lead/UTC-hour
   scores, event skill and available probability diagrams. For temperature, select an individual
   station and fixed lead for the time series.
3. Repeat with a different lead range, station group or APRFC filter to explore sensitivity.

**Questions this page can answer:** Does NBM have a warm bias at coastal stations? Do errors grow
from Day 1 to Day 3? Does a model underpredict high-end events? Is a probabilistic forecast calibrated?

**Read the charts:** the observed-versus-forecast scatter diagonal indicates agreement; points
above or below it indicate high or low forecasts according to the axes. Category charts reveal
distributional differences but not correct timing. Bulk statistics pool pairs, so stations or
runs with more reports can contribute more observations.""",
        'all'),
    'storm': (
        'Investigate a specific storm or forecast evolution, not long-term model climatology.',
        """**How to get the most out of it**

1. Use **By initialization time** to examine one model run across the event. Choose its initialization,
   plot dates, forecast projection range and stations. Optionally compare another run or model.
2. Use **By valid time** to hold an event target or window fixed and compare forecasts made at
   progressively shorter leads. Inspect lead-trend scores and individual station traces.
3. Look at maps, observed values, signed/absolute errors, spread and interval plots together.
   Filter to balanced stations when offered if you need the same station sample through the event.

**Questions this page can answer:** Did the forecast capture the onset, peak and end of an event?
How did the predicted magnitude change as the event approached? Did observations fall within the
forecast spread? Where did one run outperform another?

**Read the plots:** lower absolute error is better, signed error is forecast minus observed,
and a wider ensemble interval means more forecast spread, not necessarily more error. A calibrated
central 80% interval should contain roughly 80% of observations over many comparable cases;
one storm cannot establish calibration. Gray/missing observations are unverified, not zero.
Forecast and observation accumulation windows need to match; run offsets select initialization,
not verification time.""",
        'prob'),
    'compare': (
        'Compare two forecasts fairly on common sites, valid targets and the same matched observation.',
        """**How to get the most out of it**

1. Select Models A and B, their common element, point percentiles (if applicable), observation
   source, dates and forecast lead range. Lead limits apply to A, or the forecast model if A is URMA.
2. Choose an initialization offset for B where needed. Negative means an earlier B run. Use
   reference-time tolerance for run matching and observation tolerance for the verifying report;
   use the offset guide for examples. Both models still verify the same valid target.
3. Select the same station population, run the comparison, and inspect the paired sample,
   difference map, scores by lead/day/valid hour, and threshold/probability skill.

**Questions this page can answer:** Does Model B reduce MAE relative to A on the same cases?
Is an experimental forecast better during heavy precipitation? Does the advantage vary by region,
lead, elevation, or wind regime?

**Read the comparison:** compare MAE/RMSE and event skill together, and inspect sample counts for
each group. Difference maps indicate the better value for the selected metric; bias is judged
by distance from zero and frequency bias by distance from one. Different initialization offsets
mean different actual lead times: check both leads in the paired data. A shared-case comparison
is fairer but may exclude times/places where one model lacks forecasts.""",
        'all'),
    'scorecard': (
        'Summarize how several models score for a common element, period and lead range.',
        """**How to get the most out of it**

1. Choose an element, verifying source, forecast projection range, period and station population.
   Select the available models and event threshold. Choose a point percentile for probabilistic models.
2. Select **Shared cases** to compare the same station/target/observation sample, or **Each model’s available cases** to measure each model's individual coverage and performance.
3. Build the scorecard and review the counts, actual lead ranges and point/probability scores
   before drawing conclusions. Download the tables for a larger experiment.

**Questions this page can answer:** Which models have the smallest Day 1–3 temperature errors?
Which best detect high wind events? Does a model's probability calibration differ from others?

**Read the scorecard:** look at each metric's direction of improvement, not an arbitrary ranking
across unlike units. Shared cases can still have different numbers of forecast leads per model;
all-available samples may differ substantially. A high POD with high FAR indicates a detection/
false-alarm tradeoff. Do not infer statistical significance from small score differences alone.""",
        'prob'),
    'snowfall': (
        'Compare archived forecasts with manually reviewed snowfall totals for one event.',
        """**How to get the most out of it**

1. Upload or select a QC-reviewed event CSV. Confirm its observed UTC start/end and accumulation
   duration. Review/exclude unusable reports rather than treating missing values as zero.
2. Choose the forecast products, accumulation duration, endpoint tolerance, matching radius,
   percentile and (for QPF-derived snow only) snow-to-liquid ratio. The shared forecast projection
   limits complete forecasts by their actual ending lead, without trimming their accumulation windows.
3. Run verification. Compare shared reports across all runs or per-run available reports,
   inspect the selected-run error map, matching distances and site spread/trends.

**Questions this page can answer:** Which run best captured the storm-total snowfall? How did
snowfall predictions evolve as the event approached? Was observed snowfall above the forecast
distribution? Where are large local errors?

**Read the charts:** signed bias shows over/underprediction, MAE typical error, RMSE highlights
larger misses (all in inches); lower MAE/RMSE are better. Gray map markers have no scored pair.
Forecasts matched at the same archived location across products improve comparability, but
point-to-gauge representativeness and terrain still matter. QPF times a fixed snow ratio assumes
all precipitation fell as snow; it is not a native snow forecast. Summed interval percentiles
are not event-total quantiles and must not be interpreted as percentile ranks. Compare equal,
complete accumulation windows whenever possible.""",
        'snow'),
}


def render_page_help(page, ui=st):
    title, body, guide = HELP[page]
    with ui.expander('Help: using this page', expanded=False):
        ui.markdown(title)
        ui.markdown(body)
        render_walkthrough(page, ui)
        ui.markdown(COMMON_SAMPLE)
        if page in {'map', 'aggregate', 'storm', 'compare', 'scorecard'}:
            ui.markdown(
                "**Precipitation reference options:** APRFC QC gauges verify against QC precipitation "
                "amounts; 24-hour periods prefer the native 12Z–12Z total or use four complete "
                "6-hour QC periods when needed. The APRFC QC station filter keeps ordinary OBS "
                "values from stations with eligible QC coverage in the request; the stricter "
                "window mask keeps ordinary OBS only for matching QC-valid windows. These filters "
                "can change the station/time sample, so compare their pair counts as well as scores."
            )
        if guide in {'point', 'all', 'prob'}:
            ui.markdown('**Metric guide**')
            ui.markdown(POINT_GUIDE)
            ui.markdown(ETS_HELP)
        if guide == 'all':
            ui.markdown(FSS_HELP)
        if guide in {'all', 'prob'}:
            ui.markdown(PROB_GUIDE)
