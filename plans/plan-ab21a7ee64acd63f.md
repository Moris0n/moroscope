# Moroscope Refactoring Plan: Personal Astrological Weather Forecast

Phased refactoring plan to transform Moroscope from an audit-heavy POC into a privacy-first, calendar-driven "personal weather forecast" for astrology with deterministic daily impact scoring and a widget-ready API.

## 1. Codebase Audit: Keep, Redesign, Delete

### What Should Stay (And Why)
- **Two-Step Verified LLM Pipeline (`backend/app/extract.py`, `backend/app/prompts.py`, `backend/app/llm.py`)**:
  - *Why keep*: The separation between the user-blind **Extractor** (cached per document/sign/month) and deterministic **quote + day verification** (`quote_in_document`, `days_named`, `verify_event`) is the strongest engineering asset in the repo. It guarantees zero hallucinated dates and keeps LLM costs O(1) per source document per sign/month.
- **Direct Source Readers & SSRF-Safe Fetching (`backend/app/webpages.py`, `backend/app/youtube.py`, `backend/app/sources.py`)**:
  - *Why keep*: Fail-closed HTML parsers for the 5 curated sources, YouTube RSS/chapter extraction, and public-IP redirect validation work reliably and are covered by offline fixture tests and `scripts/check_sources.py`.
- **Astronomical Ephemeris & Offline Geocoder (`backend/app/chart.py`, `backend/app/places.py`)**:
  - *Why keep*: Skyfield + JPL DE421 (`POST /api/chart`) and the 34k-city GeoNames search (`GET /api/places`) accurately compute Sun, Moon, Rising, and day-boundary uncertainty without external API dependencies.
- **Single-Source Schema & Type Generation (`backend/app/models.py`, `backend/scripts/export_schema.py`, `npm run gen:types`)**:
  - *Why keep*: Generating `src/types/api.generated.ts` from Pydantic v2 models with strict validation (`extra="ignore"`, `strict=True`, privacy-safe `error_messages`) prevents frontend/backend drift.
- **Deterministic `.ics` Generation (`backend/app/ics.py`)**:
  - *Why keep*: Clean RFC 5545 calendar builder with stable UIDs.

### What Should Be Redesigned (And Why a Rewrite Is Worth It)
- **Ranking & House-to-Life-Area Mapping (`backend/app/priorities.py`, `backend/app/forecast.py`)**:
  - *Problem in POC*:
    1. `with_house_areas` unconditionally appends *all* life areas of a computed whole-sign house (e.g., House 5 always adds both `love` and `creativity`; House 8 adds both `money` and `rest`), and `inFocus` marks 20 out of 21 events as `True` when a user picks 3 priorities (noted in `project.md` line 200).
    2. If a user states `kids: ["none"]` or `relationship: "married"`, the current code only appends `"Also stated: no children"` to the narrative string while still allowing generic 5th-house parenting or single-dating interpretations to leak through.
    3. Merged events take the ID of the first-ranked member (`members[0].id`), causing event IDs to mutate when focus areas change.
  - *Why rewrite*: Replacing binary `inFocus` + naive house expansion with **Context-Aware House Reframing** and a **Deterministic Impact Scoring Engine** solves the "everything is in focus" noise, prevents irrelevant life-context framing in code before the Synthesizer runs, and produces stable canonical IDs and daily weather digests.
- **Synthesizer Output & Assembly (`backend/app/forecast.py`, `backend/app/prompts.py`)**:
  - *Problem in POC*: The Synthesizer only groups events and writes a month `theme` plus per-event `summary`/`personalNote`. There is no daily aggregation, no daily headline/action recommendation for high-impact days, and no structured day-by-day digest.
  - *Why rewrite*: Extending assembly to build a `DailyDigest` array (with deterministic weather state, 0–5 intensity, life-area scores, and Synthesizer-worded daily headlines/actions for active days, while quiet days deterministically render as `clear`) directly powers both the Calendar UI and the `GET /api/daily` widget endpoint without extra LLM calls.
