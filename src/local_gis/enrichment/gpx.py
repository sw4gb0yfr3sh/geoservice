"""Timed GPX track segments and UTC matching. All parsing uses the uploaded stream."""

import math
import re
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal
from xml.etree.ElementTree import ParseError
from zoneinfo import ZoneInfo

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel

from local_gis.enrichment.point import LookupFailure

ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}:[0-9]{2}"
                 r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?")
NAMESPACES = ("", "{http://www.topografix.com/GPX/1/0}", "{http://www.topografix.com/GPX/1/1}")


def check_deadline(deadline):
    if monotonic() >= deadline:
        raise LookupFailure(503, "track_timeout", "Split the batch or submit a smaller GPX and retry.")


def corrected_time(value: str | None, zone: ZoneInfo | None, offset: float) -> datetime:
    if not value or not ISO.fullmatch(value):
        raise ValueError("invalid_iso_timestamp")
    try:
        local = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid_iso_timestamp") from None
    try:
        if local.tzinfo is None:
            if zone is None:
                raise ValueError("timezone_required")
            candidates = set()
            for fold in (0, 1):
                utc = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                if utc.astimezone(zone).replace(tzinfo=None) == local:
                    candidates.add(utc)
            if not candidates:
                raise ValueError("nonexistent_local_time")
            if len(candidates) != 1:
                raise ValueError("ambiguous_local_time")
            local = candidates.pop()
        return local.astimezone(UTC) + timedelta(seconds=offset)
    except OverflowError:
        raise ValueError("invalid_iso_timestamp") from None


@dataclass(frozen=True, slots=True)
class Sample:
    lat: float
    lon: float
    ele: float | None
    time: datetime | None
    segment: int


class TimeBracket(BaseModel):
    start_utc: datetime
    end_utc: datetime
    gap_seconds: float


class Match(TimeBracket):
    kind: Literal["exact", "interpolated"]
    segment: int
    fraction: float
    lat: float
    lon: float
    gpx_elevation_m: float | None


class Track:
    def __init__(self, segments, skipped):
        segments.sort(key=lambda s: s[0].time)
        self.samples = []
        self.skipped_segments = skipped
        for segment in segments:
            if self.samples and segment[0].time <= self.samples[-1].time:
                raise LookupFailure(422, "overlapping_segments", "Supply track segments with disjoint time ranges.")
            self.samples.extend(segment)
        self.times = [s.time for s in self.samples]

    def rejected_bracket(self, instant):
        i = bisect_left(self.times, instant)
        start, end = self.times[i-1:i+1]
        return TimeBracket(start_utc=start, end_utc=end, gap_seconds=(end-start).total_seconds())

    def match(self, instant, max_gap):
        i = bisect_left(self.times, instant)
        if i < len(self.times) and self.times[i] == instant:
            p = self.samples[i]
            return Match(kind="exact", segment=p.segment, start_utc=instant, end_utc=instant,
                         gap_seconds=0, fraction=0, lat=p.lat, lon=p.lon, gpx_elevation_m=p.ele), None
        if i == 0 or i == len(self.times):
            return None, "outside_time_range"
        a, b = self.samples[i-1:i+1]
        if a.segment != b.segment:
            return None, "segment_break"
        gap = (b.time - a.time).total_seconds()
        if gap > max_gap:
            return None, "gap_exceeded"
        f = (instant - a.time).total_seconds() / gap
        delta_lon = (b.lon - a.lon + 180) % 360 - 180
        lon = (a.lon + delta_lon * f + 180) % 360 - 180
        ele = None if a.ele is None or b.ele is None else (1-f)*a.ele + f*b.ele
        return Match(kind="interpolated", segment=a.segment, start_utc=a.time, end_utc=b.time,
                     gap_seconds=gap, fraction=f, lat=a.lat + f*(b.lat-a.lat), lon=lon,
                     gpx_elevation_m=ele), None


def read_sample(element, ns, segment, geometry_only=False):
    def child(name):
        nodes = element.findall(ns + name)
        if not nodes:
            return None
        if len(nodes) > 1 or len(nodes[0]) or not (nodes[0].text or "").strip():
            raise ValueError
        return nodes[0].text.strip()

    lat, lon = float(element.attrib["lat"]), float(element.attrib["lon"])
    if geometry_only:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
        return (lon, lat)
    ele, time = child("ele"), child("time")
    height = float(ele) if ele is not None else None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and (height is None or math.isfinite(height))):
        raise ValueError
    return Sample(lat, lon, height, corrected_time(time, None, 0) if time else None, segment)


def parse_track(stream, settings, deadline, *, geometry_only=False):
    check_deadline(deadline)
    stack, segments, points = [], [], []
    count = elements = segment = skipped = 0
    ns = ""
    try:
        for event, elem in ElementTree.iterparse(stream, events=("start", "end"), forbid_dtd=True):
            if event == "start":
                if not stack:
                    if elem.tag not in {prefix + "gpx" for prefix in NAMESPACES}:
                        raise ValueError
                    ns = elem.tag[:-3]
                stack.append(elem.tag.removeprefix(ns) if elem.tag.startswith(ns) else "#foreign")
                elements += 1
                if elements % 256 == 1:
                    check_deadline(deadline)
                if elements > settings.gpx_max_elements or len(stack) > 64:
                    raise LookupFailure(413, "xml_limit", "Reduce XML elements or nesting in the GPX.")
                continue
            if stack == ["gpx", "trk", "trkseg", "trkpt"]:
                count += 1
                if count > settings.gpx_max_points:
                    raise LookupFailure(413, "point_limit", "Split the GPX into smaller tracks.")
                points.append(read_sample(elem, ns, segment + 1, geometry_only))
            elif stack == ["gpx", "trk", "trkseg"]:
                segment += 1
                if geometry_only:
                    if points:
                        segments.append(points)
                elif not points or any(p.time is None for p in points):
                    skipped += 1
                elif any(b.time <= a.time for a, b in zip(points, points[1:])):
                    raise LookupFailure(422, "nonmonotonic_segment", "Remove duplicate or decreasing GPX times.")
                else:
                    segments.append(points)
                points = []
            # Keep direct children until their track point has been parsed.
            if stack[:4] != ["gpx", "trk", "trkseg", "trkpt"] or len(stack) <= 4:
                elem.clear()
            stack.pop()
    except (ValueError, KeyError, ParseError, DefusedXmlException, LookupError) as exc:
        raise LookupFailure(422, "invalid_gpx", "Check GPX XML, coordinates and any required point times.") from exc
    if geometry_only:
        if not segments:
            raise LookupFailure(422, "empty_track", "Supply a GPX track segment with at least one point.")
        return segments
    if not segments:
        raise LookupFailure(422, "no_timed_segments", "Supply at least one fully timed GPX track segment.")
    return Track(segments, skipped)
