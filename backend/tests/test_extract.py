import logging

import pytest
from pydantic import ValidationError

from app.config import AgentConfig
from app.extract import (
    EXTRACTION_CACHE_VERSION,
    _cache_path,
    days_named,
    quote_in_document,
    squash,
    verify_answer,
)
from app.models import EventAngle, ExtractedEvent
from app.validation import parse_month_range
from app.youtube import slice_transcript

from .helpers import Upstream, extracted_event, make_deps

NOVEMBER = parse_month_range("November 2026")
PAGE = (
    "Scorpio Monthly Horoscope November 2026\n"
    "Turn a fresh page at the Scorpio new moon on November 9\n"
    "Fixture new moon paragraph. “Retrograde relief!” Mercury and Venus turn direct "
    "November 13.\nThe Sun is in your sign until the 22nd. From November 3 to 13 take it slow.\n"
    "All month long Jupiter is on your side."
)
TRANSCRIPT = (
    "my dear scorpios on the 13th of november mercury and venus turn direct and then around "
    "the twenty second the sun moves on and on november nine there is a new moon in your sign "
    "from the 9th until the 20th you get one of those windows"
)


def doc(content=PAGE, url="https://astro.example/nov-2026"):
    return {"url": url, "source": "astro.example", "title": "t", "content": content}


def verify(*events, document=None, month=NOVEMBER):
    return verify_answer(list(events), document or doc(), month)


def test_a_quote_is_found_whatever_its_case_punctuation_and_spacing():
    assert squash("  “Retrograde relief!”\nMercury ") == "retrograderelieffmercury".replace(
        "ff", "f"
    )
    assert quote_in_document("new moon on November 9", PAGE) is not None
    assert quote_in_document("NEW MOON on  november 9", PAGE) is not None
    assert (
        quote_in_document('"Retrograde relief!" Mercury and Venus turn direct November 13', PAGE)
        is not None
    )
    # Across a heading and its paragraph, and in a transcript without any punctuation.
    assert quote_in_document("new moon on November 9. Fixture new moon paragraph", PAGE) is not None
    assert (
        quote_in_document("On the 13th of November, Mercury and Venus turn direct.", TRANSCRIPT)
        is not None
    )
    # Shortened with an ellipsis: the parts must be there, in that order.
    assert quote_in_document("Scorpio new moon ... Mercury and Venus turn direct", PAGE) is not None
    assert quote_in_document("Mercury and Venus turn direct … Scorpio new moon", PAGE) is None

    assert quote_in_document("full moon on November 9", PAGE) is None
    assert quote_in_document("Mercury and Venus turn direct November 14", PAGE) is None
    assert quote_in_document("new moon", PAGE) is None, "too short to prove anything"
    assert quote_in_document("... !!! ...", PAGE) is None
    # Match at position 0 returns 0 (not None).
    assert quote_in_document("Scorpio Monthly Horoscope", PAGE) == 0


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("the new moon on November 9", {9}),
        ("On November 9th, the New Moon", {9}),
        ("Nov 12-14", {12, 14}),
        ("from the 9th until the 20th", {9, 20}),
        ("the 13th of november", {13}),
        ("around the twenty second", {22}),
        ("the twenty-first and the thirty first", {21, 31}),
        ("the thirteenth, the third and the thirtieth", {13, 3, 30}),
        ("on november nine", {9}),
        ("november twenty two", {22}),
        ("twelve november", {12}),
        ("one of those two windows in 2026", set()),
        ("twenty people, 40 days, day 0", set()),
        ("New Moon at 2:02 AM", {2}),  # a time reads like a day: the check is lenient here
    ],
)
def test_the_days_a_text_names_in_digits_or_spelled_out(text, days):
    assert days_named(text) == days