- **Onboarding & Personal Data Architecture (`src/components/Onboarding.tsx`, `src/components/NatalProfilePanel.tsx`, `backend/app/pipeline.py`)**:
  - *Problem in POC*:
    1. Personal onboarding blocks the user behind a 3-step modal wizard (`birth` → `life` → `focus`) before they ever see the app.
    2. `save_profile_snapshot` writes `name`, `birthDate`, `birthTime`, and `birthLocation` to `data/profiles/<uuid>.json` on the server (flagged in `project.md` line 219 as a privacy issue), while generated forecasts live *only* in `localStorage` (making future iOS/Watch widgets impossible without re-running the LLM pipeline).
  - *Why rewrite*: Moving to **1-Step Instant Onboarding** + **Progressive Profiling** gets users to the calendar in seconds. Splitting storage into **Device-Only PIIVault** (name, raw birth date/time/coords) and **Server SQLite Sync Store** (keyed by an anonymous `syncToken`, storing only derived signs, sanitized life-context rules, and generated monthly/daily digests) fixes the server PII leak *and* unlocks instant `GET /api/daily` widget reads.
- **Main Dashboard UI (`src/App.tsx`, `src/components/ProfileSummary.tsx`, `src/components/ForecastResults.tsx`, `src/components/TransitHeatmapMatrix.tsx`)**:
  - *Problem in POC*: The Dashboard stacks a heavy `ProfileSummary` control panel (with timezone dropdowns and chart priority toggles), a long chronological audit list of 20+ raw events with source-drop diagnostics, and a 900px-wide horizontal-scroll matrix. There is no "Today" view and no standard monthly calendar grid.
  - *Why rewrite*: A **Calendar-First Digest UI** (`TodayForecastCard` + interactive `MonthCalendarGrid` + slide-over `DayDetailSheet`) matches the "personal weather forecast" mental model and works naturally on mobile viewports.

### What Should Be Deleted (And Why)
- **`src/components/EnergyWaveChart.tsx` (424 lines) & `src/components/ActivityScheduler.tsx` (461+ lines)**:
  - *Why delete*: Dead code from the original AI Studio prototype; not rendered anywhere and driven by hardcoded sine-wave math.
- **Synthetic generator code in `src/utils/astrologyEngine.ts` (`generateWeeklyForecasts`, `DEFAULT_SOURCES`, `CATEGORY_METADATA`, `ENERGY_DIMENSIONS_METADATA`, `PLANETARY_HOURS_RULERS`, `ASPECT_DESCRIPTIONS` — ~500 lines) & synthetic types in `src/types/astrology.ts` (`ActivityCategory`, `EnergyDimension`, `HoroscopeSource`, `ScheduledActivity`, `HourlyEnergySlot`, `DailyEnergyForecast`)**:
  - *Why delete*: Only used by the dead chart components; pollutes the type system with a second conflicting taxonomy.Keep only `ZODIAC_SIGNS`, `ZODIAC_METADATA`, and `getEffectiveChartSign`.
- **`backendUrl` UI override in `src/components/NatalProfilePanel.tsx` and `profile.backendUrl`**:
  - *Why delete*: As noted in `project.md` line 218, `HostGuardMiddleware` enforces same-origin (`Origin` host must match `Host`), so cross-origin `backendUrl` overrides always fail with 403 in a browser.
- **`data/profiles/<uuid>.json` flat-file profile writer (`_write_profile_snapshot` in `backend/app/pipeline.py` and `POST /api/profiles`)**:
  - *Why delete*: Stores raw birth PII on disk and cannot query forecast digests by date for widgets. Replace with the clean SQLite persistence module (`backend/app/store.py`).
- **Legacy `celestialpulse_*` storage fallback (`src/utils/storage.ts`) & `LEGACY_PRIORITY_AREAS` (`src/utils/forecastShared.ts`)**:
  - *Why delete*: POC migration shims from the pre-rename prototype that are no longer needed once versioned `v2` storage and export/import are introduced.

---

## 2. Core Architecture & Design

### 2.1 Onboarding & Personal Data Management

#### Low-Friction 1-Step Onboarding + Progressive Profiling
1. **First Screen (Single Step, <10 seconds)**:
   - User either taps their **Zodiac Sign** (12-sign grid) *or* enters their **Birth Date** (which immediately resolves their Sun & Moon sign via `/api/chart` and highlights their sign).
   - One primary CTA: **"See My Forecast"** → lands directly on the Calendar + Today's Forecast view.
