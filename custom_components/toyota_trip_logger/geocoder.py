"""Zone matching and cached OpenStreetMap Nominatim reverse geocoding."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any, Callable

_LOGGER = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "HomeAssistant-ToyotaTripLogger/1.0 (personal homelab)"
MIN_REQUEST_INTERVAL_S = 1.1


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance between two GPS coordinates in meters."""
    radius = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * radius * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def grid_key(lat: float, lon: float) -> str:
    """Round coordinates to ~100m grid key for reverse-geocode caching."""
    return f"{round(lat, 3):.3f},{round(lon, 3):.3f}"


def format_coords(lat: float | None, lon: float | None) -> str:
    """Format GPS coordinates as a compact fallback label."""
    if lat is None or lon is None:
        return "Unknown"
    return f"{lat:.4f}, {lon:.4f}"


def match_zone(
    lat: float | None, lon: float | None, zones: list[dict[str, Any]]
) -> str | None:
    """Return name of the closest Home Assistant zone containing (lat, lon)."""
    if lat is None or lon is None:
        return None

    best_name: str | None = None
    best_dist: float | None = None
    for zone in zones:
        z_lat = zone.get("latitude")
        z_lon = zone.get("longitude")
        z_radius = zone.get("radius")
        z_name = zone.get("name")
        if z_lat is None or z_lon is None or z_radius is None or not z_name:
            continue
        dist = haversine_m(lat, lon, float(z_lat), float(z_lon))
        if dist <= float(z_radius) and (best_dist is None or dist < best_dist):
            best_dist = dist
            best_name = str(z_name)
    return best_name


def parse_nominatim_response(payload: dict[str, Any]) -> dict[str, str | None]:
    """Extract concise place, city, and full address from Nominatim JSON."""
    addr = payload.get("address") if isinstance(payload.get("address"), dict) else {}

    city = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("municipality")
        or addr.get("hamlet")
        or addr.get("county")
    )

    road = addr.get("road")
    house_number = addr.get("house_number")
    if road and house_number:
        road_part = f"{road} {house_number}"
    else:
        road_part = (
            road
            or addr.get("amenity")
            or addr.get("shop")
            or addr.get("building")
            or addr.get("neighbourhood")
            or addr.get("suburb")
        )

    place: str | None
    if road_part and city and road_part != city:
        place = f"{road_part}, {city}"
    else:
        place = road_part or city or payload.get("name") or payload.get("display_name")

    display_name = payload.get("display_name")
    return {
        "place": str(place) if place else None,
        "city": str(city) if city else None,
        "address": str(display_name) if display_name else None,
    }


def endpoint_display_label(geo: dict[str, Any], prefer_place: bool = False) -> str:
    """Choose the best human-readable label for a trip endpoint."""
    if geo.get("zone"):
        return str(geo["zone"])
    if prefer_place and geo.get("place"):
        return str(geo["place"])
    if geo.get("city"):
        return str(geo["city"])
    if geo.get("place"):
        return str(geo["place"])
    return format_coords(geo.get("lat"), geo.get("lon"))


def build_route_label(start_geo: dict[str, Any], end_geo: dict[str, Any]) -> str:
    """Build a concise 'From → To' label for a trip.

    If both endpoints resolve to the same city (and neither is a named zone),
    upgrade to the street/place label when distinct so intra-city trips stay readable.
    """
    same_city = (
        not start_geo.get("zone")
        and not end_geo.get("zone")
        and start_geo.get("city")
        and start_geo.get("city") == end_geo.get("city")
    )
    prefer_place = bool(
        same_city
        and start_geo.get("place")
        and end_geo.get("place")
        and start_geo.get("place") != end_geo.get("place")
    )

    start_label = endpoint_display_label(start_geo, prefer_place=prefer_place)
    end_label = endpoint_display_label(end_geo, prefer_place=prefer_place)
    return f"{start_label} \u2192 {end_label}"


