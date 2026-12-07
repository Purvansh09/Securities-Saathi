"""GET /insights/health (Phase 4 step 2), /tax-timing (step 3), /news (step 5), /suggestions (step 6);
POST /insights/explain (step 7); GET /insights/evaluation (step 8).

Reads the caller's ledger (same rows as the holdings page), the stored price history from the
backfill, and the Nifty 50 closes; the maths is in services/insights/health.py. Nothing is
predicted and nothing is stored (rule 17: description, not forecasting).
"""

from datetime import date, timedelta
from typing import Literal
from decimal import Decimal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Query

from app.api.v1.portfolio import _s, build_positions, fetch_ledger, today_ist
from app.api.v1.tax import capital_gains
from app.core.auth import get_current_user_id
from app.core.db import get_db
from app.schemas.insights import (
    GrowthPoint,
    BacktestEval,
    CategoryOption,
    ClusterEval,
    EvaluationReport,
    StrategyEval,
    ThresholdEval,
    VolatilityEval,
    VolModelEval,
    ExplainRequest,
    ExplainResponse,
    MixOut,
    MixPart,
    PortfolioRiskOut,
    SuggestionsReport,
    Clusters,
    Concentration,
    CorrelationGroup,
    Finding,
    HarvestOut,
    Headline,
    HealthReport,
    HoldingHealth,
    HoldingNews,
    LotTiming,
    NewsReport,
    RiskSummary,
    TaxCostOut,
    TaxTimingReport,
    VolForecastInfo,
    Weighted,
)
from app.core.config import get_settings
from app.services.insights import explain, health, optimizer, tax_timing
from app.services.tax.report import taxed_lots
from app.services.tax.rules import RULES_VERIFIED_ON

router = APIRouter(prefix="/insights", tags=["insights"])

BENCHMARK = "Nifty 50"
PERIODS = {"1y": health.TRADING_DAYS, "2y": 2 * health.TRADING_DAYS}


def _f(x: float | None, scale: float = 1.0, dp: int = 4) -> str | None:
    if x is None:
        return None
    v = round(x * scale, dp)
    return f"{0.0 if v == 0 else v:.{dp}f}"  # never "-0.0000"


def _pct(x: float | None) -> str | None:
    return _f(x, 100)


def _risk(vol, b, dd: health.Drawdown | None, calendar: list[date]) -> RiskSummary:
    return RiskSummary(
        volatility_pct=_pct(vol),
        beta=_f(b),
        max_drawdown_pct=_pct(dd.depth if dd else None),
        drawdown_peak=calendar[dd.peak_index] if dd and dd.depth > 0 else None,
        drawdown_trough=calendar[dd.trough_index] if dd and dd.depth > 0 else None,
    )


async def _calendar(conn: asyncpg.Connection, as_of: date, returns: int) -> tuple[list[date], dict]:
    """The trading-day calendar: the last N+1 days the Nifty 50 closed (N returns), and its closes."""
    rows = await conn.fetch(
        """
        select price_date, close from public.index_prices
        where index_name = $1 and price_date <= $2
        order by price_date desc limit $3
        """,
        BENCHMARK,
        as_of,
        returns + 1,
    )
    return sorted(r["price_date"] for r in rows), {r["price_date"]: r["close"] for r in rows}


async def _history(conn: asyncpg.Connection, ids: list, calendar: list[date]) -> tuple[dict, dict]:
    """Prices and JUMP/GAP-flagged days (price_flags) per security id inside the calendar."""
    prices: dict = {i: [] for i in ids}
    flagged: dict = {i: set() for i in ids}
    if calendar and ids:
        for r in await conn.fetch(
            """
            select security_id, price_date, price from public.security_prices
            where security_id = any($1::uuid[]) and price_date between $2 and $3
            """,
            ids,
            calendar[0],
            calendar[-1],
        ):
            prices[r["security_id"]].append((r["price_date"], r["price"]))
        for r in await conn.fetch(
            """
            select security_id, price_date from public.price_flags
            where security_id = any($1::uuid[]) and price_date between $2 and $3
            """,
            ids,
            calendar[0],
            calendar[-1],
        ):
            flagged[r["security_id"]].add(r["price_date"])
    return prices, flagged


