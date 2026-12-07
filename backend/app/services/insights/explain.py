"""Phase 4 step 7: Claude explains the insights in plain language (rule 16: it explains, never computes).

Pipeline, per topic (health check, what to add, tax timing, Phase 3 capital-gains tax):
1. `*_facts()` turns the already-computed report into a small dict of labelled figures, rounded the
   way the page shows them (percentages to 2 dp, rupees to the paisa, dates as "7 Dec 2026").
   Rupees were whole at first, which made "Rs 89 tax + Rs 4 cess = Rs 92" (really 88.89 + 3.56 = 92.45).
   This dict is the ONLY thing Claude sees: no ledger, no account details, no user id.
2. Claude rewrites it as a short summary and a few points (structured output).
3. `unsupported_numbers()` pulls every number out of the answer and checks it against the numbers in
   the facts (a figure may be rounded to fewer decimals, nothing else). Any other number -- a sum,
   a difference, a made-up target -- rejects the answer; Claude gets one retry, told which numbers
   were not allowed. A second failure returns no text at all, and the page keeps its own figures.
   Phrases that read as a buy/sell instruction are rejected the same way (rule 18), and so are ratios
   in words ("twice as volatile"), which are computed figures without digits.
4. Answers that pass are cached by a hash of (topic, prompt version, model, facts), so the same
   figures are never sent twice. The facts include the date, so the cache turns over daily.

Pure except `claude_ask` (network); the checker and the fact builders have unit tests.
"""

from __future__ import annotations

import hashlib
import logging
import json
import re
import ssl
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Awaitable, Callable

from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
PROMPT_VERSION = "4"  # 2: no ratios in words; 3: counts given in the facts, don't count list items  # bump when the prompt changes, so cached answers to the old prompt aren't reused
MAX_ATTEMPTS = 2
MAX_HOLDINGS = 15  # facts list at most this many holdings / lots (largest first)


class Explanation(BaseModel):
    """Claude's structured answer."""

    summary: str = Field(description="Two or three plain sentences: the main picture")
    points: list[str] = Field(description="Two to five short points, one idea each")


# --- Formatting helpers: the facts carry figures exactly as the page shows them ---------------------


def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def pct(v, dp: int = 2) -> str | None:
    d = _dec(v)
    return None if d is None else f"{d.quantize(Decimal(1).scaleb(-dp), ROUND_HALF_UP)}%"


def num(v, dp: int = 2) -> str | None:
    d = _dec(v)
    return None if d is None else str(d.quantize(Decimal(1).scaleb(-dp), ROUND_HALF_UP))


def indian(n: int) -> str:
    """1234567 -> '12,34,567' (Indian digit grouping, as on the rest of the site)."""
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + groups + [tail])
    return ("-" if n < 0 else "") + s


def rupees(v) -> str | None:
    """To the paisa, as the page shows it: whole rupees would let rounded parts disagree with their
    rounded total. Claude may still write the whole-rupee figure (rounding is allowed)."""
    d = _dec(v)
    if d is None:
        return None
    d = d.quantize(Decimal("0.01"), ROUND_HALF_UP)
    whole, paise = divmod(abs(d), 1)
    text = f"Rs {indian(int(whole))}.{int(paise * 100):02d}"
    return "-" + text if d < 0 else text


def day(d: date | None) -> str | None:
    return None if d is None else f"{d.day} {d:%b %Y}"


def _clean(x):
    """Drop None values and empty lists/dicts, so Claude isn't shown blanks to explain."""
    if isinstance(x, dict):
        out = {k: _clean(v) for k, v in x.items()}
        return {k: v for k, v in out.items() if v not in (None, [], {})}
    if isinstance(x, list):
        return [_clean(v) for v in x if v is not None]
    return x


# --- The number check ---------------------------------------------------------------------------

# A number: digits with optional thousands commas and decimals ("1,25,000", "33.72", "2026").
_NUMBER = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")


def numbers_in(text: str) -> list[Decimal]:
    return [Decimal(m.group().replace(",", "")) for m in _NUMBER.finditer(text)]


def allowed_numbers(facts_text: str) -> set[Decimal]:
    """Every number in the facts, plus the same number rounded to 0, 1 or 2 decimals (the answer may
    say "about 34%" for 33.72%). Signs are ignored: "lowers it by 3.24 points" restates "-3.24"."""
    out: set[Decimal] = set()
    for n in numbers_in(facts_text):
        out.add(n.normalize())
        for dp in (0, 1, 2):
            out.add(n.quantize(Decimal(1).scaleb(-dp), ROUND_HALF_UP).normalize())
    return out