2. **Progressive Inline Upgrades (Non-blocking banners/drawers on the Dashboard & Profile tab)**:
   - **Upgrade 1 — "Unlock Rising Sign accuracy"**: Inline prompt to add birth time & city (`POST /api/chart` runs on the server, returns `{sun, moon, rising}`, and discards the birth input immediately).
   - **Upgrade 2 — "Tailor to your life right now"**: Quick-select chips for Focus Areas (up to 3) and Life Context (work, relationship, kids stage, upcoming dates).

#### Strict Privacy Boundaries & Data Management
| Data Category | Examples | Stored in Browser (`localStorage`) | Stored on Server (SQLite) | Sent to Nebius LLM | Sent to Tavily Search |
|---|---|---|---|---|---|
| **Identity & Birth PII** | `name`, `birthDate`, `birthTime`, `birthPlace` (`lat`, `lon`, `label`) | Yes (`moroscope_pii_vault_v2`) | **Never** (used transiently in memory by `POST /api/chart` only) | **Never** | **Never** |
| **Chart & Sync Profile** | `syncToken`, `sunSign`, `moonSign`, `risingSign`, `readingSign`, `operatingTimezone`, `focusAreas` | Yes | Yes (`profiles` table) | Only `readingSign` & `focusAreas` | Only `readingSign`, `month`, `focusAreas` |
| **Life Context** | `relationship`, `work`, `kids`, `moneyFocus`, `healthFocus`, `goals`, `upcomingEvents` | Yes | Optional (user toggle: device-only vs. synced for mobile regeneration; default device-only) | Yes (as structured reframing rules + templated narrative in Synthesizer only) | **Never** |
| **Scored Monthly & Daily Digests** | `DailyDigest[]`, `ForecastEvent[]`, scores, headlines, `.ics` | Yes (`moroscope_forecasts_v2`) | Yes (`forecasts` table, keyed by `syncToken` + `month`, TTL/deletable) | Output of Synthesizer | **Never** |

- **Transparent Data Controls (Privacy & Data Drawer in Profile Tab)**:
  - Visual privacy table showing exactly what lives on-device vs. server vs. AI.
  - **Export My Data (`.json`)**: Single-click download of `{ profile, piiVault, sourceSettings, forecasts }`.
  - **Import Data (`.json`)**: Restore profile and forecast history on a new browser/device.
  - **One-Click Erase**:
    - *"Clear Personal Context"* (downgrades to general sign mode, strips personal notes).
    - *"Delete Server Sync Data & Local Vault"* (`DELETE /api/sync/{syncToken}` wipes SQLite rows + clears `localStorage`).

---

### 2.2 Deterministic Impact Scoring Pipeline (`backend/app/scoring.py`)

Every day $d$ in the target month and every `LifeArea` $a \in \text{LIFE\_AREAS}$ is scored **deterministically in Python** from verified extracted events—never invented by the LLM.

#### Step 1: Event-Day PresenceWeight $w(e, d)$
For a merged `ForecastEvent` $e$ built from verified source extractions $M_e$:
- **Exact Hit ($w = 1.0$)**: $d = e.\text{date}$ (for a sky event) or $d \in [e.\text{date}, e.\text{endDate}]$ for a short period ($\le 5$ days).
- **Extended Period Hit ($w = 0.6$)**: $d \in [e.\text{date}, e.\text{endDate}]$ for a period $> 5$ days (e.g., a retrograde spanning 20 days contributes background pressure rather than peaking every single day).
- **Active Window Overlap ($w = 0.45$)**: $d \neq e.\text{date}$, but $d \in [w_s.\text{start}, w_s.\text{end}]$ for at least one source's verified `ActiveWindow` $w_s$ on event $e$.

#### Step 2: Verifiable Event Signal $S(e)$
$$S(e) = B(\text{type}, \text{aspect}) \times C(|M_e|) \times P(e, \text{priorities})$$
1. **Base Event Weight $B(\text{type}, \text{aspect})$**:
   - `solarEclipse` / `lunarEclipse`: $1.8$
   - `newMoon` / `fullMoon` / `retrograde` / `direct`: $1.4$
   - `goodTime` / `caution` with planetary aspect (`conjunction`, `square`, `opposition`, `trine`, `sextile`, `ingress`): $1.2$
   - Plain `goodTime` / `caution` / `keyDate`: $1.0$
