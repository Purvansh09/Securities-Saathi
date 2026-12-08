# Securities Saathi

**One portfolio view for every Indian investment you own, with honest, measurable insights on top.**
Investors hold stocks, ETFs, mutual funds and bonds across many brokers and apps, and none of them
shows the whole picture. Securities Saathi lets you record buys and sells by hand or import your
broker's trade file. It then shows your total holdings, profit and loss, XIRR, capital-gains tax and
downloadable statements, plus a portfolio health check, tax-timing analysis and "what to add next"
analysis, each tested against real market data.

Built as a college minor project, topic T-2: *"Development of universal utility for analysis of
investment and trading in listed securities on NSE/BSE"*.

---

## Features

### Portfolio
| | |
|---|---|
| **Dashboard** | Current value, unrealised and realised P/L, XIRR, a "₹100 in your holdings vs ₹100 in the Nifty 50" chart, allocation, top holdings, a health snapshot and the tax-free gains left this year |
| **Holdings** | Every position with cost, latest price, P/L, XIRR and weight; click through to a price chart, the open lots and FIFO sale matches |
| **Transactions** | Add a buy or sell with security search; selling more than you hold is rejected; deletes are soft and audited |
| **Excel / CSV import** | Upload a tradebook from Zerodha, Groww, Upstox or Angel One, review every row, fix problems, then commit. Unrecognised layouts are mapped by Claude (AI) |
| **XIRR** | Annualised return that accounts for when each rupee went in and came out, for the whole portfolio and each holding |
| **Capital-gains tax** | Each sale classified as short or long term, taxed under the right rule, with loss set-off, the ₹1.25 lakh exemption and an estimated tax for each financial year |
| **Statements** | Holdings and capital-gains statements as formatted Excel or printable PDF |
| **Daily market data** | About 22,700 NSE/BSE stocks, ETFs and mutual funds, with closing prices and NAVs refreshed every trading day, plus the Nifty 50 index |

