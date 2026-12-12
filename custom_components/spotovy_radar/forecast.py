"""Odpovědi `GET /api/v1/forecast` (`spotovyradar-forecast/1`) a `GET /api/v1/co2`
(`spotovyradar-co2/1`) a výpočty nad nimi.

Čisté funkce bez Home Assistantu a bez I/O, testuje je repozitář Spotového Radaru
(`tests/unit/test_integrations.py`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from typing import Any, Protocol
from zoneinfo import ZoneInfo

FORMAT = "spotovyradar-forecast/1"
BANDS = ("negative", "cheap", "normal", "expensive")
CHEAP_BANDS = frozenset({"negative", "cheap"})
# Jednotka cen podle trhu účtu: CZ v Kč (OTE), SK v € (OKTE), PL v zł (PSE, od 0.5.0).
# Neznámá → Kč jako ve verzi 0.1.
UNITS = ("CZK/kWh", "EUR/kWh", "PLN/kWh")
CO2_FORMAT = "spotovyradar-co2/1"
# Intenzita CO₂ je z výroby v Česku, nabízí se jen účtům s českým trhem (ceny v Kč).
CO2_UNIT = UNITS[0]

_KEY_RE = re.compile(r"^sr_live_([a-z2-7]{8})_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class Point:
    start: datetime
    end: datetime
    official: bool
    spot: float
    spot_p10: float
    spot_p90: float
    p_negative: float
    band: str
    final: float | None = None
    final_p10: float | None = None
    final_p90: float | None = None

    @property
    def price(self) -> float:
        """Koncová cena, když je v účtu tarif, jinak spot (v jednotce `Forecast.unit`)."""
        return self.spot if self.final is None else self.final

    @property
    def price_p10(self) -> float:
        return self.spot_p10 if self.final_p10 is None else self.final_p10

    @property
    def price_p90(self) -> float:
        return self.spot_p90 if self.final_p90 is None else self.final_p90


@dataclass(frozen=True, slots=True)
class Co2Point:
    start: datetime
    end: datetime
    co2: float  # g CO₂ na kWh, přímé emise z výroby v Česku


@dataclass(frozen=True, slots=True)
class Forecast:
    generated_at: datetime
    issued_at: datetime | None
    official_until: datetime | None
    has_final: bool
    vat_included: bool
    points: tuple[Point, ...]
    unit: str = UNITS[0]
    co2: tuple[Co2Point, ...] = ()


class _Slot(Protocol):
    @property
    def start(self) -> datetime: ...

    @property
    def end(self) -> datetime: ...


def key_prefix(key: str) -> str | None:
    """Veřejný prefix klíče `sr_live_<prefix>_<tajemství>`, nebo None u jiného tvaru."""
    match = _KEY_RE.fullmatch(key)
    return match.group(1) if match else None


def _time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Čas není text")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("Čas bez časové zóny")
    return moment


def _optional_time(value: Any) -> datetime | None:
    return None if value is None else _time(value)


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("Hodnota není číslo")
    return float(value)


def _optional_number(value: Any) -> float | None:
    return None if value is None else _number(value)


def _point(raw: Any) -> Point:
    if not isinstance(raw, dict):
        raise ValueError("Bod není objekt")
    band = raw.get("band")
    return Point(
        start=_time(raw.get("start")),
        end=_time(raw.get("end")),
        official=raw.get("source") == "official",
        spot=_number(raw.get("spot")),
        spot_p10=_number(raw.get("spot_p10")),
        spot_p90=_number(raw.get("spot_p90")),
        p_negative=_number(raw.get("p_negative")),
        band=band if band in BANDS else "normal",
        final=_optional_number(raw.get("final")),
        final_p10=_optional_number(raw.get("final_p10")),
        final_p90=_optional_number(raw.get("final_p90")),
    )


def parse_forecast(body: Any) -> Forecast:
    """Ověří formát odpovědi a převede ji na `Forecast`. Jiný tvar → ValueError."""
    if not isinstance(body, dict) or body.get("format") != FORMAT:
        raise ValueError("Neznámý formát odpovědi")
    points = body.get("points")
    if not isinstance(points, list):
        raise ValueError("Odpověď nemá body")
    return Forecast(
        generated_at=_time(body.get("generated_at")),
        issued_at=_optional_time(body.get("forecast_issued_at")),
        official_until=_optional_time(body.get("official_until")),
        has_final=bool(body.get("has_final")),
        vat_included=bool(body.get("vat_included")),
        points=tuple(sorted((_point(p) for p in points), key=lambda p: p.start)),
        unit=unit if (unit := body.get("unit")) in UNITS else UNITS[0],
    )


def parse_co2(body: Any) -> tuple[Co2Point, ...]:
    """Ověří odpověď `/api/v1/co2` a vrátí body seřazené podle času. Jiný tvar → ValueError."""
    if not isinstance(body, dict) or body.get("format") != CO2_FORMAT:
        raise ValueError("Neznámý formát odpovědi CO₂")
    points = body.get("points")
    if not isinstance(points, list):
        raise ValueError("Odpověď CO₂ nemá body")
    parsed = []
    for raw in points:
        if not isinstance(raw, dict):
            raise ValueError("Bod není objekt")
        parsed.append(
            Co2Point(_time(raw.get("start")), _time(raw.get("end")), _number(raw.get("co2")))
        )
    return tuple(sorted(parsed, key=lambda p: p.start))


def current_point[S: _Slot](points: Iterable[S], now: datetime) -> S | None:
    """Čtvrthodina, která právě běží. Mezi dotazy na API se posouvá podle hodin."""
    return next((p for p in points if p.start <= now < p.end), None)


def upcoming[S: _Slot](points: Iterable[S], now: datetime) -> list[S]:
    """Běžící a budoucí čtvrthodiny."""
    return [p for p in points if p.end > now]


HALF_HOUR = timedelta(minutes=30)
# 48 h po 30 min: výchozí horizont EMHASS a plánovačů nad ním (např. Smart Storage EMS).
HALF_HOUR_STEPS = 96


def half_hour_values(
    points: Sequence[Point], now: datetime, value: Callable[[Point], float]
) -> list[float]:
    """Rolující řada „od teď“: průměr `value` za každou půlhodinu od běžící (krok 0), nejvýš
    `HALF_HOUR_STEPS` hodnot. Končí před první půlhodinou, které chybí čtvrthodina; nic se
    nedomýšlí. Půlhodiny se zarovnávají v UTC, v CZ, SK i PL je to totéž co místní čas."""
    utc = now.astimezone(UTC)
    slot = utc.replace(minute=utc.minute - utc.minute % 30, second=0, microsecond=0)
    by_start = {p.start: p for p in points}
    values: list[float] = []
    for i in range(HALF_HOUR_STEPS):
        first = by_start.get(slot + i * HALF_HOUR)
        second = by_start.get(slot + i * HALF_HOUR + QUARTER)
        if first is None or second is None:
            break
        values.append(round((value(first) + value(second)) / 2, 4))
    return values


def lowest_window[S: _Slot](
    points: Sequence[S],
    now: datetime,
    value: Callable[[S], float],
    *,
    hours: float,
    within: timedelta,
) -> S | None:
    """Začátek souvislého okna o délce `hours` s nejnižším průměrem `value` od běžící
    čtvrthodiny, které skončí nejpozději za `within`. Při shodě vyhrává dřívější."""
    future = upcoming(points, now)
    size = round(hours * 4)
    if size < 1:
        return None
    limit = now + within
    best: tuple[float, S] | None = None
    for i in range(len(future) - size + 1):
        window = future[i : i + size]
        if window[-1].end > limit:
            break
        if any(a.end != b.start for a, b in pairwise(window)):
            continue
        average = sum(value(p) for p in window) / size
        if best is None or average < best[0]:
            best = (average, window[0])
    return None if best is None else best[1]


def cheapest_window(
    points: Sequence[Point], now: datetime, *, hours: float, within: timedelta
) -> Point | None:
    """Nejlevnější okno podle průměru ceny (koncová, jinak spot)."""
    return lowest_window(points, now, lambda p: p.price, hours=hours, within=within)


def cleanest_window(
    points: Sequence[Co2Point], now: datetime, *, hours: float, within: timedelta
) -> Co2Point | None:
    """Okno s nejnižší průměrnou intenzitou CO₂."""
    return lowest_window(points, now, lambda p: p.co2, hours=hours, within=within)


# --- akce pro automatizace (D170): okno do termínu, plán po čtvrthodinách, souhrn dnů --------

MARKET_TZ = ZoneInfo("Europe/Prague")  # obchodní den OTE i OKTE
QUARTER = timedelta(minutes=15)


def window_before(
    points: Sequence[Point],
    now: datetime,
    *,
    hours: float,
    until: datetime,
    after: datetime | None = None,
) -> Point | None:
    """Nejlevnější souvislé okno o délce `hours`, které začne nejdřív v `after` (jinak teď)
    a skončí nejpozději v `until`. None, když se do termínu nevejde."""
    shown = [p for p in points if after is None or p.start >= after]
    return lowest_window(shown, now, lambda p: p.price, hours=hours, within=until - now)


def cheapest_slots(
    points: Sequence[Point],
    now: datetime,
    *,
    count: int,
    until: datetime,
    after: datetime | None = None,
) -> list[Point]:
    """`count` nejlevnějších čtvrthodin od běžící (nebo od `after`) do `until`, seřazené
    podle času. Při shodě ceny vyhrává dřívější. Méně čtvrthodin = vrátí, co se vejde."""
    candidates = [
        p for p in upcoming(points, now) if p.end <= until and (after is None or p.start >= after)
    ]
    chosen = sorted(candidates, key=lambda p: (p.price, p.start))[: max(count, 0)]
    return sorted(chosen, key=lambda p: p.start)


def slots_for(*, hours: float | None = None, kwh: float | None = None, power_kw: float = 0.0,
              efficiency: float = 1.0) -> int:  # fmt: skip
    """Počet čtvrthodin: přímo z hodin, nebo z energie do spotřebiče přes výkon a účinnost
    (energie ze sítě = kWh / účinnost). Zaokrouhluje se nahoru."""
    if hours is not None:
        return math.ceil(hours * 4 - 1e-9)
    if kwh is None or power_kw <= 0 or efficiency <= 0:
        raise ValueError("Zadejte hodiny, nebo kWh s výkonem")
    return math.ceil(kwh / efficiency / (power_kw / 4) - 1e-9)


def merge_slots[S: _Slot](slots: Iterable[S]) -> list[tuple[datetime, datetime]]:
    """Navazující čtvrthodiny spojené do intervalů (začátek, konec)."""
    merged: list[tuple[datetime, datetime]] = []
    for slot in sorted(slots, key=lambda s: s.start):
        if merged and merged[-1][1] == slot.start:
            merged[-1] = (merged[-1][0], slot.end)
        else:
            merged.append((slot.start, slot.end))
    return merged


@dataclass(frozen=True, slots=True)
class DaySummary:
    day: date  # obchodní den (Europe/Prague)
    average: float
    cheapest: Point  # začátek nejlevnějšího okna
    cheapest_price: float
    peak: Point  # začátek nejdražšího okna
    peak_price: float
    forecast: bool  # aspoň část dne je predikce
    complete: bool  # den má všechny čtvrthodiny (dnešek od teď ne)


def day_summaries(points: Sequence[Point], now: datetime, *, hours: float = 3) -> list[DaySummary]:
    """Souhrn každého obchodního dne od dneška: průměr, nejlevnější a nejdražší souvislé
    okno `hours` (jen v budoucnu). Den kratší než okno se vynechá."""
    size = math.ceil(hours * 4 - 1e-9)
    by_day: dict[date, list[Point]] = {}
    for p in upcoming(points, now):
        by_day.setdefault(p.start.astimezone(MARKET_TZ).date(), []).append(p)
    summaries = []
    for day, day_points in by_day.items():
        if len(day_points) < size:
            continue
        sums = [
            (sum(p.price for p in day_points[i : i + size]) / size, i)
            for i in range(len(day_points) - size + 1)
            if all(a.end == b.start for a, b in pairwise(day_points[i : i + size]))
        ]
        if not sums:
            continue
        low = min(sums, key=lambda s: (s[0], s[1]))
        high = max(sums, key=lambda s: (s[0], -s[1]))
        start = datetime.combine(day, time(), tzinfo=MARKET_TZ)
        expected = round((datetime.combine(day + timedelta(days=1), time(), tzinfo=MARKET_TZ)
                          - start) / QUARTER)  # fmt: skip
        summaries.append(
            DaySummary(
                day=day,
                average=sum(p.price for p in day_points) / len(day_points),
                cheapest=day_points[low[1]],
                cheapest_price=low[0],
                peak=day_points[high[1]],
                peak_price=high[0],
                forecast=any(not p.official for p in day_points),
                complete=len(day_points) == expected,
            )
        )
    return summaries
