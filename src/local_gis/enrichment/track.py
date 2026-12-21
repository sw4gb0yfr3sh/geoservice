"""Ordered batch results with one lazily opened point lookup snapshot."""

from contextlib import ExitStack
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from local_gis.enrichment.gpx import Match, TimeBracket, check_deadline, corrected_time, parse_track
from local_gis.enrichment.models import PointQuery, PointResult
from local_gis.enrichment.point import LookupFailure, coordinate_reader


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1, max_length=128)
    captured_at: str | None = None

    @field_validator("captured_at", mode="before")
    @classmethod
    def timestamp_or_missing(cls, value):
        # A bad observation affects only this item.
        return value if isinstance(value, str) and len(value) <= 64 else None


class TrackOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    timestamps: list[Capture] = Field(min_length=1)
    camera_timezone: str | None = Field(default=None, min_length=1, max_length=128)
    clock_offset_seconds: float = Field(default=0, ge=-86400, le=86400)
    max_gap_seconds: float = Field(default=30, gt=0, le=3600)
    lang: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")
    radius_m: float = Field(default=500, ge=0, le=5000)

    @field_validator("camera_timezone")
    @classmethod
    def known_zone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ValueError, ZoneInfoNotFoundError, UnicodeError):
                raise ValueError("Use an installed IANA time zone.") from None
        return value


class TrackItem(BaseModel):
    id: str
    status: Literal["matched", "no_match", "invalid_timestamp", "out_of_coverage", "data_unavailable"]
    reason: str | None = None
    corrected_utc: datetime | None = None
    match: Match | None = None
    rejected_bracket: TimeBracket | None = None
    enrichment: PointResult | None = None


class Batch(BaseModel):
    crs: Literal["EPSG:4326"] = "EPSG:4326"
    camera_timezone: str | None
    clock_offset_seconds: float
    max_gap_seconds: float
    skipped_segments: int
    items: list[TrackItem]


def enrich_track(stream, options, settings, deadline):
    track = parse_track(stream, settings, deadline)
    zone = ZoneInfo(options.camera_timezone) if options.camera_timezone else None
    results, cache = [], {}
    with ExitStack() as stack:
        lookup = None
        for item in options.timestamps:
            check_deadline(deadline)
            try:
                utc = corrected_time(item.captured_at, zone, options.clock_offset_seconds)
            except ValueError as exc:
                results.append(TrackItem(id=item.id, status="invalid_timestamp", reason=str(exc)))
                continue
            match, reason = track.match(utc, options.max_gap_seconds)
            result = TrackItem(id=item.id, corrected_utc=utc, match=match, status="no_match", reason=reason)
            if reason in ("segment_break", "gap_exceeded"):
                result.rejected_bracket = track.rejected_bracket(utc)
            if match:
                key = (match.lat, match.lon)
                if key not in cache:
                    if lookup is None:
                        lookup = stack.enter_context(coordinate_reader(settings))
                    try:
                        cache[key] = lookup(PointQuery(lat=match.lat, lon=match.lon,
                                                       lang=options.lang, radius_m=options.radius_m))
                    except LookupFailure as exc:
                        if exc.code != "osm_unavailable":
                            raise
                        cache[key] = None
                result.enrichment = cache[key]
                if result.enrichment is None:
                    result.status, result.reason = "data_unavailable", "osm_unavailable"
                elif result.enrichment.coverage == "outside":
                    result.status, result.reason = "out_of_coverage", "outside_coverage"
                else:
                    result.status = "matched"
            results.append(result)
    check_deadline(deadline)
    return Batch(camera_timezone=options.camera_timezone, clock_offset_seconds=options.clock_offset_seconds,
                 max_gap_seconds=options.max_gap_seconds, skipped_segments=track.skipped_segments, items=results)
