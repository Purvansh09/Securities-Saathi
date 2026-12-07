# CLAUDE.md — Portfolio Aggregator (minor project)

## Project
College minor project, topic T-2 (guide: Dr. Jigarkumar Shah): "Development of universal utility for analysis of investment and trading in listed securities on NSE/BSE".

Investors hold securities across many platforms and cannot see their total position in one place. We build a dashboard where a user records buys and sells (stocks, ETFs, mutual funds, bonds), either one by one or by uploading an Excel file, and then sees valuation, P/L, XIRR, statements and a tax classification.

**Update (2026-12-06):** the faculty guide liked the project and now asks for an AI/ML feature that suggests how to improve a portfolio (hold short vs long term, what to add next for better returns or diversification). This supersedes the earlier "no ML needed" decision and is built as Phase 4, "Portfolio Insights" (see below). Everything before Phase 4 stays ML-free: ledger, FIFO, XIRR and tax are deterministic.

AI/ML is allowed only where it can be measured honestly: classic ML on price history (clustering, volatility forecasting), a pretrained FinBERT model for headline sentiment, and Claude for parsing messy Excel files and explaining already-computed results. Do not predict stock returns. Do not add ML for its own sake.

## Stack
- Backend: Python 3.11+, FastAPI, Pydantic v2, asyncpg with plain parameterized SQL (no ORM auto-migrations)
- Database, auth, file storage: Supabase (Postgres, Supabase Auth, Supabase Storage)
- Frontend: React + TypeScript + Vite, supabase-js (auth only), TanStack Query, Recharts
- AI: Claude API for the Excel-parsing fallback and plain-language explanations (it never produces numbers)
- ML (Phase 4, offline jobs only, `jobs/requirements.txt`, NOT in `backend/requirements.txt`): pandas/numpy/scikit-learn, `arch` (GARCH), LightGBM, PyPortfolioOpt, `transformers` + `torch` (ProsusAI/finbert). The API container must stay light: it only reads precomputed results and does small maths (health check, tax timing, optimiser)
- Deploy later: Render or Railway (backend), Vercel (frontend)

## Repo layout
```
CLAUDE.md
supabase/migrations/        # SQL migrations, the single source of truth for the schema
backend/
  app/
    main.py
    core/                   # config, auth (JWT verify), db pool
    api/v1/                 # routers: me, securities, transactions, portfolio, (later) imports, reports, tax
    services/               # ledger.py, fifo.py, valuation.py, securities_sync/, xirr.py, statements.py, tax/, imports/
      insights/             # (Phase 4) health.py, tax_timing.py, optimizer.py, explain.py: light, API-side
    schemas/                # Pydantic models
  tests/
jobs/                       # (Phase 4) offline ML: prices_backfill.py, news.py, sentiment.py, volatility.py, backtest.py
                            # own requirements.txt; run on the laptop or GitHub Actions, write results to Postgres
frontend/
```

## Non-negotiable rules
1. **The ledger is the source of truth.** `transactions` holds every BUY and SELL. Holdings, average cost, P/L, XIRR and tax are derived from it. Never store a mutable "current holding" row, and never expose POST/PUT/PATCH on holdings.
2. **No hard deletes on user data.** DELETE /transactions sets `deleted_at`. PATCH edits the row, and a DB trigger snapshots the old row into `transaction_revisions`. Every query on `transactions` filters `deleted_at is null` unless it is an audit query.
3. **One `securities` table.** ISIN is the identifier in every table and API. Type-specific fields (bond coupon and maturity, MF scheme code and AMC, NSE and BSE symbols) go in the `metadata` jsonb column. Do not create per-asset-type tables.
4. **Money and quantity are `Decimal` / `numeric`, never float.** JSON carries them as strings. Round only at the presentation layer.
5. **Sell validation.** The running balance for a user + security must never go negative at any point in time. On every create, edit or delete of a transaction: take `pg_advisory_xact_lock(hashtextextended(user_id::text || security_id::text, 0))`, apply the change, call `ledger_balance_ok(user_id, security_id)`, and if it returns false roll back and return HTTP 422. This also catches back-dated edits that would invalidate later sells.
6. **FIFO lot matching** for realised P/L and holding period. Implement it as a pure function in `services/fifo.py` with unit tests: partial lot sales, multiple lots, and same-timestamp ordering (BUY before SELL).
7. **Excel imports never write to the ledger directly.** Upload creates an `imports` row and stores the file in Supabase Storage. Parsing fills `import_rows` (staging). The user reviews and fixes rows. `commit` moves confirmed rows into `transactions`. Commit must be idempotent (`transactions.import_row_id` is unique). Try rule-based pandas parsing first and call the LLM only for files the rules cannot map.
8. **Tax classification is a deterministic rule engine, not ML and not an LLM.** Holding-period thresholds, rates and exemptions live in a versioned config with effective dates, because they change. Verify the current rules on the Income Tax Department site before encoding them. The LLM may only turn the engine's output into plain language.
9. **Use XIRR, not CAGR,** for returns, because cash flows are irregular.
10. **Bonds are approximated.** Retail bonds are not priced continuously. Value them at face value plus accrued interest unless a price exists, and flag the value as `estimated` in API responses.
11. **Time.** Store `timestamptz` in UTC and display in IST. Financial years run 1 April to 31 March.
12. **Do not hand-roll auth.** Supabase Auth handles signup, login, refresh and password reset from the frontend. No security questions. The backend only verifies the JWT and reads `sub` as `user_id`.
13. **The backend's DB connection bypasses RLS,** so every query on a user table must be scoped by `user_id` from the verified JWT. Never take `user_id` from a request body. RLS stays enabled as defense in depth.
14. **Secrets** are never committed. Keep `.env` in `.gitignore` and maintain `.env.example`.

Phase 4 rules (Portfolio Insights):
15. **ML runs offline, the API only reads.** Training, FinBERT scoring and forecasting happen in `jobs/` and write to Postgres. No torch/transformers/lightgbm/arch import inside `backend/app`.
16. **Claude explains, it never computes.** The insights engine returns structured results (suggestion, numbers, reason code); Claude only rewrites them in plain language and may not introduce a figure that is not in its input.
17. **No return prediction.** Volatility, correlation and sentiment are modelled; "which stock will go up" is not. Sentiment is a feature and a display, never a buy signal.
18. **Educational and category-level, with a disclaimer.** Personalised buy/sell/hold advice on specific securities is SEBI-regulated. Suggestions are phrased as portfolio analysis ("a banking ETF would lower estimated volatility from 18% to 14%"), not stock tips. Every insights response and screen carries the disclaimer.
19. **Honest evaluation.** Walk-forward splits only (train on the past, test on the future), never random splits. Every feature uses only data available on that date (no look-ahead). Each ML model is compared to a naive baseline, and results are reported even when the model barely wins. Each run is logged in `model_runs` (model, version, data window, metrics).
20. **Hold-long/short advice is rule-based** and reuses `services/tax/` rule sets (no duplicated thresholds or rates).
21. **Market data tables are shared, not per-user** (prices, news, scores, forecasts): RLS on, readable by authenticated users, written only by the jobs' DB role.