2. **Source Consensus Multiplier $C(k)$** (where $k = |\text{distinct sources in } M_e|$):
   - $k = 1 \implies 1.0$
   - $k = 2 \implies 1.35$
   - $k \ge 3 \implies 1.65$ (strong multi-astrologer consensus)
3. **User Priority & Context Multiplier $P(e, \text{priorities})$**:
   - Touches user's #1 `focusArea` or a `LifeContext.upcomingEvents` date ($\pm 1$ day): $1.35$
   - Touches user's #2–#3 `focusArea`: $1.20$
   - Touches a life-context derived area: $1.10$
   - Otherwise: $1.0$

#### Step 3: Per-Life-Area Daily Score & Weather State
For day $d$ and life area $a$, let $E_{d,a} = \{ e \mid a \in e.\text{lifeAreas} \text{ and } w(e,d) > 0 \}$:
- Raw area score: $R(d, a) = \sum_{e \in E_{d,a}} w(e, d) \cdot S(e)$
- Mapped to discrete **Intensity `0..5`**:
  - $R = 0 \implies 0$ (`clear`)
  - $0 < R < 0.8 \implies 1$ (light / active window)
  - $0.8 \le R < 1.3 \implies 2$ (moderate)
  - $1.3 \le R < 2.0 \implies 3$ (notable)
  - $2.0 \le R < 2.8 \implies 4$ (high impact / multi-source)
  - $R \ge 2.8 \implies 5$ (peak transit / major consensus)
- **Weather State (`WeatherState`)**:
  - `clear`: $E_{d,a} = \emptyset$ (quiet day—rendered as calm/clear skies)
  - `favorable`: all directional events in $E_{d,a}$ are `goodTime` (or `goodTime` + `keyDate` with favourable weight $\ge 2\times$ caution weight)
  - `caution`: all directional events in $E_{d,a}$ are `caution` (or `caution` weight $\ge 2\times$ favourable weight)
  - `mixed`: both `goodTime` and `caution` are active, or `keyDate`-only turning point

#### Step 4: Overall Day Score
- `intensity`: $\max_{a} \text{intensity}(d, a)$ (boosted by $+1$ up to $5$ if $\ge 3$ life areas have intensity $\ge 2$).
- `state`: derived from the dominant directional weights across the user's top impacted areas (`clear` when `intensity == 0`).

---

### 2.3 Context-Aware Personalization (`backend/app/priorities.py`)

Instead of blindly appending all house areas (`HOUSE_AREAS[5] = ("love", "creativity")` and `kids` adding `family` on house 5) and relying only on prompt instructions:

1. **Deterministic House-to-Area Reframing Table (`reframe_house_areas`)**:
   - **5th House**:
     - If `kids` contains `["none"]`: map 5th-house transits strictly to `("creativity", "love")` (if single/dating/lookingForPartner) or `("creativity",)` (if married/inRelationship and not looking for partner); **exclude** `family`/parenting tags unless explicitly about home (`house == 4`).
     - If `kids` has active stages (`trying`, `expecting`, `under5`, `age5to12`, `teens`): include `"family"` on 5th-house events.
   - **7th House**:
     - If `relationship == "single"` and not `lookingForPartner`: map 7th-house transits to `"communication"` / `"community"` (1-on-1 collaborations/contracts) alongside `"love"`.
   - **10th & 6th House**:
     - If `work == "retired"`: reframe 10th-house from job-hunting to `"community"` / `"creativity"` (public role/vocation) and 6th-house to `"health"` (daily routines).
     - If `work == "student"`: add `"learning"` to 10th/6th house academic milestones.
2. **Explicit Exclusion & Framing Directives for the Synthesizer**:
   - `Priorities.narrative()` is upgraded to emit structured `framingRules` passed in `synthesizer_payload`:
     - Example: `"excludeAngles": ["parenting or children (user stated: no children)", "dating apps or finding a new partner (user stated: married)"]`
     - Example: `"reframeRules": ["5th house transits -> creative projects, joy, or romance with spouse"]`