async def _forecasts(conn: asyncpg.Connection, ids: list):
    """Latest volatility forecasts (jobs/volatility.py), from the model its own evaluation selected."""
    run = await conn.fetchrow(
        """
        select id, selected_model, data_to, params, metrics from public.model_runs
        where job = 'volatility' and selected_model is not null
        order by finished_at desc limit 1
        """
    )
    out: dict = {}
    if run and ids:
        for r in await conn.fetch(
            """
            select security_id, vol_annual from public.vol_forecasts
            where run_id = $1 and model = $2 and security_id = any($3::uuid[])
            """,
            run["id"],
            run["selected_model"],
            ids,
        ):
            out[r["security_id"]] = float(r["vol_annual"])
    return run, out



@router.get("/health", response_model=HealthReport)
async def get_health(
    period: str = Query(default="1y", pattern="^(1y|2y)$"),
    user_id: UUID = Depends(get_current_user_id),
    conn: asyncpg.Connection = Depends(get_db),
) -> HealthReport:
    as_of = today_ist()
    positions = [p for p in build_positions(await fetch_ledger(conn, user_id), as_of) if p.is_open]

    calendar, closes = await _calendar(conn, as_of, PERIODS[period])
    ids = [p.security.security_id for p in positions]
    prices, flagged = await _history(conn, ids, calendar)
    run, forecast_by_id = await _forecasts(conn, ids)

    inputs = [
        health.HoldingIn(
            key=p.security.isin,
            name=p.security.name,
            type=p.security.type,
            sector=p.security.sector,
            value=p.value,
            prices=prices[p.security.security_id],
            flagged=flagged[p.security.security_id],
        )
        for p in positions
    ]
    res = health.analyse(
        inputs,
        calendar,
        closes,
        {p.security.isin: forecast_by_id[p.security.security_id] for p in positions if p.security.security_id in forecast_by_id},
    )
    forecast = None
    if run:
        scores = ((run["metrics"] or {}).get("models") or {}).get(run["selected_model"], {})
        forecast = VolForecastInfo(
            model=run["selected_model"],
            as_of=run["data_to"],
            horizon_days=int((run["params"] or {}).get("horizon_days", 21)),
            run_id=str(run["id"]),
            portfolio_volatility_pct=_pct(res.portfolio_forecast_volatility),
            qlike=_f(scores.get("qlike")),
            qlike_vs_trailing_pct=_f(scores.get("qlike_vs_trailing_pct"), dp=2),
            mae_vol_pts=_f(scores.get("mae_vol_pts"), dp=2),
        )

    by_isin = {p.security.isin: p.security for p in positions}
    order = sorted(range(len(inputs)), key=lambda j: (-res.holdings[j].weight, inputs[j].key))
    largest = res.holdings[order[0]] if order else None

    return HealthReport(
        as_of=as_of,
        period=period,
        start_date=calendar[0] if calendar else None,
        end_date=calendar[-1] if calendar else None,
        trading_days=max(len(calendar) - 1, 0),
        min_observations=health.MIN_OBSERVATIONS,
        value_covered_pct=_pct(res.covered_weight),
        portfolio=_risk(res.portfolio_volatility, res.portfolio_beta, res.portfolio_drawdown, calendar),
        benchmark=_risk(res.market_volatility, 1.0 if res.market_volatility else None, res.market_drawdown, calendar),
        benchmark_name=BENCHMARK,
        concentration=Concentration(
            holdings_count=len(inputs),
            effective_holdings=_f(res.effective_holdings, dp=2),
            largest_holding=Weighted(key=largest.key, name=by_isin[largest.key].name, weight_pct=_pct(largest.weight))
            if largest
            else None,
            top5_weight_pct=_pct(res.top5_weight),
            largest_sector=Weighted(key=res.largest_sector[0], weight_pct=_pct(res.largest_sector[1]))
            if res.largest_sector
            else None,
            asset_classes=[Weighted(key=k, weight_pct=_pct(w)) for k, w in res.asset_classes],
        ),
        clusters=Clusters(
            min_correlation=_f(health.CLUSTER_MIN_CORRELATION, dp=2),
            shrinkage=_f(res.shrinkage),
            holdings_analysed=sum(1 for k in res.holdings if k.analysed),
            groups=[
                CorrelationGroup(isins=g.members, weight_pct=_pct(g.weight), avg_correlation=_f(g.avg_correlation))
                for g in res.groups
            ],
        ),
        holdings=[
            HoldingHealth(
                isin=k.key,
                symbol=by_isin[k.key].symbol,
                name=by_isin[k.key].name,
                type=by_isin[k.key].type,
                weight_pct=_pct(k.weight),
                analysed=k.analysed,
                observations=k.observations,
                excluded_returns=k.excluded_returns,
                volatility_pct=_pct(k.volatility),
                beta=_f(k.beta),
                max_drawdown_pct=_pct(k.drawdown.depth if k.drawdown else None),
                group=k.group,
                forecast_volatility_pct=_pct(k.forecast_volatility),
            )
            for k in (res.holdings[j] for j in order)
        ],
        findings=[
            Finding(code=f.code, isins=f.keys, numbers={k: _f(v, dp=4) for k, v in f.numbers.items()})
            for f in res.findings
        ],
        forecast=forecast,
        growth=_growth(calendar, res.portfolio_growth, res.market_growth),
    )