### Insights (AI/ML)
| | |
|---|---|
| **Health check** | Volatility, beta and worst fall vs the Nifty 50; concentration (largest holding, top 5, sector, effective number of holdings); groups of holdings that move together, from a shrunk correlation matrix |
| **Volatility forecast** | Next-month volatility for each holding and the portfolio, from whichever model won a walk-forward test (GARCH, LightGBM, EWMA, trailing) |
| **Tax timing** | For each open lot: tax if sold today, the date it turns long term and the tax then, the exemption left this year, and gains/losses on hand. Uses the same tax rules as the Tax page, never its own |
| **What to add** | If new money (5–30% of today's value) went into one of 14 broad categories (sectors, broad market, gold, silver, US tech, government bonds), how would risk change? Plus the lowest-volatility spread across categories |
| **News** | Recent headlines for your stocks with FinBERT sentiment, shown as information, never as a signal |
| **In plain words** | Claude rewrites the computed results in plain language. Every number in its answer is checked against the figures it was given, and the answer is withheld if one doesn't match |
| **How well it works** | The backtest results on screen: model scores, the replay of "what to add", and the clustering check |

---

## How the insights were tested

Every model is compared against a simple baseline on data it never saw (walk-forward: train on the
past, test on the future, no look-ahead), and results are reported even where the model barely wins.

- **Volatility forecast** (32,120 forecasts, 711 securities, Nov 2025 – Nov 2026). Mean QLIKE
  (lower is better): trailing volatility 1.180, EWMA 0.555, **GARCH 0.374 (selected, 68% better than
  trailing)**, LightGBM 0.771. LightGBM had the lowest average error (7.85 vs 9.07 volatility points).
- **"What to add" replay** (600 synthetic portfolios × 10 dates, each option then held for 63 trading
  days). The category shown first lowered realised volatility by 2.48 points on average, and did
  better than adding the Nifty 50 in 99.5% of cases and a random category in 99.8%. *Caveat:* the rule
  for which category is shown first was chosen on these same dates, so this is not yet an independent
  test; it will be re-run on later data.
- **Correlation groups** hold up out of sample: stocks grouped together had an average correlation of
  0.64 over the next 63 days, against 0.26 between groups.
- **Sentiment** is collected nightly. Whether it improves the volatility forecast will be tested once
  about 2–3 months of headlines exist; the test is built and logged as pending.

---

## Tech stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2, asyncpg with plain parameterised SQL (no ORM), numpy
- **Database, auth, files:** Supabase (Postgres, Supabase Auth, Supabase Storage)
- **Frontend:** React 19, TypeScript, Vite, TanStack Query, Recharts. A dark "glass" theme with a sidebar
- **Offline ML jobs** (separate environment, never loaded by the API): pandas, scikit-learn, `arch`
  (GARCH), LightGBM, PyTorch + Hugging Face `transformers` (ProsusAI/finbert)
- **AI:** Claude API, used only to map the columns of unrecognised import files and to explain
  already-computed results
- **Files:** pandas + openpyxl to read Excel, openpyxl and fpdf2 to write the statements
- **Market data:** NSE and BSE bhavcopy files, the NSE equity/ETF lists and Nifty 500 list, NSE index
  closes, AMFI NAVs, and headlines from the GDELT Project

```
 React (Vite)  ──JWT──▶  FastAPI  ──asyncpg──▶  Supabase Postgres  ◀── nightly jobs/ (prices, news,
      │                     │  └────────────▶  Supabase Storage        FinBERT, volatility forecasts)
      └── Supabase Auth     ├──────────────▶  Claude API (import fallback + explanations)
          (login only)      └── daily sync ─▶  NSE / BSE / AMFI public files
```

The API never trains or runs a model. The heavy ML runs offline in `jobs/`, writes its results to
Postgres, and the API only reads them and does light maths (health check, tax timing, optimiser).

---

## Design decisions

These are the rules the whole project is built around (the full list is in [`CLAUDE.md`](CLAUDE.md)).

1. **The ledger is the source of truth.** Only buys and sells are stored. Holdings, average cost,
   P/L, XIRR and tax are all *derived* from them on every request, so they can never drift out
   of sync. There is no way to edit a holding directly.
2. **Nothing is ever hard-deleted.** Deleting a transaction sets `deleted_at`, and a database
   trigger copies every edit and delete into `transaction_revisions`, a full audit trail.
3. **Money is never a float.** All amounts and quantities are `Decimal` in Python and `numeric`
   in Postgres, and travel as strings in JSON. Rounding happens only when displaying.
4. **You can't sell what you don't own.** Every write takes a per-holding advisory lock and
   re-checks the running balance over time. A sale that would ever leave a holding negative,
   including one exposed by a back-dated edit, is rejected.
5. **FIFO lot matching.** Sells are matched to the oldest buys first. That gives realised P/L,
   holding periods and the short- or long-term split for tax.
6. **XIRR, not CAGR,** because real investors add and withdraw money at irregular dates.
7. **Imports never write straight to the ledger.** Upload, then staging rows, then your review,
   then commit. Committing twice can't create duplicates.
8. **Tax is a fixed-rule engine, not ML or an LLM.** Rates and holding periods live in a dated
   config ([`backend/app/services/tax/rules.py`](backend/app/services/tax/rules.py)) checked against
   the Income Tax Department's published guidance.
9. **Claude explains, it never computes.** It only rewrites numbers the engine produced, and an
   automatic check rejects any answer containing a figure that isn't in its input.
10. **No return prediction.** Volatility, correlation and sentiment are modelled; "which stock will
    go up" is not. Suggestions are category-level portfolio analysis, never stock tips.
11. **Honest evaluation.** Walk-forward splits only, a naive baseline for every model, and every
    run logged in `model_runs` with its data window and metrics.
12. **Times are stored in UTC and shown in IST;** financial years run from 1 April to 31 March.

---

## Repository layout

```
backend/
  app/
    api/v1/            routers: me, securities, transactions, portfolio, analysis (XIRR),
                       imports, tax, reports (statements), insights, internal (daily jobs)
    core/              config, JWT verification (ES256 via JWKS + legacy HS256), DB pool
    services/          ledger, fifo, valuation, xirr, statements,
                       imports/ (parsing, LLM fallback, staging, commit),
                       tax/ (rules, engine), securities_sync/ (daily NSE/BSE/AMFI job),
                       insights/ (health, tax_timing, optimizer, explain)
    schemas/           Pydantic models
  scripts/             run_daily_sync.ps1 (Windows Task Scheduler wrapper)
  tests/               pytest suite
jobs/                  offline ML: prices_backfill, news (GDELT), sentiment (FinBERT),
                       volatility (GARCH/LightGBM walk-forward), backtest; own requirements.txt
frontend/              React + TypeScript app
supabase/migrations/   SQL migrations, the single source of truth for the schema
supabase/seed.sql      a small verified seed list of securities
samples/               sample broker tradebooks for trying the import
CLAUDE.md              project spec, rules and build log
```

---

## Running it locally

### Prerequisites
- Python 3.11 or newer, and Node.js 20 or newer
- A [Supabase](https://supabase.com) project
- *(Optional)* an [Anthropic API key](https://console.anthropic.com) for the AI import fallback and
  the "In plain words" explanations

### 1. Database
Apply the SQL files in `supabase/migrations/` to your Supabase project **in filename order**
(SQL editor or the Supabase CLI). Optionally run `supabase/seed.sql`.

In the Supabase dashboard, under **Authentication → URL Configuration**, set the Site URL and a
redirect URL to `http://localhost:5173`.

### 2. Backend
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # macOS/Linux: cp .env.example .env
```
Fill in `backend/.env` (each variable is explained in `.env.example`):

| Variable | Where to find it |
|---|---|
| `SUPABASE_URL` | Project Settings → Data API (the bare URL, no `/rest/v1/`) |
| `SUPABASE_JWT_SECRET` | Project Settings → Data API → JWT Settings (legacy secret) |
| `SUPABASE_PUBLISHABLE_KEY` | Project Settings → API Keys (`sb_publishable_…`) |
| `DATABASE_URL` | **Connect** button → Session pooler URI (port 5432) |
| `INTERNAL_SYNC_SECRET` | Make one up: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `ANTHROPIC_API_KEY` | Optional; needed for the AI import fallback and the "In plain words" explanations |

Start the API:
```bash
uvicorn app.main:app --reload --port 8000
```
Interactive API docs are then at http://localhost:8000/docs.

### 3. Load market data (first run)
```bash
python -m app.services.securities_sync all
```
This downloads the NSE/BSE/AMFI lists and the latest prices (about 15 seconds). Run it daily after
market close to keep prices fresh; on Windows, `backend/scripts/run_daily_sync.ps1` is ready for
Task Scheduler.

### 4. Frontend
```bash
cd frontend
npm install
copy .env.example .env.local    # macOS/Linux: cp .env.example .env.local
npm run dev
```
Set `VITE_SUPABASE_PUBLISHABLE_KEY` in `frontend/.env.local`, and set `VITE_API_URL` if the API
isn't on port 8000. Then open http://localhost:5173, create an account, and try importing one of
the files in `samples/`.

### 5. Insights jobs (optional)
The Insights tabs need about two years of price history and the model results. The jobs have their
own environment so PyTorch never ends up in the API. Run these **from the repository root**:
```bash
python -m venv jobs/.venv
jobs\.venv\Scripts\activate     # macOS/Linux: source jobs/.venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r jobs/requirements.txt

python -m jobs.prices_backfill   # ~2 years of prices for the Nifty 500, NSE ETFs and your holdings
python -m jobs.volatility        # walk-forward evaluation + today's forecasts (< 1 min)
python -m jobs.news              # this week's headlines from GDELT (slow: the API is rate-limited)
python -m jobs.sentiment         # FinBERT scores for new headlines
python -m jobs.backtest          # the "what to add" replay and clustering check (~1 min)
```
After that, `run_daily_sync.ps1` also runs the news, sentiment and volatility jobs each night if
`jobs/.venv` exists.

### Tests
```bash
cd backend && python -m pytest -q
cd frontend && npm test
python -m pytest jobs/tests -q   # from the repository root, in the jobs environment
```

---

## API overview

All endpoints are under `/api/v1` and need a Supabase JWT (`Authorization: Bearer …`), except
`/health`. Amounts are decimal strings.

| Area | Endpoints |
|---|---|
| Profile | `GET/PATCH /me` |
| Securities | `GET /securities?q=`, `GET /securities/{isin}`, `/{isin}/price`, `/{isin}/history?from=&to=` |
| Transactions | `POST/GET /transactions`, `GET/PATCH/DELETE /transactions/{id}` |
| Portfolio | `GET /portfolio/summary`, `/holdings`, `/holdings/{isin}`, `/allocation?by=` |
| Returns | `GET /analysis/xirr` |
| Import | `POST/GET /imports`, `GET /imports/{id}`, `PATCH /imports/{id}/rows/{row}`, `POST /imports/{id}/commit`, `DELETE /imports/{id}` |
| Tax | `GET /tax/capital-gains?fy=2026-27` |
| Statements | `GET /reports/holdings?format=xlsx\|pdf`, `GET /reports/realised?fy=&format=xlsx\|pdf` |
| Insights | `GET /insights/health?period=1y\|2y`, `/tax-timing`, `/news?days=`, `/suggestions?period=&add_pct=`, `/evaluation`, `POST /insights/explain` |
| Daily jobs | `POST /internal/sync-securities`, `POST /internal/refresh-prices` (needs `X-Internal-Secret`) |

---

## Disclaimers

**Not investment advice.** The insights are educational portfolio analysis, not a recommendation to
buy or sell anything. Securities Saathi is not a SEBI-registered investment adviser. Past price
behaviour can change, and volatility forecasts describe how much prices may swing, not which way.

**Tax figures are estimates.** The capital-gains figures are an estimate to help you plan, not tax
advice. They follow the Income Tax Department's published rules (last checked October 2026), and the
app states on screen what it does not model: tax on slab-rate gains, surcharge, indexation for older
non-equity sales, the 31 January 2018 grandfathered cost, and non-deductible STT. Check your figures
with a tax professional before filing.

---

## Data sources and credits

- Market data: NSE and BSE public bhavcopy and list files, AMFI NAV files
- News: [The GDELT Project](https://www.gdeltproject.org/) (headlines, publisher and link only; no article text is stored)
- Sentiment model: [ProsusAI/finbert](https://huggingface.co/ProsusAI/finbert)
- Explanations and import fallback: [Claude](https://www.anthropic.com/) by Anthropic

---

## License

[MIT](LICENSE) © 2026 Purvansh09
