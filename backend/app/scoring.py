"""Deterministic per-day scoring from verifiable event signals only.

Produces daily intensity (0..5) and weather state ("clear", "favorable", "caution", "mixed")
from source consensus, event type/aspect, active-window overlap, emphasis, and kind.
No user personalization or house reframing is used here.
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from .extract import VerifiedEvent
from .models import DayScore, ForecastEvent, WeatherState
from .validation import MonthRange, parse_iso_date

_ECLIPSE_ASPECTS = frozenset({"solarEclipse", "lunarEclipse"})
_LUNATION_ASPECTS = frozenset({"newMoon", "fullMoon"})
_STATION_ASPECTS = frozenset({"retrograde", "direct"})


@dataclass(frozen=True)
class _NormalizedEvent:
    id: str
    date: dt.date
    end_date: dt.date | None
    type: str
    aspect: str | None
    emphasis: str
    kind: str
    source_urls: tuple[str, ...]
    windows: tuple[tuple[dt.date | None, dt.date | None], ...]


def _normalize(event: VerifiedEvent | ForecastEvent) -> _NormalizedEvent | None:
    start = parse_iso_date(event.date)
    if start is None:
        return None
    end = parse_iso_date(event.end_date) if event.end_date else None
    if isinstance(event, VerifiedEvent):
        extracted = event.event
        w_start = parse_iso_date(event.active_from) if event.active_from else None
        w_end = parse_iso_date(event.active_until) if event.active_until else None
        windows = ((w_start, w_end),) if (w_start or w_end) else ()
        return _NormalizedEvent(
            id=event.id,
            date=start,
            end_date=end,
            type=event.type,
            aspect=extracted.aspect,
            emphasis=extracted.emphasis,
            kind=extracted.kind,
            source_urls=(event.url,),
            windows=windows,
        )
    windows = tuple(
        (
            parse_iso_date(w.start) if w.start else None,
            parse_iso_date(w.end) if w.end else None,
        )
        for w in (event.active_windows or [])
        if w.start or w.end
    )
    return _NormalizedEvent(
        id=event.id,
        date=start,
        end_date=end,
        type=event.type,
        aspect=event.aspect,
        emphasis=event.emphasis,
        kind=event.kind,
        source_urls=tuple(event.source_urls),
        windows=windows,
    )


def _aspect_weight(aspect: str | None) -> float:
    if not aspect:
        return 0.0
    if aspect in _ECLIPSE_ASPECTS:
        return 1.5
    if aspect in _LUNATION_ASPECTS:
        return 1.0
    if aspect in _STATION_ASPECTS:
        return 0.75
    return 0.5


def _in_window(event: _NormalizedEvent, day: dt.date) -> bool:
    if event.end_date is not None or day == event.date:
        return False
    for w_start, w_end in event.windows:
        lo = w_start or event.date
        hi = w_end or event.date
        if lo <= day <= hi:
            return True
    return False


def _month_days(events: Sequence[_NormalizedEvent], month: MonthRange | None) -> list[dt.date]:
    if month is not None:
        year, mon = month.year, month.month
    elif events:
        year, mon = events[0].date.year, events[0].date.month
    else:
        return []
    count = calendar.monthrange(year, mon)[1]
    return [dt.date(year, mon, day) for day in range(1, count + 1)]


def _weather_for(types: set[str]) -> WeatherState:
    has_favorable = "goodTime" in types
    has_caution = "caution" in types
    if has_favorable and has_caution:
        return "mixed"
    if has_favorable:
        return "favorable"
    if has_caution:
        return "caution"
    return "clear"


def _to_intensity(raw: float) -> int:
    if raw <= 0.0:
        return 0
    return max(1, min(5, int(raw + 0.5)))


def score_month_days(
    events: Sequence[VerifiedEvent | ForecastEvent],
    month: MonthRange | None = None,
) -> list[DayScore]:
    """Score every calendar day of the month from verifiable event signals only.

    Accepts `VerifiedEvent` or `ForecastEvent` items. When `month` is omitted, the month is
    inferred from the first event's date (returning an empty list when there are no events).
    """
    normalized = [item for event in events if (item := _normalize(event)) is not None]
    days = _month_days(normalized, month)
    if not days:
        return []

    scored: list[DayScore] = []
    for day in days:
        raw = 0.0
        spike_sources: set[str] = set()
        active_types: set[str] = set()
        touching_ids: list[str] = []

        for event in normalized:
            if event.end_date is None and event.date == day:
                # Exact single-day event.
                base = 0.5 if event.kind == "background" else 1.0
                raw += base + _aspect_weight(event.aspect)
                if event.emphasis == "major":
                    raw += 1.0
                if event.kind != "background":
                    spike_sources.update(event.source_urls)
                active_types.add(event.type)
                touching_ids.append(event.id)
            elif event.end_date is not None and event.date <= day <= event.end_date:
                # Multi-day period covering this day.
                long_period = (event.end_date - event.date).days >= 4
                base = 0.5 if (event.kind == "background" or long_period) else 0.75
                raw += base
                if event.aspect:
                    raw += 0.25
                if event.emphasis == "major":
                    raw += 0.5
                if event.kind != "background" and not long_period:
                    spike_sources.update(event.source_urls)
                active_types.add(event.type)
                touching_ids.append(event.id)
            elif _in_window(event, day):
                # Active-window overlap around a sky event.
                overlap = 0.5
                if event.emphasis == "major" or event.aspect in (
                    _ECLIPSE_ASPECTS | _LUNATION_ASPECTS
                ):
                    overlap = 0.75
                raw += overlap
                active_types.add(event.type)
                touching_ids.append(event.id)

        if len(spike_sources) >= 2:
            raw += min(1.5, 0.75 * (len(spike_sources) - 1))

        scored.append(
            DayScore(
                date=day.isoformat(),
                intensity=_to_intensity(raw),
                weather=_weather_for(active_types),
                event_ids=list(dict.fromkeys(touching_ids)),
            )
        )
    return scored
