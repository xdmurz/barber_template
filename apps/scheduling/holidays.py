"""Polish public holidays (dni ustawowo wolne od pracy).

Fixed dates plus the movable feasts that depend on Easter. Christmas Eve (24 December)
is a public holiday from 2025 on.
"""

from datetime import date, timedelta
from functools import cache

FIXED = [(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 25), (12, 26)]


def easter_sunday(year: int) -> date:
    """Gregorian Easter (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


@cache
def polish_holidays(year: int) -> frozenset[date]:
    easter = easter_sunday(year)
    days = {date(year, month, day) for month, day in FIXED}
    days |= {
        easter,
        easter + timedelta(days=1),  # Easter Monday
        easter + timedelta(days=49),  # Pentecost (Zielone Świątki)
        easter + timedelta(days=60),  # Corpus Christi (Boże Ciało)
    }
    if year >= 2025:
        days.add(date(year, 12, 24))  # Wigilia
    return frozenset(days)


def is_polish_holiday(day: date) -> bool:
    return day in polish_holidays(day.year)