def test_an_event_is_kept_only_with_a_quote_from_the_document_that_names_its_day():
    good = extracted_event(date="2026-11-09", quote="Scorpio new moon on November 9")
    events, dropped = verify(
        good,
        extracted_event(date="2026-11-09", quote="Scorpio full moon on November 9"),
        extracted_event(date="2026-11-10", quote="Scorpio new moon on November 9"),
        extracted_event(date="2026-11-22", quote="Fixture new moon paragraph."),
        extracted_event(date="2026-11-09", quote="moon on"),
        good,
        extracted_event(date="2026-11-31", quote="Scorpio new moon on November 9"),
        extracted_event(lifeAreas=["lottery"], quote="Scorpio new moon on November 9"),
        extracted_event(title=" ", date="2026-11-09", quote="Scorpio new moon on November 9"),
        "not an object",
    )
    assert [(e.date, e.end_date, e.type, e.url) for e in events] == [
        ("2026-11-09", None, "goodTime", "https://astro.example/nov-2026")
    ]
    assert dropped == [
        "the quote is not in the source text",
        "the quote does not name the day",
        "the quote does not name the day",
        "the quote is not in the source text",
        "the event was returned twice",
        "the event has an invalid shape",
        "the event has an invalid shape",
        "the event has an invalid shape",
        "the event has an invalid shape",
    ]


def test_spans_are_cut_to_the_month_and_need_the_first_or_the_last_day_in_the_quote():
    span = "From November 3 to 13 take it slow"
    until = "The Sun is in your sign until the 22nd"
    events, dropped = verify(
        extracted_event(date="2026-11-03", endDate="2026-11-13", quote=span, tone="caution"),
        extracted_event(date="2026-11-01", endDate="2026-11-22", quote=until, tone="neutral"),
        extracted_event(date="2026-10-23", endDate="2026-11-22", quote=until),
        extracted_event(date="2026-11-13", endDate="2026-12-05", quote=span),
        extracted_event(date="2026-11-13", endDate="2026-11-13", quote="turn direct November 13"),
        # Nothing to name for a whole month, but the quote must still be there.
        extracted_event(
            date="2026-11-01", endDate="2026-11-30", quote="All month long Jupiter is on your side"
        ),
        extracted_event(date="2026-10-01", endDate="2026-12-31", quote="All month long Jupiter"),
        extracted_event(date="2026-11-01", endDate="2026-11-30", quote="All year long Jupiter"),
        extracted_event(date="2026-11-13", endDate="2026-11-03", quote=span),
        extracted_event(date="2026-11-04", endDate="2026-11-12", quote=span),
        extracted_event(date="2026-12-03", endDate="2026-12-13", quote=span),
        extracted_event(date="2026-10-03", endDate="2026-10-13", quote=span),
    )
    assert [(e.date, e.end_date, e.type) for e in events] == [
        ("2026-11-03", "2026-11-13", "caution"),
        ("2026-11-01", "2026-11-22", "keyDate"),
        ("2026-11-13", "2026-11-30", "goodTime"),
        ("2026-11-13", None, "goodTime"),
        ("2026-11-01", "2026-11-30", "goodTime"),
        ("2026-11-01", "2026-11-30", "goodTime"),
    ]
    assert dropped == [
        "the event was returned twice",  # from October 23: the same event once cut to the month
        "the quote is not in the source text",
        "the end date is before the start date",
        "the quote does not name the day",
        "the dates are outside the month",
        "the dates are outside the month",
    ]


def test_a_window_of_up_to_three_days_may_be_quoted_by_any_of_its_days():
    text = (
        "venus sextiles jupiter 28th of november active day before day after really lovely "
        "then the 30th of november the sun will trine saturn active the day before the day after"
    )
    venus = "Venus sextiles Jupiter 28th of November active day before day after"
    saturn = "30th of November, the sun will trine Saturn"
    events, dropped = verify(
        extracted_event(date="2026-11-27", endDate="2026-11-29", quote=venus),
        extracted_event(date="2026-11-29", endDate="2026-12-01", quote=saturn),
        extracted_event(date="2026-11-28", endDate="2026-11-29", quote=venus),
        # Four days are a span like any other: its first or its last day.
        extracted_event(date="2026-11-26", endDate="2026-11-29", quote=venus),
        extracted_event(date="2026-11-24", endDate="2026-11-26", quote=venus),
        document=doc(text),
    )
    assert [(e.date, e.end_date) for e in events] == [
        ("2026-11-27", "2026-11-29"),
        ("2026-11-29", "2026-11-30"),
        ("2026-11-28", "2026-11-29"),
    ]
    assert dropped == ["the quote does not name the day"] * 2


