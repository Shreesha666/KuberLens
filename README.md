<div align="center">
  <img src="static/branding/logo/kuberlens-primary-logo.png" alt="KuberLens Logo" width="96" />
  <h1>KuberLens — Indian Stock Market Research &amp; Intelligence Platform</h1>
  <p>📊 Personal equity research, technical &amp; fundamental analysis, FIFO portfolio intelligence, IPO analytics, paper trading, and ML shadow evaluation built for NSE and BSE markets.</p>
</div>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.12%20%7C%203.13-blue?style=flat-square&logo=python&logoColor=white" alt="Python" /></a>
  <a href="https://www.djangoproject.com/"><img src="https://img.shields.io/badge/Django-5.1-092E20?style=flat-square&logo=django&logoColor=white" alt="Django 5.1" /></a>
  <a href="https://htmx.org/"><img src="https://img.shields.io/badge/UI-HTMX%20%2B%20Bootstrap%205-7952B3?style=flat-square" alt="HTMX + Bootstrap 5" /></a>
  <a href="https://lightgbm.readthedocs.io/"><img src="https://img.shields.io/badge/ML-LightGBM%20%2B%20scikit--learn-orange?style=flat-square" alt="ML Stack" /></a>
  <a href="ARCHITECTURE.md"><img src="https://img.shields.io/badge/Architecture-Modular%20Monolith-informational?style=flat-square" alt="Architecture" /></a>
</p>

KuberLens is a **Django Modular Monolith** engineered for Indian equity markets (**NSE** and **BSE**). It unifies market research, interactive charting, FIFO portfolio accounting, IPO lifecycle tracking, quantitative swing scanning, virtual paper trading, ML regime/ranking models, and an embedded MkDocs user guide in a single self-hosted web application.

<div align="center">
  <img src="static/branding/kuberlens-hero.svg" width="100%" alt="KuberLens Animated Hero Banner" />
</div>

> [!NOTE]
> **⚖️ Regulatory Disclaimer:** KuberLens is designed strictly for personal research, educational analysis, and risk modeling. Algorithmic signals, ML rankings, and target projections are derived from historical data and mathematical formulas and do not constitute investment advice.

---

## 📑 Table of Contents