# Counts written as words ("six holdings") are figures too. "one" is left out: it is mostly not a
# count ("one holding is above the limit") and rejecting it would only cause pointless retries.
_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split()) if i != 1}
_WORD = re.compile(r"\b(" + "|".join(_WORDS) + r")\b", re.I)


def answer_numbers(text: str) -> list[Decimal]:
    return numbers_in(text) + [Decimal(_WORDS[m.group().lower()]) for m in _WORD.finditer(text)]


def unsupported_numbers(text: str, allowed: set[Decimal]) -> list[str]:
    seen, bad = set(), []
    for n in answer_numbers(text):
        k = n.normalize()
        if k not in allowed and k not in seen:
            seen.add(k)
            bad.append(f"{k:f}")
    return bad


# Instruction-like phrasing about buying or selling (rule 18). Conditional wording such as "if you
# sold now" stays allowed: the tax-timing tab is about exactly that comparison.
_ADVICE = re.compile(
    r"\b(you should|you must|we recommend|i recommend|recommended to|it is advisable to|consider)\s+"
    r"(buy|buying|sell|selling|add|adding|invest|investing|exit|exiting|book|booking)\b",
    re.I,
)


def advice_phrases(text: str) -> list[str]:
    return [m.group() for m in _ADVICE.finditer(text)]


# A ratio written in words is a computed figure too ("swung about twice as much as the Nifty" from
# 30.69% vs 14.69%): seen in the first live run, which the digit check alone can't catch.
_RATIO = re.compile(
    r"\b(twice|thrice|doubled?|tripled?|halved|half as|(?:two|three|four|five|six|ten|\d+(?:\.\d+)?)[ -]?(?:times|fold)|\d+(?:\.\d+)?x)\b",
    re.I,
)


def ratio_phrases(text: str) -> list[str]:
    return [m.group() for m in _RATIO.finditer(text)]


# --- Fact builders (one per topic) -----------------------------------------------------------------

FINDINGS = {
    "SINGLE_HOLDING_CONCENTRATION": "one holding is a larger share of the portfolio than the rule-of-thumb limit",
    "SECTOR_CONCENTRATION": "stocks from one sector are a larger share than the rule-of-thumb limit",
    "CORRELATED_GROUP": "these holdings' daily prices have moved closely together, so they behave more like one holding",
    "FEWER_GROUPS_THAN_HOLDINGS": "the holdings behave like fewer independent groups than their count suggests",
    "FEW_EFFECTIVE_HOLDINGS": "by weight, the portfolio is as diversified as only this many equal-sized holdings",
    "HIGH_BETA": "the portfolio has tended to move more than the market",
    "MORE_VOLATILE_THAN_MARKET": "the portfolio's past volatility is well above the market's",
}

MODEL_NAMES = {"trailing21": "trailing 21-day volatility", "ewma": "EWMA", "garch11": "GARCH(1,1)", "lgbm": "LightGBM"}