def test_a_sky_event_has_one_day_and_a_window_the_source_says_it_is_felt_in():
    text = (
        "9th of november active 3 days before 3 days after we have a new moon in scorpio. "
        "The Sun starts its monthlong visit to Sagittarius on November 22. "
        "From November 14 to 17, Jupiter and Mars will connect. "
        "from the 9th until the 20th do not change jobs. "
        "25th of november until february mars goes into your seventh house"
    )
    moon = "9th of November active 3 days before 3 days after we have a new moon"
    sun = "The Sun starts its monthlong visit to Sagittarius on November 22"
    trio = "From November 14 to 17, Jupiter and Mars will connect"
    jobs = "from the 9th until the 20th do not change jobs"
    mars = "25th of November until February Mars goes into your seventh house"

    def window(**fields):
        [event], dropped = verify(extracted_event(**fields), document=doc(text))
        assert dropped == []
        return event.date, event.end_date, event.active_from, event.active_until

    # As asked for: the exact day, and the window in its own fields.
    assert window(
        date="2026-11-09", quote=moon, activeFrom="2026-11-06", activeUntil="2026-11-12"
    ) == ("2026-11-09", None, "2026-11-06", "2026-11-12")
    assert window(date="2026-11-09", quote=moon) == ("2026-11-09", None, None, None)
    # A side is kept only when the quote names that day or counts days before (after) the event:
    # models fill in the end of the month by habit. A vague "monthlong" is not enough.
    assert window(
        date="2026-11-22", quote=sun, activeFrom="2026-11-20", activeUntil="2026-11-30"
    ) == ("2026-11-22", None, None, None)
    plain = "Jupiter and Mars will connect"
    assert window(
        date="2026-11-14", quote=f"From November 14 to 17, {plain}", activeUntil="2026-11-30"
    ) == ("2026-11-14", None, None, None)
    assert window(
        date="2026-11-14", quote=f"From November 14 to 17, {plain}", activeUntil="2026-11-17"
    ) == ("2026-11-14", None, None, "2026-11-17")
    # A window is cut to the month; a side that is not around the date, or no date, is left out.
    assert window(
        date="2026-11-09", quote=moon, activeFrom="2026-10-30", activeUntil="2026-12-21"
    ) == ("2026-11-09", None, "2026-11-01", "2026-11-30")
    assert window(
        date="2026-11-09", quote=moon, activeFrom="2026-11-10", activeUntil="2026-11-09"
    ) == ("2026-11-09", None, None, None)
    assert window(date="2026-11-09", quote=moon, activeFrom="soon", activeUntil="2026-11-31") == (
        "2026-11-09",
        None,
        None,
        None,
    )

    # A sky event that came with an end date all the same: the quote names its first day only, so
    # the end date was the window.
    assert window(date="2026-11-09", endDate="2026-11-12", quote=moon, aspect="newMoon") == (
        "2026-11-09",
        None,
        None,
        "2026-11-12",
    )
    # ... and still one day, even where the quote does not back the window.
    assert window(date="2026-11-22", endDate="2026-11-30", quote=sun, aspect="ingress") == (
        "2026-11-22",
        None,
        None,
        None,
    )
    assert window(date="2026-11-25", endDate="2027-02-01", quote=mars, aspect="ingress") == (
        "2026-11-25",
        None,
        None,
        None,
    )
    assert window(
        date="2026-11-09",
        endDate="2026-11-12",
        quote=moon,
        aspect="newMoon",
        activeFrom="2026-11-06",
        activeUntil="2026-11-11",
    ) == ("2026-11-09", None, "2026-11-06", "2026-11-11")
    # A quote that names both days describes a period, with or without an aspect. A period has
    # no window.
    assert window(date="2026-11-14", endDate="2026-11-17", quote=trio, aspect="conjunction") == (
        "2026-11-14",
        "2026-11-17",
        None,
        None,
    )
    assert window(date="2026-11-09", endDate="2026-11-20", quote=jobs, activeFrom="2026-11-08") == (
        "2026-11-09",
        "2026-11-20",
        None,
        None,
    )

    # The same sky event has the same id whichever way the window arrived.
    as_window, _ = verify(
        extracted_event(date="2026-11-09", quote=moon, activeUntil="2026-11-12"),
        document=doc(text),
    )
    as_end_date, _ = verify(
        extracted_event(date="2026-11-09", endDate="2026-11-12", quote=moon, aspect="newMoon"),
        document=doc(text),
    )
    assert as_window[0].id == as_end_date[0].id