3. **Focused `inFocus` Definition**:
   - Fix the POC bug where 20/21 events are marked `inFocus`: an event is `inFocus = True` **only** if it touches one of the user's top 3 hand-picked `focusAreas`, matches an `upcomingEvents` date ($\pm 1$ day), or has `rank == 0` in derived priorities.
4. **Canonical Merged Event IDs**:
   - Fix the POC bug where merged event IDs change when `focusAreas` change: a merged event's ID is computed deterministically from `sha256(sorted(member.id for member in members))[:12]`, making it invariant to priority ranking order.

---

### 2.4 Calendar-First Digest UI (`src/components/`)

Replace the current audit-heavy dashboard with a clean 3-part layout:

1. **Compact Context Bar (replaces bulky `ProfileSummary`)**:
   - Single sleek header row: `[♏ Scorpio Rising · Personal] [Month Picker: < November 2026 >] [Refresh / Export .ics]`.
   - Progressive profiling pills appear subtly if incomplete (`+ Add birth time for Rising sign`, `+ Add life focus`).
2. **Hero: `TodayForecastCard.tsx`**:
   - Defaults to **Today** (if within the viewed month) or the **Selected Day** from the calendar.
   - Displays:
     - **Weather State Badge & Intensity Meter (0–5)**: e.g., `Favorable · 4/5 Intensity` or `Clear Skies · 0/5` on quiet days.
     - **Daily Headline & Action Recommendation**: e.g., *"Strong window for career pitches and contract clarity"* (or *"Calm astrological weather — steady pace for routine plans"* on clear days).
     - **Top Impacted Life Areas (up to 3)**: Horizontal score pills with `0–5` dot/bar indicators and state color (`emerald` for favorable, `amber` for caution, `violet` for mixed/turning point, `slate` for clear).
     - **Personal Note / Upcoming Plan Callout**: Highlighted if the user has a matching `upcomingEvent` or personal note on that day.
3. **Primary View: `MonthCalendarGrid.tsx` (with View Switcher: `Calendar` | `Life Area Heatmap` | `All Key Dates`)**:
   - Standard 7-column (Mon–Sun) monthly calendar grid.
   - Each day cell shows:
     - Day number + subtle background tint for high-intensity days (`intensity >= 3`).
     - Weather icon/indicator (`✦` key sky event, emerald dot for favorable, amber triangle/dot for caution, empty/clear for quiet days).
     - Up to 2 compact event pills on desktop (or colored life-area dots on mobile).
     - Filter bar above the calendar: `[All Areas]` + the user's `focusAreas` chips to filter the calendar in place.
   - Clicking any day updates the `TodayForecastCard` / opens `DayDetailSheet.tsx` showing the full event cards, sky details (`planets`, `aspect`, `house`), active windows, and clickable source citations.
4. **Diagnostics & Settings Moved Out of Main Flow**:
   - Per-source extraction diagnostics (`events` kept vs `dropped`, evidence mode) move out of the main dashboard and into the **Sources** tab (`SourcesManager.tsx`) and a collapsible `"Source Verification Details"` footer inside the day detail drawer.

---

### 2.5 Storage & User Management (`backend/app/store.py`)

Simplest modular persistence layer using Python's built-in `sqlite3` (`DATA_DIR / "moroscope.db"`, WAL mode enabled):

- **Why SQLite over flat JSON files**:
  - Atomic concurrent reads/writes without temp-file race conditions.
  - Indexing by `(sync_token, target_month)` and querying a single day `YYYY-MM-DD` for `GET /api/daily` in `< 2ms`.
  - Zero external server dependencies (stdlib `sqlite3`), easily swappable via a repository class (`ForecastStore`) if Postgres is ever needed later.
