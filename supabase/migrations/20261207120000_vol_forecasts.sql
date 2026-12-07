-- Phase 4 step 4: volatility forecasts and the model-run log (CLAUDE.md rules 19 and 21).
-- Written only by jobs/volatility.py (postgres role); any signed-in user can read.

-- ---------------------------------------------------------------------------
-- model_runs: one row per run of an offline ML job, with how it was evaluated. Every reported
-- metric must trace back to a row here (rule 19: honest evaluation, logged).
-- ---------------------------------------------------------------------------
create table public.model_runs (
  id             uuid primary key default gen_random_uuid(),
  job            text not null,                 -- e.g. 'volatility'
  started_at     timestamptz not null,
  finished_at    timestamptz not null default now(),
  data_from      date not null,                 -- first price date used
  data_to        date not null,                 -- last price date used (the forecast date)
  eval_from      date,                          -- first walk-forward origin evaluated
  eval_to        date,
  params         jsonb not null default '{}',   -- horizon, windows, refit cadence, model settings
  metrics        jsonb not null default '{}',   -- per model: MAE, QLIKE, n, vs-baseline, by type
  selected_model text,                          -- the model whose forecasts the app shows
  notes          text
);

create index model_runs_job_idx on public.model_runs (job, finished_at desc);

alter table public.model_runs enable row level security;
create policy model_runs_select on public.model_runs
  for select to authenticated using (true);

-- ---------------------------------------------------------------------------
-- vol_forecasts: forecast annualised volatility over the next `horizon_days` trading days, per
-- security and model, as of a price date. Volatility only: rule 17 forbids return prediction.
-- ---------------------------------------------------------------------------
create table public.vol_forecasts (
  security_id  uuid not null references public.securities (id) on delete cascade,
  as_of        date not null,
  model        text not null,                   -- 'trailing21' | 'ewma' | 'garch11' | 'lgbm'
  horizon_days integer not null check (horizon_days > 0),
  vol_annual   numeric(10, 6) not null check (vol_annual >= 0),  -- 0.25 = 25% a year
  run_id       uuid not null references public.model_runs (id) on delete cascade,
  primary key (security_id, as_of, model, horizon_days)
);

create index vol_forecasts_run_idx on public.vol_forecasts (run_id);

alter table public.vol_forecasts enable row level security;
create policy vol_forecasts_select on public.vol_forecasts
  for select to authenticated using (true);