def test_a_window_that_lands_on_another_event_about_the_same_matter_is_two_events():
    text = (
        "Venus in Libra aligns with your ruling planet Jupiter on the 4th & 28th. "
        "9th of november active 3 days before 3 days after we have a new moon. "
        "On the 12th the sun squares mars."
    )
    twice = "Venus in Libra aligns with your ruling planet Jupiter on the 4th & 28th"
    moon = "9th of November active 3 days before 3 days after we have a new moon"
    events, dropped = verify(
        extracted_event(date="2026-11-04", quote=twice, activeUntil="2026-11-28"),
        extracted_event(date="2026-11-28", quote=twice, activeFrom="2026-11-04"),
        # Another matter on the day a real window ends: the window stands.
        extracted_event(
            date="2026-11-09",
            quote=moon,
            planets=["Moon"],
            activeFrom="2026-11-06",
            activeUntil="2026-11-12",
        ),
        extracted_event(
            date="2026-11-12", quote="On the 12th the sun squares mars", planets=["Sun", "Mars"]
        ),
        document=doc(text),
    )
    assert dropped == []
    assert [(e.date, e.active_from, e.active_until) for e in events] == [
        ("2026-11-04", None, None),
        ("2026-11-28", None, None),
        ("2026-11-09", "2026-11-06", "2026-11-12"),
        ("2026-11-12", None, None),
    ]


def test_transcript_quotes_are_checked_like_any_other():
    events, dropped = verify(
        extracted_event(
            date="2026-11-13", quote="On the 13th of November Mercury and Venus turn direct"
        ),
        extracted_event(date="2026-11-22", quote="around the twenty second the sun moves on"),
        extracted_event(date="2026-11-09", quote="on november nine there is a new moon"),
        extracted_event(
            date="2026-11-09", endDate="2026-11-20", quote="from the 9th until the 20th"
        ),
        extracted_event(date="2026-11-01", quote="you get one of those windows"),
        document=doc(TRANSCRIPT, "https://www.youtube.com/watch?v=x&t=180s"),
    )
    assert [e.date for e in events] == ["2026-11-13", "2026-11-22", "2026-11-09", "2026-11-09"]
    assert dropped == ["the quote does not name the day"]