## Data model
Full DDL is in `supabase/migrations/20260928130000_phase1_schema.sql`, hardened by
`20260928134500_harden_functions.sql` (pins `search_path` on the SQL/PLpgSQL functions, revokes
direct RPC execution on the two trigger-only functions). Both are applied to the live "Securities
Saathi" project; the Supabase security advisor reports zero lints as of the second migration.

| Table / view | Purpose |
|---|---|
| `profiles` | One row per auth user, created by trigger on signup |
| `securities` | Master list of stocks, ETFs, MFs, bonds. Unique ISIN. `is_custom` rows are user-added and visible only to their creator |
| `security_prices` | Daily close price or NAV per security |
| `transactions` | The ledger. BUY/SELL, quantity, price, charges, `executed_at`, soft delete |
| `transaction_revisions` | Audit snapshots written by trigger on every update or soft delete |
| `imports`, `import_rows` | Excel upload tracking and staging rows (Phase 2 flow, tables exist now) |
| `latest_prices`, `v_holdings`, `v_holdings_valued` | Derived views. Cost basis of remaining lots still comes from FIFO in Python |

## API conventions
- Base path `/api/v1`. Bearer JWT on everything except the health check.
- Money and quantity as decimal strings. Timestamps as ISO 8601 UTC.
- Cursor or page pagination on every list endpoint from the start.
- Errors as `{ "detail": "...", "code": "SNAKE_CASE" }`. Use 422 for validation and ledger violations.
- File downloads stream, they do not return JSON.

Phase 1 endpoints:
- `GET/PATCH /me`
- `GET /securities?q=&type=&limit=&cursor=`, `GET /securities/{isin}`, `GET /securities/{isin}/price`, `GET /securities/{isin}/history?from=&to=`
- `POST/GET /transactions`, `GET/PATCH/DELETE /transactions/{id}` (DELETE is a soft delete)
- `GET /portfolio/summary`, `GET /portfolio/holdings?type=`, `GET /portfolio/holdings/{isin}`, `GET /portfolio/allocation?by=asset_class|sector`
- Internal, protected by a secret header: `POST /internal/sync-securities`, `POST /internal/refresh-prices`

Later phases: `/imports/*`, `/reports/*`, `/analysis/xirr`, `/tax/*`.

## Securities sync
Daily job merges these sources into `securities`, keyed by ISIN. URLs and file formats change often, so verify each one on the publisher's site before coding against it, and make the sync fail loudly if expected columns disappear.
- NSE equity list CSV (`EQUITY_L.csv` on nsearchives.nseindia.com). Needs a browser-like User-Agent header. Do not scrape the live NSE pages.
- ~~BSE "List of Scrips" download~~ -- **blocked** (403 from BSE's bot protection even with
  browser headers, checked 2026-09-29). Replaced by: BSE bhavcopy (UDiFF CSV) for BSE symbols/codes
  and BSE-only equities (ISIN security-type `01` only, so NCDs/bonds stay out), and NSE's
  `ind_nifty500list.csv` "Industry" column for sector (top 500 companies; others Unclassified).
- ETFs: NSE `eq_etfseclist.csv`. An ETF is also an AMFI scheme; it stays type ETF, AMFI adds its scheme code/AMC to metadata
- Mutual funds: AMFI `NAVAll.txt`. Each ISIN is its own security (growth and dividend options differ). Store the scheme code in `metadata`. Skip rows with no ISIN.
  Format as of 2026-09: 8 `;` columns, now with separate **Plan** and **Option** columns
- Bonds: not synced yet (seed + user-added custom securities). NSE/BSE debt lists are a later addition
- Prices: NSE bhavcopy (UDiFF zip), then BSE bhavcopy for what NSE lacks, AMFI NAV for MFs only (ETFs use market price). No yfinance needed

Rules: dedupe on ISIN (a stock on both exchanges is one row, both symbols in `metadata`). Mark securities that vanish from the lists `is_active = false`, never delete them. If a sync inserts an ISIN that exists as a custom security, promote it (`is_custom = false`, `created_by = null`).