def health_facts(h) -> dict:
    name = {x.isin: x.symbol or x.name for x in h.holdings}

    def finding(f) -> dict:
        out = {"what": FINDINGS.get(f.code, f.code), "holdings": [name.get(i, i) for i in f.isins]}
        for k, v in f.numbers.items():
            if k.endswith("_pct"):
                out[k.removesuffix("_pct")] = pct(v)
            elif k in ("count", "holdings", "groups"):
                out[k] = int(Decimal(v))
            else:
                out[k] = num(v, 1 if k == "effective_holdings" else 2)
        return out

    c = h.concentration
    f = h.forecast
    return _clean({
        "as_of": day(h.as_of),
        "window": f"{day(h.start_date)} to {day(h.end_date)}, {h.trading_days} trading days of closing prices",
        "share_of_value_with_enough_history": pct(h.value_covered_pct),
        "portfolio": {
            "past_volatility": pct(h.portfolio.volatility_pct),
            "beta": num(h.portfolio.beta),
            "worst_fall_peak_to_low": pct(h.portfolio.max_drawdown_pct),
        },
        h.benchmark_name: {
            "past_volatility": pct(h.benchmark.volatility_pct),
            "worst_fall_peak_to_low": pct(h.benchmark.max_drawdown_pct),
        },
        "volatility_forecast": {
            "next_trading_days": f.horizon_days,
            "portfolio_forecast_volatility": pct(f.portfolio_volatility_pct),
            "model": MODEL_NAMES.get(f.model, f.model),
        } if f else None,
        "concentration": {
            "holdings": c.holdings_count,
            "effective_holdings": num(c.effective_holdings, 1),
            "largest_holding": f"{name.get(c.largest_holding.key, c.largest_holding.key)}, {pct(c.largest_holding.weight_pct)}"
            if c.largest_holding else None,
            "top_5_holdings": pct(c.top5_weight_pct),
            "largest_stock_sector": f"{c.largest_sector.key}, {pct(c.largest_sector.weight_pct)}" if c.largest_sector else None,
            "asset_classes": {a.key: pct(a.weight_pct) for a in c.asset_classes},
        },
        "findings": [finding(x) for x in h.findings],
        "holdings_listed": f"the {MAX_HOLDINGS} largest" if len(h.holdings) > MAX_HOLDINGS else "all",
        "holdings": [
            {
                "name": x.symbol or x.name,
                "type": x.type,
                "weight": pct(x.weight_pct),
                "past_volatility": pct(x.volatility_pct),
                "forecast_volatility": pct(x.forecast_volatility_pct),
                "beta": num(x.beta),
                "worst_fall": pct(x.max_drawdown_pct),
                "note": None if x.analysed else "not enough price history; left out of the risk figures",
            }
            for x in h.holdings[:MAX_HOLDINGS]
        ],
    })


def suggestions_facts(s) -> dict:
    def risk(r):
        return None if r is None else {
            "estimated_volatility": pct(r.estimated_volatility_pct),
            "past_volatility": pct(r.historical_volatility_pct),
            "worst_fall": pct(r.max_drawdown_pct),
        }

    return _clean({
        "as_of": day(s.as_of),
        "window": f"{day(s.start_date)} to {day(s.end_date)}" if s.start_date else None,
        "question": "how the portfolio's risk would change if new money went into one broad category; nothing is sold",
        "new_money": f"{num(s.add_pct, 0)}% of today's value, {rupees(s.add_amount)}",
        "share_of_value_with_enough_history": pct(s.value_covered_pct),
        "volatility_forecasts_from": MODEL_NAMES.get(s.forecast_model, s.forecast_model) if s.forecast_model else "past prices",
        "portfolio_now": risk(s.before),
        "highlighted_category": next(
            (f"{o.category}: the calmest category that lowers estimated volatility (the page leads with it; "
             "in a test on past dates this simple rule did better than picking the lowest estimate)"
             for o in s.options if o.headline), None),
        "categories_compared": sum(1 for o in s.options if o.analysed),
        "categories_that_lower_estimated_volatility": sum(1 for o in s.options if o.code == "LOWERS_VOLATILITY"),
        "categories_lowest_estimated_volatility_after_first": [
            {
                "category": o.category,
                "its_own_volatility": pct(o.volatility_pct),
                "correlation_with_portfolio": num(o.correlation_with_portfolio),
                "portfolio_after": risk(o.after),
                "change_in_estimated_volatility_points": num(o.estimated_volatility_change_pts),
                "effect": {"LOWERS_VOLATILITY": "lowers", "RAISES_VOLATILITY": "raises"}.get(o.code or ""),
                "already_held": pct(o.already_held_pct) if Decimal(o.already_held_pct) > 0 else None,
            }
            for o in s.options
            if o.analysed
        ],
        "lowest_volatility_spread": {
            "split_of_new_money": {p.category: pct(p.share_of_new_money_pct) for p in s.mix.parts},
            "max_per_category": pct(s.mix.cap_per_category_pct),
            "portfolio_after": risk(s.mix.after),
            "change_in_estimated_volatility_points": num(s.mix.estimated_volatility_change_pts),
        } if s.mix else None,
    })