- **Database Schema (`backend/app/store.py`)**:
  1. `sync_profiles`:
     - `sync_token TEXT PRIMARY KEY` (UUIDv4 capability token generated on first sync; stored in browser `localStorage` and passed via `Authorization: Bearer <sync_token>` or `X-Sync-Token`).
     - `mode TEXT NOT NULL` (`'general' | 'personal'`)
     - `sun_sign TEXT NOT NULL`, `moon_sign TEXT NOT NULL`, `rising_sign TEXT`
     - `use_rising_primary INTEGER NOT NULL`
     - `operating_timezone TEXT NOT NULL`
     - `focus_areas_json TEXT NOT NULL`
     - `updated_at TEXT NOT NULL`
     - *(Note: `name`, `birth_date`, `birth_time`, `birth_location` are never stored here.)*
  2. `monthly_forecasts`:
     - `sync_token TEXT NOT NULL`
     - `month_key TEXT NOT NULL` (`'YYYY-MM'`, e.g., `'2026-11'`)
     - `target_month TEXT NOT NULL` (`'November 2026'`)
     - `reading_sign TEXT NOT NULL`
     - `forecast_json TEXT NOT NULL` (serialized `MonthlyForecast` including `days: list[DailyDigest]`)
     - `sources_json TEXT NOT NULL`
     - `evidence_json TEXT NOT NULL`
     - `generated_at TEXT NOT NULL`
     - `PRIMARY KEY (sync_token, month_key)`

---

## 3. Proposed Data Models (`backend/app/models.py` & `GET /api/daily`)

### 3.1 User Profile Models (Privacy-Split)

```python
WeatherState = Literal["clear", "favorable", "caution", "mixed"]
IntensityScore = Annotated[int, Field(ge=0, le=5)]

class SyncProfile(ApiModel):
    """What the server stores and needs for forecasts. Zero raw birth PII."""
    mode: Literal["general", "personal"] = "general"
    sun_sign: ZodiacSign
    moon_sign: ZodiacSign | None = None
    rising_sign: ZodiacSign | None = None
    use_rising_primary: bool = False
    operating_timezone: TimeZone = "UTC"
    target_month: TargetMonth
    focus_areas: FocusAreas = []
    # Sent only during POST /api/horoscope/synthesize; never persisted to SQLite unless user opts in
    life_context: LifeContext | None = None
```
*(For backwards compatibility during transition, `PersonalProfile` and `GeneralProfile` in `models.py` will continue to be accepted by `POST /api/horoscope/synthesize`, but `stored_profile()` strips `name`, `birth_date`, `birth_time`, and `birth_location` so PII never touches disk).*

### 3.2 Scored Daily Digest Models

```python
class AreaImpact(ApiModel):
    """Deterministic daily score for a single life area."""
    area: LifeArea
    intensity: IntensityScore  # 0 (clear) to 5 (peak)
    state: WeatherState        # "clear" | "favorable" | "caution" | "mixed"
    in_focus: bool = False
    event_ids: list[str] = []

class DailyAction(ApiModel):
    """Glanceable recommendation for a specific day."""
    headline: _bounded(120)    # e.g. "Favorable window for career talks; pace financial decisions"
    do: _bounded(160) | None = None     # Concrete "good time to..." action from verified events
    avoid: _bounded(160) | None = None  # Concrete caution from verified events
    personal_callout: _bounded(200) | None = None  # Tied to upcomingEvents or lifeContext

class DailyDigest(ApiModel):
    """One calendar day's complete astrological weather."""
    date: IsoDate
    state: WeatherState
    intensity: IntensityScore
    consensus_sources: int = 0          # Distinct sources backing events active on this day
    headline: str                       # Deterministic calm message on clear days; Synthesizer headline on active days
    action: DailyAction | None = None
    top_areas: list[AreaImpact] = []    # Ranked by (in_focus, intensity), only areas with intensity > 0
    event_ids: list[str] = []           # Exact + active-window events touching this day
    sky_highlights: list[str] = []      # e.g. ["New Moon in Scorpio", "Mercury turns direct"]
```

`MonthlyForecast` gains `days: list[DailyDigest]` (one entry per calendar day of the month, `1..daysInMonth`):
```python
class MonthlyForecast(ApiModel):
    theme: str
    events: list[ForecastEvent]
    days: list[DailyDigest]
    ics_content: str
```

### 3.3 Widget-Ready `GET /api/daily` Contract