def test_ids_come_from_the_source_the_dates_and_the_quote_not_from_the_wording():
    quote = "Scorpio new moon on November 9"
    base = extracted_event(date="2026-11-09", quote=quote)

    def event_id(event=base, document=None, month=NOVEMBER):
        [verified], _ = verify(event, document=document, month=month)
        return verified.id

    first = event_id()
    reworded = {
        **base,
        "title": "Other",
        "advice": "Other",
        "tone": "caution",
        "lifeAreas": ["love"],
    }
    assert event_id(reworded) == first
    assert event_id({**base, "quote": "scorpio  NEW MOON on november 9!"}) == first
    assert event_id({**base, "quote": "the Scorpio new moon on November 9"}) != first
    assert event_id({**base, "endDate": "2026-11-12"}) != first
    assert event_id(document=doc(url="https://other.example/nov")) != first
    december = doc(PAGE.replace("November", "December"))
    in_december = {**base, "date": "2026-12-09", "quote": quote.replace("November", "December")}
    assert event_id(in_december, december, parse_month_range("December 2026")) != first


def test_optional_details_outside_the_known_values_are_left_out_not_fatal():
    event = ExtractedEvent.model_validate(
        extracted_event(
            planets=["mercury", "Venus", "Vulcan", "Mercury", 7],
            aspect="wobble",
            house=13,
            inSign="Ophiuchus",
            lifeAreas=["career", "lottery", "career", "love"],
        )
    )
    assert event.planets == ["Mercury", "Venus"]
    assert (event.aspect, event.house, event.in_sign) == (None, None, None)
    assert event.life_areas == ["career", "love"]

    kept = ExtractedEvent.model_validate(
        extracted_event(planets=[], aspect="newMoon", house=8, inSign="Scorpio")
    )
    assert (kept.planets, kept.aspect, kept.house, kept.in_sign) == (None, "newMoon", 8, "Scorpio")
    assert ExtractedEvent.model_validate(extracted_event(house="8")).house is None


def test_caption_noise_is_stripped_before_quote_verification():
    cues = [
        (0.0, ">> [Music] On the 13th of November [snorts]"),
        (4.0, "[laughter] Mercury and Venus [gasps] turn direct [Applause]"),
    ]
    cleaned = slice_transcript(cues, 0, 10)
    assert cleaned == "On the 13th of November Mercury and Venus turn direct"
    events, dropped = verify(
        extracted_event(
            date="2026-11-13", quote="On the 13th of November Mercury and Venus turn direct"
        ),
        document=doc(cleaned),
    )
    assert len(events) == 1 and dropped == []


def test_quote_tolerance_handles_five_word_stutter_and_rejects_fabrications():
    stutter_doc = (
        "my dear scorpios on the 13th of november you know like i mean "
        "mercury and venus turn direct in your sign"
    )
    quote = "on the 13th of november mercury and venus turn direct"
    pos = quote_in_document(quote, stutter_doc)
    assert pos == stutter_doc.index("on the 13th")

    # 6 skipped document tokens exceeds the budget.
    too_long_stutter = (
        "my dear scorpios on the 13th of november you know like i mean well "
        "mercury and venus turn direct"
    )
    assert quote_in_document(quote, too_long_stutter) is None

    # One-directional: extra/fabricated words in the quote never match.
    assert (
        quote_in_document("on the 13th of november mars and venus turn direct", stutter_doc) is None
    )
    assert (
        quote_in_document("on the 14th of november mercury and venus turn direct", stutter_doc)
        is None
    )
    # Short quote cannot bridge unrelated sentences with a wrong date.
    two_events = "new moon on November 9. Mercury turns direct November 13."
    assert quote_in_document("new moon on November 13", two_events) is None


def test_day_lookbehind_accepts_day_immediately_before_quote():
    content = (
        "Heading: November 9 brings a Scorpio new moon. "
        "Fresh starts in career and creative work open up now."
    )
    events, dropped = verify(
        extracted_event(
            date="2026-11-09", quote="Fresh starts in career and creative work open up now."
        ),
        document=doc(content),
    )
    assert len(events) == 1 and dropped == []

    # Too far back (>10 words before the quote): dropped.
    far_content = (
        "November 9 is notable because "
        + " ".join(["filler"] * 12)
        + " Fresh starts in career and creative work open up now."
    )
    events, dropped = verify(
        extracted_event(
            date="2026-11-09", quote="Fresh starts in career and creative work open up now."
        ),
        document=doc(far_content),
    )
    assert events == [] and dropped == ["the quote does not name the day"]

    # When the quote itself names a day, lookbehind does not override a wrong date.
    events, dropped = verify(
        extracted_event(
            date="2026-11-09",
            quote="On November 13 fresh starts in career open up now.",
        ),
        document=doc("November 9 note: On November 13 fresh starts in career open up now."),
    )
    assert events == [] and dropped == ["the quote does not name the day"]


