"""Phase 4 step 3: hold long or short? Tax timing for open lots. Pure, no DB, no clock.

Every number comes from the Phase 3 tax engine (rule 20: no thresholds of its own):
- whether a sale on a given date is short or long term: tax.engine.classify_lot;
- what a sale costs in tax: the *marginal* tax, i.e. summarize_year for the financial year with the
  sale added, minus the same year without it. So set-off against gains and losses already realised
  this year, and the s.112A exemption still unused, are applied exactly as the Tax page applies them.

Assumptions, stated to the user:
- "Later" uses today's price. This is not a forecast (rule 17); it isolates the effect of the
  calendar. If the price moves, the gain moves with it.
- Each lot is assessed as if it were the only thing sold. Under FIFO, selling N units of a security
  always sells its oldest lot first, so `units_before` says how many units would have to go first.
- Sale charges (brokerage, STT) aren't known in advance and aren't deducted.
- Slab-rate gains can't be turned into tax without the person's income; they're reported as the
  amount added to slab income instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.services.fifo import IST
from app.services.tax.engine import (
    AssetClass,
    LotTax,
    YearSummary,
    add_months,
    classify_lot,
    classify_security,
    financial_year,
    fy_bounds,
    summarize_year,
)
from app.services.tax.report import TaxedLot
from app.services.tax.rules import RULE_SETS
from app.services.valuation import Position, SecurityRef

_ZERO = Decimal(0)


@dataclass(frozen=True)
class TaxCost:
    """Marginal effect of one hypothetical sale on its financial year."""

    fy: str
    tax: Decimal  # flat-rate tax including cess; negative = the sale lowers this year's tax
    slab_income: Decimal  # change in income taxed at the person's slab rate


def total_tax(s: YearSummary) -> Decimal:
    return s.special_rate_tax + s.cess


def marginal(fy: str, realised: list[tuple[LotTax, Decimal]], extra: list[tuple[LotTax, Decimal]]) -> TaxCost:
    before = summarize_year(fy, realised)
    after = summarize_year(fy, realised + extra)
    return TaxCost(fy, total_tax(after) - total_tax(before), after.slab_income - before.slab_income)


def long_term_from(asset: AssetClass, acquired: date, as_of: date) -> date | None:
    """First sale date, on or after as_of, that classify_lot treats as long term; None if never
    (s.50AA). Candidates are the day after each rule set's holding period ends, so a future rule
    change is picked up from rules.py rather than assumed here."""
    if classify_lot(asset, acquired, as_of).term == "LONG":
        return as_of
    candidates = sorted(
        {add_months(acquired, m) + timedelta(days=1) for rs in RULE_SETS for m in (rs.months_listed, rs.months_other)}
    )
    for d in candidates:
        if d >= as_of and classify_lot(asset, acquired, d).term == "LONG":
            return d
    return None


@dataclass
class LotAdvice:
    security: SecurityRef
    asset: AssetClass
    position_in_fifo: int  # 1 = the oldest open lot, sold first
    units_before: Decimal  # units of older lots that a sale would use up first
    acquired: date
    quantity: Decimal
    cost: Decimal
    value: Decimal
    gain: Decimal
    now: LotTax
    now_cost: TaxCost
    long_term_on: date | None  # None: never long term (s.50AA)
    days_to_long_term: int | None
    later: LotTax | None
    later_cost: TaxCost | None
    code: str  # reason code, see advise()

    @property
    def saving_by_waiting(self) -> Decimal | None:
        """Flat-rate tax saved by selling on long_term_on instead of today. None when it can't be a
        single number: no later date, a loss (see the loss harvest instead), or slab-rate income on
        either side, which can't be netted against flat-rate tax without the person's slab."""
        if self.later_cost is None or self.gain <= 0:
            return None
        if self.now_cost.slab_income != 0 or self.later_cost.slab_income != 0:
            return None
        return self.now_cost.tax - self.later_cost.tax


@dataclass
class Harvest:
    """A FIFO prefix of one security's lots: the units that can be sold without touching a lot of
    a different kind (e.g. the long-term lots before the first short-term one)."""

    security: SecurityRef
    units: Decimal
    gain: Decimal  # negative for a loss harvest
    lots: int


@dataclass
class TaxTimingResult:
    as_of: date
    fy: str
    fy_end: date
    days_to_fy_end: int
    lots: list[LotAdvice]
    unpriced: list[SecurityRef]
    exemption_limit: Decimal
    exemption_used: Decimal  # by sales already made this financial year
    realised_tax: Decimal  # this year's flat-rate tax so far, with cess
    gain_harvest: list[Harvest]
    gain_harvest_total: Decimal
    gain_harvest_tax: Decimal  # tax if all of gain_harvest were sold now
    loss_harvest: list[Harvest]
    loss_harvest_total: Decimal  # negative
    loss_harvest_saving: Decimal  # this year's tax reduction if all loss_harvest were sold now
    notes: list[str] = field(default_factory=list)


def _realised(lots: list[TaxedLot], fy: str) -> list[tuple[LotTax, Decimal]]:
    return [(t.tax, t.match.gain) for t in lots if t.fy == fy]


def advise(positions: list[Position], realised: list[TaxedLot], as_of: date) -> TaxTimingResult:
    fy = financial_year(as_of)
    _, fy_end = fy_bounds(fy)
    this_year = _realised(realised, fy)
    base = summarize_year(fy, this_year)

    lots: list[LotAdvice] = []
    unpriced: list[SecurityRef] = []
    gain_harvest: list[Harvest] = []
    loss_harvest: list[Harvest] = []

    for p in positions:
        if not p.is_open:
            continue
        if p.quote is None:
            unpriced.append(p.security)
            continue
        sec = p.security
        asset = classify_security(sec.type, sec.name, sec.metadata, sec.exchange)
        price = p.quote.price
        before = _ZERO
        sec_lots: list[LotAdvice] = []
        for i, lot in enumerate(p.fifo.open_lots, start=1):
            acquired = lot.acquired_at.astimezone(IST).date()
            value = lot.quantity * price
            gain = value - lot.cost
            now = classify_lot(asset, acquired, as_of)
            now_cost = marginal(fy, this_year, [(now, gain)])
            lt_on = long_term_from(asset, acquired, as_of)
            later = later_cost = None
            if lt_on is not None and lt_on > as_of:
                later = classify_lot(asset, acquired, lt_on)
                later_fy = financial_year(lt_on)
                later_cost = marginal(later_fy, _realised(realised, later_fy), [(later, gain)])

            if lt_on is None:
                code = "ALWAYS_SHORT_TERM"
            elif lt_on == as_of:
                code = "LONG_TERM_GAIN" if gain > 0 else "LONG_TERM_LOSS"
            elif gain <= 0:
                code = "SHORT_TERM_LOSS"
            elif later_cost is not None and later_cost.tax < now_cost.tax:
                code = "WAIT_FOR_LONG_TERM"
            elif later_cost is not None and later_cost.slab_income < now_cost.slab_income:
                code = "WAIT_FOR_LONG_TERM_SLAB"  # saves slab-rate tax we can't put a number on
            else:
                code = "NO_SAVING_FROM_WAITING"

            advice = LotAdvice(
                security=sec, asset=asset, position_in_fifo=i, units_before=before, acquired=acquired,
                quantity=lot.quantity, cost=lot.cost, value=value, gain=gain,
                now=now, now_cost=now_cost, long_term_on=lt_on,
                days_to_long_term=None if lt_on is None else (lt_on - as_of).days,
                later=later, later_cost=later_cost, code=code,
            )
            sec_lots.append(advice)
            before += lot.quantity

        lots += sec_lots
        # FIFO prefixes: long-term equity gains (exemption harvesting) and losses (loss harvesting).
        g = _prefix(sec, sec_lots, lambda a: a.code == "LONG_TERM_GAIN" and a.now.category == "EQUITY")
        if g:
            gain_harvest.append(g)
        lh = _prefix(sec, sec_lots, lambda a: a.gain < 0)
        if lh:
            loss_harvest.append(lh)

    def sales(harvests: list[Harvest]) -> list[tuple[LotTax, Decimal]]:
        """The lots each harvest would sell: the first h.lots open lots of that security."""
        out = []
        for h in harvests:
            prefix = [a for a in lots if a.security.security_id == h.security.security_id][: h.lots]
            out += [(a.now, a.gain) for a in prefix]
        return out

    gain_total = sum((h.gain for h in gain_harvest), _ZERO)
    gain_tax = marginal(fy, this_year, sales(gain_harvest)).tax if gain_harvest else _ZERO
    loss_total = sum((h.gain for h in loss_harvest), _ZERO)
    loss_saving = -marginal(fy, this_year, sales(loss_harvest)).tax if loss_harvest else _ZERO

    notes = [
        "“Later” assumes today's price: this shows the effect of waiting, not a forecast of the price.",
        "Each lot is shown as if sold on its own. Under FIFO, selling a security always sells its oldest units first.",
        "Brokerage, STT and other sale charges aren't deducted.",
        "Slab-rate gains are shown as income added to your slab, since the tax depends on your other income.",
    ]
    if loss_harvest and loss_saving == 0:
        notes.append("Selling at a loss saves no tax this year unless you have gains to set it off against; unused losses can be carried forward for 8 years if you file on time.")

    return TaxTimingResult(
        as_of=as_of, fy=fy, fy_end=fy_end, days_to_fy_end=(fy_end - as_of).days,
        lots=lots, unpriced=unpriced,
        exemption_limit=base.exemption_limit, exemption_used=base.exemption_used, realised_tax=total_tax(base),
        gain_harvest=gain_harvest, gain_harvest_total=gain_total, gain_harvest_tax=gain_tax,
        loss_harvest=loss_harvest, loss_harvest_total=loss_total, loss_harvest_saving=loss_saving,
        notes=notes,
    )


def _prefix(sec: SecurityRef, sec_lots: list[LotAdvice], keep) -> Harvest | None:
    units, gain, n = _ZERO, _ZERO, 0
    for a in sec_lots:
        if not keep(a):
            break
        units += a.quantity
        gain += a.gain
        n += 1
    return Harvest(sec, units, gain, n) if n else None