- **Endpoint**: `GET /api/daily?date=YYYY-MM-DD&tz=Europe/London`
- **Auth / Identification**:
  - Primary (synced user / iOS widget): `Authorization: Bearer <syncToken>` (or `X-Sync-Token: <syncToken>`). Reads the pre-generated `DailyDigest` from SQLite in `< 2ms` with `Cache-Control: private, max-age=900`.
  - Stateless fallback (no token): `GET /api/daily?sign=Scorpio&date=2026-11-15&focus=career,love` — if cached extractions exist for `Scorpio` + `November 2026`, computes the deterministic `DailyDigest` on the fly without an LLM call; otherwise returns `status: "needs_generation"`.
- **Response Shape (`DailyForecastResponse`)**:

```json
{
  "date": "2026-11-15",
  "timezone": "Europe/London",
  "sign": "Scorpio",
  "signKind": "rising",
  "status": "ready",
  "weather": {
    "state": "favorable",
    "intensity": 4,
    "label": "High Favorable Momentum",
    "consensusSources": 4
  },
  "digest": {
    "headline": "New Moon in Scorpio opens a strong window for career and creative launches.",
    "do": "Pitch new projects or schedule key 1-on-1 talks.",
    "avoid": null,
    "personalCallout": "Matches your focus on Career & Work."
  },
  "topAreas": [
    { "area": "career", "label": "Career & Work", "intensity": 4, "state": "favorable", "inFocus": true },
    { "area": "creativity", "label": "Creativity & Fun", "intensity": 3, "state": "favorable", "inFocus": false }
  ],
  "events": [
    {
      "id": "9f8a7b6c5d4e",
      "title": "New Moon in Scorpio",
      "type": "goodTime",
      "isExactToday": true,
      "skySummary": "Sun, Moon · New Moon · 1st house",
      "summary": "Four sources highlight the November 15 New Moon as a personal reset.",
      "sourceCount": 4
    }
  ],
  "updatedAt": "2026-11-01T09:15:00Z"
}
```

---

## 4. Three-Phase Implementation Plan

### Phase 1: Scoring Engine, Context-Aware Reframing & Calendar-First Browser UI
*Goal: Deliver the complete "personal weather forecast" experience in the browser with deterministic daily scoring, context-aware reframing, 1-step onboarding, and dead-code cleanup.*

1. **Delete Dead Prototype Code**:
   - Delete `src/components/EnergyWaveChart.tsx` and `src/components/ActivityScheduler.tsx`.
   - Strip synthetic wave generators and unused types from `src/utils/astrologyEngine.ts` and `src/types/astrology.ts`.
   - Remove the broken `backendUrl` override input from `src/components/NatalProfilePanel.tsx`.
2. **Context-Aware Personalization (`backend/app/priorities.py`)**:
   - Replace static `with_house_areas` with `reframe_house_areas(life_areas, house, life_context)` so 5th/7th/10th/6th house inferences respect `kids: ["none"]`, `relationship`, and `work`.
   - Emit explicit `excludeAngles` and `reframeRules` in `Priorities` and pass them to the Synthesizer.
   - Tighten `inFocus` to top-3 `focusAreas`, `upcomingEvents` matches, or primary derived priority, and make merged event IDs canonical hashes of sorted member IDs.
3. **Deterministic Impact Scoring & Daily Digests (`backend/app/scoring.py`, `backend/app/forecast.py`, `backend/app/models.py`)**:
   - Add `WeatherState`, `AreaImpact`, `DailyAction`, and `DailyDigest` to `backend/app/models.py`.
   - Implement `score_month_days()` in `backend/app/scoring.py` using verifiable signals (exact hit vs. period vs. active window, source consensus count, aspect weight, priority match).
   - Extend `SYNTHESIZER_PROMPT` and `assemble_forecast()` so active days get concise `do`/`avoid`/headline wording from verified events, while quiet days deterministically render as `state="clear", intensity=0`.
   - Run `npm run gen:types` to update `backend/schema/api.schema.json` and `src/types/api.generated.ts`.