def _growth(calendar: list[date], portfolio: list[float] | None, market: list[float] | None) -> list[GrowthPoint]:
    if portfolio is None and market is None:
        return []
    return [
        GrowthPoint(
            date=d,
            portfolio=_f(portfolio[i], dp=2) if portfolio else None,
            benchmark=_f(market[i], dp=2) if market else None,
        )
        for i, d in enumerate(calendar)
    ]


def _cost(c: tax_timing.TaxCost | None) -> TaxCostOut | None:
    return None if c is None else TaxCostOut(fy=c.fy, tax=_s(c.tax), slab_income=_s(c.slab_income))


def _rate(r) -> str | None:
    return None if r is None else f"{r.normalize():f}"


def _harvest(h: tax_timing.Harvest) -> HarvestOut:
    return HarvestOut(isin=h.security.isin, symbol=h.security.symbol, name=h.security.name, units=_s(h.units), lots=h.lots, gain=_s(h.gain))


@router.get("/tax-timing", response_model=TaxTimingReport)
async def get_tax_timing(
    user_id: UUID = Depends(get_current_user_id),
    conn: asyncpg.Connection = Depends(get_db),
) -> TaxTimingReport:
    """For each open lot: short or long term today, when it turns long term, and the tax if sold
    now vs then at today's price; plus how much of this year's s.112A exemption is left and which
    gains or losses could use it. All tax figures come from services/tax (rule 20)."""
    as_of = today_ist()
    positions = build_positions(await fetch_ledger(conn, user_id), as_of)
    res = tax_timing.advise(positions, taxed_lots(positions), as_of)

    # Soonest to turn long term first, then already long term, then never.
    def order(a: tax_timing.LotAdvice):
        d = a.days_to_long_term
        return (0 if d and d > 0 else 1 if d == 0 else 2, d or 0, a.security.isin, a.position_in_fifo)

    return TaxTimingReport(
        as_of=res.as_of,
        fy=res.fy,
        fy_end=res.fy_end,
        days_to_fy_end=res.days_to_fy_end,
        exemption_limit=_s(res.exemption_limit),
        exemption_used=_s(res.exemption_used),
        exemption_left=_s(res.exemption_limit - res.exemption_used),
        realised_tax=_s(res.realised_tax),
        lots=[
            LotTiming(
                isin=a.security.isin, symbol=a.security.symbol, name=a.security.name, type=a.security.type,
                asset_basis=a.asset.basis, classification_certain=a.asset.certain,
                position_in_fifo=a.position_in_fifo, units_before=_s(a.units_before), acquired_on=a.acquired,
                quantity=_s(a.quantity), cost=_s(a.cost), value=_s(a.value), gain=_s(a.gain),
                term_now=a.now.term, rule_now=a.now.rule, rate_now_pct=_rate(a.now.rate),
                tax_if_sold_now=_cost(a.now_cost), long_term_on=a.long_term_on,
                days_to_long_term=a.days_to_long_term, rule_later=a.later.rule if a.later else None,
                tax_if_sold_later=_cost(a.later_cost),
                saving_by_waiting=_s(a.saving_by_waiting), code=a.code,
            )
            for a in sorted(res.lots, key=order)
        ],
        unpriced=[s.name for s in res.unpriced],
        gain_harvest=[_harvest(h) for h in res.gain_harvest],
        gain_harvest_total=_s(res.gain_harvest_total),
        gain_harvest_tax=_s(res.gain_harvest_tax),
        loss_harvest=[_harvest(h) for h in res.loss_harvest],
        loss_harvest_total=_s(res.loss_harvest_total),
        loss_harvest_saving=_s(res.loss_harvest_saving),
        notes=res.notes,
        rules_verified_on=RULES_VERIFIED_ON,
    )


