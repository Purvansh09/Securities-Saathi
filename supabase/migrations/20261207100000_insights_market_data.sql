-- Phase 4 step 1: market data for Portfolio Insights (CLAUDE.md "Phase 4").
--
-- Shared reference data, not user data (rule 21): RLS is on, any signed-in user can read, and
-- only the sync/backfill jobs write (they connect as postgres and bypass RLS).

-- ---------------------------------------------------------------------------
-- Daily traded volume, from the bhavcopy. Feature for the volatility model (step 4).
-- Null for NAVs and for rows written before this column existed.
-- ---------------------------------------------------------------------------
alter table public.security_prices
  add column volume bigint check (volume >= 0);

-- ---------------------------------------------------------------------------
-- index_prices: benchmark index closes (Nifty 50). An index has no ISIN, so it is kept out of
-- securities, whose key is the ISIN (rule 3). Decided with the user on 2026-12-07.
-- ---------------------------------------------------------------------------
create table public.index_prices (
  index_name text not null,                       -- as NSE names it, e.g. 'Nifty 50'
  price_date date not null,
  close      numeric(20, 6) not null check (close > 0),
  source     text not null default 'NSE',
  created_at timestamptz not null default now(),
  primary key (index_name, price_date)
);

alter table public.index_prices enable row level security;
create policy index_prices_select on public.index_prices
  for select to authenticated using (true);

-- ---------------------------------------------------------------------------
-- price_flags: suspicious points in a price series, written by jobs/prices_backfill.py.
--   JUMP: a one-day move too large to be ordinary trading. Usually a split or bonus issue,
--         which the prices are NOT adjusted for yet, so later steps must not treat it as a return.
--   GAP:  the security has no price for several trading days before this one (suspension,
--         illiquidity), so the return across the gap is not a one-day return.
-- ---------------------------------------------------------------------------
create table public.price_flags (
  security_id uuid not null references public.securities (id) on delete cascade,
  price_date  date not null,                      -- the day whose return is suspect
  kind        text not null check (kind in ('JUMP', 'GAP')),
  prev_date   date not null,
  prev_price  numeric(20, 6) not null,
  price       numeric(20, 6) not null,
  log_return  numeric(12, 6) not null,
  missing_days integer not null default 0,        -- trading days with no price between prev_date and price_date
  created_at  timestamptz not null default now(),
  primary key (security_id, price_date, kind)
);

alter table public.price_flags enable row level security;
create policy price_flags_select on public.price_flags
  for select to authenticated using (true);

-- ---------------------------------------------------------------------------
-- insights_universe(): the ONE definition of which securities get ~2 years of price history.
-- Used by the daily prune (store.prune_prices) and the backfill. Nifty 500 stocks (flag set by
-- the daily sync from NSE's index list), every active NSE ETF, and anything ever traded.
-- The Nifty 50 benchmark lives in index_prices and is always kept.
-- ---------------------------------------------------------------------------
create function public.insights_universe()
returns table (security_id uuid)
language sql
stable
set search_path = public, pg_temp
as $$
  select s.id
  from public.securities s
  where s.is_active
    and ((s.type = 'STOCK' and s.metadata ->> 'nifty500' = 'true')
         or (s.type = 'ETF' and s.exchange = 'NSE'))
  union
  select distinct t.security_id
  from public.transactions t
$$;

-- Jobs only. Not an RPC endpoint (see 20260928134500_harden_functions.sql).
revoke execute on function public.insights_universe() from public, anon, authenticated;