4. **Calendar-First Digest UI & 1-Step Onboarding (`src/components/`)**:
   - Redesign `src/components/Onboarding.tsx` into a 1-screen sign/birth-date start that lands directly on the Dashboard.
   - Create `src/components/TodayForecastCard.tsx` (weather state, 0–5 intensity, headline, `do`/`avoid` actions, top impacted life areas).
   - Create `src/components/MonthCalendarGrid.tsx` and `src/components/DayDetailSheet.tsx` as the primary Dashboard view, with `TransitHeatmapMatrix` available as a secondary view tab.
   - Move source verification counts out of the main dashboard flow into `SourcesManager.tsx` and the day detail drawer.

### Phase 2: Privacy-First Data Management & SQLite Sync Store
*Goal: Eliminate server-side birth PII storage, introduce transparent user data controls (export/import/delete), and persist anonymized profiles + monthly digests in SQLite.*

1. **SQLite Persistence Layer (`backend/app/store.py`)**:
   - Implement `ForecastStore` backed by `DATA_DIR / "moroscope.db"` (`sync_profiles` and `monthly_forecasts` tables).
   - Replace `_write_profile_snapshot` flat-file JSON storage in `backend/app/pipeline.py` so `name`, `birthDate`, `birthTime`, and `birthLocation` are never written to disk on the server.
2. **Sync Token & Data Lifecycle Endpoints (`backend/app/main.py`)**:
   - Return `syncToken` (reusing `profileId` UUID format for backwards compatibility) from `POST /api/profiles` and `POST /api/horoscope/synthesize`.
   - Add `GET /api/forecasts/{month_key}` and `DELETE /api/sync/{sync_token}` (wipes server SQLite profile and stored forecasts).
3. **Client Privacy Vault & Data Controls (`src/utils/storage.ts`, `src/components/NatalProfilePanel.tsx`)**:
   - Separate device-only `PIIVault` (`name`, `birthDate`, `birthTime`, `birthPlace`) from synced profile state.
   - Add a **Privacy & Your Data** section in `NatalProfilePanel.tsx` with:
     - Clear visual breakdown of On-Device vs. Server vs. AI data boundaries.
     - **Export Data (`.json`)** and **Import Data (`.json`)**.
     - **Delete All Data** (calls `DELETE /api/sync/{syncToken}` and clears `localStorage`).

### Phase 3: Widget-Ready `GET /api/daily` Endpoint & Mobile Sync Readiness
*Goal: Expose the lightweight weather-style daily endpoint and hourly/interval readiness for iOS/Apple Watch widgets.*

1. **`GET /api/daily` Endpoint (`backend/app/main.py`, `backend/app/daily.py`)**:
   - Implement `GET /api/daily` supporting both `Bearer <syncToken>` (instant read from `monthly_forecasts` SQLite table) and stateless query params (`?sign=Scorpio&date=YYYY-MM-DD&focus=...` computed from cached source extractions when available).
   - Add HTTP caching headers (`ETag`, `Cache-Control: private, max-age=900`) suitable for iOS WidgetKit `TimelineProvider` polling.
2. **Optional Skyfield Daily Ephemeris Enrichment**:
   - Enrich `GET /api/daily` with exact daily Moon sign and lunar phase computed via existing `ChartCalculator` (`backend/app/chart.py`), giving even quiet `clear` days an astronomical grounding badge (e.g., *"Waxing Gibbous Moon in Taurus · Clear Skies"*).
3. **End-to-End Contract & Performance Tests**:
   - Add `backend/tests/test_scoring.py`, `backend/tests/test_store.py`, and `backend/tests/test_daily_api.py`.
   - Verify `npm run gen:types`, `npm run lint`, `npm test`, `npm run test:api`, and `npm run build`.

---

## 5. Verification Plan
- **Backend tests**: `cd backend && uv run pytest` (existing 231 tests + new unit tests for `scoring.py`, context-aware reframing in `priorities.py`, SQLite `store.py`, and `GET /api/daily`).
- **Backend lint/format**: `cd backend && uv run ruff check . && uv run ruff format --check .`
- **Schema & Type sync**: `npm run gen:types` (verified by schema sync test).
- **Frontend tests & build**: `npm run lint && npm test && npm run build`.
- **Notebook update**: Update `backend/notebooks/forecast_walkthrough.ipynb` to display the new daily impact scores and reframed priorities.