# --- News sentiment (step 5) ------------------------------------------------------------------

SENTIMENT_MODEL = "ProsusAI/finbert"
NEWS_PROVIDER = "GDELT Project (gdeltproject.org)"
LATEST_HEADLINES = 5


@router.get("/news", response_model=NewsReport)
async def get_news(
    days: int = Query(30, ge=7, le=90),
    user_id: UUID = Depends(get_current_user_id),
    conn: asyncpg.Connection = Depends(get_db),
) -> NewsReport:
    """Recent headlines and FinBERT tone for each held stock. Written by jobs/news.py and
    jobs/sentiment.py; this only reads. Rule 17: tone of headlines, not a buy/sell signal."""
    as_of = today_ist()
    positions = [p for p in build_positions(await fetch_ledger(conn, user_id), as_of) if p.is_open]
    ids = [p.security.security_id for p in positions]
    since = as_of - timedelta(days=days)

    # A stock is "tracked" once the fetcher has queried it at least once.
    tracked = {r["security_id"] for r in await conn.fetch(
        "select distinct security_id from public.news_fetches where security_id = any($1::uuid[])", ids)}
    last_fetched = await conn.fetchval("select max(fetched_at) from public.news_fetches")
    rows = await conn.fetch(
        """
        select n.security_id, n.title, n.url, n.source_domain, n.published_at, s.label, s.score
        from public.news_items n
        left join public.sentiment_scores s on s.news_item_id = n.id and s.model = $3
        where n.security_id = any($1::uuid[]) and n.published_at >= $2::date
        order by n.published_at desc
        """,
        ids, since, SENTIMENT_MODEL,
    )
    by_sec: dict = {}
    for r in rows:
        by_sec.setdefault(r["security_id"], []).append(r)

    out = []
    for p in positions:
        sec = p.security
        items = by_sec.get(sec.security_id, [])
        scored = [r for r in items if r["score"] is not None]
        counts = {k: sum(1 for r in scored if r["label"] == k) for k in ("positive", "negative", "neutral")}
        is_tracked = sec.type == "STOCK" and sec.security_id in tracked
        status = "NOT_TRACKED" if not is_tracked else "OK" if scored else "NO_RECENT_NEWS"
        avg = sum(float(r["score"]) for r in scored) / len(scored) if scored else None
        out.append(HoldingNews(
            isin=sec.isin, symbol=sec.symbol, name=sec.name, type=sec.type, status=status,
            headlines_in_window=len(items), scored_in_window=len(scored), average_score=_f(avg),
            **counts,
            latest=[
                Headline(title=r["title"], url=r["url"], source=r["source_domain"], published_at=r["published_at"],
                         label=r["label"], score=_f(float(r["score"])) if r["score"] is not None else None)
                for r in items[:LATEST_HEADLINES]
            ],
        ))
    # Tracked stocks with news first (most headlines first), then no news, then untracked.
    rank = {"OK": 0, "NO_RECENT_NEWS": 1, "NOT_TRACKED": 2}
    out.sort(key=lambda h: (rank[h.status], -h.headlines_in_window, h.name))
    return NewsReport(as_of=as_of, window_days=days, model=SENTIMENT_MODEL, provider=NEWS_PROVIDER,
                      last_fetched_at=last_fetched, holdings=out)


# --- What to add next (step 6) ----------------------------------------------------------------


def _prisk(r: optimizer.PortfolioRisk | None) -> PortfolioRiskOut | None:
    if r is None:
        return None
    return PortfolioRiskOut(
        estimated_volatility_pct=_pct(r.estimated_volatility),
        historical_volatility_pct=_pct(r.historical_volatility),
        max_drawdown_pct=_pct(r.max_drawdown),
    )


def _change(before: optimizer.PortfolioRisk | None, after: optimizer.PortfolioRisk | None) -> str | None:
    if before is None or after is None or before.estimated_volatility is None:
        return None
    return _f(after.estimated_volatility - before.estimated_volatility, 100, dp=2)