def tax_timing_facts(t) -> dict:
    def cost(c):
        if c is None:
            return None
        out = {"financial_year": c.fy, "tax": rupees(c.tax)}
        if Decimal(c.slab_income) != 0:
            out["income_taxed_at_your_slab"] = rupees(c.slab_income)
        return out

    waiting = sorted((x for x in t.lots if x.saving_by_waiting and Decimal(x.saving_by_waiting) > 0),
                     key=lambda x: -Decimal(x.saving_by_waiting))
    others = [x for x in t.lots if x not in waiting]
    return _clean({
        "as_of": day(t.as_of),
        "financial_year": t.fy,
        "financial_year_ends": f"{day(t.fy_end)}, in {t.days_to_fy_end} days",
        "section_112A_exemption_for_long_term_equity_gains": {
            "limit": rupees(t.exemption_limit), "used_this_year": rupees(t.exemption_used), "left": rupees(t.exemption_left),
        },
        "tax_on_gains_already_realised_this_year": rupees(t.realised_tax),
        "open_lots": len(t.lots),
        "lots_where_waiting_lowers_tax_count": len(waiting),
        "lots_where_waiting_lowers_tax_listed": f"the {min(len(waiting), MAX_HOLDINGS)} with the largest saving"
        if len(waiting) > MAX_HOLDINGS else None,
        "lots_where_waiting_lowers_tax": [
            {
                "holding": x.symbol or x.name,
                "bought_on": day(x.acquired_on),
                "units": num(x.quantity, 4).rstrip("0").rstrip("."),
                "gain_at_todays_price": rupees(x.gain),
                "term_now": x.term_now.lower(),
                "if_sold_now": cost(x.tax_if_sold_now),
                "turns_long_term_on": f"{day(x.long_term_on)}, in {x.days_to_long_term} days",
                "if_sold_then_at_todays_price": cost(x.tax_if_sold_later),
                "tax_saved_by_waiting": rupees(x.saving_by_waiting),
            }
            for x in waiting[:MAX_HOLDINGS]
        ],
        "other_lots_count": len(others),
        "other_lots_already_long_term": sum(1 for x in others if x.term_now == "LONG"),
        "long_term_gains_that_fit_this_years_exemption": {
            "holdings_count": len(t.gain_harvest),
            "holdings": [h.symbol or h.name for h in t.gain_harvest],
            "total_gain": rupees(t.gain_harvest_total),
            "tax_if_all_sold": rupees(t.gain_harvest_tax),
        } if t.gain_harvest else None,
        "losses_on_hand": {
            "holdings_count": len(t.loss_harvest),
            "holdings": [h.symbol or h.name for h in t.loss_harvest],
            "total_loss": rupees(t.loss_harvest_total),
            "this_years_tax_lower_by_if_sold": rupees(t.loss_harvest_saving),
        } if t.loss_harvest else None,
        "holdings_without_a_price": t.unpriced,
        "assumptions": t.notes,
    })


def tax_facts(r) -> dict:
    s = r.summary
    return _clean({
        "financial_year": f"{r.fy} ({day(r.period_from)} to {day(r.period_to)})",
        "sales_in_year": len(r.lots),
        "classification_uncertain_for": sorted({x.symbol or x.name for x in r.lots if not x.classification_certain}),
        "buckets": [
            {
                "bucket": b.label,
                "rate": pct(b.rate_pct, 1) if b.rate_pct is not None else "your slab rate",
                "gains": rupees(b.gains),
                "losses": rupees(b.losses),
                "net": rupees(b.net),
                "losses_from_other_buckets_set_off": rupees(b.set_off) if Decimal(b.set_off) else None,
                "exemption_applied": rupees(b.exemption) if Decimal(b.exemption) else None,
                "taxable": rupees(b.taxable),
                "tax": rupees(b.tax),
            }
            for b in r.buckets
            if Decimal(b.gains) or Decimal(b.losses)
        ],
        "summary": {
            "section_112A_exemption_limit": rupees(s.exemption_limit),
            "section_112A_exemption_used": rupees(s.exemption_used),
            "special_rate_tax": rupees(s.special_rate_tax),
            "cess": rupees(s.cess),
            "total_estimated_tax": rupees(s.total_estimated_tax),
            "gains_added_to_slab_income": rupees(s.slab_income),
            "short_term_loss_carried_forward": rupees(s.short_term_loss_carried),
            "long_term_loss_carried_forward": rupees(s.long_term_loss_carried),
        },
        "notes": s.notes,
    })


# --- Prompt -----------------------------------------------------------------------------------------

TOPICS = {
    "health": "a health check of the user's current portfolio (risk, concentration, holdings that move together)",
    "suggestions": "what would happen to the portfolio's risk if new money went into broad categories (not specific stocks)",
    "tax_timing": "whether waiting for open lots to turn long-term would lower tax, and this year's exemption",
    "tax": "the capital-gains tax estimate for one financial year",
}

