"""Annotated, archive-independent examples for the verification working group."""
from pathlib import Path

EXAMPLES = Path(__file__).with_name('help_examples')

STORM = """**Question:** Did the forecast capture the timing and magnitude of the peak gust?

1. In **Storm Zoom**, choose **By initialization time**, NDFD, **Wind Gust**, and station
   observations. Pick an archived run and set the UTC plot dates around the event. Under
   **Choose specific sites**, load two or three station IDs and select **Generate Storm Timeseries**.
2. Select a station in the results. Compare the forecast and observed traces, and use the
   map or snapshots to see whether other stations show the same pattern.
3. Download the figure and the available case CSVs. Record the run initialization, UTC
   event window and station IDs. To see how forecasts changed as the event approached,
   switch to **By valid time** and hold the event target fixed.
"""
STORM_CAPTION = (
    'Synthetic example. The forecast peak of 40 kt comes six hours before the observed peak '
    'of 47 kt. Report the timing error and the 7 kt peak-magnitude difference separately. '
    'A peak-to-peak difference compares different valid times in this example.'
)

BULK = """**Question:** Across a month, which model had smaller gust errors over Days 1–3?

1. In **Verification Overview**, choose NDFD, **Wind Gust**, station observations and a UTC
   month with coverage. Set **Forecast Projection** to Day 1 through Day 3. Build the map,
   then use **All-Sites Overview** to check bias, MAE and pair counts.
2. In **Model Comparison**, choose NDFD as A and NBM as B, with the same element,
   observation source, dates and station scope. Check the carried-over lead range.
   Use the reference guide to match the intended initialization cycles. For example, with
   NDFD at 00Z and NBM from 19Z the previous day, set B’s offset to −5 hours and the
   reference tolerance to 0 hours for an exact cycle match, when both cycles are archived.
3. Run the comparison and open **Lead & valid hour**. Select **MAE** and read the scores
   alongside the shared pair counts. Note which model’s leads group the cases, and use
   **Download all paired cases (CSV)** to check both models’ actual forecast leads.
"""
BULK_CAPTION = (
    'Synthetic example. The illustration groups cases by forecast day. The app’s lead chart shows individual forecast hours. '
    'Both models use the same 80, 70 and 50 pairs within Days 1, 2 and 3 '
    'respectively. NBM has lower MAE in this example, but its Day 3 advantage is only 0.2 kt '
    'and rests on 50 pairs. Bias shows the direction of systematic error. MAE shows its typical size.'
)

SNOW = """**Question:** Did the forecast capture the storm total over the observed accumulation period?

1. Choose a QC-reviewed event CSV and confirm the observed UTC start and end.
2. Choose the forecast accumulation length and start with zero endpoint tolerance for an
   exact time comparison. Check the matched forecast point and distance for each report.
3. If you allow a time offset, read the actual forecast window before interpreting the
   score. Review run detail and the lead-time chart, then export the paired results.
"""
SNOW_CAPTION = (
    'Synthetic example. Both forecasts cover 24 hours. The second ends six hours later, '
    'so it omits the first six hours of the observed event and includes six hours after it.'
)

PRACTICE = """**Change one filter and explain the result.** Start from the completed bulk comparison
and change Day 1–3 to Day 2–3. Rerun, compare the counts, and look at the paired CSV. In the
illustration, the shared count would fall from 200 to 120 because Day 1's 80 pairs were removed.

When you share a finding, include:

- The question and a one-sentence result.
- The models, element, verification source, UTC date range, stations and lead range.
- The initialization offset and tolerances when applicable, the number of paired cases,
  and the event threshold if you used one.
- The plot and paired-case CSV so someone else can reproduce the comparison.
"""

BULK_PAGE_TIPS = {
    'map': 'Use the station map to choose sites for follow-up. Check the all-sites counts before interpreting a regional pattern.',
    'aggregate': 'Carry the storm stations over from Verification Overview and vary the lead range. Report how many pairs the station group contributes at each lead.',
    'compare': 'Run the bulk comparison, then change only the lead range. Inspect the paired CSV to confirm which cases left the sample.',
    'scorecard': 'Use Shared cases for a multi-model comparison, and check the counts and actual lead ranges for each model before ranking them.',
}


def show_example(ui, steps, filename, caption):
    ui.markdown(steps)
    ui.image(str(EXAMPLES / filename), caption=caption, width='stretch')


def render_walkthrough(page, ui):
    ui.markdown('**Worked walkthrough**')
    if page == 'home':
        event, bulk, practice = ui.tabs(['Case-specific verification', 'Bulk verification', 'Practice and share'])
        show_example(event, STORM, 'storm-gust.png', STORM_CAPTION)
        show_example(bulk, BULK, 'bulk-gust.png', BULK_CAPTION)
        practice.markdown(PRACTICE)
    elif page == 'storm':
        show_example(ui, STORM, 'storm-gust.png', STORM_CAPTION)
    elif page == 'snowfall':
        show_example(ui, SNOW, 'snowfall-window.png', SNOW_CAPTION)
    else:
        show_example(ui, BULK_PAGE_TIPS[page], 'bulk-gust.png', BULK_CAPTION)