@router.get("/suggestions", response_model=SuggestionsReport)
async def get_suggestions(
    period: str = Query(default="1y", pattern="^(1y|2y)$"),
    add_pct: Literal["5", "10", "20", "30"] = Query(default="10", description="new money as % of today's portfolio value"),
    user_id: UUID = Depends(get_current_user_id),
    conn: asyncpg.Connection = Depends(get_db),
) -> SuggestionsReport:
    """How adding money to each broad category would change the portfolio's estimated volatility,
    and the lowest-volatility mix of categories. Categories, not stock picks (rule 18); no return
    estimates anywhere (rule 17). Maths in services/insights/optimizer.py."""
    add_share = int(add_pct) / 100
    as_of = today_ist()
    positions = [p for p in build_positions(await fetch_ledger(conn, user_id), as_of) if p.is_open]

    cand_rows = await conn.fetch(
        "select id, isin from public.securities where isin = any($1::text[])", [c.isin for c in optimizer.CANDIDATES]
    )
    cand_id = {r["isin"]: r["id"] for r in cand_rows}
    candidates = [c for c in optimizer.CANDIDATES if c.isin in cand_id]

    calendar, _ = await _calendar(conn, as_of, PERIODS[period])
    ids = list({*(p.security.security_id for p in positions), *cand_id.values()})
    prices, flagged = await _history(conn, ids, calendar)
    run, fc = await _forecasts(conn, ids)

    def series(key, sid, value):
        return optimizer.Series(key, value, prices.get(sid, []), flagged.get(sid, set()), fc.get(sid))

    res = optimizer.suggest(
        [series(p.security.isin, p.security.security_id, float(p.value)) for p in positions],
        [(c, series(c.isin, cand_id[c.isin], 0.0)) for c in candidates],
        calendar,
        add_share,
    )
    total = sum((p.value for p in positions), Decimal(0))
    options = sorted(
        res.candidates,
        key=lambda c: (c.after is None, c.after.estimated_volatility if c.after else 0, c.candidate.category),
    )
    by_isin = {c.isin: c for c in candidates}
    mix = None
    if res.mix:
        mix = MixOut(
            parts=[
                MixPart(category=by_isin[i].category, proxy_isin=i, share_of_new_money_pct=_pct(w))
                for i, w in sorted(res.mix.weights.items(), key=lambda kv: -kv[1])
            ],
            after=_prisk(res.mix.after),
            estimated_volatility_change_pts=_change(res.before, res.mix.after),
            cap_per_category_pct=_pct(optimizer.MIX_CAP),
        )
    return SuggestionsReport(
        as_of=as_of,
        period=period,
        start_date=calendar[0] if calendar else None,
        end_date=calendar[-1] if calendar else None,
        add_pct=_f(add_share, 100, dp=0),
        add_amount=_s(total * Decimal(add_pct) / 100),
        value_covered_pct=_pct(res.covered_weight) if positions else None,
        holdings_analysed=res.holdings_analysed,
        shrinkage=_f(res.shrinkage),
        forecast_model=run["selected_model"] if run else None,
        before=_prisk(res.before),
        options=[
            CategoryOption(
                category=c.candidate.category,
                asset_class=c.candidate.asset_class,
                proxy_isin=c.candidate.isin,
                proxy_symbol=c.candidate.proxy_symbol,
                analysed=c.analysed,
                volatility_pct=_pct(c.volatility),
                correlation_with_portfolio=_f(c.correlation_with_portfolio),
                after=_prisk(c.after),
                estimated_volatility_change_pts=_change(res.before, c.after),
                already_held_pct=_pct(c.already_held_weight),
                code=c.code,
                headline=c.headline,
            )
            for c in options
        ],
        mix=mix,
        notes=res.notes,
    )


# --- Plain-language explanations (step 7) ---------------------------------------------------------


def get_explainer() -> explain.Ask | None:
    """Claude, or None when no API key is configured. A dependency so tests can swap in a fake."""
    return explain.claude_ask if get_settings().anthropic_api_key else None