SYSTEM = """You explain figures from an Indian portfolio app to a retail investor in plain English.

Rules:
- Use only the facts given. Every number you write must appear in the facts, written the same way or rounded to fewer decimals. Do not calculate anything new: no sums, differences, ratios, averages, projections or targets, and no ratios in words either ("twice", "three times", "half as"). To compare two figures, give both and say "higher", "lower" or "much higher". Don't count items in a list yourself: use the counts given, and if none is given, don't state one. Lists may be shortened; say so when it matters.
- Write rupee amounts as in the facts ("Rs 1,25,000"), not in lakh or crore.
- Explain what the figures mean, briefly, the way a careful teacher would; define a term like volatility or beta in a few words the first time.
- This is educational analysis, not advice. Never tell the user to buy, sell, hold, add or exit anything, and never predict returns or prices. Conditional wording is fine ("if these were sold now, ...").
- Categories such as "Gold" or "Large caps" are broad categories, not product recommendations.
- No disclaimer, greeting or sign-off: the page already shows the disclaimer.
- Summary: two or three sentences. Points: two to five, each one short sentence or two."""


def user_message(topic: str, facts: dict) -> str:
    return f"Topic: {TOPICS[topic]}.\n\nFacts (JSON):\n{json.dumps(facts, ensure_ascii=False, indent=1)}"


def input_hash(topic: str, facts: dict) -> str:
    payload = json.dumps({"topic": topic, "prompt": PROMPT_VERSION, "model": MODEL, "facts": facts},
                         sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


# --- Asking Claude, checking, retrying ------------------------------------------------------------

Ask = Callable[[str, list[dict]], Awaitable[Explanation | None]]


@dataclass
class Outcome:
    status: str  # OK | REJECTED | UNAVAILABLE
    explanation: Explanation | None = None
    attempts: int = 0
    rejected: list[str] = field(default_factory=list)  # numbers / phrases from the last rejected answer


async def explain(topic: str, facts: dict, ask: Ask) -> Outcome:
    allowed = allowed_numbers(json.dumps(facts, ensure_ascii=False))
    messages = [{"role": "user", "content": user_message(topic, facts)}]
    bad: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        answer = await ask(SYSTEM, messages)
        if answer is None:
            return Outcome("UNAVAILABLE", attempts=attempt)
        text = "\n".join([answer.summary, *answer.points])
        numbers = unsupported_numbers(text, allowed)
        phrases = advice_phrases(text)
        ratios = ratio_phrases(text)
        if not numbers and not phrases and not ratios:
            return Outcome("OK", answer, attempt)
        bad = numbers + phrases + ratios
        log.warning("explain %s: attempt %d rejected: %s", topic, attempt, bad)
        problems = []
        if numbers:
            problems.append(f"these numbers are not in the facts: {', '.join(numbers)}")
        if phrases:
            problems.append(f"these phrases read as an instruction to trade: {'; '.join(phrases)}")
        if ratios:
            problems.append(f"these are ratios you computed: {'; '.join(ratios)}")
        messages += [
            {"role": "assistant", "content": answer.model_dump_json()},
            {"role": "user", "content": f"Rejected: {' and '.join(problems)}. Rewrite it following the rules, "
                                        "using only numbers that appear in the facts."},
        ]
    return Outcome("REJECTED", attempts=MAX_ATTEMPTS, rejected=bad)


async def claude_ask(system: str, messages: list[dict]) -> Explanation | None:  # pragma: no cover - network
    import anthropic

    from app.core.config import get_settings

    # The OS certificate store (same reason as services/imports/llm.py: antivirus HTTPS inspection).
    client = anthropic.AsyncAnthropic(
        api_key=get_settings().anthropic_api_key,
        http_client=anthropic.DefaultAsyncHttpxClient(verify=ssl.create_default_context()),
        timeout=60.0,
    )
    async with client:
        response = await client.messages.parse(
            model=MODEL,
            max_tokens=3000,
            output_config={"effort": "low"},  # rewording given facts, not a reasoning problem
            output_format=Explanation,
            system=system,
            messages=messages,
        )
    if response.stop_reason != "end_turn":
        return None  # refused or cut off
    return response.parsed_output
