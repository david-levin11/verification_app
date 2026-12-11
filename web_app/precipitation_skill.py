"""Threshold skill from matched point forecasts and station observations."""

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from probability import threshold_event


PRECIPITATION_ELEMENTS = {'precip6hr', 'precip24hr'}
EARTH_RADIUS_KM = 6371.0


def station_neighborhoods(metadata, stations, radius_km):
    columns = ['station_id', 'latitude', 'longitude']
    coordinates = metadata.reindex(columns=columns)
    coordinates = coordinates.loc[coordinates.station_id.isin(stations)].copy()
    coordinates[['latitude', 'longitude']] = coordinates[['latitude', 'longitude']].apply(
        pd.to_numeric, errors='coerce'
    )
    coordinates = coordinates.loc[
        coordinates.latitude.between(-90, 90) & coordinates.longitude.between(-180, 180)
    ].drop_duplicates('station_id')
    lat, lon = np.radians(coordinates[['latitude', 'longitude']].to_numpy(dtype=float).T)
    xyz = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    tree = cKDTree(xyz)
    chord = 2 * np.sin(radius_km / (2 * EARTH_RADIUS_KM))
    distances = tree.sparse_distance_matrix(tree, chord, output_type='coo_matrix')
    # Zero distance includes the center and any distinct station at the same location.
    distances.data[:] = 1
    return pd.Index(coordinates.station_id), distances.tocsr().astype(np.int32)


def threshold_skill(cases, forecast_columns, snapshot_columns, metadata, thresholds,
                    operator, radius_km):
    """Pool ETS contingency counts and FSS fraction sums over the selected cases."""
    value_columns = ['obs_value', *forecast_columns]
    values = cases[value_columns].to_numpy(dtype=float, na_value=np.nan)
    shared = np.isfinite(values).all(axis=1)
    cases = cases.loc[shared].reset_index(drop=True)
    values = values[shared]
    thresholds = np.asarray(thresholds, dtype=float)
    event_frames = [pd.DataFrame(np.broadcast_to(values[:, i, None], (len(cases), len(thresholds))))
                    for i in range(len(value_columns))]
    obs_events, *forecast_events = [
        threshold_event(frame, thresholds, operator).to_numpy() for frame in event_frames
    ]
    observed = obs_events.sum(axis=0)

    fss_error = np.zeros((len(forecast_columns), len(thresholds)))
    fss_reference = np.zeros_like(fss_error)
    n_neighborhoods = 0
    if {'station_id', *snapshot_columns}.issubset(cases):
        stations, adjacency = station_neighborhoods(metadata, cases.station_id, radius_km)
        spatial = cases[['station_id', *snapshot_columns]].copy()
        spatial['station_index'] = stations.get_indexer(spatial.station_id)
        spatial = spatial.loc[spatial.station_index.ge(0)].drop_duplicates(
            ['station_id', *snapshot_columns]
        )
        for _, snapshot in spatial.groupby(list(snapshot_columns), sort=False):
            if len(snapshot) < 2:
                continue
            indices = snapshot.station_index.to_numpy()
            neighbors = adjacency[indices][:, indices]
            count = neighbors.getnnz(axis=1)
            eligible = count >= 2
            if not eligible.any():
                continue
            neighbors = neighbors[eligible]
            sample_sizes = count[eligible, None]
            n_neighborhoods += eligible.sum()
            obs_fraction = (neighbors @ obs_events[snapshot.index].astype(int)) / sample_sizes
            for i, events in enumerate(forecast_events):
                forecast_fraction = (neighbors @ events[snapshot.index].astype(int)) / sample_sizes
                fss_error[i] += ((forecast_fraction - obs_fraction) ** 2).sum(axis=0)
                fss_reference[i] += (forecast_fraction ** 2 + obs_fraction ** 2).sum(axis=0)

    tables = []
    for i, (column, events) in enumerate(zip(forecast_columns, forecast_events)):
        hits = (events & obs_events).sum(axis=0)
        forecast = events.sum(axis=0)
        random_hits = observed * forecast / max(len(cases), 1)
        denominator = observed + forecast - hits - random_hits
        ets = np.divide(hits - random_hits, denominator,
                        out=np.full(len(thresholds), np.nan), where=denominator > 0)
        fss = 1 - np.divide(fss_error[i], fss_reference[i],
                            out=np.full(len(thresholds), np.nan), where=fss_reference[i] > 0)
        tables.append(pd.DataFrame({
            'forecast': column, 'threshold': thresholds, 'operator': operator,
            'pairs': len(cases), 'observed_events': observed, 'forecast_events': forecast,
            'hits': hits, 'neighborhoods': n_neighborhoods, 'radius_km': radius_km,
            'ets': ets, 'fss': fss,
        }))
    return pd.concat(tables, ignore_index=True)
