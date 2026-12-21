# Alaska Point Verification Dashboard

A Streamlit app for verifying archived weather forecasts against station
observations in Alaska. It reads monthly Parquet archives produced by the
[Alaska verification archiver](https://github.com/david-levin11/alaska_verification).
Forecast and observation archives are read-only inputs; this app does not collect
new forecasts or observations.

## What you can do

| Page | Purpose |
| --- | --- |
| Verification Overview | Score all stations that match the filters, view pooled results, and select sites on the station map. |
| Selected-Site Verification | Verify stations selected on the map or entered by ID, with summaries by forecast lead and event category. |
| Storm Specific Zoom | Explore a model run through spatial snapshots, storm evolution, and station details; optionally compare a second model. |
| Model Comparison | Compare two models against the same matched observations, with reference-time offsets and deterministic or probabilistic scoring. |

Model options include NBM, NBMQMD, NDFD, HRRR, RRFS, REFS, and configured
experimental variants. URMA is available for supported verification combinations.
Core workflows cover wind, gust, relative humidity, minimum RH, maximum/minimum temperature,
and 6-/24-hour precipitation. Available elements and probability controls depend
on the selected model and page; see [the configuration](web_app/config.py).
Snow has separate archive/observation requirements and is not supported in Storm
Specific Zoom.

Features include bias, MAE/RMSE, categorical event verification, probabilistic
diagnostics where available, wind-direction angular errors, and minimum observed
wind-speed filters. Six-hour precipitation station graphics show endpoint markers
for deterministic forecasts or a single probabilistic plume, without accumulation
window bars or a lower window panel. Probabilistic station graphics show distribution information;
deterministic guidance does not require percentile fields. REFS completeness is
judged against the expected membership at each lead, including scheduled member
departures.

Selected-Site Verification picks up the model, element, and date range from
Verification Overview when those selections change. You can then adjust the
Selected-Site settings independently. Station selections on the Overview map
propagate to the other analysis pages. Manual station lists are also supported.
All available archived forecast hours are eligible within the selected lead
range, without inventing missing forecast increments.

## Dates, archive coverage, and downloads

Analysis pages default to the latest calendar month with overlapping forecast
and observation archive coverage, ending on the last available day. Model
Comparison considers both models and observations. Untouched defaults follow a
change of model or element; deliberately selected dates remain unchanged.
Storm Zoom also defaults its initialization to the latest archived run whose
initialization timestamps are available in the metadata.

Before running, the controls show available UTC dates and explain partial
coverage or gaps in plain language. A request with no archive overlap is disabled;
a partial request can run using available data. Each monthly file is checked for
an appropriate value field, so a temperature file misplaced in a precipitation
folder is identified before querying. These checks read cached Parquet footer
statistics, not full archives. Dates fall back to filename months with an explicit
estimate notice if statistics are missing. Coverage describes archive dates;
individual stations, runs, leads, observation windows, and valid values still
require matching when an analysis runs.

Results show maps, plots, and headline metrics. Detailed tables, station metadata,
paired cases, scorecards, and technical diagnostics are available as CSV/JSON
under **Downloads — tables and diagnostics**, rather than displayed inline.
Archives and administrator-configured data paths are not changed by these controls.

## Map color scales

Verification Overview, Model Comparison station differences, and Storm Zoom spatial
snapshots offer **Standard**, **Fit to data**, and **Custom** under **Map color
scale**. Standard uses fixed ranges by element/metric; Fit to data uses robust
95th-percentile limits (5th–95th for forecast/observed values). Custom accepts a
symmetric ± limit for signed metrics and minimum/maximum limits otherwise.
Settings are independent by page, element, and metric and survive page changes.
These controls recolor existing results without rerunning archive queries.

| Element | Standard bias/signed error | Standard MAE/RMSE/absolute error |
| --- | --- | --- |
| 6-hour precipitation | ±0.25 in | 0–0.50 in |
| 24-hour precipitation | ±0.50 in | 0–1.00 in |
| Maximum/minimum temperature | ±5°F | 0–10°F |
| RH/minimum RH | ±10 percentage points | 0–20 percentage points |
| Wind/gust | ±5 kt | 0–10 kt |

Model Comparison maps show **advantage for A**, not the original scores; their
standard signed limits use the element's bias limit for continuous metrics and
±0.25 for probability/proportion-score differences. Positive advantage favors A;
negative favors B. Bias compares distance from zero, and frequency bias compares
distance from one. Standard POD/FAR/CSI/probability maps keep a 0–1 scale;
percentiles use 0–100. Counts adapt to the data rather than use physical defaults.

Colorbars are centered below each map, use compact labels, and always have extensions at
both ends. Sequential scales (including MAE and POD) use five discrete color bands
with identical boundaries for markers and legends. Signed scales remain smooth. Absolute temperature maps (forecast/observed values
and station forecast/observed maxima) use 5°F bands, including negative temperatures.
The compact legend thins its tick labels when needed; all 5°F color boundaries
remain present. Custom limits are honored exactly, with shorter end bands when needed.
Values outside a color range use end colors;
a caption reports how many plotted station values fall outside each limit.
Tooltips, tables, scores, and selected stations retain their actual values.
Fixed ranges are display defaults, not acceptable-error thresholds. Current
limits and units appear inside the scale controls. Shared defaults live in
[web_app/color_scales.py](web_app/color_scales.py).

## Snowfall event verification

Open **Snowfall Event Verification** and choose a curated CSV from the configured
event archive or upload one. Legacy exports work directly using `Lat`, `Lon`, and
`snowfall` (inches). Confirm the observed UTC window. The app can populate it from
`event_start_utc` and `event_end_utc`, or from a filename ending in
`_Valid_YYYYMMDDHHMM_YYYYMMDDHHMM.csv`.

Select an accumulation duration and forecast products. Each run uses a native
accumulation or a complete sequence of archived intervals from the same
initialization. Valid time is exact by default. A nonzero tolerance selects
one nearest ending time per run and shows its offset. For percentile products,
p50 is the default for scores and the error map. Select another percentile to
score it. The run table shows the archived amounts and where observations fall
relative to them. The spread chart follows one report across forecast leads for all selected
products, including deterministic forecasts.
The app uses native event percentiles or computes REFS percentiles from the
complete set of archived member totals for that window. NBM snowfall uses
native percentiles only. For other products, a sum of interval percentiles is
available only when the product lacks a native percentile for that duration.
These sums are labeled separately and do not produce an event percentile rank. For QPF products, the selected fixed snow-to-liquid ratio applies
to the entire liquid accumulation and assumes all precipitation falls as snow.

Reports use a fixed archived station for all runs. When multiple products are
selected, only stations with a usable forecast from every selected product are
eligible. LSRs match by coordinates within the selected radius. The report preview and match CSV show row exclusions,
unmatched reports, distances, and reports sharing a forecast location. Trends
show bias, MAE, or RMSE by forecast lead. Shared samples use the same report rows
across all runs with pairs. Run detail includes the signed error map and actual
accumulation window.

## Verification Scorecard and Storm Zoom trends

The Verification Scorecard summarizes one element over the selected forecast
lead range. Each row shows a model and its pair count. Colors compare models
within each metric. Bias is best near zero and frequency bias near one.
The shared sample uses common stations, forecast targets, and matched reports.
Each model contributes all its selected leads for those targets, so the lead
coverage and pair counts can differ. The CSV includes the actual lead bounds
and number of distinct targets for each model.

For a probabilistic archive, the point scorecard uses the chosen percentile
(p50 by default). A separate probability scorecard uses Brier score, reliability
error, and probability bias for the selected event. It compares the common
probability sample among models with usable event probabilities when shared
cases are selected.

In Storm Zoom, choose **By valid time** to score every archived forecast valid
at a single UTC time or in a UTC window. The chart runs from the longest to the
shortest archived lead and shows the pair count at each point. The station view
shows how the point forecast and, where available, the event probability
changed for one station and valid time.

In either Storm Zoom mode, use **Stations to load → Choose specific sites**
to select stations by name or enter station IDs. **Verification Overview
selections** uses the station set selected on the map.

## Choosing comparison reference offsets

Model Comparison's **Choosing a Model B offset** guide shows typical model/element
run hours, a worked A-hour example, day rollover, the nearest nominal B hour,
and whether it fits the current reference tolerance. **Use this offset** applies
a same-time/earlier B example without running verification. A fixed offset may
fit only some A hours; schedule warnings are advisory, never matching restrictions.
Actual archived runs, shared targets, lead coverage, and observations still decide
which cases can be verified.

For NDFD A at 00/12Z, the preceding NBM wind B run at previous-day 19Z or
same-day 07Z uses **−5 h**. The preceding NBMQMD B run at previous-day 12Z or
same-day 00Z uses **−12 h**. Offset 0 with reference
tolerance ±1 h may select the later NBM 01Z for NDFD 00Z. The guide uses the
configured source for each element: NBM QMD-source temperature/precipitation
fields have different initialization hours from NBM wind/gust; NBM MinRH uses
00/12Z. NDFD 00/12Z are typical hours supplied by the archive owner, not a filter
on reconstructed archive reference times. Reference tolerance concerns model runs;
observation tolerance concerns valid-time/window matching. Earlier B runs have
longer leads at the same valid target.

## Rebuilding station metadata

`build_ak_station_metadata.py` uses the same geographic inventory bounds as
`alaska_verification/regional_stations.py` (source blob
`6c3bf93066bb4355bbf76c869eb95a5bebf1c603`): mainland/central Alaska
−180 to −129° longitude, 50–73° latitude, plus western Aleutians
170 to 180° longitude, 50–73° latitude. These boxes deliberately include offshore
and neighboring sites; state/CWA labels do not determine inclusion.

The two Synoptic bbox requests use −179.999999 and +179.999999 near the dateline,
matching the archiver's API workaround. Every returned station is independently
validated against the true bounds, including ±180°. Missing, nonnumeric,
nonfinite, out-of-bounds coordinates and blank station IDs are rejected. The
inventory is deduplicated by exact station ID across both requests. A failed
request aborts the build instead of writing a partial region inventory.

No `state` or `status` filter is sent, and the default variable restriction is
None. Inactive and other returned statuses are retained for historical
verification, including marine stations with missing state/CWA labels. This
inventory describes currently returned metadata; it cannot recover stations
removed from the upstream catalog or supply missing historical observations.

Run the generator in an environment with `geopandas`, `requests`, and the normal
pandas/Parquet dependencies installed. Set `SYNOPTIC_TOKEN`, check the script's
existing `BASE_DIR` output location, then run:

```bash
python build_ak_station_metadata.py
```

It writes `ak_station_metadata.csv`, `.parquet`, and `.gpkg` under its configured
metadata directory. Replace the metadata used by the local/server app with the
new output and restart the app. The generator preserves exact IDs such as
`NDBCRIXA2` when returned within the bounds and assigns WFO using the shared
public/coastal/offshore/Synoptic fallback below. GIS-specific tests run when
GeoPandas is installed; the app itself does not require GIS dependencies.

## Stations with missing CWA/WFO metadata

All pages normalize station metadata before WFO filtering. Existing valid
`wfo_best` assignments are preserved. Missing/blank assignments are filled in
order from public-zone, coastal-marine-zone, offshore-zone WFO, then Synoptic CWA.
The metadata builder uses the same policy, fixing its omission of marine WFOs.
`wfo_assignment_source` records the field used and is included in detailed outputs
and map tooltips where available.

For an existing `NDBC...` metadata row still lacking a WFO, the viewer can inherit
from its exact unprefixed station ID only when coordinates agree within 1 km and
nearby matching ID records agree on WFO. Station IDs and observation series are
kept separate. Missing coordinates, conflicting assignments, unrelated nearby
stations, and absent aliases do not trigger guesses. This does not add a station
missing from metadata entirely or replace point-in-polygon zone assignments.

To include an offshore site in a regional query, ensure the configured metadata
contains its exact archive station ID, coordinates, and a WFO or assigned marine
zone WFO. Rebuild/update metadata or add a verified `wfo_best` assignment when
needed, then restart the app to reload it. Selecting the relevant WFO includes
that site without querying all Alaska observations. Forecast/observation coverage
and other station filters still apply. The app does not rewrite production metadata.

## Category charts and all-sites overview

After building a station map, **Station Map** and **All-Sites Overview** tabs
separate the map from category-frequency and confusion-matrix graphics. The
overview pools every matched pair in the completed run, including sites without
coordinates. Station selections and map sample/color filters do not restrict it;
use Selected-Site Verification for a selected group. Probability verification also
appears in the overview for probabilistic models. Rebuild a map from an older
session to populate its category chart inputs.

Verification Overview and Selected-Site Verification share **Chart categories** controls.
Choose **Default** or **Custom**, entering strictly increasing, comma-separated
numeric upper boundaries (1–30 values). Categories include open-ended tails;
each boundary belongs to the bin ending at that value. Invalid entries show a
message and use defaults until corrected. Controls are independent by page and
weather element, redraw the saved paired values without querying archives, and
do not change matching, threshold metrics, or map color scales. Wind defaults
retain Marine/Beaufort names; custom categories use numeric labels. Precipitation
and wind defaults are unchanged.

New default finite boundaries (upper inclusive):

| Element | Boundaries |
| --- | --- |
| Maximum temperature (°F) | −40, −20, 0, 10, 20, 32, 50, 70, 80 |
| Minimum temperature (°F) | −50, −40, −30, −20, −10, 0, 10, 20, 32, 50 |
| RH and minimum RH (%) | 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90 |

For example, MaxT starts with ≤−40°F and ends with >80°F. Numeric interval
labels make every category explicit. Empty categories remain on the axes.
Category-frequency bars show same/lower/higher forecast categories within each
observed category (each populated bar sums to 100%, with case counts). Confusion
matrix cells show percentages of all categorized pairs. Stations with more pairs
contribute more weight. Detailed categorized cases, confusion counts, and category
definitions remain downloadable, without inline text tables.

## Verification Overview probability verification

For probabilistic guidance, Verification Overview offers Brier score, binned reliability
error, mean forecast probability, observed event frequency on probability cases,
and mean probability minus observed frequency (percentage points). Positive
probability differences mean probabilities were too high on average; errors in
different probability bins can cancel, so inspect the reliability plot as well.
The existing deterministic forecast event frequency uses the selected point
forecast; it is distinct from mean forecast probability.

Zero-probability event counts and rates identify observed threshold events given
exactly zero probability. The rate denominator is **all observed events among
valid matched probability cases**, not all forecasts. No observed events gives an
undefined rate, omitted from that map. Tooltips include probability case counts,
observed event counts, and zero-probability forecast counts. A minimum probability
case control filters map stations only; colors retain Standard/Fit/Custom options.

The all-sites probability overview reuses Selected-Site Verification's reliability
plot with 10% probability bins and sample-count bars. It includes all valid cases
in the completed map run, even stations without coordinates, and weights each
forecast/observation case equally. Stations with more cases contribute more.
Map selection and display filters do not change this overview; use Aggregate
Verification for selected groups. The plot and scores keep the completed run's
threshold, operator, dates, and model when controls are edited. Detailed case,
bin, summary, and station results remain downloads rather than inline tables.
Missing probabilities/observations and incomplete REFS ensembles are excluded,
never converted to zero. Matching rules and the Storm comparison map are unchanged.

## Storm probability outcomes

For a probabilistic Storm Zoom snapshot, choose **Threshold probability**.
**Observed outcomes to highlight** lets users highlight observed events with
non-zero probability, observed events with exactly zero probability, or both.
**Show only highlighted outcomes** filters the map display without changing
verification cases, scores, station selection, or the other graphics.

Probability remains the circle fill color. A green outline and **+** identify an
observed event assigned non-zero probability; a red outline and **!** identify an
observed event assigned zero probability. Other outcomes are gray, and tooltips
identify observations that are missing. Missing observations never count as an
event not occurring. Very small positive probabilities remain distinct from zero
in classifications and tooltip text. Gold still marks the selected station.

The event uses the selected threshold/operator and the existing matched report
or accumulation window. These are snapshot outcomes, not a reliability assessment:
a small non-zero chance followed by an event is not automatically a good forecast.
Quantile-derived probabilities remain estimates with the documented tie/tail
assumptions; tooltips retain the probability source. Incomplete REFS distributions
and unavailable probabilities are not converted to zero.

## Quick start with conda

Use Python 3.12 in a dedicated environment, separate from the archiver.
Run these commands from the directory where you want to install the app:

```bash
git clone --branch main https://github.com/david-levin11/verification_app.git
cd verification_app
conda env create -f environment.yml
```

Before launching, configure your data locations as described below. Then, from
the repository root:

```bash
conda run --no-capture-output -n verification-app python -m streamlit run web_app/app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true
```

For local use, open `http://localhost:8501`. Stop the foreground process with
Ctrl+C. The conda environment uses the pinned runtime dependencies in
[requirements.txt](requirements.txt). An existing Python 3.12 environment can
instead install them with `python -m pip install -r requirements.txt`.

## Configure the archive paths

Create `.streamlit/secrets.toml` **inside the repository root**:

```toml
[local]
archive_root = '/data/alaska_verification/model'
refs_root = '/data/alaska_verification/derived/refs'
metadata_path = '/data/alaska_verification/metadata/ak_station_metadata.parquet'
```

Replace these example paths with the actual server or local paths. Windows paths
are supported; use single-quoted TOML strings to keep backslashes literal, e.g.
`archive_root = 'G:\My Drive\Verification\model'`.

| Setting | Must point to |
| --- | --- |
| `archive_root` | The directory containing model-name folders and `obs`. |
| `refs_root` | The REFS derived directory containing element folders such as `wind`, `rh`, and `precip6hr`; do not append the element to this setting. |
| `metadata_path` | The station metadata Parquet or CSV file. |

These are administrator settings. Visitors cannot edit data paths through the
app. The same settings apply to all four pages, independently of browser state.
The settings file is excluded from Git; create it separately on each machine.
Restart Streamlit after changing it, and launch from the repository root so
Streamlit can discover the file.

When settings are omitted, the app uses `model/`, `derived/refs/`, and
`metadata/ak_station_metadata.parquet` inside the repository. Relative configured
paths also resolve from the repository root. No data archives are bundled with
the app. See [LOCAL_CONFIGURATION.md](LOCAL_CONFIGURATION.md) for details.

## Expected archive layout

The three configured locations can be on different filesystems. A typical layout
contains paths like:

```text
model/nbm/wind/2026_10_archive.parquet
model/nbmqmd/wind/2026_10_archive.parquet
model/ndfd/wind/2026_10_archive.parquet
model/rrfs/wind/2026_10_archive.parquet
model/obs/wind/2026_10_archive.parquet
derived/refs/wind/2026_10_archive.parquet
derived/refs/rh/2026_10_archive.parquet
derived/refs/precip6hr/2026_10_archive.parquet
metadata/ak_station_metadata.parquet
```

Other elements use their own element directories. Some model and observation
archives combine wind and gust; the app supports documented gust-column fallback.
REFS wind and gust share the derived `wind` archive. Archive schemas must be
compatible with the archiver and app; arbitrary Parquet files are not sufficient.
Google Drive for desktop can expose a local filesystem path on Windows. Keep
Drive running and allow files to synchronize; offline availability can reduce
on-demand download delays.

## Verify individual REFS members

Choose a model labeled **REFS · member · lag** in Verification Overview,
Selected-Site Verification, Storm Zoom, or Model Comparison. In Verification
Scorecard, turn on **Include individual REFS members** and select the members to
score. Member forecasts use deterministic verification.

Member verification reads the station-level source Parquets from the model
archive root. RRFS control and HRRR use their own folders. RRFS perturbations
use `rrfsens` with `member_id` values `m001` through `m005`. The app applies the
default Alaska REFS cycle and lead recipe and uses the selected member wherever
its source data are available. Availability of the other ensemble members does
not affect the individual score.

Member leads and reference offsets use the REFS cycle. A six-hour-lagged
member at REFS f024 comes from the prior source cycle at native f030. Use
zero offset to compare members from the same REFS cycle. Shared scorecard
samples also match the REFS cycles across selected members. Paired-case
downloads include the member ID, native initialization time and native lead.

## URMA verification

URMA can verify forecasts of 2-meter temperature, relative humidity, MaxT,
and MinT in every verification page, including Verification Scorecard. Select
URMA as the model to evaluate its analyses against station observations in
Verification Overview, Selected-Site Verification, Storm Zoom, or Model
Comparison. In Model Comparison, an analysis used on either side is aligned by
station and verification target. The forecast's leads are used for grouping.

Hourly URMA references require the exact station and valid time. URMA MaxT uses
the 12Z to next-day 06Z UTC window and MinT uses the 00Z to 18Z UTC window.
Both are derived from 18 hourly samples, with the endpoint excluded. The app
uses the stored window start date for matching, and checks the bounds when both
products provide them. MaxT archives are partitioned by endpoint month, so a
window beginning on the last day of a month may be loaded from the next
monthly file. URMA values are gridded analyses sampled at station locations.
For the archive schema and analysis derivation, see
[URMA surface archives](https://github.com/david-levin11/alaska_verification/blob/main/URMA_SURFACE.md).
## Experimental NDFD

Select `ndfd_exp` to read existing `model/ndfd_exp/<element>/YYYY_MM_archive.parquet`
files. Use the same archive root as operational NDFD and NBM. The app uses the
stored initialization and requires the importer's 72-hour initialization
marker. For earlier exports, see the [archiver’s initialization repair instructions](https://github.com/david-levin11/alaska_verification/blob/main/EXPERIMENTAL_NDFD.md).
Forecast files are partitioned by initialization month. The app can read older
files to capture targets across month boundaries.

Coverage shows gaps between archived experimental targets, including gaps
inside a month. A date range with partial coverage uses the pairs available.
All experimental lead hours are selected by default when verifying a single
model or using experimental NDFD as Model A.

| Product | Observation archive | Supported comparison |
| --- | --- | --- |
| Wind, gust, RH, six-hour precipitation | `obs` | Operational NDFD or compatible NBM products |
| 12-hour MinRH | `obs_12hr` | Operational MinRH using matching windows or date alignment |
| Derived 12-hour MaxT and MinT | `obs_12hr` | Exact windows for single-model verification, or date alignment in Model Comparison |
| Native MaxT, MinT, and MinRH | `obs_exp` | Exact windows for single-model verification, or date alignment in Model Comparison |

MaxT dates refer to the 12Z start of the 12Z–00Z UTC window. MinT dates refer
to the 00Z start of the 00Z–12Z UTC window. Both products require observations
with adequate archived coverage and matching start and end times. Model Comparison offers **Align by verification date** for MaxT, MinT, and
MinRH. Select **NDFD_EXP (12 h extrema from hourly grids)** for derived extrema
or **NDFD_EXP (native extrema from export)** for the original periods. Use the
alignment option to compare either against operational NDFD or NBM using
the same observation from `obs`, `obs_exp`, or `obs_12hr`. Forecast
initialization offset and reference tolerance still apply. Forecast and
observation windows may differ, and paired downloads keep their archived
bounds where available. Native forecasts use the MaxT window start date and
the MinT or MinRH window end date in this mode. For alternate MaxT observations, the verification
date is the window start date. For alternate MinT and MinRH observations,
it is the endpoint date. If `obs_exp` has multiple covered windows for one
date and station, the nominal native window takes priority, followed by the
longest available window and latest endpoint. Exact-window verification of native experimental extrema uses the archived
endpoints, including partial periods with adequate observed coverage.

## Matching and interpreting comparisons

Verification Overview, Selected-Site Verification, Storm Specific Zoom, and Model Comparison
treat a matching NDBC-prefixed and unprefixed station ID as one physical site.
For example, selecting either `RIXA2` or `NDBCRIXA2` searches both archive IDs.
Metadata filters select sites, and the app can then use an alternate network's
archive rows for those sites. The map shows one marker per site, and verifying
the same initialization and target through both aliases counts as one case.


- Instantaneous observations match using a configurable time tolerance, so an
  observation reported at :53 can verify the following top-of-hour forecast.
- Temperature extrema and precipitation retain their date/window and accumulation
  conventions. A wide time tolerance does not make different accumulation
  durations equivalent.
- Model Comparison scores common forecast cases against the same observation.
  A negative Model B reference offset selects earlier guidance, useful when
  comparing human-edited NDFD with the NBM cycle available to forecasters.
- A configured model/element does not guarantee archive coverage. Review the
  matching diagnostics and sample counts before interpreting a score difference.

## Internal server deployment

`main` is the deployment baseline. The experimental `community-cloud-test` branch
is separate and is not required to read the production archive.

The intended server setup uses a dedicated conda environment, a persistent
Streamlit process managed by systemd or the site's process manager, and Apache
as the internal reverse proxy. Apache must forward both HTTP and WebSocket
traffic. Keeping Apache running alone does not keep Streamlit running. Adapt
proxy configuration to the Apache version and chosen URL/subpath.

The server account needs read access to the archive and metadata, and writable
temporary space. Configure internal-network access at the server/proxy layer;
this app does not supply an organizational sign-in flow. Before making it
available to users, run a short production-data test, including a REFS case, and
confirm navigation, maps, tables, and WebSocket connectivity through Apache.

Record the deployed commit or published release tag. Stop the app for code and
dependency updates, restart, and repeat the production-data test. Viewer rollback
should not modify the production archive. Paths and installation details are in
[LOCAL_CONFIGURATION.md](LOCAL_CONFIGURATION.md).

## Tests and troubleshooting

The regression suite uses synthetic data. In the app environment:

```bash
conda run -n verification-app python -m pip install pytest
conda run --no-capture-output -n verification-app python -m pytest -q
```

Passing Python tests does not validate the production archive or the browser's
network connection to a hosted app. If a map or table fails to render, inspect
both the Streamlit service log and browser network/console errors. For missing
verification cases, first check configured paths, archive months, station IDs,
lead ranges, reference offsets, and observation windows.

## Detailed guides

- [Administrator paths and installation](LOCAL_CONFIGURATION.md)
- [Model comparison and matching](MODEL_COMPARISON.md)
- [Storm verification](STORM_VERIFICATION.md)
- [Minimum relative humidity](MINRH_VERIFICATION.md)
- [Wind gust verification](GUST_VERIFICATION.md)
- [RRFS and derived REFS](RRFS_REFS_VERIFICATION.md)
- [Verification changes and conventions](VERIFICATION_CHANGES.md)
- [Legacy interval timestamp repair](INTERVAL_TIMESTAMP_REPAIR.md)
