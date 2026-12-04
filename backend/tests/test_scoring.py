from app.extract import verify_answer
from app.forecast import assemble_forecast, rank_events
from app.models import ActiveWindow, ForecastEvent
from app.priorities import build_priorities
from app.scoring import score_month_days
from app.validation import parse_month_range

from .helpers import extracted_event

NOVEMBER = parse_month_range("November 2026")
A, B, C = "https://a.example/nov", "https://b.example/nov", "https://c.example/nov"


def _forecast_event(
    event_id: str = "a1b2c3d4e5f6",
    date: str = "2026-11-09",
    *,
    end_date: str | None = None,
    event_type: str = "goodTime",
    source_urls: list[str] | None = None,
    aspect: str | None = None,
    emphasis: str = "normal",
    kind: str = "spike",
    active_windows: list[ActiveWindow] | None = None,
    in_focus: bool = False,
    house: int | None = None,
    personal_note: str | None = None,
) -> ForecastEvent:
    return ForecastEvent(
        id=event_id,
        date=date,
        end_date=end_date,
        title="Event title",
        type=event_type,
        life_areas=["career"],
        summary="Event summary.",
        source_urls=source_urls or [A],
        aspect=aspect,
        emphasis=emphasis,
        kind=kind,
        active_windows=active_windows,
        in_focus=in_focus,
        house=house,
        personal_note=personal_note,
    )


def _by_date(days):
    return {day.date: day for day in days}


def test_empty_events_produce_empty_or_clear_month():
    assert score_month_days([]) == []
    days = score_month_days([], NOVEMBER)
    assert len(days) == 30
    assert all(
        day.intensity == 0 and day.weather == "clear" and day.event_ids == [] for day in days
    )


def test_weather_states_cover_clear_favorable_caution_and_mixed():
    events = [
        _forecast_event("111111111111", "2026-11-03", event_type="keyDate"),
        _forecast_event("222222222222", "2026-11-05", event_type="goodTime"),
        _forecast_event("333333333333", "2026-11-07", event_type="caution"),
        _forecast_event("444444444444", "2026-11-09", event_type="goodTime"),
        _forecast_event("555555555555", "2026-11-09", event_type="caution", source_urls=[B]),
    ]
    by_day = _by_date(score_month_days(events, NOVEMBER))
    assert (by_day["2026-11-01"].intensity, by_day["2026-11-01"].weather) == (0, "clear")
    assert by_day["2026-11-03"].weather == "clear" and by_day["2026-11-03"].intensity >= 1
    assert by_day["2026-11-05"].weather == "favorable"
    assert by_day["2026-11-07"].weather == "caution"
    assert by_day["2026-11-09"].weather == "mixed"
    assert by_day["2026-11-09"].event_ids == ["444444444444", "555555555555"]


def test_source_consensus_increases_intensity_for_both_verified_and_forecast_events():
    single = _by_date(score_month_days([_forecast_event(aspect="newMoon", source_urls=[A])]))
    consensus = _by_date(
        score_month_days([_forecast_event(aspect="newMoon", source_urls=[A, B, C])])
    )
    assert consensus["2026-11-09"].intensity > single["2026-11-09"].intensity

    # Separate VerifiedEvents from two sources on the same day also trigger consensus.
    text = "New moon in Scorpio on November 9 brings change."
    doc_a = {"url": A, "source": "a.example", "title": "t", "content": text}
    doc_b = {"url": B, "source": "b.example", "title": "t", "content": text}
    raw = extracted_event(
        date="2026-11-09", quote="New moon in Scorpio on November 9", aspect="newMoon"
    )
    v_a, _ = verify_answer([raw], doc_a, NOVEMBER)
    v_b, _ = verify_answer([raw], doc_b, NOVEMBER)
    one_src = _by_date(score_month_days(v_a, NOVEMBER))
    two_src = _by_date(score_month_days(v_a + v_b, NOVEMBER))
    assert two_src["2026-11-09"].intensity > one_src["2026-11-09"].intensity


def test_aspect_emphasis_kind_and_window_overlap_affect_intensity():
    plain = _by_date(score_month_days([_forecast_event(aspect=None)]))
    lunation = _by_date(score_month_days([_forecast_event(aspect="newMoon")]))
    eclipse = _by_date(score_month_days([_forecast_event(aspect="solarEclipse")]))
    major = _by_date(score_month_days([_forecast_event(aspect="newMoon", emphasis="major")]))
    background = _by_date(
        score_month_days(
            [
                _forecast_event(
                    date="2026-11-01",
                    end_date="2026-11-30",
                    kind="background",
                    source_urls=[A, B],
                )
            ]
        )
    )
    assert plain["2026-11-09"].intensity < lunation["2026-11-09"].intensity
    assert lunation["2026-11-09"].intensity <= eclipse["2026-11-09"].intensity
    assert major["2026-11-09"].intensity > lunation["2026-11-09"].intensity
    assert background["2026-11-09"].intensity == 1

    # Active-window overlap scores neighbouring days lower than the exact day.
    windowed = _by_date(
        score_month_days(
            [
                _forecast_event(
                    date="2026-11-09",
                    aspect="newMoon",
                    event_type="caution",
                    active_windows=[
                        ActiveWindow(source_url=A, start="2026-11-07", end="2026-11-11")
                    ],
                )
            ]
        )
    )
    assert windowed["2026-11-06"].intensity == 0
    assert 0 < windowed["2026-11-08"].intensity < windowed["2026-11-09"].intensity
    assert windowed["2026-11-08"].weather == "caution"
    assert windowed["2026-11-10"].weather == "caution"
    assert windowed["2026-11-12"].intensity == 0


def test_intensity_is_capped_at_five_and_ignores_personalization():
    heavy = [
        _forecast_event(
            f"00000000000{i}",
            "2026-11-09",
            aspect="solarEclipse",
            emphasis="major",
            source_urls=[A, B, C],
        )
        for i in range(4)
    ]
    assert _by_date(score_month_days(heavy))["2026-11-09"].intensity == 5

    base = _forecast_event("111111111111", "2026-11-09", aspect="trine")
    personalized = _forecast_event(
        "111111111111",
        "2026-11-09",
        aspect="trine",
        in_focus=True,
        house=10,
        personal_note="Big career day for you.",
    )
    assert score_month_days([base], NOVEMBER) == score_month_days([personalized], NOVEMBER)


def test_assemble_forecast_wires_scored_days():
    text = "New moon in Scorpio on November 9."
    doc = {"url": A, "source": "a.example", "title": "t", "content": text}
    verified, dropped = verify_answer(
        [
            extracted_event(
                date="2026-11-09",
                quote="New moon in Scorpio on November 9",
                aspect="newMoon",
                emphasis="major",
            )
        ],
        doc,
        NOVEMBER,
    )
    assert dropped == []
    ranked = rank_events(verified, build_priorities([], {}), "Scorpio")
    errors, forecast = assemble_forecast({"theme": "Quiet month.", "groups": []}, ranked)
    assert errors == [] and forecast is not None
    assert len(forecast.days) == 30
    by_day = _by_date(forecast.days)
    assert by_day["2026-11-09"].intensity >= 3
    assert by_day["2026-11-09"].weather == "favorable"
    assert by_day["2026-11-01"].intensity == 0
