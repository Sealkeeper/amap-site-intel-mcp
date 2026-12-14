"""Input validation, boundary guards, sanitization, and safe math helpers."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Legal mainland China + offshore island bounding box (GCJ-02 / WGS-84)
CHINA_LNG_MIN = 73.0
CHINA_LNG_MAX = 135.5
CHINA_LAT_MIN = 3.0
CHINA_LAT_MAX = 54.0

VALID_CATEGORIES: Tuple[str, ...] = (
    "specialty_coffee",
    "quick_service_food",
    "convenience_retail",
    "fitness_wellness",
    "ev_charging",
    "pharmacy_clinic",
)

VALID_TRAVEL_MODES: Tuple[str, ...] = ("walking", "driving", "transit")
VALID_TIME_OF_DAY: Tuple[str, ...] = ("weekday_peak", "weekday_offpeak", "weekend")
VALID_EXPORT_FORMATS: Tuple[str, ...] = ("markdown", "json", "both")
VALID_DATA_MODES: Tuple[str, ...] = ("auto", "live", "offline")

WEIGHT_KEYS: Tuple[str, ...] = (
    "foot_traffic",
    "transit_access",
    "competitor_headroom",
    "rent_efficiency",
)

DEFAULT_WEIGHTS: Dict[str, float] = {
    "foot_traffic": 0.35,
    "transit_access": 0.25,
    "competitor_headroom": 0.20,
    "rent_efficiency": 0.20,
}

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_WHITESPACE_RE = re.compile(r"\s+")


class ValidationError(ValueError):
    """Raised when tool arguments fail schema or domain boundary validation."""


def _ensure_finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"Field '{field}' must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise ValidationError(f"Field '{field}' must be finite (got {value!r}).")
    return num


def validate_china_coord(lng: Any, lat: Any) -> Tuple[float, float]:
    """Validate that (lng, lat) falls within China's legal coordinate bounds."""
    lng_f = _ensure_finite_number(lng, "lng")
    lat_f = _ensure_finite_number(lat, "lat")
    if not (CHINA_LNG_MIN <= lng_f <= CHINA_LNG_MAX):
        raise ValidationError(
            f"Longitude {lng_f} out of legal China bounds [{CHINA_LNG_MIN}, {CHINA_LNG_MAX}]."
        )
    if not (CHINA_LAT_MIN <= lat_f <= CHINA_LAT_MAX):
        raise ValidationError(
            f"Latitude {lat_f} out of legal China bounds [{CHINA_LAT_MIN}, {CHINA_LAT_MAX}]."
        )
    return round(lng_f, 6), round(lat_f, 6)


def validate_enum(value: Any, allowed: Iterable[str], field: str) -> str:
    """Validate that a string value belongs to a strict allowed enum."""
    allowed_tuple = tuple(allowed)
    if not isinstance(value, str) or value not in allowed_tuple:
        raise ValidationError(
            f"Invalid value for '{field}': {value!r}. Allowed: {', '.join(allowed_tuple)}."
        )
    return value


def validate_radius(radius_m: Any, min_m: int = 200, max_m: int = 5000) -> int:
    """Validate search radius in meters."""
    val = _ensure_finite_number(radius_m, "radius_m")
    radius_int = int(round(val))
    if radius_int < min_m or radius_int > max_m:
        raise ValidationError(
            f"Field 'radius_m' must be between {min_m} and {max_m} meters (got {radius_m!r})."
        )
    return radius_int


def validate_positive_float(
    value: Any,
    field: str,
    min_val: float = 0.01,
    max_val: float = 1_000_000.0,
) -> float:
    """Validate a strictly positive bounded float."""
    val = _ensure_finite_number(value, field)
    if val < min_val or val > max_val:
        raise ValidationError(
            f"Field '{field}' must be within [{min_val}, {max_val}] (got {val})."
        )
    return val


def validate_minutes_list(minutes: Any) -> List[int]:
    """Validate isochrone travel-time rings in minutes."""
    if minutes is None:
        return [5, 10, 15]
    if not isinstance(minutes, list) or not (1 <= len(minutes) <= 6):
        raise ValidationError("Field 'minutes' must be a list of 1 to 6 integer values.")
    cleaned: List[int] = []
    for item in minutes:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValidationError(f"Each entry in 'minutes' must be numeric (got {item!r}).")
        val = int(round(float(item)))
        if not (1 <= val <= 60):
            raise ValidationError(f"Isochrone minutes must be in [1, 60] (got {val}).")
        if val not in cleaned:
            cleaned.append(val)
    cleaned.sort()
    return cleaned


def normalize_weights(weights: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """Validate and normalize scoring weights with division-by-zero protection."""
    if weights is None:
        return dict(DEFAULT_WEIGHTS)
    if not isinstance(weights, dict):
        raise ValidationError("Field 'weights' must be an object mapping dimension names to floats.")

    unknown = set(weights.keys()) - set(WEIGHT_KEYS)
    if unknown:
        raise ValidationError(
            f"Unknown weight keys: {', '.join(sorted(unknown))}. Allowed: {', '.join(WEIGHT_KEYS)}."
        )

    merged: Dict[str, float] = dict(DEFAULT_WEIGHTS)
    for key, raw in weights.items():
        val = _ensure_finite_number(raw, f"weights.{key}")
        if val < 0.0:
            raise ValidationError(f"Weight 'weights.{key}' must be non-negative (got {val}).")
        merged[key] = val

    total = sum(merged.values())
    if total <= 1e-12:
        raise ValidationError("Sum of scoring weights must be greater than zero.")
    return {k: round(safe_div(v, total, 0.0), 6) for k, v in merged.items()}


def sanitize_text(value: Any, max_len: int = 80, default: str = "Unnamed Site") -> str:
    """Sanitize untrusted text against control chars, HTML/script tags, and markdown breaks."""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValidationError("Text fields must be strings.")
    cleaned = _HTML_TAG_RE.sub("", value)
    cleaned = _CONTROL_CHARS_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("|", "/").replace("`", "'").replace("$", "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return default
    return cleaned[:max_len]


def safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """Division with explicit zero/near-zero denominator guard."""
    if not math.isfinite(numerator) or not math.isfinite(denominator):
        return default
    if abs(denominator) < 1e-12:
        return default
    return numerator / denominator


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    """Clamp numeric value into [low, high]."""
    if not math.isfinite(value):
        return low
    return max(low, min(high, value))


def haversine_km(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """Great-circle distance between two coordinates in kilometers."""
    r = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return r * c