Implementation: `backend/app/services/securities_sync/` (sources -> merge -> store, orchestrated by
jobs). Safety: missing columns raise `SourceFormatError`; core sources below a row floor abort
before writing; a run that would deactivate > 5% of synced rows rolls back. Deactivation only
applies to NSE/AMFI rows of types STOCK/ETF/MF (BSE-only rows come from a daily trade file, and
bonds aren't synced). Metadata is merged (`||`), never replaced; sector is only overwritten with a
non-null value; existing ETF names are kept. Hand-entered (`MANUAL`) prices are never overwritten.
Price history is pruned to 7 days for securities with no transactions (about 20k prices/day
would fill the free tier's 500 MB in about a year), but a security's latest price is never pruned.
Since Phase 4 step 1 the prune also keeps 2 years + 30 days (`UNIVERSE_HISTORY_DAYS`) for the
insights universe (`public.insights_universe()`: Nifty 500 stocks, NSE ETFs, anything held; about
870 securities, ~440k rows). The Nifty 50 benchmark is in `index_prices` and is never pruned.

## Phase 1 scope and build order
1. ✅ Scaffold repo and config, create the Supabase project, apply the migration
2. ✅ Auth: JWT verification dependency, `GET/PATCH /me`
   - The project signs user tokens with **asymmetric ES256 keys**, not the legacy shared secret.
     `core/auth.py` routes on the token header: ES256/RS256 are verified against the public key
     from `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` (matched by `kid`, cached 10 min, sent
     with `SUPABASE_PUBLISHABLE_KEY` as `apikey`); HS256 is verified only against
     `SUPABASE_JWT_SECRET` (old tokens). Anything else, including `alg: none`, is 401. HS256 is
     never checked against a public key, which blocks algorithm-confusion forgery. A JWKS fetch
     failure returns 503, not 401. Needs `cryptography`. Tests cover each case.
   - `SUPABASE_URL` must be the bare project URL, with no `/rest/v1/` suffix.
3. ✅ Securities sync (NSE, BSE, AMFI) and the securities search endpoints
   - Sync job: see "Securities sync" above. Run: `python -m app.services.securities_sync sync`
     or `POST /api/v1/internal/sync-securities` with `X-Internal-Secret`. First live run
     (2026-09-29): 22,743 securities (2,587 NSE stocks, 1,985 BSE-only stocks, 351 ETFs,
     17,820 MF ISINs), merged over the 49 seed rows in 10 s; re-run inserts 0, deactivates 0.
     The seed (`supabase/seed.sql`) stays as a fallback for a fresh project.
   - **Scheduled (temporary): Windows Task Scheduler** on the dev laptop, task
     "Securities Saathi - daily sync", Mon-Fri 8:00 pm IST (after exchange/AMFI files publish),
     runs `backend/scripts/run_daily_sync.ps1` (sync + prices, logs to `backend/logs/`, keeps 30,
     exits non-zero on failure -> Task Scheduler "Last Run Result"). Catches up at next logon if
     the laptop was off; allowed on battery; needs network. Check it with
     `Get-ScheduledTaskInfo -TaskName "Securities Saathi - daily sync"`.
   - **Planned: move to a GitHub Actions cron** (`30 14 * * 1-5` = 8 pm IST) running
     `python -m app.services.securities_sync all` with `DATABASE_URL` as a repo secret. Needs the
     repo pushed to GitHub first. Unregister the Windows task once that's running, so the two
     don't both run.
   - ✅ Search endpoints (`app/api/v1/securities.py`): `GET /securities` (search by name/
     symbol/ISIN prefix, type filter, cursor pagination), `GET /securities/{isin}`,
     `GET /securities/{isin}/price`, `GET /securities/{isin}/history`. 14 tests against a
     fake connection, plus the actual search/filter/pagination SQL verified against the
     live seeded data (ticker match, name substring, ISIN prefix, type filter, and
     pagination landing exactly on all 49 rows).
4. ✅ Price refresh job, price and history endpoints
   - `python -m app.services.securities_sync prices [--date YYYY-MM-DD]` or
     `POST /api/v1/internal/refresh-prices`. Walks back over weekends/holidays to the latest
     bhavcopy. First run: 22,736 prices (NSE 2,939, BSE 2,003, AMFI 17,794); every active MF has
     a price; 1,126 bhavcopy rows unmatched (bonds/SGBs, not in the master). A first version
     pruned stale-but-latest NAVs; fixed, and the prune now always keeps each latest price.
   - 14 unit tests (`tests/test_securities_sync.py`) on fixtures cut from the real files:
     column checks, AMFI sections/options/N.A. NAVs, ISIN type filter, merge precedence, price
     precedence (NSE EQ series > NSE > BSE > AMFI), row floors, endpoint secret.
5. ✅ Transaction CRUD with ledger validation (rule 5)
   - `app/api/v1/transactions.py`: `POST/GET/PATCH/DELETE /transactions`, `GET /transactions/{id}`.
     Every write goes through `services/ledger.py::run_guarded` (advisory lock scoped to
     `(user_id, security_id)`, apply the change, check `ledger_balance_ok`, 422 on violation --
     the lock+check wrap the whole DB transaction so a failed check rolls back the write too).
     PATCH only allows correcting quantity/price/charges/executed_at/notes, never `txn_type`
     or `isin` -- changing what was bought/sold is a new transaction. DELETE is a soft delete
     (rule 2). 19 tests against a fake connection, plus the real SQL text (insert...returning,
     the joined list/get select, the dynamic-SET update, the soft-delete update) verified
     against the live database: a real oversell and a real delete-of-a-depended-on-BUY both
     correctly flipped `ledger_balance_ok` to false, and a legitimate delete correctly set
     `deleted_at` and left the ledger valid. All test data cleaned up afterward.
6. ✅ Portfolio: FIFO service, summary, holdings, allocation
   - `services/fifo.py` (pure): matches SELLs against the oldest BUY lots, same ordering as
     `ledger_balance_ok`. Buy charges go into lot cost; sell charges reduce proceeds; partial
     splits are pro rata with the last slice taking the remainder, quantized to 10 dp
     internally so later sums stay exact (at 28-digit default precision, 31/3 x 3 came back
     as 30.999...). Holding days use IST dates (rule 11). 17 tests.
   - `services/valuation.py` (pure, valuation date passed in): holdings with no price yet are
     carried at cost (market_value null, counted in `unpriced_holdings`) instead of dropping
     out of totals. Bonds without a price are face value + accrued interest, 30/360,
     coupon dates stepped back from maturity (semi-annual default), flagged `estimated`
     (rule 10). Face value defaults to 100; `face_value`/`coupon_frequency` in metadata
     override. 21 tests.
   - `app/api/v1/portfolio.py`: `GET /portfolio/summary`, `/holdings?type=` (sorted by value,
     weights always relative to the whole portfolio), `/holdings/{isin}` (open lots +
     realised matches, 404 if never traded), `/allocation?by=asset_class|sector` (missing
     sector -> "Unclassified"). One ledger query per request; nothing is stored. Outputs are
     formatted to 6 dp (the DB's scale); display rounding stays in the frontend. 16 tests,
     plus the real query run on the live DB (throwaway user, 4 securities, a soft-deleted
     row that must be ignored, two prices for one security) and its rows fed through the
     pipeline: every total matched the hand-computed figures. Test data cleaned up.
   - Fixed alongside: the asyncpg pool now registers json/jsonb codecs (`core/db.py`).
     Without them jsonb came back as str, which would have broken `metadata` on
     `GET /securities/{isin}` and `preferences` on `/me` against the real DB.
7. Frontend: login, dashboard with totals by asset class, security search, add-transaction form, holdings table
   - Built in `frontend/` (Vite 8, React 19, TS, TanStack Query 5, Recharts 3, react-router 7 for the
     four pages). supabase-js is used for auth only; every data call goes to the FastAPI backend
     with the session's JWT (`src/lib/api.ts`). Env in `frontend/.env.local` (`.env.example`
     documents it; everything `VITE_*` is public, so no secrets there).
   - Pages: sign in / sign up / forgot + reset password; Dashboard (summary stats, allocation
     donut by asset class or sector, totals-by-asset-class table); Holdings (type filter, click
     through to open lots and FIFO matches); Transactions (add form with security search,
     last-price prefill and "you hold N" on sells; ledger with soft delete and load-more).
   - Decimal strings are sent as typed and only turned into numbers for display
     (`src/lib/format.ts`). The trade time input is read as IST and sent as UTC. The backend
     remains the only validator of the ledger; its 422 message is shown as-is.
   - Verified: tsc clean, 23 vitest tests (IST conversion, decimal input, error flattening),
     production build, sign-in page renders with no console errors, CORS from :5173 to the API
     works, no horizontal scroll at 375 px. Signed-in pages not yet exercised with a real account.

Out of scope for Phase 1: Excel import, statements, XIRR, tax, risk score.

## Phase 2 progress
User's choices (2026-09-29): import rules for Zerodha, Groww, Upstox/Angel One; LLM column-mapping
fallback built now; statements as Excel + PDF. Build order: XIRR -> imports -> statements.

1. ✅ XIRR (rule 9) -- `services/xirr.py`: Decimal-only bisection on NPV(r) = 0 with Excel's
   actual/365 convention (bisection can't diverge; widens the bracket to 1,000,000x, returns None
   when undefined: one-sided flows, everything on one day, or off the scale). BUY = -(qty x price
   + charges), SELL = qty x price - charges, dated by IST day; open holdings add one final inflow
   at today's value (cost when unpriced, same as the dashboard, flagged `includes_unpriced`).
   `GET /analysis/xirr` gives portfolio + per security (closed positions included), with
   `short_period` (< 365 days) so the UI can warn that annualising a few weeks exaggerates.
   Tests: Microsoft's documented XIRR example (agrees to Excel's 1e-8 precision, and our root
   has the smaller NPV), closed-form cases, leap year, undefined cases, and the endpoint against
   an independent float solver. UI: XIRR card on the dashboard, XIRR column on holdings.
2. ✅ Excel import (rule 7) -- run end to end by the user on 2026-10-06 (upload -> review ->
   commit). Fixed on the way: `window.confirm()` is silently cancelled in some embedded browsers
   (the Claude app's pane returns false in 1 ms), so all confirmations now use
   `components/ConfirmButton.tsx` (two-step in-page confirm). LLM fallback verified live (2026-10-06): an unrecognisable file
   ("Scrip / Ticker", "Txn Dt", "Dir.", 2-line preamble) mapped correctly in ~6 s; that run
   also showed "Sale" was missing from the sell words (added, with tests).
   - Storage: bucket `imports` (private, 5 MB, csv/xlsx) via migration `20261006100000`, RLS on
     storage.objects: own `<user_id>/` folder only. The backend reads/writes with the *caller's*
     JWT, no service-role key. Migration `20261006110000` adds `imports.profile`.
   - `services/imports/`: `table.py` (read csv/xlsx to a string grid, header row = the row in the
     first 40 matching most aliases, one alias table covers all brokers; profiles only label the
     broker), `rows.py` (day-first dates, Excel serials, Indian number formats, value/qty when no
     price, missing time -> 15:30 IST, cancelled orders and F&O auto-excluded, plain-English
     issues), `llm.py` (Claude Opus 5.5 at low effort, structured output via `messages.parse`;
     only the first 15 rows are sent; it returns column *names*, which are checked against the
     real header before use; rows are then parsed by the same code; the UI discloses this),
     `service.py` (security resolution ISIN > symbol/BSE code > exact name, preferring active and
     NSE; duplicate-of-ledger rows get a non-blocking "Warning: " issue and need an explicit
     confirm; commit locks every affected (user, security) in a fixed order, inserts with
     `on conflict (import_row_id) do nothing`, runs `ledger_balance_ok` for each, rolls the whole
     import back on any oversell).
   - API `api/v1/imports.py`: POST (multipart), GET list/detail, PATCH row, POST commit
     (idempotent), DELETE (soft discard). Same file twice -> 409 (server-side sha256).
   - Verified: 20 parsing tests (Zerodha with preamble, Groww value-not-price + cancelled,
     Upstox split date/time + total row, real .xlsx, invented LLM column names dropped); commit
     SQL run on the live DB inside a rolled-back transaction (resolve, idempotent re-commit,
     duplicate warning, oversell blocked; ledger unchanged afterwards).
   - UI: Import page (drop zone, history) and review page (needs attention / ready / excluded,
     inline row editor with security picker, include/exclude, sticky commit bar).
3. ✅ Statements (Excel + PDF) -- `services/statements.py` lays out a `Statement` (summary +
   tables + notes) as .xlsx (openpyxl, real numbers, Indian digit grouping) or PDF (fpdf2, A4
   landscape, Helvetica so amounts read "Rs"). `api/v1/reports.py`: `GET /reports/holdings` and
   `GET /reports/realised?fy=` with `format=xlsx|pdf`, streamed with Content-Disposition. Built from
   the same FIFO/valuation/XIRR/tax functions as the screens. Download buttons on Holdings and Tax
   (fetch with the bearer token -> blob, since a plain link can't send it).

## Phase 3 progress
1. ✅ Tax classifier (rule 8) -- `services/tax/`: `rules.py` (dated RuleSets; pick by *sale* date:
   before / from 23 Jul 2024; s.50AA cut-off 1 Apr 2023; grandfathering cut-off 1 Feb 2018; 4% cess),
   `engine.py` (classify security: stock/equity ETF/equity-oriented MF by AMFI category -> EQUITY;
   gold/silver/international ETF -> OTHER listed; debt ETF/debt MF -> DEBT_FUND; bonds by listing;
   uncertain categories flagged for the user. Classify lot: "held more than N months" = sold after
   purchase + N months; equity 111A/112A rates, other LTCG s.112, other STCG at slab. Year summary:
   net per bucket, short-term losses set off against slab gains first, then higher flat rates,
   then other LTCG, equity LTCG last; long-term losses only against LTCG; then the s.112A
   exemption; estimated tax + cess; slab gains reported, not taxed; losses carried shown.)
   Not modelled, and said so to the user: slab tax, surcharge, pre-2024 indexation, the 31-Jan-2018
   grandfathered cost, STT non-deductibility. Rules verified on incometaxindia.gov.in on 2026-10-07
   (pages state "as amended by the Finance Act, 2026"; the Income-tax Act 2025 renumbers sections
   but keeps these rates for 2026-27). `GET /tax/capital-gains?fy=`. 26 engine tests (incl. the
   department's own SBI-shares illustrations) + endpoint/statement tests. UI: Tax page.
2. LLM plain-language summary of the tax output -- built on the Phase 4 step 7 explanation layer (topic `tax`, "In plain words" box on the Tax page); see step 7 there.
3. Dashboard polish, optional risk score -- not started. The risk score is replaced by the Phase 4 health check.

## Phase 4: Portfolio Insights (AI/ML) -- built (2026-12-07)
Scope agreed 2026-12-06. In: portfolio health check, hold long-term vs short-term, "what to add next"
(portfolio optimisation), next-month volatility forecast (GARCH vs LightGBM vs baselines), FinBERT
headline sentiment, Claude explanations, backtest. Out (list as Future Work): goal/SIP Monte Carlo
planner, chat over the portfolio, corporate actions, MF Direct-vs-Regular cost check, benchmark XIRR.
Dependency order matters: 1 -> 2 -> 3 -> (4, 5) -> 6 -> 7 -> 8. (6 uses 4's forecasts, not 5's sentiment.)

Flow: nightly job (prices, news, sentiment, volatility forecasts) -> Postgres -> FastAPI
`/api/v1/insights/*` reads and does the light maths -> Claude explains -> Insights page.

1. ✅ Price-history backfill (2026-12-07). Decision: the Nifty 50 goes in its own `index_prices`
   table (keeps rule 3 intact). Migration `20261207100000_insights_market_data.sql`: `index_prices`,
   `price_flags`, `security_prices.volume`, and `public.insights_universe()` -- the single definition
   of the universe (active Nifty 500 stocks via `metadata.nifty500`, which the daily sync now writes
   as true/false; active NSE ETFs; anything ever traded), used by both the prune and the backfill.
   `jobs/prices_backfill.py` reuses the backend's parsers: NSE UDiFF bhavcopy archives (BSE only if a
   held security is BSE-only), NSE `ind_close_all_DDMMYYYY.csv` for the index, AMFI NAV history for
   held funds (fetched per fund house: `mf=<code>` works, a per-scheme filter is ignored; codes are
   found by probing). Re-runnable: days already loaded (index close + 200 universe prices with
   volume) are skipped. The daily refresh now also stores volume and the Nifty 50 close.
   Not split-adjusted: `price_flags` marks JUMP (|ln return| > 0.25) and GAP (> 5 trading days with
   no price; holidays don't count). Later steps must drop flagged returns.
   First run: 866 securities (498 stocks, 367 ETFs, 1 held MF), 2024-11-07 to 2026-12-04, 511 trading
   days, 366,847 prices + 520 NAVs in 132 s; 47 JUMPs (they match real bonus issues/splits, e.g.
   HDFCBANK, NESTLEIND, PIDILITIND, NMDC, plus the VEDL demerger), 6 GAPs (illiquid debt ETFs).
   DB 66 MB -> 114 MB (`security_prices` 60 MB, 443k rows). 17 tests in `jobs/tests`.
2. ✅ Health check (2026-12-07). `services/insights/health.py` (pure, numpy only; numpy now pinned
   in backend/requirements.txt, no scipy/scikit-learn), `GET /insights/health?period=1y|2y`,
   Insights page (nav "Insights") with the rule-18 disclaimer. Daily log returns between consecutive
   Nifty 50 trading days only (no forward fill), flagged days dropped, annualised with sqrt(252);
   portfolio series = today's weights applied to past returns (re-weighted on days a holding has no
   return); holdings with < 60 returns are listed but left out of the risk figures, and the page
   shows the share of value covered. Concentration: largest holding, top 5, largest stock sector,
   asset classes, effective holdings 1/sum(w^2). Correlation clustering: average linkage on a shrunk
   correlation matrix, merge while average correlation >= 0.6 (0.7 until 2026-12-08, see step 8). **Deviation:** plain Ledoit-Wolf
   (toward scaled identity) was replaced by the Ledoit-Wolf intensity in Schaefer & Strimmer's
   (2005) off-diagonal form, because on a real 3-holding portfolio with a silver ETF the diagonal's
   fat-tail noise drove the intensity to 1.0 and erased every correlation (now 0.46; 0.05 on a
   22-holding portfolio). Findings are structured codes with their numbers (rule 16), thresholds
   as named rules of thumb in health.py (holding 20%, stock sector 30%, beta 1.2, volatility 1.25x
   Nifty, effective holdings 5); the page phrases them with fixed templates until step 7.
   18 tests, incl. an entry-by-entry check of the shrinkage formula and an endpoint test.
3. ✅ Hold long/short advisor (2026-12-07). `services/insights/tax_timing.py` (pure),
   `GET /insights/tax-timing`, "Tax timing" tab on the Insights page. No thresholds of its own
   (rule 20): long-term dates come from `classify_lot` (first date it returns LONG, trying each
   rule set's holding period, so s.50AA lots come back "never"); every tax figure is the *marginal*
   tax from `summarize_year` (year with the sale minus year without), so set-off with this year's
   realised gains/losses and the remaining s.112A exemption apply exactly as on the Tax page. Per
   open lot: term now, tax if sold now, long-term date and days, tax if sold then (in that date's
   FY), saving by waiting, reason code (WAIT_FOR_LONG_TERM, WAIT_FOR_LONG_TERM_SLAB,
   NO_SAVING_FROM_WAITING, LONG_TERM_GAIN/LOSS, SHORT_TERM_LOSS, ALWAYS_SHORT_TERM). Portfolio: days
   to 31 March, exemption used/left, long-term equity gains on hand (FIFO prefix of long-term lots,
   since FIFO sells oldest first) with the tax if all sold, losses on hand (FIFO prefix of loss
   lots) with this year's tax saving. Stated assumptions: "later" uses today's price (not a
   forecast), each lot as if sold alone, sale charges not deducted, slab-rate amounts shown as slab
   income (no single "saving" figure when either side is slab income). 12 tests with hand-worked
   figures + an endpoint test. Checked in the browser on real data.
4. ✅ Volatility forecast (2026-12-07). `jobs/volatility.py` (jobs venv: arch, lightgbm,
   scikit-learn pinned in jobs/requirements.txt), migration `20261207120000_vol_forecasts.sql`
   (`model_runs`, `vol_forecasts`; latest forecasts only, run history in model_runs). Target:
   sqrt(252 * mean(r^2)) over the next 21 trading days (needs >= 15 returns). Returns via the
   health check's `return_matrix` (same rules). Walk-forward: origins every 5 trading days after
   252 returns of history; GARCH refitted every 63 days on data up to the block start, then rolled
   forward with fixed parameters; LightGBM retrained every 21 days only on origins whose target
   window had ended (`training_rows`), log target + Duan smearing. Tests include rewriting the
   future and checking past GARCH forecasts don't change. Selection metric declared up front: mean
   QLIKE (Patton 2011); MAE and medians reported too. **First run (2026-12-07, run b1415489):**
   n = 32,120 (711 securities x 48 origins, Nov 2025 - Nov 2026). MAE (vol pts) / QLIKE: trailing
   9.07 / 1.180; EWMA 8.45 / 0.555; GARCH 8.28 / 0.374 (selected, -68% QLIKE); LightGBM 7.85 /
   0.771 (best MAE, -13%). Medians: QLIKE GARCH 0.105 vs LightGBM 0.106, i.e. tied for the typical
   security; the means are driven by near-zero-volatility liquid/debt ETFs. LightGBM gain
   importance: rv21 59%, rv63 16%, rv5 10%, is_etf 8%, everything else small (recent volatility is
   what predicts volatility). Runtime < 1 min. Shown on the Health tab: forecast per holding and a
   portfolio forecast sqrt(w' D C D w) with the shrunk correlation. Runs nightly after the price
   refresh from `run_daily_sync.ps1` when jobs/.venv exists (after news and sentiment). Sentiment ablation: see step 5.
5. ✅ FinBERT sentiment (2026-12-07; history deliberately short, see "Outcome"). Migration
   `20261207130000_news_sentiment.sql` (`news_items`, `sentiment_scores`, `news_fetches`).
   **Source changed 2026-12-07 (user's decision): the GDELT Project's DOC 2.0 API**, not Google News
   RSS. Google's feed restricts use to "a personal feed reader for personal, non-commercial use";
   GDELT's terms allow academic and commercial use with a citation (shown on the News tab).
   `jobs/news.py`: news universe = held stocks + Nifty 50 (ETFs/funds/bonds have no company news);
   query `"<name without Ltd>" sourcecountry:india sourcelang:english`, weekly Monday-Sunday windows
   (250-article cap per query); keeps only articles whose *headline* names the company
   (case-sensitive name, or ticker >= 3 letters); stores headline, domain, URL, GDELT's seen time,
   never article text. GDELT is slow and strict: ~30-45 s per response, 429 below one request per
   5 s (we wait 7 s, back off 45 s on 429), so ~1 min per stock-week. Resumable via `news_fetches`;
   history is fetched newest week first across all stocks. Nightly: this week (+ last week on
   Mondays), ~1 query per stock. `jobs/sentiment.py`: ProsusAI/finbert on CPU (torch 2.15 CPU,
   transformers 5.26), score = P(pos) - P(neg); label order read from the model config.
   `GET /insights/news?days=7|30|90` and a "News" tab: per held stock the tone over the window,
   counts, latest 5 headlines with publisher and link; "no recent news" is never shown as a neutral
   score; funds/ETFs marked not tracked; rule-17 wording. Ablation in `jobs/volatility.py`
   (`metrics.sentiment_ablation` in model_runs): LightGBM with vs without `log_news21`/`sent21`,
   same training rows, scored on news-universe stocks at origins whose 21-day sentiment window lies
   inside the news history; a headline counts from the first 15:30 IST close at or after it.
   Known limits: thin coverage (GDELT indexes a subset of Indian outlets; e.g. 1-2 headlines/week for
   some large caps), names that are ordinary words. Tests: 7 (jobs) + 2 (ablation features) + 2 (API).
   **Outcome (2026-12-07).** GDELT throttles hard: in the backfill 124 of 160 requests were refused
   (429), i.e. ~4 min per stock-week, so 6 months would have taken days. The user chose to stop after
   the newest week, which on a Monday was a single day: 47 of 53 stocks fetched (6 were still being
   refused), 6 articles seen, 1 kept (Adani Enterprises NCD issue, FinBERT positive). History now
   builds up through the nightly run. The ablation ran and is logged as skipped in model_runs
   (run 658b25b2: "only 0 origins after the news history starts"); it needs ~21 trading days of news
   before the first origin plus ~21 after for the target, i.e. roughly 2-3 months of nightly runs.
   The forecasts themselves are unchanged by this (same n = 32,120, GARCH QLIKE 0.374, selected).
   Also fixed: the job now opens a short DB connection per write (the pooler closed the one held
   idle during GDELT waits), and titles join GDELT's split numbers ("Rs 1, 000" -> "Rs 1,000").
6. ✅ "What to add next" (2026-12-07). `services/insights/optimizer.py` (pure, numpy),
   `GET /insights/suggestions?period=1y|2y&add_pct=5|10|20|30`, "What to add" tab. Question: if new
   money worth add_pct of today's value went into one broad category, how would estimated volatility,
   past volatility and the worst past fall change; and which split of that money across categories
   lowers estimated volatility most (no more than 50% of it in any one category, so it can't collapse
   into "all bonds"). Existing holdings are fixed (nothing sold). 14 fixed categories (broad market,
   sectors, gold, silver, Nasdaq 100, 8-13 yr G-secs), each measured with the most liquid NSE ETF
   tracking it (median traded value, Nov 2025 - Dec 2026), identified by ISIN; the ETF is shown as the
   data source, not a pick (rule 18). Liquid ETFs left out (near-zero volatility makes "hold cash" the
   trivial answer). Covariance = D C D: C = the health check's shrunk correlation over holdings +
   categories, D = step-4 forecast volatility (selected model) or historical.
   **Deviations from the original plan, both from the rules:** (a) no max-Sharpe: it needs expected
   returns, which rule 17 forbids; minimum variance only. (b) no PyPortfolioOpt: it would bring
   cvxpy + scipy into the API for a ~15-variable problem; instead projected gradient onto the capped
   simplex in numpy, cross-checked against scipy SLSQP on 8 random problems in
   `jobs/tests/test_optimizer_crosscheck.py` (same optimum every time, never worse). Tests: 7 backend
   (hand-worked solver cases incl. inverse-variance and "already held" cases, ordering on synthetic
   series, endpoint) + 8 cross-checks. On the real 3-holding portfolio (96.7% one stock): before
   33.72% (Health tab 33.71%), every category lowers it at +10%, 8-13 yr G-secs most (-3.24 pts).
   The health endpoint's price/flag/forecast loading was moved into shared helpers used by both.
7. ✅ Explanation layer (2026-12-07). `services/insights/explain.py`, `POST /insights/explain`
   {topic: health | suggestions | tax_timing | tax, period, add_pct, fy}, migration
   `20261207140000_insight_explanations.sql`, an "In plain words" box on the Health, What to add and
   Tax timing tabs and the Tax page (also covers Phase 3 step 2). Pipeline: the endpoint recomputes the
   report exactly as its own endpoint does; a per-topic fact builder reduces it to labelled figures as
   the page shows them (2 dp %, rupees to the paisa in Indian grouping, "7 Dec 2026"), names not ISINs,
   no account details, plus explicit counts ("open_lots", "categories_that_lower_estimated_volatility")
   and a note when a list is shortened (top 15). That dict is all Claude sees (claude-opus-5-5, effort
   low, structured output: summary + 2-5 points). **Checks on every answer (rules 16, 18):** (a) every
   number, including counts written as words ("six"; "one" exempt), must equal a number in the facts or
   that number rounded to 0/1/2 dp (signs ignored, commas stripped), so a correct but computed difference
   (33.72 - 30.48 = 3.24) or "Rs 1.25 lakh" is rejected; (b) ratios in words ("twice", "three times",
   "2.5x") are rejected; (c) instruction-like phrases ("you should sell", "consider adding") are
   rejected, conditional wording ("if sold now") is allowed. One retry, told exactly what was rejected
   (logged as a warning); a second failure returns REJECTED and no text. Only on click (POST: it sends
   data to Anthropic and costs a call); the box says what is sent and shows the exact facts under "What
   was sent to Claude". Cache: `insight_explanations`, unique (user_id, sha256 of topic + prompt version
   + model + facts); the facts carry the date, so it turns over daily; only checked answers are stored;
   reads scoped by user_id, RLS select-own. Statuses: OK, NOTHING_TO_EXPLAIN, UNAVAILABLE (no key, API
   error, refusal), REJECTED. The Health tab keeps its fixed-template findings alongside.
   **Live run (2026-12-07), 10 answers on two real portfolios:** 9 passed first time, 1 (Tax page) was
   rejected once and passed on the retry (reason not recorded; logging was added after), none ended
   REJECTED; a repeat request came from the cache with no call. Reading them surfaced three holes that
   the digit check alone missed, each fixed with a test and a prompt-version bump: "about twice as much
   as the Nifty" (ratio in words, v2); "All 15 lots" when the list was capped at 15 of 22 and "six
   holdings" counted by Claude (v3: counts in the facts, number words checked); "Rs 89 tax + Rs 4 cess =
   Rs 92" because whole-rupee rounding made the parts disagree with the total (v4: paisa, as the page).
   Remaining limit: a wrong *qualitative* claim with no number (e.g. "close to the market") is not
   caught mechanically; the prompt and the visible facts are the guard. Tests: 18.
8. ✅ Backtest (2026-12-07). `jobs/backtest.py` (`model_runs` job 'backtest'), `GET /insights/evaluation`
   (latest volatility + backtest runs; shared, not per user), "How well it works" tab on the Insights
   page (step-4 model table with the step-5 ablation status, the replay, the clustering check; its
   sentences are conditional on the numbers, so a new run can't contradict them). No new tables.
   **Design.** Origins every 21 trading days with 252 days of history before and 63 after (10 origins,
   17 Nov 2025 - 26 Nov 2026); outcomes overlap (stated). (1) "What to add": 600 synthetic Nifty 500
   portfolios (1-3 stocks, 10-15 stocks, 4-6 stocks of one sector; Dirichlet weights; fixed seed) run
   through the real `optimizer.suggest` (it now accepts a return matrix, so the replay is the same
   code) on the past window only; each option then held for 63 days and scored on realised volatility
   and worst fall vs the unchanged portfolio and three naive baselines: Nifty 50, the category with
   the lowest own volatility, a random category. Plus ranking quality (Spearman of predicted vs
   realised after-volatility across the 14 categories, vs ranking by own volatility) and predicted vs
   realised change. Deviation: the replay uses historical volatility for D, because past step-4
   forecasts aren't stored (vol_forecasts keeps only the latest). (2) Clustering: 200 portfolios of
   16 stocks + 4 ETFs and 200 of 20 stocks, clustered as the health check does on the past year;
   scored by next-63-day correlation within vs between groups, against grouping by NSE sector; ARI
   stability between past- and next-window groupings (only portfolios where either has a group, since
   two all-singleton groupings score 1 by convention); thresholds 0.5/0.6/0.7 for stocks only.
   **First results (run 1d65a1d2, 67 s, before the 2026-12-08 changes below).** Volatility change over the next 63 days, pts (worst-fall change):
   engine's pick -2.39 (-1.23); engine's capped spread -2.18 (-1.21); Nifty 50 -1.79 (-0.75); lowest-
   own-vol category -2.48 (-1.20); random category -1.65 (-0.85). Every option lowered realised
   volatility in 100% of cases (adding 10% of almost anything less tied to stocks does), so only the
   comparisons count: the engine beat Nifty 50 in 93.5% and a random category in 96% of cases, but NOT
   the lowest-own-vol rule (1%): they agree in 535 of 600 cases (G-secs); in the 65 where the engine
   used correlation to prefer gold/silver/IT, it was better only 9.2% of the time, +0.82 pts worse on
   average. Ranking: Spearman 0.61 (engine) vs 0.44 (own volatility), so correlation does improve the
   ordering, just not the top pick here. Predicted -2.44 vs realised -2.39 pts, MAE 0.48 pts (well
   calibrated). Clustering: groups found hold up next period (within 0.77 vs between 0.28, mixed
   portfolios; sector grouping 0.31 vs 0.27), but at 0.7 123 of 163 groups are ETFs tracking the same
   thing and only 12 of 200 stock-only portfolios get any group; ARI stability 0.23 (mixed, n 155) and
   0.10 (stocks, n 25). Stocks only at 0.5: 132/200 portfolios get a group, next-period within 0.54 vs
   between 0.25 (0.6: 49/200, 0.64 vs 0.26).
   **Changes made on these results (2026-12-08, user's decision):**
   (a) Correlation-cluster threshold 0.7 -> 0.6 (`health.CLUSTER_MIN_CORRELATION`). On the real
   22-holding portfolio: 13 groups instead of 16 (new: HCLTECH+INFY+TCS; BAJFINANCE+ULTRACEMCO with the
   Nifty ETFs and the large & midcap fund).
   (b) "What to add" leads with the calmest category (lowest own estimated volatility) among those that
   lower the portfolio's estimated volatility (`optimizer.headline_pick`, `CategoryOption.headline`,
   "shown first" badge + note on the tab; the Claude facts name it). The table is still ordered by the
   estimate (correlation helps the ordering). The mix is unchanged (min-variance, 50% cap).
   Re-run (run 1a2ef314): shown-first pick -2.48 pts (worst fall -1.20), beats Nifty 50 in 99.5% and a
   random category in 99.8%; the old lowest-estimate pick, kept as a comparison, -2.39. It led with
   8-13 yr G-secs in all 600 cases, so in practice the tab leads with bonds for almost every portfolio
   while they are the calmest category. **Caveat (shown on the tab):** the rule was chosen on these same
   dates (data to 2026-11-26, `HEADLINE_RULE_CHOSEN_ON_DATA_TO`), so this run is not an independent test
   of it; re-run the backtest once later months exist (the tab drops the caveat automatically when the
   scored window passes that date). At 0.6: mixed portfolios 185/200 with a group (115 of 243 groups
   ETF-only), within 0.69 vs between 0.27; stocks only 49/200, 0.64 vs 0.26.
   Tests: 8 jobs (scoring helpers incl. ARI hand example and tie-aware Spearman, no-look-ahead:
   rewriting the future leaves the choice and prediction unchanged) + 2 API (fixture = the real run's
   metrics JSON). Two bugs found by the tests: Spearman ranks broke ties by position; outcome() turned
   the health helpers' "fewer than 60 observations" None into a silent 0. Run by hand
   (`python -m jobs.backtest`), not nightly: the conclusion changes slowly.
All Phase 4 tables so far came via new migrations: `index_prices`, `price_flags`,
`security_prices.volume` (step 1), `model_runs`, `vol_forecasts` (step 4), `news_items`,
`sentiment_scores`, `news_fetches` (step 5), `insight_explanations` (step 7). Step 8 writes only `model_runs`.

## UI redesign (started 2026-12-08)
User's choice: dark "glass" look with one accent colour (references: crypto/fintech dashboards on
Dribbble). Dark only for now. Tokens in `frontend/src/index.css`: translucent panels with backdrop
blur over fixed colour glows, lime accent (`--accent`), lavender second (`--lav`), coral for losses,
Inter for text and JetBrains Mono for figures (Google Fonts link in index.html). Sidebar navigation
(`components/Layout.tsx`, inline SVG icons in `components/Icons.tsx`, no icon dependency).
Dashboard rebuilt as a bento grid: greeting + value + "growth of Rs 100" chart vs Nifty 50, a lime
card for the s.112A exemption left, key figures, allocation bar, top holdings, health snapshot, and
the rule-18 disclaimer. The chart needed one backend addition: `GET /insights/health` now returns
`growth` (value of 100 per day for today's analysed holdings at today's weights, and for the index;
`health.growth_path`, same log-return path as max_drawdown). It is labelled as the current mix's
behaviour, not the user's actual past returns.
Other pages (2026-12-08): page headers with a one-line description; Holdings has a summary strip and
a narrower table (avg cost under invested, weight bar under value, so XIRR fits); holding detail has
a price chart (`components/PriceChart.tsx`, 3M/1Y/2Y, avg-cost line only when it lies within the
price range); the "In plain words" box is lavender so Claude's text always looks different from
computed figures; health findings as dotted rows; the "shown first" category card has a lime outline;
import drop zone with an icon. The top stat rows on Holdings, Tax and the Insights tabs (Health, What to
add, Tax timing) are lime (`.stats-lime`: dark text, dark green/red for gains/losses). Fixed on the way: `GET /securities/{isin}/history` passed `from`/`to`
to asyncpg as strings (500 on any dated request); they are now `date` query params (422 on bad input).

Presentation: the existing 24-slide Securities Saathi deck needs a tech-stack slide and Phase 4
methodology, work-done and results slides once steps 2-6 and 8 exist.

Later: Phase 2 is Excel upload with review step, downloadable P/L and holding statements, XIRR. Phase 3 is tax classifier plus LLM summary, dashboard polish. Phase 4 is the AI/ML insights above.

Done when: migrations apply cleanly to a fresh Supabase project, tests pass, and a user can sign up, find a security, add BUY and SELL entries, and see holdings with total and per-asset-class valuation. A SELL larger than the holding is rejected, and a soft-deleted transaction disappears from holdings but appears in `transaction_revisions`.

## Working agreements
- Read this file first. Ask before deviating from the rules above.
- Change the schema only through new migration files. Never edit an applied migration.
- Write tests with the code and run them before calling anything done. FIFO, ledger validation and (later) XIRR need unit tests.
- Small commits, one concern each.
- Add short comments explaining non-obvious design choices. The author has to defend this project in a viva.
- Do not add dependencies without a reason.
- Update this file when a decision changes.

## Commands
```
cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp backend/.env.example backend/.env   # then fill in the real secrets, see comments in that file
cd backend && source .venv/bin/activate && uvicorn app.main:app --reload
cd backend && source .venv/bin/activate && pytest -q
cd frontend && npm install && cp .env.example .env.local   # then fill in the publishable key
cd frontend && npm run dev        # http://localhost:5173, needs the backend on :8000
cd frontend && npm test && npm run build   # type-check with `npx tsc --noEmit`; plain `tsc -b` writes .js files into src/
# Phase 4 offline jobs. Run from the REPO ROOT (jobs/ is a package that imports backend code).
# Step 1 needs only the backend's dependencies, so the backend venv works; from step 4 on, use a
# separate venv so torch never enters the API image:
python3 -m venv jobs/.venv && source jobs/.venv/bin/activate && pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu && pip install -r jobs/requirements.txt
python -m jobs.prices_backfill            # ~2 years for the insights universe; re-runnable, skips loaded days
python -m jobs.prices_backfill --flags-only
python -m jobs.volatility                 # walk-forward evaluation + today's forecasts (jobs venv)
python -m jobs.volatility --no-write      # evaluate and print only
python -m jobs.news                       # nightly headlines (GDELT); --backfill-days 182 for history (~1 day, resumable)
python -m jobs.sentiment                  # FinBERT scores for unscored headlines
python -m jobs.backtest                   # step 8 replay + clustering check (~1 min); --no-write to print only
python -m pytest jobs/tests -q
```
New migrations are applied with the Supabase MCP `apply_migration` tool (project: Securities Saathi,
id `vmonemnomwyjwacagkuc`, region ap-south-1, org "purvansh playground") rather than the Supabase CLI,
since this was built without local Docker. Keep the SQL file in `supabase/migrations/` in sync with
whatever gets applied -- that file is the record of the schema, the live project is just where it runs.