def reapply_zones_to_db(db: Any, zones: list[dict[str, Any]]) -> dict[str, int]:
    """Re-match all stored trip endpoints against current HA zones (no API calls)."""
    trips = db.get_trips_for_zone_refresh()
    cache = db.get_all_cached_geocodes()

    def _recompute_endpoint(
        lat: float | None,
        lon: float | None,
        old_zone: str | None,
        old_place: str | None,
        city: str | None,
    ) -> tuple[str | None, str | None]:
        new_zone = match_zone(lat, lon, zones)
        if new_zone:
            return new_zone, new_zone
        if old_zone is not None:
            cached = (
                cache.get(grid_key(lat, lon))
                if lat is not None and lon is not None
                else None
            )
            return None, (cached or {}).get("place") or city
        return None, old_place

    updates: list[dict[str, Any]] = []
    for trip in trips:
        new_start_zone, new_start_place = _recompute_endpoint(
            trip.get("start_lat"),
            trip.get("start_lon"),
            trip.get("start_zone"),
            trip.get("start_place"),
            trip.get("start_city"),
        )
        new_end_zone, new_end_place = _recompute_endpoint(
            trip.get("end_lat"),
            trip.get("end_lon"),
            trip.get("end_zone"),
            trip.get("end_place"),
            trip.get("end_city"),
        )

        start_geo = {
            "zone": new_start_zone,
            "place": new_start_place,
            "city": trip.get("start_city"),
            "lat": trip.get("start_lat"),
            "lon": trip.get("start_lon"),
        }
        end_geo = {
            "zone": new_end_zone,
            "place": new_end_place,
            "city": trip.get("end_city"),
            "lat": trip.get("end_lat"),
            "lon": trip.get("end_lon"),
        }
        new_route = build_route_label(start_geo, end_geo)

        old_tuple = (
            trip.get("start_zone"),
            trip.get("start_place"),
            trip.get("end_zone"),
            trip.get("end_place"),
            trip.get("route_label"),
        )
        new_tuple = (
            new_start_zone,
            new_start_place,
            new_end_zone,
            new_end_place,
            new_route,
        )
        if new_tuple != old_tuple:
            updates.append(
                {
                    "trip_id": trip["trip_id"],
                    "start_zone": new_start_zone,
                    "start_place": new_start_place,
                    "end_zone": new_end_zone,
                    "end_place": new_end_place,
                    "route_label": new_route,
                }
            )

    if updates:
        db.update_trip_locations(updates)

    return {"checked": len(trips), "updated": len(updates)}


class TripGeocoder:
    """Rate-limited, PostgreSQL-cached reverse geocoder backed by Nominatim."""

    def __init__(
        self,
        db: Any,
        session_getter: Callable[[], Any],
        enable_geocoding: bool = True,
    ) -> None:
        self._db = db
        self._session_getter = session_getter
        self._enable_geocoding = enable_geocoding
        self._lock = asyncio.Lock()
        self._last_request_monotonic = 0.0

    def set_enabled(self, enabled: bool) -> None:
        """Toggle external reverse geocoding dynamically from options flow."""
        self._enable_geocoding = enabled

    async def resolve_point(
        self,
        lat: float | None,
        lon: float | None,
        zones: list[dict[str, Any]],
        executor_fn: Callable[..., Any],
    ) -> dict[str, Any]:
        """Resolve a coordinate into zone, place, city, and address."""
        zone = match_zone(lat, lon, zones)
        result: dict[str, Any] = {
            "lat": lat,
            "lon": lon,
            "zone": zone,
            "place": zone,
            "city": None,
            "address": None,
        }

        if lat is None or lon is None:
            return result

        key = grid_key(lat, lon)
        try:
            cached = await executor_fn(self._db.get_cached_geocode, key)
        except Exception as err:
            _LOGGER.warning("Failed reading geocode cache for %s: %s", key, err)
            cached = None

        if cached:
            result["place"] = zone or cached.get("place")
            result["city"] = cached.get("city")
            result["address"] = cached.get("address")
            return result

        if not self._enable_geocoding:
            return result

        fetched = await self._fetch_nominatim(lat, lon)
        if fetched:
            result["place"] = zone or fetched.get("place")
            result["city"] = fetched.get("city")
            result["address"] = fetched.get("address")
            try:
                await executor_fn(
                    self._db.set_cached_geocode,
                    key,
                    lat,
                    lon,
                    fetched.get("place"),
                    fetched.get("city"),
                    fetched.get("address"),
                    "nominatim",
                )
            except Exception as err:
                _LOGGER.warning("Failed writing geocode cache for %s: %s", key, err)

        return result

    async def _fetch_nominatim(self, lat: float, lon: float) -> dict[str, str | None] | None:
        async with self._lock:
            now = time.monotonic()
            wait_s = MIN_REQUEST_INTERVAL_S - (now - self._last_request_monotonic)
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            self._last_request_monotonic = time.monotonic()

            try:
                session = self._session_getter()
                params = {
                    "lat": f"{lat:.6f}",
                    "lon": f"{lon:.6f}",
                    "format": "jsonv2",
                    "addressdetails": "1",
                    "zoom": "18",
                }
                headers = {"User-Agent": USER_AGENT}
                async with session.get(
                    NOMINATIM_URL, params=params, headers=headers, timeout=10
                ) as resp:
                    if resp.status != 200:
                        _LOGGER.warning(
                            "Nominatim returned HTTP %s for %.4f,%.4f",
                            resp.status,
                            lat,
                            lon,
                        )
                        return None
                    payload = await resp.json()
                    if not isinstance(payload, dict):
                        return None
                    return parse_nominatim_response(payload)
            except Exception as err:
                _LOGGER.warning(
                    "Nominatim lookup failed for %.4f,%.4f: %s", lat, lon, err
                )
                return None