@router.post("/explain", response_model=ExplainResponse)
async def post_explain(
    body: ExplainRequest,
    user_id: UUID = Depends(get_current_user_id),
    conn: asyncpg.Connection = Depends(get_db),
    ask: explain.Ask | None = Depends(get_explainer),
) -> ExplainResponse:
    """Claude's plain-language reading of one insights tab (or the Phase 3 tax report). The report is
    recomputed here, exactly as its own endpoint does, and reduced to labelled figures; Claude may
    only reword them (rule 16), and any answer with a number not in those figures is rejected.
    POST, not GET: it is an explicit user action that can cost an API call."""
    if body.topic == "health":
        r = await get_health(period=body.period, user_id=user_id, conn=conn)
        facts = explain.health_facts(r) if r.concentration.holdings_count else None
    elif body.topic == "suggestions":
        r = await get_suggestions(period=body.period, add_pct=body.add_pct, user_id=user_id, conn=conn)
        facts = explain.suggestions_facts(r) if r.before else None
    elif body.topic == "tax_timing":
        r = await get_tax_timing(user_id=user_id, conn=conn)
        facts = explain.tax_timing_facts(r) if r.lots else None
    else:
        r = await capital_gains(fy=body.fy, user_id=user_id, conn=conn)
        facts = explain.tax_facts(r) if r.lots else None

    if facts is None:
        return ExplainResponse(topic=body.topic, status="NOTHING_TO_EXPLAIN")

    key = explain.input_hash(body.topic, facts)
    hit = await conn.fetchrow(
        """
        select summary, points, model, created_at, attempts from public.insight_explanations
        where user_id = $1 and input_hash = $2
        """,
        user_id,
        key,
    )
    if hit:
        return ExplainResponse(
            topic=body.topic, status="OK", summary=hit["summary"], points=list(hit["points"]), model=hit["model"],
            cached=True, created_at=hit["created_at"], attempts=hit["attempts"], facts=facts,
        )
    if ask is None:
        return ExplainResponse(topic=body.topic, status="UNAVAILABLE", facts=facts)

    try:
        out = await explain.explain(body.topic, facts, ask)
    except Exception:  # noqa: BLE001 - any API/network failure: the page still has its own figures
        return ExplainResponse(topic=body.topic, status="UNAVAILABLE", facts=facts)
    if out.status != "OK":
        return ExplainResponse(topic=body.topic, status=out.status, attempts=out.attempts, facts=facts)

    e = out.explanation
    created = await conn.fetchval(
        """
        insert into public.insight_explanations (user_id, topic, input_hash, model, summary, points, attempts)
        values ($1, $2, $3, $4, $5, $6, $7)
        on conflict (user_id, input_hash) do update set summary = excluded.summary
        returning created_at
        """,
        user_id, body.topic, key, explain.MODEL, e.summary, e.points, out.attempts,
    )
    return ExplainResponse(
        topic=body.topic, status="OK", summary=e.summary, points=e.points, model=explain.MODEL,
        created_at=created, attempts=out.attempts, facts=facts,
    )


# --- Evaluation (step 8) ------------------------------------------------------------------------


def _strategy(key: str, m: dict) -> StrategyEval:
    return StrategyEval(
        key=key, n=m["n"],
        vol_change_pts_mean=_f(m["vol_change_pts_mean"], dp=2), vol_change_pts_median=_f(m["vol_change_pts_median"], dp=2),
        lowered_vol_pct=_f(m["lowered_vol_share"], 100, dp=1), dd_change_pts_mean=_f(m["dd_change_pts_mean"], dp=2),
        lowered_dd_pct=_f(m["lowered_dd_share"], 100, dp=1),
    )


def _volatility_eval(run) -> VolatilityEval:
    m = run["metrics"] or {}
    models = []
    for name, x in (m.get("models") or {}).items():
        by = x.get("by_type") or {}
        models.append(VolModelEval(
            model=name, qlike=_f(x.get("qlike")), qlike_median=_f(x.get("qlike_median")),
            qlike_vs_trailing_pct=_f(x.get("qlike_vs_trailing_pct"), dp=2), mae_vol_pts=_f(x.get("mae_vol_pts"), dp=2),
            mae_vs_trailing_pct=_f(x.get("mae_vs_trailing_pct"), dp=2),
            stock_qlike=_f((by.get("STOCK") or {}).get("qlike")), etf_qlike=_f((by.get("ETF") or {}).get("qlike")),
        ))
    models.sort(key=lambda v: float(v.qlike) if v.qlike else 9e9)
    return VolatilityEval(
        run_id=str(run["id"]), finished_at=run["finished_at"], eval_from=run["eval_from"], eval_to=run["eval_to"],
        n=m.get("n"), securities=m.get("securities"), origins=m.get("origins"), selected_model=run["selected_model"],
        models=models, sentiment_ablation=m.get("sentiment_ablation"),
    )


