"""Regex and Markdown-table extraction of financial metrics (EN/FR formats, k/M/Md/B/T suffixes)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from investment_committee.schemas import (
    MAX_QUOTE_CHARS,
    FinancialMetric,
    Language,
    MetricName,
    MetricUnit,
    PitchDocument,
)

__all__ = [
    "PnLSnapshot",
    "detect_dominant_currency",
    "extract_metrics",
    "extract_pnl_snapshot",
    "parse_numeric_token",
]

_CURRENCY_MAP: Final[dict[str, str]] = {
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "chf": "CHF",
    "cad": "CAD",
}

_MULTIPLIERS: Final[dict[str, float]] = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "thousands": 1_000.0,
    "millier": 1_000.0,
    "milliers": 1_000.0,
    "m": 1_000_000.0,
    "mm": 1_000_000.0,
    "mn": 1_000_000.0,
    "million": 1_000_000.0,
    "millions": 1_000_000.0,
    "b": 1_000_000_000.0,
    "bn": 1_000_000_000.0,
    "billion": 1_000_000_000.0,
    "billions": 1_000_000_000.0,
    "md": 1_000_000_000.0,
    "mds": 1_000_000_000.0,
    "milliard": 1_000_000_000.0,
    "milliards": 1_000_000_000.0,
    "t": 1_000_000_000_000.0,
    "trillion": 1_000_000_000_000.0,
    "trillions": 1_000_000_000_000.0,
}

# Number core supporting spaces/thin-spaces/commas/dots: e.g. 1 500 000, 4,400, 1,5, 2,400.50
_NUM_CORE: Final = (
    r"(?P<sign>[+-])?\s*"
    r"(?P<cur_pre>US\$|\$|€|£|(?:USD|EUR|GBP|CHF|CAD)\b)?\s*"
    r"(?P<num>\d{1,3}(?:[\s\u00a0\u202f']\d{3})+(?:[.,]\d+)?|"
    r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|"
    r"\d+(?:[.,]\d+)?)"
    r"\s*(?P<mult>"
    r"trillions?|billions?|milliards?|millions?|thousands?|milliers?|"
    r"Mds|Md|MM|mn|bn|[kKmMbBtT](?![a-zA-ZÀ-ÿ])"
    r")?"
    r"\s*(?P<cur_post>€|\$|£|\b(?:USD|EUR|GBP|CHF|CAD|euros?)\b)?"
    r"\s*(?P<unit_post>%|x\b|:\s*1\b|\b(?:months?|mois|mos?\b|years?|ans?\b))?"
)
_VALUE_RE: Final = re.compile(_NUM_CORE, re.IGNORECASE)

_ANNUAL_HINT_RE: Final = re.compile(
    r"(?i)(?:\b(?:annual(?:ly)?|annuel(?:le)?|yearly|per\s+year|par\s+an|\bacv\b|"
    r"contrat\s+annuel)\b|/\s*(?:yr|year|an)\b)"
)
_MONTHLY_HINT_RE: Final = re.compile(
    r"(?i)(?:\b(?:monthly|mensuel(?:le)?|per\s+month|par\s+mois|\bmrr\b)\b|/\s*(?:mo|month|mois)\b)"
)


@dataclass(slots=True)
class PnLSnapshot:
    """Structured financial series extracted from Markdown P&L / projection tables."""

    revenue_series: list[tuple[str, float]] = field(default_factory=list)
    implied_gross_margins: list[tuple[str, float]] = field(default_factory=list)
    section_id: str | None = None
    revenue_quote: str = ""
    margin_quote: str = ""


def _parse_raw_digits(num_str: str, *, language: Language, has_en_currency: bool) -> float:
    """Convert an EN or FR formatted number string to ``float``."""
    # Remove space / thin-space / apostrophe thousands separators.
    cleaned = re.sub(r"[\s\u00a0\u202f']", "", num_str)

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            # European 1.234,56
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            # Anglo 1,234.56
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) > 2:
            # Multiple commas -> definitely thousands separators (1,400,000)
            cleaned = "".join(parts)
        else:
            left, right = parts
            if len(right) == 3 and left != "0":
                # e.g. 4,400 or 2,400B -> thousands in EN or USD/GBP, decimal only if FR without $
                if has_en_currency or language is Language.EN:
                    cleaned = left + right
                else:
                    # In French typography thousands use spaces, so 1,500 is rare; check magnitude:
                    cleaned = f"{left}.{right}"
            else:
                cleaned = f"{left}.{right}"
    return float(cleaned)


def parse_numeric_token(
    text: str,
    *,
    language: Language = Language.EN,
    default_multiplier: float = 1.0,
    default_currency: str | None = None,
) -> tuple[float, MetricUnit, str | None] | None:
    """Parse the first numeric value + unit + currency from ``text``."""
    for match in _VALUE_RE.finditer(text):
        # Skip bare section numbers or years like 2024/2025 when better tokens follow.
        raw_num = match.group("num")
        sign = -1.0 if match.group("sign") == "-" else 1.0
        cur_raw = (match.group("cur_pre") or match.group("cur_post") or "").strip().lower()
        currency = _CURRENCY_MAP.get(cur_raw, default_currency)
        has_en_cur = currency in {"USD", "GBP"}

        try:
            value = sign * _parse_raw_digits(raw_num, language=language, has_en_currency=has_en_cur)
        except ValueError:
            continue

        mult_raw = (match.group("mult") or "").strip().lower()
        unit_raw = (match.group("unit_post") or "").strip().lower()

        # Single-letter multipliers only match when not followed by letters ("months" != "m").
        if mult_raw:
            value *= _MULTIPLIERS.get(mult_raw, 1.0)
        elif not unit_raw and default_multiplier != 1.0:
            value *= default_multiplier

        if unit_raw == "%":
            return value, MetricUnit.PERCENT, None
        if unit_raw.startswith("x") or unit_raw.startswith(":"):
            return value, MetricUnit.RATIO, None
        if unit_raw in {"month", "months", "mois", "mo", "mos"}:
            return value, MetricUnit.MONTHS, None
        if unit_raw in {"year", "years", "an", "ans"}:
            return value * 12.0, MetricUnit.MONTHS, None
        if currency is not None or mult_raw:
            return value, MetricUnit.CURRENCY, currency
        return value, MetricUnit.COUNT, None
    return None


@dataclass(frozen=True, slots=True)
class _MetricPattern:
    name: MetricName
    expected_unit: MetricUnit
    label_re: re.Pattern[str]


# Ordered from most specific (LTV/CAC, CAC payback, revenue growth) to general (CAC, LTV, revenue).
_METRIC_PATTERNS: Final[tuple[_MetricPattern, ...]] = (
    _MetricPattern(
        MetricName.LTV_CAC,
        MetricUnit.RATIO,
        re.compile(r"(?i)\b(?:ratio\s+)?LTV\s*[/:\-]\s*CAC\b"),
    ),
    _MetricPattern(
        MetricName.PAYBACK,
        MetricUnit.MONTHS,
        re.compile(
            r"(?i)\b(?:CAC\s+payback(?:\s+period)?|payback(?:\s+period)?|"
            r"d[ée]lai\s+de\s+recouvrement(?:\s+du\s+CAC)?|"
            r"retour\s+sur\s+CAC|temps\s+de\s+remboursement(?:\s+du\s+CAC)?)\b"
        ),
    ),
    _MetricPattern(
        MetricName.CAC,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)(?<![/\w])(?:blended\s+|paid\s+|fully[- ]loaded\s+)?"
            r"(?:CAC\b|customer\s+acquisition\s+cost|co[ûu]t\s+d['’]acquisition(?:\s+client)?)"
            r"(?!\s*(?:payback|/\s*LTV))"
        ),
    ),
    _MetricPattern(
        MetricName.LTV,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)(?<![/\w])(?:customer\s+lifetime\s+value|lifetime\s+value|"
            r"valeur\s+(?:de\s+)?vie\s+client|(?:CLTV|CLV|LTV)\b)(?!\s*[/:\-]\s*CAC)"
        ),
    ),
    _MetricPattern(
        MetricName.REVENUE_GROWTH,
        MetricUnit.PERCENT,
        re.compile(
            r"(?i)\b(?:(?:YoY|annual|ARR|revenue)\s+growth(?:\s+rate)?|"
            r"growth\s+\(YoY\)|CAGR|TCAC|"
            r"croissance(?:\s+annuelle|\s+YoY|\s+du\s+CA|\s+du\s+chiffre\s+d['’]affaires|\s+de\s+l['’]ARR)|"
            r"taux\s+de\s+croissance)\b"
        ),
    ),
    _MetricPattern(
        MetricName.ARR,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:current\s+|ending\s+)?(?:ARR|annual\s+recurring\s+revenue|"
            r"revenu\s+r[ée]current\s+annuel|CA\s+r[ée]current\s+annuel)\b"
            r"(?!\s*(?:growth|multiple))"
        ),
    ),
    _MetricPattern(
        MetricName.MRR,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:current\s+)?(?:MRR|monthly\s+recurring\s+revenue|"
            r"revenu\s+r[ée]current\s+mensuel)\b"
        ),
    ),
    _MetricPattern(
        MetricName.GROSS_MARGIN,
        MetricUnit.PERCENT,
        re.compile(
            r"(?i)\b(?:gross\s+margin(?:\s*\(GM\))?|taux\s+de\s+marge\s+brute|marge\s+brute)\b"
        ),
    ),
    _MetricPattern(
        MetricName.EBITDA_MARGIN,
        MetricUnit.PERCENT,
        re.compile(
            r"(?i)\b(?:EBITDA\s+margin|operating\s+margin|"
            r"marge\s+d['’]EBITDA|marge\s+op[ée]rationnelle|marge\s+d['’]exploitation)\b"
        ),
    ),
    _MetricPattern(
        MetricName.NET_BURN,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:monthly\s+net\s+burn|net\s+(?:monthly\s+)?burn(?:\s+rate)?|"
            r"monthly\s+burn(?:\s+rate)?|cash\s+burn(?:\s+rate)?|burn\s+rate|"
            r"burn\s+mensuel(?:\s+net)?|burn\s+net(?:\s+mensuel)?|"
            r"consommation\s+(?:mensuelle\s+)?de\s+tr[ée]sorerie)\b"
        ),
    ),
    _MetricPattern(
        MetricName.CASH,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:cash\s+(?:on\s+hand|balance|position|available|in\s+bank)|"
            r"available\s+cash|current\s+cash|"
            r"tr[ée]sorerie(?:\s+disponible|\s+actuelle|\s+nette|\s+en\s+banque)?|"
            r"cash\s+disponible|liquidit[ée]s\s+disponibles)\b"
        ),
    ),
    _MetricPattern(
        MetricName.RUNWAY,
        MetricUnit.MONTHS,
        re.compile(
            r"(?i)\b(?:(?:cash\s+|current\s+|claimed\s+)?runway|"
            r"autonomie\s+financi[èe]re|horizon\s+de\s+tr[ée]sorerie|visibilit[ée]\s+tr[ée]sorerie)\b"
        ),
    ),
    _MetricPattern(
        MetricName.NRR,
        MetricUnit.PERCENT,
        re.compile(
            r"(?i)\b(?:NRR|NDR|net\s+(?:revenue|dollar)\s+retention|"
            r"(?:taux\s+de\s+)?r[ée]tention\s+nette(?:\s+des\s+revenus)?)\b"
        ),
    ),
    _MetricPattern(
        MetricName.CHURN,
        MetricUnit.PERCENT,
        re.compile(
            r"(?i)\b(?:(?:monthly|annual|logo|customer|gross)\s+churn(?:\s+rate)?|"
            r"churn(?:\s+mensuel|\s+annuel|\s+rate)?|"
            r"taux\s+d['’]attrition(?:\s+mensuel|\s+annuel)?|"
            r"taux\s+de\s+r[ée]siliation|attrition\s+(?:mensuelle|annuelle))\b"
        ),
    ),
    _MetricPattern(
        MetricName.ARPU,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:ARPU|ARPA|ACV|average\s+revenue\s+per\s+(?:user|account|customer)|"
            r"annual\s+contract\s+value|average\s+contract\s+value|"
            r"revenu\s+(?:mensuel\s+|annuel\s+)?moyen\s+par\s+(?:client|utilisateur|compte)|"
            r"panier\s+(?:annuel\s+|mensuel\s+)?moyen|abonnement\s+mensuel\s+moyen|"
            r"contrat\s+annuel\s+moyen)\b"
        ),
    ),
    _MetricPattern(
        MetricName.TAM,
        MetricUnit.CURRENCY,
        re.compile(r"(?i)\b(?:TAM|total\s+addressable\s+market|march[ée]\s+total\s+adressable)\b"),
    ),
    _MetricPattern(
        MetricName.SAM,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:SAM|serviceable\s+(?:addressable|available)\s+market|"
            r"march[ée]\s+adressable(?:\s+accessible)?)\b"
        ),
    ),
    _MetricPattern(
        MetricName.SOM,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:SOM|serviceable\s+obtainable\s+market|"
            r"march[ée]\s+cible(?:\s+accessible|\s+atteignable)?|part\s+de\s+march[ée]\s+cible)\b"
        ),
    ),
    _MetricPattern(
        MetricName.PRE_MONEY_VALUATION,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:pre[- ]money\s+valuation|valuation\s*\(pre[- ]money\)|"
            r"valorisation\s+pr[ée][- ]money|pre[- ]money)\b"
        ),
    ),
    _MetricPattern(
        MetricName.FUNDING_ASK,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:funding\s+ask|amount\s+raising|raising|seed\s+ask|series\s+a\s+ask|"
            r"round\s+size|besoin\s+de\s+financement|montant\s+recherch[ée]|"
            r"lev[ée]e\s+(?:de\s+fonds\s+)?(?:recherch[ée]e|vis[ée]e|en\s+cours))\b"
        ),
    ),
    _MetricPattern(
        MetricName.CUSTOMERS,
        MetricUnit.COUNT,
        re.compile(
            r"(?i)\b(?:(?:paying|active|enterprise)\s+)?(?:customers|logos\s+payants|"
            r"clients(?:\s+payants|\s+actifs)?|entreprises\s+clientes)\b"
        ),
    ),
    _MetricPattern(
        MetricName.HEADCOUNT,
        MetricUnit.COUNT,
        re.compile(
            r"(?i)\b(?:(?:ending\s+)?headcount|team\s+size|full[- ]time\s+employees|FTEs?|"
            r"effectif(?:s)?(?:\s+total|\s+actuel|\s+fin\s+d['’]ann[ée]e)?|collaborateurs\s+ETP|ETP\b)\b"
        ),
    ),
    _MetricPattern(
        MetricName.REVENUE,
        MetricUnit.CURRENCY,
        re.compile(
            r"(?i)\b(?:(?:annual|recogni[sz]ed|current|FY\d{2,4})\s+revenue|"
            r"chiffre\s+d['’]affaires(?:\s+reconnu|\s+annuel|\s+actuel|\s+20\d{2})?)\b"
            r"(?!\s*(?:growth|retention|per\s+|par\s+))"
        ),
    ),
)


def detect_dominant_currency(doc: PitchDocument) -> str | None:
    """Detect the primary ISO currency code (``USD``, ``EUR``, ``GBP``...) of ``doc``."""
    full_text = "\n".join(s.text for s in doc.sections)
    eur_hits = len(re.findall(r"€|\bEUR\b|\beuros?\b", full_text, re.IGNORECASE))
    usd_hits = len(re.findall(r"\$|\bUSD\b", full_text, re.IGNORECASE))
    gbp_hits = len(re.findall(r"£|\bGBP\b", full_text, re.IGNORECASE))
    counts = [("EUR", eur_hits), ("USD", usd_hits), ("GBP", gbp_hits)]
    best_code, best_count = max(counts, key=lambda item: item[1])
    return best_code if best_count > 0 else None


def _infer_period(local_segment: str, metric_name: MetricName) -> str | None:
    # Strip trailing parenthetical conversions like "($6,000 blended ACV)" or "(14 400 € / an)"
    primary = re.sub(r"\([^)]*\)", " ", local_segment)
    for target in (primary, local_segment):
        m_mo = _MONTHLY_HINT_RE.search(target)
        m_yr = _ANNUAL_HINT_RE.search(target)
        if m_mo and m_yr:
            return "monthly" if m_mo.start() < m_yr.start() else "annual"
        if m_mo:
            return "monthly"
        if m_yr:
            return "annual"
    if metric_name is MetricName.MRR:
        return "monthly"
    if metric_name is MetricName.ARR:
        return "annual"
    year_match = re.search(r"\b(20\d{2}[EeAaRrPp]?|FY\s?20\d{2}[A-Za-z]?|[AY]\s?[1-5])\b", primary)
    if year_match:
        return year_match.group(1).strip()
    return None


def _table_scale_and_currency(
    header_or_label: str, fallback_currency: str | None
) -> tuple[float, str | None]:
    """Detect unit hints like ``(k€)``, ``($M)``, ``(en M€)`` in table headers or row labels."""
    lower = header_or_label.lower()
    currency = fallback_currency
    if "€" in lower or "eur" in lower:
        currency = "EUR"
    elif "$" in lower or "usd" in lower:
        currency = "USD"
    elif "£" in lower or "gbp" in lower:
        currency = "GBP"

    if re.search(
        r"\(\s*(?:en\s+|in\s+)?(?:\$|€|£)?\s*(?:md|mds|b|bn)\s*(?:\$|€|£|eur|usd)?\s*\)", lower
    ):
        return 1_000_000_000.0, currency
    if re.search(
        r"\(\s*(?:en\s+|in\s+)?(?:\$|€|£)?\s*(?:m|mm|mn|millions?)\s*(?:\$|€|£|eur|usd)?\s*\)",
        lower,
    ):
        return 1_000_000.0, currency
    if re.search(
        r"\(\s*(?:en\s+|in\s+)?(?:\$|€|£)?\s*(?:k|thousands?|milliers?)\s*(?:\$|€|£|eur|usd)?\s*\)",
        lower,
    ):
        return 1_000.0, currency
    return 1.0, currency


_REV_ROW_RE: Final = re.compile(
    r"(?i)^(?:\*\*)?\s*(?:total\s+|recogni[sz]ed\s+|net\s+|annual\s+)?(?:revenue|"
    r"chiffre\s+d['’]affaires(?:\s+reconnu|\s+total|\s+ht)?|"
    r"ca(?:\s+reconnu|\s+total|\s+annuel|\s+ht)|revenus?(?:\s+reconnus?|\s+totaux)?)\b"
    r"(?!\s*(?:growth|croissance|retention))"
)
_ARR_ROW_RE: Final = re.compile(
    r"(?i)^(?:\*\*)?\s*(?:ending\s+|total\s+)?arr\b(?!\s*(?:growth|croissance|multiple))"
)
_COGS_ROW_RE: Final = re.compile(
    r"(?i)(?:\bcogs\b|\bcost\s+of\s+(?:goods\s+sold|revenue|sales)\b|\bdirect\s+.*\bcosts?\b|"
    r"\bco[ûu]ts?\s+(?:directs?|des\s+ventes|des\s+revenus|de\s+revient)\b|\bachats\s+consomm[ée]s\b)"
)
_GP_ROW_RE: Final = re.compile(
    r"(?i)^(?:\*\*)?\s*(?:gross\s+profit|marge\s+brute(?:\s+en\s+valeur)?)\b(?!\s*\(\s*%)"
)
_SEP_CELL_RE: Final = re.compile(r"^:?-{2,}:?$")


def _split_md_row(line: str) -> list[str]:
    stripped = line.strip().strip("|")
    return [cell.strip().strip("*").strip() for cell in stripped.split("|")]


def extract_pnl_snapshot(doc: PitchDocument) -> PnLSnapshot:
    """Parse Markdown P&L / financial projection tables for revenue series and implied GM."""
    dom_currency = detect_dominant_currency(doc)
    snapshot = PnLSnapshot()

    for section in doc.sections:
        lines = section.text.splitlines()
        idx = 0
        while idx < len(lines):
            line = lines[idx].strip()
            if "|" not in line or idx + 1 >= len(lines):
                idx += 1
                continue
            sep_cells = _split_md_row(lines[idx + 1])
            if not sep_cells or not all(_SEP_CELL_RE.match(c) for c in sep_cells if c):
                idx += 1
                continue

            headers = _split_md_row(line)
            table_scale, table_cur = _table_scale_and_currency(
                headers[0] if headers else "", dom_currency
            )
            rows: list[tuple[list[str], str]] = []
            j = idx + 2
            while j < len(lines) and "|" in lines[j]:
                row_line = lines[j].strip()
                row_cells = _split_md_row(row_line)
                if row_cells and not all(_SEP_CELL_RE.match(c) for c in row_cells if c):
                    rows.append((row_cells, row_line))
                j += 1

            # Layout A: columns are periods (e.g. | Metric | 2024 | 2025 | 2026 |)
            rev_by_col: dict[int, tuple[str, float, str]] = {}
            arr_by_col: dict[int, tuple[str, float, str]] = {}
            cogs_by_col: dict[int, tuple[float, str]] = {}
            gp_by_col: dict[int, tuple[float, str]] = {}

            for cells, raw_row in rows:
                if len(cells) < 2:
                    continue
                label = cells[0]
                if "%" in label:
                    continue
                row_scale, row_cur = _table_scale_and_currency(label, table_cur)
                eff_scale = row_scale if row_scale != 1.0 else table_scale

                is_rev = bool(_REV_ROW_RE.search(label))
                is_arr = not is_rev and bool(_ARR_ROW_RE.search(label))
                is_gp = not is_rev and bool(_GP_ROW_RE.search(label))
                is_cogs = not (is_rev or is_gp) and bool(_COGS_ROW_RE.search(label))

                if not (is_rev or is_arr or is_cogs or is_gp):
                    continue

                for col_i in range(1, min(len(cells), len(headers))):
                    col_hdr = headers[col_i]
                    if re.search(r"(?i)\b(?:cagr|tcac|growth|croissance|var|delta)\b", col_hdr):
                        continue
                    parsed = parse_numeric_token(
                        cells[col_i],
                        language=doc.language,
                        default_multiplier=eff_scale,
                        default_currency=row_cur,
                    )
                    if parsed is None or parsed[1] is MetricUnit.PERCENT:
                        continue
                    val = abs(parsed[0]) if is_cogs else parsed[0]
                    if is_rev:
                        rev_by_col[col_i] = (col_hdr, val, raw_row)
                    elif is_arr:
                        arr_by_col[col_i] = (col_hdr, val, raw_row)
                    elif is_cogs:
                        cogs_by_col[col_i] = (val, raw_row)
                    elif is_gp:
                        gp_by_col[col_i] = (val, raw_row)

            chosen_rev = rev_by_col or arr_by_col
            if chosen_rev and not snapshot.revenue_series:
                snapshot.section_id = section.id
                for col_i in sorted(chosen_rev):
                    period_lbl, rev_val, raw_row = chosen_rev[col_i]
                    snapshot.revenue_series.append((period_lbl, rev_val))
                    if not snapshot.revenue_quote:
                        snapshot.revenue_quote = raw_row[:MAX_QUOTE_CHARS]
                    if rev_val > 0 and col_i in gp_by_col:
                        gp_val, gp_raw = gp_by_col[col_i]
                        snapshot.implied_gross_margins.append(
                            (period_lbl, (gp_val / rev_val) * 100.0)
                        )
                        if not snapshot.margin_quote:
                            snapshot.margin_quote = gp_raw[:MAX_QUOTE_CHARS]
                    elif rev_val > 0 and col_i in cogs_by_col:
                        cogs_val, cogs_raw = cogs_by_col[col_i]
                        snapshot.implied_gross_margins.append(
                            (period_lbl, ((rev_val - cogs_val) / rev_val) * 100.0)
                        )
                        if not snapshot.margin_quote:
                            snapshot.margin_quote = cogs_raw[:MAX_QUOTE_CHARS]

            # Layout B: rows are years/periods (e.g. | Year | Revenue | COGS | Gross Profit |)
            if not rev_by_col and len(headers) >= 2:
                rev_col = next((i for i, h in enumerate(headers) if _REV_ROW_RE.search(h)), None)
                cogs_col = next((i for i, h in enumerate(headers) if _COGS_ROW_RE.search(h)), None)
                gp_col = next((i for i, h in enumerate(headers) if _GP_ROW_RE.search(h)), None)
                if rev_col is not None and not snapshot.revenue_series:
                    rev_scale, rev_cur = _table_scale_and_currency(headers[rev_col], table_cur)
                    eff_rev_scale = rev_scale if rev_scale != 1.0 else table_scale
                    snapshot.section_id = section.id
                    for cells, raw_row in rows:
                        if len(cells) <= rev_col:
                            continue
                        period_lbl = cells[0]
                        parsed_rev = parse_numeric_token(
                            cells[rev_col],
                            language=doc.language,
                            default_multiplier=eff_rev_scale,
                            default_currency=rev_cur,
                        )
                        if parsed_rev is None:
                            continue
                        rev_val = parsed_rev[0]
                        snapshot.revenue_series.append((period_lbl, rev_val))
                        if not snapshot.revenue_quote:
                            snapshot.revenue_quote = raw_row[:MAX_QUOTE_CHARS]
                        if rev_val > 0 and gp_col is not None and len(cells) > gp_col:
                            p_gp = parse_numeric_token(
                                cells[gp_col],
                                language=doc.language,
                                default_multiplier=eff_rev_scale,
                                default_currency=rev_cur,
                            )
                            if p_gp is not None:
                                gm_pct = (
                                    p_gp[0]
                                    if p_gp[1] is MetricUnit.PERCENT
                                    else (p_gp[0] / rev_val) * 100.0
                                )
                                snapshot.implied_gross_margins.append((period_lbl, gm_pct))
                                snapshot.margin_quote = raw_row[:MAX_QUOTE_CHARS]
                        elif rev_val > 0 and cogs_col is not None and len(cells) > cogs_col:
                            p_cogs = parse_numeric_token(
                                cells[cogs_col],
                                language=doc.language,
                                default_multiplier=eff_rev_scale,
                                default_currency=rev_cur,
                            )
                            if p_cogs is not None:
                                cogs_val = abs(p_cogs[0])
                                snapshot.implied_gross_margins.append(
                                    (period_lbl, ((rev_val - cogs_val) / rev_val) * 100.0)
                                )
                                snapshot.margin_quote = raw_row[:MAX_QUOTE_CHARS]

            idx = j
    return snapshot


def _extract_value_near_label(
    clause: str,
    match_span: tuple[int, int],
    spec: _MetricPattern,
    language: Language,
    dominant_currency: str | None,
) -> tuple[float, MetricUnit, str | None] | None:
    """Extract the number right after ``label`` (preferred) or immediately before ``label``."""
    start, end = match_span
    after = clause[end:]
    after_window = re.split(r"[;|]|(?:\s[—–]\s)", after, maxsplit=1)[0]
    after_cleaned = re.sub(
        r"^\s*\((?:20\d{2}|FY\d{2,4}|YoY|mensuel|annuel|net)\)", "", after_window, flags=re.I
    )

    candidates: list[tuple[str, bool]] = []
    if after_cleaned.strip():
        candidates.append((after_cleaned[:75], True))
    before = clause[max(0, start - 20) : start]
    if before.strip() and ":" not in before and "(" not in before:
        candidates.append((before, False))

    connector_re = re.compile(
        r"(?i)^\s*(?:\*\*)?\s*(?:[:=—–\-]|is\b|of\b|at\b|equals?\b|"
        r"(?:has\s+)?stabili[sz]ed\s+at\b|ressort\s+[àa]\b|s['’][ée]tablit\s+[àa]\b|[àa]\b|de\b)"
    )

    for segment, is_after in candidates:
        for val_match in _VALUE_RE.finditer(segment):
            if is_after:
                prefix = segment[: val_match.start()]
                if prefix.strip() and not connector_re.search(prefix):
                    continue
            else:
                suffix = segment[val_match.end() :]
                if len(suffix.strip()) > 6:
                    continue

            token_text = val_match.group(0)
            parsed = parse_numeric_token(
                token_text,
                language=language,
                default_currency=dominant_currency
                if spec.expected_unit is MetricUnit.CURRENCY
                else None,
            )
            if parsed is None:
                continue
            val, unit, cur = parsed

            # Skip bare calendar years like 2024..2030 when expecting currency/percent/ratio/months.
            if (
                unit is MetricUnit.COUNT
                and spec.expected_unit is not MetricUnit.COUNT
                and 2020 <= val <= 2035
                and not val_match.group("cur_pre")
                and not val_match.group("cur_post")
                and not val_match.group("mult")
            ):
                continue

            # Reject mismatched units (e.g. percent next to CAC, or currency next to Gross Margin).
            if spec.expected_unit is MetricUnit.PERCENT and unit is not MetricUnit.PERCENT:
                continue
            if spec.expected_unit is MetricUnit.CURRENCY and unit in {
                MetricUnit.PERCENT,
                MetricUnit.MONTHS,
                MetricUnit.RATIO,
            }:
                continue
            if spec.expected_unit is MetricUnit.RATIO and unit is MetricUnit.PERCENT:
                continue
            if spec.expected_unit is MetricUnit.MONTHS and unit in {
                MetricUnit.PERCENT,
                MetricUnit.CURRENCY,
            }:
                continue
            if spec.expected_unit is MetricUnit.COUNT and unit in {
                MetricUnit.PERCENT,
                MetricUnit.CURRENCY,
                MetricUnit.MONTHS,
                MetricUnit.RATIO,
            }:
                continue

            # Coerce bare numbers into expected unit when unambiguous (e.g. LTV/CAC: 4.5).
            final_unit = spec.expected_unit
            final_cur = (cur or dominant_currency) if final_unit is MetricUnit.CURRENCY else None
            return val, final_unit, final_cur

    return None


def extract_metrics(doc: PitchDocument) -> list[FinancialMetric]:
    """Deterministically extract bilingual financial metrics from ``doc``."""
    dominant_currency = detect_dominant_currency(doc)
    metrics: list[FinancialMetric] = []
    seen_primary: set[tuple[MetricName, str | None, float]] = set()

    for section in doc.sections:
        for raw_line in section.text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            # Skip markdown table separator rows.
            if line.startswith("|") and all(
                _SEP_CELL_RE.match(c) for c in _split_md_row(line) if c
            ):
                continue

            # Verbatim quote from section.text so citation verification matches cleanly.
            quote = line[:MAX_QUOTE_CHARS].rstrip()

            # Handle 2-column Markdown KV tables: | Metric | Value | ...
            if line.startswith("|"):
                cells = _split_md_row(line)
                if len(cells) == 2:
                    clauses = [f"{cells[0]}: {cells[1]}"]
                elif len(cells) >= 3 and any(
                    re.match(r"^(?:20\d{2}|FY|Y\d|A\d)", c, re.I) for c in cells[1:]
                ):
                    # Multi-year P&L table rows are handled by extract_pnl_snapshot below.
                    continue
                else:
                    clauses = [line]
            else:
                clauses = [c.strip() for c in re.split(r"\s*[|;]\s*", line) if c.strip()]

            for clause in clauses:
                for spec in _METRIC_PATTERNS:
                    for label_match in spec.label_re.finditer(clause):
                        extracted = _extract_value_near_label(
                            clause,
                            label_match.span(),
                            spec,
                            doc.language,
                            dominant_currency,
                        )
                        if extracted is None:
                            continue
                        val, unit, cur = extracted
                        period = _infer_period(clause, spec.name)

                        # Normalize annual burn to monthly net burn for consistent runway checks.
                        if spec.name is MetricName.NET_BURN and period == "annual":
                            val = round(val / 12.0, 2)
                            period = "monthly"

                        dedup_key = (spec.name, period, round(val, 4))
                        if dedup_key in seen_primary:
                            break
                        seen_primary.add(dedup_key)
                        metrics.append(
                            FinancialMetric(
                                name=spec.name,
                                value=round(val, 4),
                                unit=unit,
                                currency=cur,
                                period=period,
                                section_id=section.id,
                                raw_text=quote,
                            )
                        )
                        break

    # Supplement with P&L table revenue & YoY growth when present.
    pnl = extract_pnl_snapshot(doc)
    has_rev = any(m.name in {MetricName.REVENUE, MetricName.ARR} for m in metrics)
    if pnl.revenue_series and not has_rev:
        first_period, first_rev = pnl.revenue_series[0]
        metrics.append(
            FinancialMetric(
                name=MetricName.REVENUE,
                value=round(first_rev, 4),
                unit=MetricUnit.CURRENCY,
                currency=dominant_currency,
                period=first_period[:40] if first_period else None,
                section_id=pnl.section_id,
                raw_text=pnl.revenue_quote,
            )
        )

    has_growth = any(m.name is MetricName.REVENUE_GROWTH for m in metrics)
    if len(pnl.revenue_series) >= 2 and not has_growth:
        max_yoy_pct: float | None = None
        max_pair = ""
        for idx in range(1, len(pnl.revenue_series)):
            p_prev, v_prev = pnl.revenue_series[idx - 1]
            p_curr, v_curr = pnl.revenue_series[idx]
            if v_prev > 0:
                yoy = ((v_curr / v_prev) - 1.0) * 100.0
                if max_yoy_pct is None or yoy > max_yoy_pct:
                    max_yoy_pct = yoy
                    max_pair = f"{p_prev}->{p_curr}"
        if max_yoy_pct is not None:
            metrics.append(
                FinancialMetric(
                    name=MetricName.REVENUE_GROWTH,
                    value=round(max_yoy_pct, 2),
                    unit=MetricUnit.PERCENT,
                    currency=None,
                    period=max_pair[:40] if max_pair else None,
                    section_id=pnl.section_id,
                    raw_text=pnl.revenue_quote,
                )
            )

    return metrics
