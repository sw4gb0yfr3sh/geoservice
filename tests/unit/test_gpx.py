from datetime import UTC, datetime
from io import BytesIO
from math import inf
from zoneinfo import ZoneInfo

import pytest

from local_gis.config import Settings
from local_gis.enrichment.gpx import corrected_time, parse_track
from local_gis.enrichment.point import LookupFailure


def utc(seconds):
    return datetime(2025, 1, 1, 12, 0, seconds, tzinfo=UTC)


@pytest.mark.parametrize("value,zone,offset,expected", [
    ("2025-01-01T13:00:00+01:00", "America/New_York", 1.25, "2025-01-01T12:00:01.250000+00:00"),
    ("2025-07-01T13:00:00", "Europe/Lisbon", -3, "2025-07-01T11:59:57+00:00"),
    ("2025-10-26T01:30:00+01:00", "Europe/Lisbon", 0, "2025-10-26T00:30:00+00:00"),
])
def test_clock(value, zone, offset, expected):
    assert corrected_time(value, ZoneInfo(zone), offset).isoformat() == expected


@pytest.mark.parametrize("value,zone,reason", [
    ("2025-10-26T01:30:00", "Europe/Lisbon", "ambiguous_local_time"),
    ("2025-03-30T01:30:00", "Europe/Lisbon", "nonexistent_local_time"),
    ("2025-01-01T12:00:00", None, "timezone_required"),
    ("2025-02-30T00:00:00Z", None, "invalid_iso_timestamp"),
    ("2025-01-01", None, "invalid_iso_timestamp"),
    ("0001-01-01T00:00:00+01:00", None, "invalid_iso_timestamp"),
])
def test_invalid_clock(value, zone, reason):
    with pytest.raises(ValueError, match=reason):
        corrected_time(value, ZoneInfo(zone) if zone else None, 0)


def point(time, lat=38, lon=-9, ele=None):
    t = f"<time>{time}</time>" if time else ""
    e = f"<ele>{ele}</ele>" if ele is not None else ""
    return f'<trkpt lat="{lat}" lon="{lon}">{t}{e}</trkpt>'


def segment(*samples):
    return "<trkseg>" + "".join(samples) + "</trkseg>"


def parse(*segments, **limits):
    xml = '<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk>' + "".join(segments) + "</trk></gpx>"
    return parse_track(BytesIO(xml.encode()), Settings(db_password="test", **limits), inf)


def test_matching():
    a = point("2025-01-01T13:00:02+01:00", ele=6)
    b = point("2025-01-01T12:00:10Z", 38.08, -8.96, 14)
    c = point("2025-01-01T12:00:40Z", ele=None)
    d = point("2025-01-01T12:00:20Z", ele=0)
    track = parse(segment(d, c), segment(a, b), segment(a, point(None)))
    assert track.skipped_segments == 1
    exact, reason = track.match(utc(2), 1)
    assert reason is None and (exact.kind, exact.gpx_elevation_m, exact.gap_seconds) == ("exact", 6, 0)
    m, reason = track.match(utc(4), 8)
    assert reason is None and (m.fraction, m.segment, m.gap_seconds, m.gpx_elevation_m) == (.25, 2, 8, 8)
    assert (m.lat, m.lon) == pytest.approx((38.02, -8.99))
    assert m.start_utc == utc(2) and m.end_utc == utc(10)
    assert track.match(utc(20), 30)[0].gpx_elevation_m == 0
    assert track.match(utc(30), 30)[0].gpx_elevation_m is None
    for seconds, gap, reason in [(0, 30, "outside_time_range"), (41, 30, "outside_time_range"),
                                 (15, 30, "segment_break"), (4, 7, "gap_exceeded")]:
        assert track.match(utc(seconds), gap) == (None, reason)


A = point("2025-01-01T12:00:02Z")
B = point("2025-01-01T12:00:04Z")


@pytest.mark.parametrize("segments,reason", [
    ([segment(A, A)], "nonmonotonic_segment"), ([segment(B, A)], "nonmonotonic_segment"),
    ([segment(A, B), segment(B)], "overlapping_segments"),
    ([segment(A, point(None), B)], "no_timed_segments"),
    ([segment(point("2025-01-01T12:00:00"))], "invalid_gpx"),
    ([segment(point("bad"))], "invalid_gpx"),
    ([segment(point(None, lon="nan"))], "invalid_gpx"),
    ([segment(point(None, ele="inf"))], "invalid_gpx"),
])
def test_bad_track(segments, reason):
    with pytest.raises(LookupFailure) as exc:
        parse(*segments)
    assert exc.value.code == reason


@pytest.mark.parametrize("limits,code", [({"gpx_max_elements": 3}, "xml_limit"),
                                          ({"gpx_max_points": 1}, "point_limit")])
def test_limits(limits, code):
    with pytest.raises(LookupFailure) as exc:
        parse(segment(A, B), **limits)
    assert exc.value.code == code


def test_expired_budget():
    with pytest.raises(LookupFailure) as exc:
        parse_track(BytesIO(b"<gpx/>"), Settings(db_password="test"), 0)
    assert (exc.value.status, exc.value.code) == (503, "track_timeout")