def _backtest_eval(run) -> BacktestEval:
    m, p = run["metrics"], run["params"] or {}
    s, c = m["suggestions"], m["clustering"]
    order = ("best", "lowest_estimate", "mix", "nifty50", "lowest_own_vol", "random_category")
    clustering = []
    for v in ("stocks_and_etfs", "stocks_only"):
        x = c.get(v)
        if not x:
            continue
        fc = x["future_correlation"]
        clustering.append(ClusterEval(
            variant=v, portfolios=x["portfolios"], groups_mean=_f(x["groups_mean"], dp=2),
            multi_member_groups=x["multi_member_groups"], etf_only_groups=x["etf_only_groups"],
            with_a_group=x["with_a_multi_member_group"],
            engine_within=_f(fc["engine"]["within"], dp=2), engine_between=_f(fc["engine"]["between"], dp=2),
            sector_within=_f(fc["sector"]["within"], dp=2), sector_between=_f(fc["sector"]["between"], dp=2),
            ari_next_window=_f(x["ari_next_window_mean"], dp=2), ari_n=x["ari_next_window_n"],
        ))
    d = s["lowest_estimate_vs_calmest"]
    chosen_on = p.get("headline_rule_chosen_on_data_to")
    return BacktestEval(
        run_id=str(run["id"]), finished_at=run["finished_at"], eval_from=run["eval_from"], eval_to=run["eval_to"],
        horizon_days=p["horizon_days"], step_days=p["step_days"], history_days=p["history_days"],
        add_pct=_f(p["add_share"], 100, dp=0), cases=s["cases"],
        strategies=[_strategy(k, s["strategies"][k]) for k in order if s["strategies"].get(k)],
        by_kind=[_strategy(k, v) for k, v in s["by_kind"].items()],
        best_beats_pct={k: _f(v, 100, dp=1) for k, v in s["best_beats"].items()},
        ranking_engine=_f(s["ranking_spearman"]["engine"], dp=2),
        ranking_own_volatility=_f(s["ranking_spearman"]["own_volatility"], dp=2),
        predicted_change_pts=_f(s["prediction_pts"]["predicted_mean"], dp=2),
        realised_change_pts=_f(s["prediction_pts"]["realised_mean"], dp=2),
        prediction_mae_pts=_f(s["prediction_pts"]["mae"], dp=2),
        disagree_n=d["n"], disagree_estimate_better_pct=_f(d["estimate_better_share"], 100, dp=1),
        disagree_diff_pts=_f(d["vol_diff_pts_mean"], dp=2), headline_missing=s.get("headline_missing", 0),
        headline_rule_in_sample=bool(chosen_on and run["eval_to"] and run["eval_to"].isoformat() <= chosen_on),
        chosen=s["chosen"], volatility_input=p.get("volatility_input", ""),
        cluster_portfolio_size=c["portfolio_size"], cluster_min_correlation=_f(c["min_correlation"], dp=2),
        clustering=clustering,
        thresholds=[
            ThresholdEval(threshold=k, with_a_group=v["with_a_group"], future_within=_f(v["future_within"], dp=2),
                          future_between=_f(v["future_between"], dp=2))
            for k, v in (c.get("stocks_only_thresholds") or {}).items()
        ],
    )


@router.get("/evaluation", response_model=EvaluationReport)
async def get_evaluation(
    user_id: UUID = Depends(get_current_user_id),  # signed-in users only, though nothing here is per user
    conn: asyncpg.Connection = Depends(get_db),
) -> EvaluationReport:
    """The latest walk-forward results: step 4's volatility models (and step 5's sentiment ablation)
    and step 8's backtest of "what to add" and of the correlation clustering. Read from model_runs,
    written by jobs/volatility.py and jobs/backtest.py (rule 19: reported whether or not they flatter)."""
    latest = {
        r["job"]: r
        for r in await conn.fetch(
            """
            select distinct on (job) id, job, finished_at, eval_from, eval_to, params, metrics, selected_model
            from public.model_runs where job in ('volatility', 'backtest')
            order by job, finished_at desc
            """
        )
    }
    return EvaluationReport(
        volatility=_volatility_eval(latest["volatility"]) if "volatility" in latest else None,
        backtest=_backtest_eval(latest["backtest"]) if "backtest" in latest else None,
    )