def test_planets_fallback_for_lunations_and_logging_on_dropped_planets(caplog):
    text = "New moon in Scorpio on November 9. Full moon in Gemini on November 24. Trine on November 15."
    events, dropped = verify(
        extracted_event(
            date="2026-11-09",
            quote="New moon in Scorpio on November 9",
            aspect="newMoon",
            planets=[],
        ),
        extracted_event(
            date="2026-11-24",
            quote="Full moon in Gemini on November 24",
            aspect="fullMoon",
        ),
        extracted_event(
            date="2026-11-15",
            quote="Trine on November 15",
            aspect="trine",
            planets=[],
        ),
        document=doc(text),
    )
    assert dropped == []
    by_date = {e.date: e.event.planets for e in events}
    assert by_date == {
        "2026-11-09": ["Sun", "Moon"],
        "2026-11-24": ["Sun", "Moon"],
        "2026-11-15": None,
    }

    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        ev = ExtractedEvent.model_validate(extracted_event(planets=["Vulcan"]))
    assert ev.planets is None
    assert "Vulcan" in caplog.text


def test_extracted_event_new_fields_defaults_validation_and_cache_version(tmp_path, monkeypatch):
    default_ev = ExtractedEvent.model_validate(extracted_event())
    assert default_ev.emphasis == "normal"
    assert default_ev.kind == "spike"
    assert default_ev.do is None
    assert default_ev.avoid is None
    assert default_ev.angles == []

    rich = ExtractedEvent.model_validate(
        extracted_event(
            emphasis="major",
            kind="background",
            do="  Review contracts carefully  ",
            avoid="  Impulse purchases  ",
            angles=[
                {"audience": "parents", "note": "Check school schedules", "area": "family"},
                {"audience": "business", "note": "Delay signing"},
                {"audience": "freelancers", "note": "Not in fixed vocabulary"},
            ],
        )
    )
    assert (rich.emphasis, rich.kind) == ("major", "background")
    assert rich.do == "Review contracts carefully"
    assert rich.avoid == "Impulse purchases"
    assert [(a.audience, a.note, a.area) for a in rich.angles] == [
        ("parents", "Check school schedules", "family"),
        ("business", "Delay signing", None),
    ]

    # Free-text audience is rejected by EventAngle.
    with pytest.raises(ValidationError):
        EventAngle.model_validate({"audience": "freelancers", "note": "x"})

    # Unknown emphasis/kind fall back to defaults.
    fallback = ExtractedEvent.model_validate(extracted_event(emphasis="huge", kind="wave"))
    assert (fallback.emphasis, fallback.kind) == ("normal", "spike")

    # Cache path includes EXTRACTION_CACHE_VERSION so bumping it busts the cache.
    deps = make_deps(Upstream())
    deps.data_dir = tmp_path
    cfg = AgentConfig(
        nebius_api_key="k",
        nebius_base_url="https://nebius.example/v1",
        nebius_model="m",
        tavily_api_key="t",
    )
    payload = {
        "month": {},
        "sign": "Scorpio",
        "document": {"source": "s", "title": "t", "content": "c"},
    }
    p1 = _cache_path(deps, cfg, payload)
    monkeypatch.setattr("app.extract.EXTRACTION_CACHE_VERSION", EXTRACTION_CACHE_VERSION + 1)
    p2 = _cache_path(deps, cfg, payload)
    assert p1 != p2
    assert p1.parent == tmp_path / "cache" / "extractions"