1. [🏗️ Architecture & Design Principles](#architecture-design-principles)
2. [✨ Core Capabilities](#core-capabilities)
3. [📁 Repository Structure](#repository-structure)
4. [🛠️ Technology Stack](#technology-stack)
5. [⚙️ Configuration & Environment Variables](#configuration-environment-variables)
6. [🚀 Local Development Quickstart](#local-development-quickstart)
7. [🧭 Platform Navigation & URL Directory](#platform-navigation-url-directory)
8. [🧪 Testing & Code Quality](#testing-code-quality)
9. [🐳 Operations, Shadow EOD & Docker Runbook](#operations-shadow-eod-docker-runbook)
10. [📚 Additional Documentation](#additional-documentation)

---

<a id="architecture-design-principles"></a>
## 🏗️ Architecture & Design Principles

<div align="center">
  <img src="static/branding/kuberlens-architecture.svg" width="100%" alt="KuberLens System Architecture Walkthrough" />
</div>

```mermaid
flowchart LR
    UI["🖥️ Browser (Bootstrap 5 + HTMX + Canvas/ECharts)"] -->|HTTP / Partial Swaps| Apps["🧩 Django Apps (apps/*)"]
    Apps --> Services["⚙️ Domain Services (services/*)"]
    Services --> Integrations["🔌 External Integrations (integrations/*)"]
    Apps --> DB[("🗄️ PostgreSQL / SQLite")]
    Services --> Cache[("🔴 Redis / LocMemCache")]
    Celery["⏱️ Celery Worker & Beat"] --> Services
    Celery --> Cache
    Integrations --> Providers["🌐 Jugaad-Data · yfinance · Kite · Gemini · Logo CDNs"]
```

- ⚡ **SPA-Like HTMX Shell:** `django-htmx` swaps `#main-content` partials with browser history support (`htmx:historyRestore`) while preserving full HTML fallback on direct loads.
- 🏷️ **Canonical Asset Separation:** Canonical company identity (`Instrument` by ISIN) is decoupled from exchange-specific listings (`ExchangeListing` for NSE and BSE).
- 📒 **Immutable FIFO Ledger:** Portfolio accounting uses an append-only `HoldingTransaction` ledger; open lots, charges, and realized P&L are deterministically computed via FIFO matching.
- 🧱 **Isolated Service & Integration Layers:** Business logic lives under `services/` and external adapters under `integrations/`, keeping Django views thin.
- 🔐 **Encrypted Broker Secrets:** External broker keys and OAuth tokens are encrypted at rest with Fernet (`FIELD_ENCRYPTION_KEY`).
- 🎨 **Local-First Assets:** Equity logos (`services/logos/service.py`) resolve from local SVG storage (`static/branding/stock_logos/`) first, falling back to Shareperks/GitHub CDNs and deterministic SVG monograms.

---

<a id="core-capabilities"></a>
## ✨ Core Capabilities

| Domain | Key Features | Primary Modules |
| :--- | :--- | :--- |
| 📈 **Market Dashboard & Stocks** | Live indices overview, advance/decline breadth, smart symbol/ISIN/company search with dual-exchange (`NSE` + `BSE`) sibling resolution and dynamic `.NS`/`.BO` discovery, sector analysis, and candlestick/indicator charting (HTML5 Canvas + vendored Lightweight Charts & ECharts). | `apps/dashboard`, `apps/stocks`, `apps/market`, `apps/instruments` |
| 📐 **Technical & Fundamental Hubs** | Wilder's RSI, MACD, Bollinger Bands, ATR, Stochastic RSI, SMA/EMA, OBV; 5-factor fundamental scoring (profitability, solvency, valuation, growth, shareholding). | `apps/technical_analysis`, `apps/fundamental_analysis`, `services/indicators`, `services/fundamentals` |
| 🧠 **AI Research & Dual Recommendations** | Dual-perspective evaluator (Existing Holder vs. New Prospective Investor) with Chandelier ATR stops, structural targets, and optional Gemini AI research summaries (`AI_PROVIDER=gemini` or `fallback`). | `apps/ai_analysis`, `services/recommendations`, `services/ai`, `integrations/ai_providers` |
| 💼 **Portfolio & FIFO Holdings** | FIFO lot matching, brokerage/STT/turnover charge capitalization, bonus/split/dividend adjustments, CSV/broker import, concentration alerts, and investment journal. | `apps/portfolio`, `apps/holdings`, `services/portfolio` |
| 🚀 **IPO Intelligence Suite** | Mainboard & SME lifecycle tracking, GMP + QIB + fundamental listing predictor, bid planner with SEBI retail lottery math, Family Demat/PAN Vault with batch bidding, Link Intime/KFintech/Bigshare registrar checks, IPO comparison matrix, and debut backtester. | `apps/ipo`, `services/ipo` |
| 🎯 **Swing Trading & Risk Hub** | Quantitative scanners (SMA Pullback, Oversold Mean-Reversion, Volatility Breakout, Volume Climax), ATR position sizer, and pre/post-trade psychology journal. | `apps/trading`, `services/trading`, `services/risk` |
| 📝 **Paper Trading Terminal** | Multi-sandbox virtual execution terminal with Market, Limit, and Custom Price orders, GTT SL/target brackets, Indian brokerage/statutory tax estimation, adaptive Behavioral Coach (`Portfolio Tracking` / `Hybrid` / `Active` modes), 1-click square-off, selective bulk delete, sandbox comparison, and Trade Journal export. | `apps/paper_trading`, `services/paper_trading` |
| 🤖 **ML Engine & Shadow EOD** | LightGBM + scikit-learn stock ranking, statistical market regime classification, Risk Intelligence Dashboard, and automated shadow EOD evaluation pipeline. | `apps/ml_engine`, `services/ml`, `models/` |
| 📊 **Strategy Backtesting** | Chronological event-driven backtester modeling slippage and Indian statutory fees, reporting CAGR, Sharpe Ratio, Max Drawdown, Win Rate, and Profit Factor. | `apps/backtesting`, `services/backtesting` |
| 🔗 **Brokers, Alerts, Reports & Help** | Read-only Zerodha Kite Connect v3 sync, NSE F&O master, news & corporate actions calendar, threshold alerts & notifications, printable PDF tear-sheets/CSV exports, provider health settings, and embedded MkDocs user guide at `/help/`. | `apps/brokers`, `apps/news`, `apps/alerts`, `apps/notifications`, `apps/reports`, `apps/settings_app`, `apps/core` |

---

<a id="repository-structure"></a>
## 📁 Repository Structure

```text
📦 KuberLens/
├── 📂 apps/                  # 24 Django modular apps (accounts, stocks, ipo, portfolio, ml_engine, paper_trading, ...)
├── 📂 services/              # Isolated domain services (indicators, fundamentals, logos, ml, paper_trading, risk, ...)
├── 📂 integrations/          # External adapters (ai_providers, broker_providers, market_data)
├── 📂 config/                # Project settings (base, development, production), root URLs, Celery & WSGI/ASGI
├── 📂 templates/             # Django & HTMX partial templates organized per module
├── 📂 static/                # CSS, JS charting engine, vendored ECharts/Lightweight Charts, brand & stock SVG logos
├── 📂 scripts/               # DB backup/restore, docs builder, screenshot capture, health check & shadow EOD runners
├── 📂 docs/                  # MkDocs Material source documentation and AIML phase reports
├── 📂 site/                  # Built MkDocs static site served by Django at /help/
├── 📂 models/                # Trained ML model artifacts
├── 📂 requirements/          # Modular dependency manifests (base.txt, local.txt, production.txt)
├── 📄 requirements.txt       # Consolidated all-in-one dependency manifest
├── ⚙️ start / stop           # Executable background dev server scripts (default port 8001 + log cleanup)
└── 📂 tests/                 # 45 pytest modules (431 tests) covering views, services, ML pipelines, and integrations
```

---

<a id="technology-stack"></a>
## 🛠️ Technology Stack

| Layer | Technology |
| :--- | :--- |
| **Runtime & Framework** | Python 3.12 / 3.13, Django 5.1, Django REST Framework 3.15+ |
| **Frontend & Charting** | Bootstrap 5, `django-htmx`, HTML5 Canvas (`static/js/charting.js`), vendored `echarts` & `lightweight-charts` |
| **Database & Caching** | PostgreSQL 16 (`psycopg`), SQLite fallback in development, Redis 7 (`LocMemCache` fallback in development) |
| **Async & Scheduling** | Celery 5.4 + Celery Beat (`config`), plus cron/systemd/launchd shadow EOD scripts |
| **ML & Quantitative** | `lightgbm`, `scikit-learn`, `pandas`, `scipy`, `joblib` |
| **Market & AI Providers** | `jugaad-data`, `yfinance`, Zerodha Kite Connect adapter, optional Gemini API (`AI_PROVIDER`) |
| **Security & Docs** | `cryptography` (Fernet), Material for MkDocs (`mkdocs.yml`) |
| **Testing & Linting** | `pytest`, `pytest-django`, `pytest-cov`, `ruff` |

---

<a id="configuration-environment-variables"></a>
## ⚙️ Configuration & Environment Variables

Copy `.env.example` to `.env` in the repository root and configure values as needed:

```bash
cp .env.example .env
```

| Variable | Default / Example | Purpose |
| :--- | :--- | :--- |
| `DJANGO_SECRET_KEY` | *(required)* | Django cryptographic signing key |
| `DJANGO_DEBUG` | `True` | Debug mode toggle |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed hostnames |
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/stock_intelligence` | PostgreSQL DSN (development falls back to `db.sqlite3` if unset) |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis cache URL (development falls back to `LocMemCache` if unreachable) |
| `CELERY_BROKER_URL` | `redis://localhost:6379/0` | Celery message broker URL |
| `CELERY_RESULT_BACKEND` | `redis://localhost:6379/0` | Celery task result backend |
| `FIELD_ENCRYPTION_KEY` | *(required)* | 32-byte URL-safe base64 Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `ENABLE_JUGAAD_DATA` | `True` | Enable `jugaad-data` NSE feed |
| `ENABLE_YAHOO_FINANCE` | `True` | Enable `yfinance` market feed |
| `MARKET_DATA_PROVIDER_PRIORITY` | `jugaad,yahoo` | Ordered provider fallback priority |
| `MARKET_DATA_CACHE_TTL` | `30` | Quote cache TTL in seconds |
| `HISTORICAL_DATA_CACHE_TTL` | `86400` | Historical candle cache TTL in seconds |
| `SHAREPERKS_LOGO_BASE_URL` | `https://company-logo.shareperks.in/logo` | Base URL for ISIN vector company logos |
| `AI_PROVIDER` | `fallback` | Optional in `config/settings/base.py`: `gemini` or `fallback` |
| `GEMINI_API_KEY` | *(empty)* | Optional API key when `AI_PROVIDER=gemini` |
| `GEMINI_MODEL` | `gemini-2.0-flash` | Gemini model identifier |

---

<a id="local-development-quickstart"></a>
## 🚀 Local Development Quickstart

### 1. Create Virtual Environment & Install Dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Or install environment-specific manifests from requirements/ (e.g. requirements/local.txt)
```

### 2. Initialize Database & Admin User

```bash
python manage.py migrate
python manage.py create_dev_user
```

> [!TIP]
> `create_dev_user` creates a default superuser (`admin` / `Admin@12345`) unless it already exists. Pass `--username`, `--password`, and `--email` to customize, or run `python manage.py changepassword admin` to rotate it later.

### 3. Seed Market, Research, IPO & Portfolio Data

Run the idempotent management commands you need for local development:

```bash
# Core equity universe & historical research
python manage.py seed_instruments
python manage.py seed_nifty250
python manage.py seed_stock_research

# Portfolio, screeners, watchlists, news & IPOs
python manage.py seed_portfolio
python manage.py seed_screener_and_watchlists
python manage.py seed_news_and_events
python manage.py seed_ipo_data

# Pre-warm vector stock logos into static/branding/stock_logos/
python manage.py sync_stock_logos --concurrency 16
```

Additional operational management commands available in the project include `ingest_nse_universe`, `ingest_eod_data`, `import_market_data`, `sync_ipo_data`, `sync_dividends`, `import_user_holdings`, `scan_swing_setups`, `build_ml_dataset`, and `run_shadow_eod_pipeline`.

### 4. Build In-App Documentation & Start Server

```bash
# Build MkDocs static guide into site/ (requires mkdocs in your environment)
python manage.py build_docs

# Option A: Background helper scripts (default port 8001; pass optional port e.g. ./start 8000)
./start
./stop

# Option B: Foreground Django development server
python manage.py runserver 8000
```

Visit `http://127.0.0.1:8001/` when using `./start` (or `http://localhost:8000/` with foreground `runserver`, and append `/help/` for the embedded User Guide). `./start` writes runtime output to `logs/server_<port>.log` and keeps its PID in `/tmp`, while `./stop` terminates the server process tree and clears `logs/server_<port>.log` and `logs/django.log`.

### 5. Optional: Run Celery Worker & Beat

```bash
celery -A config worker --loglevel=info
celery -A config beat --loglevel=info
```

---

<a id="platform-navigation-url-directory"></a>
## 🧭 Platform Navigation & URL Directory

| Module | Route | Purpose |
| :--- | :--- | :--- |
| 🏠 **Executive Dashboard** | `/` | Market indices, portfolio overview, regime snapshot |
| 📋 **Stock Directory** | `/stocks/` | Searchable NSE/BSE listings, live quotes, logos |
| 🔍 **Stock Profile** | `/stocks/<symbol>/` | Candlestick chart, indicators, fundamentals, dual recommendations |
| 🧩 **Sector Analysis** | `/stocks/sectors/` | Sector-level market breakdown |
| 📐 **Technical Analysis Hub** | `/research/technical/` | Technical signals, RSI/MA scans |
| 🏛️ **Fundamental Analysis Hub** | `/research/fundamental/` | Valuation multiples, ROCE/ROE, 5-factor scores |
| 🧠 **AI Research Hub** | `/research/ai/` | AI research hub and `/research/ai/recommendations/` |
| 🚀 **IPO Intelligence Centre** | `/ipo/` | Primary market dashboard, `/ipo/issues/`, `/ipo/calendar/`, `/ipo/compare/`, `/ipo/backtest/` |
| 👨‍👩‍👧 **IPO Family Vault & Applications** | `/ipo/family-vault/` | Family Demat/PAN vault, `/ipo/applications/`, `/ipo/<symbol>/bid-planner/` |
| 💼 **Portfolio & Holdings** | `/portfolio/` | Portfolio overview, `/portfolio/import/`, `/portfolio/journal/`, `/portfolio/holdings/` |
| 📝 **Paper Trading Terminal** | `/papertrading/` | Multi-sandbox virtual terminal, custom/limit/market orders, behavioral coach, bulk delete, square-off |
| 🔎 **Stock Screener & Watchlists** | `/screener/`, `/watchlists/` | Multi-variable equity screener and user watchlists |
| 🎯 **Swing Trading & Risk** | `/trading/` | Swing setup scanner, `/trading/risk-management/`, `/trading/journal/` |
| 🤖 **ML & Risk Intelligence** | `/ml/` | ML rankings, regime engine, `/ml/risk-dashboard/`, shadow run trigger |
| 📊 **Strategy Backtesting** | `/backtesting/` | Historical strategy simulation with slippage & statutory taxes |
| 🔗 **Brokers & Derivatives** | `/brokers/` | Kite Connect settings/sync and `/brokers/derivatives/` F&O master |
| 🔔 **News, Alerts & Notifications** | `/news/`, `/alerts/`, `/notifications/` | News feed, threshold alert rules, unread notification center |
| 📄 **Reports & Settings** | `/reports/`, `/settings/data-sources/` | Printable tear-sheets, CSV exports, data provider health |
| 📚 **Health & In-App Docs** | `/core/health/`, `/help/` | Application health endpoint and embedded MkDocs user guide |

---

<a id="testing-code-quality"></a>
## 🧪 Testing & Code Quality

The `tests/` directory contains **45 test modules** (431 tests collected via `.venv/bin/python -m pytest --collect-only -q`).

```bash
# Run full test suite
.venv/bin/python -m pytest

# Run with coverage across apps, services, and integrations
.venv/bin/python -m pytest --cov=apps --cov=services --cov=integrations --cov-report=term-missing

# Run Ruff linter (configured in pyproject.toml)
.venv/bin/python -m ruff check .

# Verify in-app help docs integration
python scripts/verify_help_integration.py
```

---

<a id="operations-shadow-eod-docker-runbook"></a>
## 🐳 Operations, Shadow EOD & Docker Runbook

### 💾 Database Backup & Restore

```bash
./scripts/backup_db.sh
./scripts/restore_db.sh backups/<archive>.sql.gz
```

### 🤖 ML Shadow EOD Automation

Automated EOD dataset ingestion and shadow evaluation helpers live in `scripts/`:
- Shell runner: `scripts/run_shadow_eod_cron.sh`
- macOS launchd plist: `scripts/com.kuberlens.shadow.eod.plist`
- Linux systemd units: `scripts/kuberlens-shadow-eod.service` and `scripts/kuberlens-shadow-eod.timer`

### 📦 Docker Compose

`docker-compose.yml` defines `db` (PostgreSQL 16), `redis` (Redis 7), `web` (Gunicorn), `celery_worker`, and `celery_beat`:

```bash
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_instruments
docker compose exec web python manage.py seed_stock_research
```

> [!IMPORTANT]
> **Deployment Notes:**
> - `docker-compose.yml` defaults `POSTGRES_DB` to `stockmarket_intel` and `POSTGRES_USER` to `stockuser`, whereas `.env.example` sets `DATABASE_URL` to `stock_intelligence` with user `postgres`. Align `.env` with `docker-compose.yml` before starting containers.
> - `Dockerfile` configures `HEALTHCHECK` against `http://localhost:8000/health/`, while `config/urls.py` mounts `apps.core.urls` at `/core/health/`. Update the healthcheck URL or add a `/health/` route if deploying with the container healthcheck enforced.
> - Run `python manage.py check --deploy --settings=config.settings.production` prior to production rollout.

---

<a id="additional-documentation"></a>
## 📚 Additional Documentation

- 🏛️ [ARCHITECTURE.md](ARCHITECTURE.md) — System architecture and module boundaries
- 🔌 [DATA_SOURCES.md](DATA_SOURCES.md) — Market data providers and ingestion details
- 📜 [MASTER_SPECIFICATION_DJANGO.md](MASTER_SPECIFICATION_DJANGO.md) — Platform specification
- 📋 [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) — Overall implementation status
- 🤖 [IMPLEMENTATION_AIML.md](IMPLEMENTATION_AIML.md) — AI/ML architecture & implementation notes
- 📝 [papertrading_implementation_status.md](papertrading_implementation_status.md) — Paper trading module status
- 🚀 [IPO_research.md](IPO_research.md) — IPO intelligence design & research notes
- 🗺️ [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) — Phased development roadmap
- 📖 [docs/AIML_ARCHITECTURE.md](docs/AIML_ARCHITECTURE.md) — Detailed AIML architecture & phase reports in [docs/](docs/)
