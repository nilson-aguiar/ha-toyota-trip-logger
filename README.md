# Toyota Trip Logger

Home Assistant custom integration that permanently archives trips from the Toyota EU community integration (`ha_toyota`) into PostgreSQL, with Home Assistant zone matching, cached OpenStreetMap Nominatim reverse geocoding, searchable actions/WebSocket API, and a built-in Lovelace explorer card.

## Features

* **Event-driven trip capture:** Listens directly to `sensor.carro_corolla_recent_trips` (configurable) and logs each new trip immediately with `ON CONFLICT (trip_id) DO NOTHING` deduplication.
* **Isolated PostgreSQL storage:** Creates `toyota_trips.trips` and `toyota_trips.geocode_cache` in an isolated schema on your existing `RECORDER_DB_URL` (or a custom database URL) so Home Assistant recorder purges never delete trip history.
* **Human-readable `From → To` labels:** Matches start/end coordinates against your Home Assistant `zone.*` entities first, then reverse-geocodes via Nominatim (rate-limited at 1.1s per request and cached on a `~100m` grid in PostgreSQL). Same-city trips automatically show street/place labels when distinct.
* **Built-in Lovelace card:** Auto-registers `custom:toyota-trip-explorer-card` with **Trip Log** and **Top Routes** views, period/search/distance filters, KPI summary bar, responsive sortable tables, pagination, and expandable trip details with Google Maps and OpenStreetMap links.

## Installation (HACS)

1. Open **HACS** in Home Assistant.
2. Click the menu (⋮) → **Custom repositories**.
3. Add `https://github.com/nilson-aguiar/ha-toyota-trip-logger` with category **Integration**.
4. Find **Toyota Trip Logger** and click **Download**.
5. Restart Home Assistant.

## Configuration

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **Toyota Trip Logger**.
3. Fill in the form:
   * **Source recent trips entity:** defaults to `sensor.carro_corolla_recent_trips`
   * **Custom database URL (optional):** leave blank to reuse `RECORDER_DB_URL`
   * **PostgreSQL schema name:** defaults to `toyota_trips`
   * **Enable OpenStreetMap reverse geocoding:** enabled by default

## Backfill Existing Trips

To archive trips that are still in Home Assistant's recorder before they get purged, call the `toyota_trip_logger.backfill` action (**Developer Tools / Tools → Actions**):

```yaml
action: toyota_trip_logger.backfill
data:
  days: 30
```

## Entities Created

| Entity | Description |
| :--- | :--- |
| `sensor.corolla_last_trip_route` | Latest trip `From → To` label with full trip metadata in attributes |
| `sensor.corolla_last_trip_from` | Latest trip start location with timestamp, address, and coordinates |
| `sensor.corolla_last_trip_to` | Latest trip end location with timestamp, address, and coordinates |
| `sensor.corolla_logged_trips_count` | Total number of trips archived in PostgreSQL |
| `device_tracker.corolla_last_trip_start` | GPS pin for the start of the latest trip |
| `device_tracker.corolla_last_trip_end` | GPS pin for the end of the latest trip |

## Actions & WebSocket API

* **`toyota_trip_logger.backfill`** — scan HA recorder history (`days`, default `30`) and import unique trips.
* **`toyota_trip_logger.search_trips`** — query trips by `days`, `start_date`, `end_date`, `search`, `min_distance_km`, `limit`, and `offset` (returns `trips`, `total`, and `summary`).
* **`toyota_trip_logger.refresh_zones`** — re-match all stored trip coordinates against your current HA `zone.*` entities locally (zero Nominatim API calls) and update route labels where changed.
* **WebSocket commands:** `toyota_trip_logger/query_trips`, `toyota_trip_logger/route_summary`, `toyota_trip_logger/refresh_zones`, and `toyota_trip_logger/backfill`.

## Lovelace Card

Add the card to any dashboard view (the JS bundle is registered automatically by the integration):

```yaml
type: custom:toyota-trip-explorer-card
title: Toyota Trip Explorer
default_days: 30
page_size: 25
```

## Development & Tests

Run syntax checks and unit tests locally (uses a minimal stdlib `sqlite3` shim when `sqlalchemy` is not installed):

```bash
python3 -m py_compile custom_components/toyota_trip_logger/*.py
python3 -m json.tool hacs.json > /dev/null
python3 -m json.tool custom_components/toyota_trip_logger/manifest.json > /dev/null
python3 -m json.tool custom_components/toyota_trip_logger/strings.json > /dev/null
python3 -m json.tool custom_components/toyota_trip_logger/translations/en.json > /dev/null
node --check custom_components/toyota_trip_logger/frontend/toyota-trip-explorer-card.js
python3 -m unittest discover -s tests -v
```
