"""Turn raw document text into typed values. Deterministic, no network.

Every function returns ``None`` when the text is not a clean value of that
type: callers must then report the field as missing or uncertain, never
guess. Notes explain any interpretation that was needed (e.g. date order).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

# --------------------------------------------------------------------- amounts
CURRENCY_TOKENS = {
    "₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "rupees": "INR",
    "$": "USD", "usd": "USD", "us$": "USD",
    "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP",
}
_CUR = r"(?:₹|rs\.?|inr|us\$|\$|usd|€|eur|£|gbp)"
# 1,23,456.00 (Indian) | 123,456.00 (Western) | 123456.00 | 12
_NUM = r"\d{1,3}(?:,\d{2})*,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
AMOUNT_RE = re.compile(
    rf"(?P<neg>-|\()?[^\S\n]*(?P<cur>{_CUR})?[^\S\n]*(?P<neg2>-)?(?P<num>{_NUM})(?P<close>\))?(?![\d%])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Amount:
    value: float
    currency: Optional[str]
    text: str        # the exact text the value was read from
    start: int       # offset of ``text`` inside the searched string
    end: int


def _amount_from_match(m: re.Match, offset: int = 0) -> Amount:
    num = float(m.group("num").replace(",", ""))
    negative = bool(m.group("neg2")) or (m.group("neg") == "-") or (m.group("neg") == "(" and m.group("close"))
    cur = m.group("cur")
    s, e = m.span()
    text = m.group(0)
    lead = len(text) - len(text.lstrip())  # don't count spaces before the value
    return Amount(-num if negative else num, CURRENCY_TOKENS.get(cur.lower()) if cur else None,
                  text.strip(), offset + s + lead, offset + e)


def is_money_like(a: Amount) -> bool:
    """A currency marker, decimals (x.dd) or thousands separators: tells an
    amount apart from quantities, years, pin codes and percentages."""
    return a.currency is not None or bool(re.search(r"\.\d{2}\)?$|,\d{3}", a.text))


def find_amounts(text: str, money_only: bool = True) -> list[Amount]:
    out = []
    for m in AMOUNT_RE.finditer(text):
        a = _amount_from_match(m)
        if not money_only or is_money_like(a):
            out.append(a)
    return out


def parse_amount(text: str) -> Optional[Amount]:
    """The value when ``text`` is ONE amount (optionally with currency and
    surrounding spaces), e.g. 'Rs. 60,652.00', '$1,284.50', '1,150.00'."""
    m = AMOUNT_RE.fullmatch(text.strip())
    return _amount_from_match(m) if m else None


def parse_number(text: str) -> Optional[float]:
    """A plain quantity like '40', '12.5', '1,200' (no currency)."""
    m = re.fullmatch(rf"\s*({_NUM})\s*", text)
    return float(m.group(1).replace(",", "")) if m else None


def parse_quantity(text: str) -> Optional[tuple[float, Optional[str]]]:
    """'40 Nos' -> (40.0, 'Nos'); '12' -> (12.0, None)."""
    m = re.fullmatch(rf"\s*({_NUM})\s*([A-Za-z]{{1,6}}\.?)?\s*", text)
    if not m:
        return None
    return float(m.group(1).replace(",", "")), (m.group(2) or None)


def parse_percent(text: str) -> Optional[float]:
    m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", text)
    return float(m.group(1)) if m else None


# ----------------------------------------------------------------------- dates
_MONTHS = {m: i for i, names in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
     ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
     ("oct", "october"), ("nov", "november"), ("dec", "december")], start=1) for m in names}
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_ORD = r"(?:st|nd|rd|th)?"
DATE_RE = re.compile(
    r"(?P<n1>\d{1,2})[-/.](?P<n2>\d{1,2})[-/.](?P<n3>\d{4}|\d{2})(?!\d)"                               # 28-11-2026
    r"|(?P<y4>\d{4})[-/.](?P<m4>\d{1,2})[-/.](?P<d4>\d{1,2})(?!\d)"                                     # 2026-11-28
    rf"|(?P<d5>\d{{1,2}}){_ORD}[\s,-]*(?:day\s+of\s+)?(?P<mon5>{_MON})\.?[\s,-]*(?P<y5>\d{{4}}|\d{{2}})(?!\d)"  # 27-Nov-2026
    rf"|(?P<mon6>{_MON})\.?\s+(?P<d6>\d{{1,2}}){_ORD},?\s+(?P<y6>\d{{4}})(?!\d)",                        # Nov 30, 2026
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedDate:
    iso: str
    text: str
    start: int
    end: int
    note: Optional[str] = None


def _year(y: str) -> int:
    n = int(y)
    return 2000 + n if len(y) == 2 else n


def _mk(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _date_from_match(m: re.Match, order: str) -> Optional[tuple[date, Optional[str]]]:
    g = m.groupdict()
    if g["n1"]:
        a, b, y = int(g["n1"]), int(g["n2"]), _year(g["n3"])
        first = (y, b, a) if order == "DMY" else (y, a, b)
        second = (y, a, b) if order == "DMY" else (y, b, a)
        d = _mk(*first)
        if d:
            note = None
            if a <= 12 and b <= 12 and a != b:
                note = f"numeric date read as {'day-month-year' if order == 'DMY' else 'month-day-year'} (configured order)"
            return d, note
        d = _mk(*second)
        if d:
            other = "month-day-year" if order == "DMY" else "day-month-year"
            return d, f"numeric date read as {other}: the configured order gives an impossible date"
        return None
    if g["y4"]:
        d = _mk(int(g["y4"]), int(g["m4"]), int(g["d4"]))
        return (d, None) if d else None
    if g["mon5"]:
        d = _mk(_year(g["y5"]), _MONTHS[g["mon5"].lower()[:3] if g["mon5"].lower()[:4] != "sept" else "sep"], int(g["d5"]))
        return (d, None) if d else None
    d = _mk(int(g["y6"]), _MONTHS[g["mon6"].lower()[:3]], int(g["d6"]))
    return (d, None) if d else None


def find_dates(text: str, order: str = "DMY") -> list[ParsedDate]:
    out = []
    for m in DATE_RE.finditer(text):
        r = _date_from_match(m, order)
        if r:
            out.append(ParsedDate(r[0].isoformat(), m.group(0), m.start(), m.end(), r[1]))
    return out


def parse_date(text: str, order: str = "DMY") -> Optional[ParsedDate]:
    """The date when ``text`` starts with one (trailing text is ignored)."""
    m = DATE_RE.match(text.strip())
    if not m:
        return None
    r = _date_from_match(m, order)
    lead = len(text) - len(text.lstrip())
    return ParsedDate(r[0].isoformat(), m.group(0), lead + m.start(), lead + m.end(), r[1]) if r else None


# ------------------------------------------------------------- amount in words
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i >= 2}
_SCALES = {"hundred": 100, "thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
           "million": 1_000_000, "crore": 10_000_000, "crores": 10_000_000, "billion": 1_000_000_000}
_FILLER = {"and", "only", "rupees", "rupee", "rs", "inr", "dollars", "dollar", "usd", "us", "amount", "of", "the"}
_CENTS = {"paise", "paisa", "cents", "cent"}


def _words_value(words: list[str]) -> Optional[int]:
    total = current = 0
    seen = False
    for w in words:
        if w in _UNITS:
            current += _UNITS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in _SCALES:
            total += (current or 1) * _SCALES[w]
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


def words_to_number(text: str) -> Optional[float]:
    """'INR Sixty Thousand Six Hundred Fifty Two Only' -> 60652.0
    'Rupees One Lakh Twenty Thousand and Fifty Paise Only' -> 120000.5
    Returns None if any word is not a number word or filler."""
    tokens = [t for t in re.split(r"[\s,\-]+", text.lower().replace(".", " ")) if t]
    if not tokens:
        return None
    cents_at = next((i for i, t in enumerate(tokens) if t in _CENTS), None)
    main, frac = (tokens[:cents_at], tokens[cents_at + 1:]) if cents_at is not None else (tokens, [])
    if cents_at is not None:
        # "... and fifty paise": the cents words are just before "paise"
        j = max((i for i, t in enumerate(main) if t == "and"), default=None)
        if j is None:
            return None
        main, cents_words = main[:j], main[j + 1:]
    else:
        cents_words = []
    main = [t for t in main if t not in _FILLER]
    if any(t not in _FILLER for t in frac):
        return None
    whole = _words_value(main)
    if whole is None:
        return None
    cents = _words_value([t for t in cents_words if t not in _FILLER]) if cents_words else 0
    if cents is None or cents >= 100:
        return None
    return whole + cents / 100


# ------------------------------------------------------------------------ GSTIN
GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first14: str) -> str:
    """Official GSTIN check digit (mod 36 over the first 14 characters)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _GST_CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GST_CHARS[(36 - total % 36) % 36]


def gstin_checksum_ok(gstin: str) -> bool:
    g = gstin.strip().upper()
    return bool(GSTIN_RE.fullmatch(g)) and gstin_check_char(g[:14]) == g[14]
