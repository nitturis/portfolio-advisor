# System Design Document — Portfolio Advisor (`v1.4.0`)

## 1. Architectural Overview

Portfolio Advisor is a local-first, privacy-preserving wealth management engine written in Python (`>= 3.11`) with a zero-framework threaded HTTP + vanilla JS Web UI (`src/web/`) and a batch Markdown report CLI (`src/main.py`).

### Design Philosophy (IPS 1.4)
- **Deterministic math owns numbers:** Goal future-value SIPs, FIFO capital gains, FD vs. Arbitrage post-tax spreads, 3-axis equity scoring (`0–100`), ETF iNAV premiums, and integer share counts are computed purely in deterministic Python (`src/analytics/`).
- **AI assists evidence & skepticism:** Local Ollama or OpenAI-compatible LLMs (`src/analytics/ai_verifier.py`) verify temporary vs. structural weakness via tool calling (`get_stock_context`, Screener/NSE quarterly results) — never placing unapproved trades and never overriding intact quality/coverage gates blindly.
- **No PII or secrets in source control:** All household configs, broker exports, API keys, and price/fundamental caches sit inside gitignored local directories (`config/user_profile.json`, `data/inbox/`, `data/cache/`, `llm_secrets/`).

```mermaid
flowchart LR
    subgraph Inputs ["Local Inputs (Gitignored)"]
        INBOX["data/inbox/<br/>ICICI / Zerodha / FDs / Other CSV"]
        CFG["config/<br/>user_profile.json · other_assets.json<br/>watchlist.json · llm_providers.json"]
        SEC["llm_secrets/<br/>API Keys"]
    end

    subgraph Ingest ["Ingest & Live Data (src/ingest)"]
        LOAD["loaders.py<br/>Authoritative Regex Parsers"]
        MKT["market_data.py<br/>AMFI NAV · NSE Quote · Yahoo 200DMA"]
        FUND["fundamentals.py &amp; sector_filings.py<br/>Screener Ratios · NSE SHP · Nifty 50 Index"]
        MFAN["mf_analytics.py<br/>MFAPI Rolling CAGR/Sharpe · NSE Bulk ETF"]
    end

    subgraph Core ["Deterministic &amp; AI Engines (src/analytics)"]
        ENG["engine.py &amp; transactions.py<br/>Glide Path · FIFO Gains · FD vs Arbitrage"]
        AIV["ai_verifier.py<br/>3-Axis IPS Scorer · Multi-LLM Tool Calls"]
        HIST["history_store.py<br/>SQLite Snapshots &amp; Outcome Tracker"]
        REP["reports.py<br/>Tab 1–7 ViewModels &amp; Tab 6→7 Pipeline"]
    end

    subgraph Surface ["Delivery Interfaces"]
        WEB["src/web/server.py &amp; views.py<br/>7-Tab Responsive Web UI + JSON APIs"]
        CLI["src/main.py<br/>Weekly / Monthly / Yearly Markdown Reports"]
        BROK["External Broker Confirmation<br/>Zerodha Kite · Coin · ICICI Direct"]
    end

    INBOX --> LOAD --> ENG
    CFG --> ENG
    CFG --> REP
    LOAD --> MKT --> REP
    MKT --> FUND --> AIV --> REP
    MKT --> MFAN --> REP
    SEC --> AIV
    ENG --> REP
    REP --> HIST
    REP --> WEB --> BROK
    REP --> CLI
```

---

## 2. Module & Package Architecture

| Layer | Module | Primary Responsibility |
| :--- | :--- | :--- |
| **Packaging & Entrypoints** | `pyproject.toml`, `src/main.py`, `src/web/server.py` | Installs `portfolio-advisor-web` (`src.web.server:main`) and `portfolio-advisor-cli` (`src.main:main`). |
| **Ingest & Parsing** | `src/ingest/loaders.py` | Regex-matched loading (`icici_eqt_summary`, `icici_eqportfolio`, `icici_eqt_all`, `icici_mf`, `zerodha_holdings`, `fixed_deposits`, `other_investments`). Uses authoritative equity summary files when present alongside duplicate raw exports. |
| **Market & Fundamental Feeds** | `src/ingest/market_data.py`, `src/ingest/fundamentals.py`, `src/ingest/sector_filings.py`, `src/ingest/mf_analytics.py` | Thread-safe `NseSession` (NSE cookie bootstrap), AMFI NAVAll + MFAPI historical NAVs (`rf = 6.5%`, UTI Nifty 50 benchmark `120716`), bulk NSE ETF `iNAV` / turnover (`/api/etf`), Nifty 50 constituents (`/api/equity-stockIndices`), Screener ratios/quarters, and bank/capital-goods KPI extractors (`GNPA`, `NNPA`, `NIM`, `CASA`, `order_book_cr`). |
| **Core Financial Engines** | `src/analytics/engine.py`, `src/analytics/transactions.py` | Goal FV SIP math (`_allocate_goal_sips`), age-based retirement glide path (`100 - age` clamped `[35, 80]`, de-risking `5%/yr` inside lead years), T-24 purchase glide alerts, Feb 1–Mar 15 rebalance + Apr 1–May 31 Corporate NPS alerts, FIFO tax ledger (`LTCG` vs `STCG`), and `analyze_fd_vs_mf()` slab-aware Arbitrage comparison. |
| **3-Axis IPS & AI Auditor** | `src/analytics/ai_verifier.py` | Quantitative scorer (`evaluate_pre_exit_quantitatively`), `< 55%` missing-data gate (`INSUFFICIENT DATA`), multi-provider LLM runner (`ollama` + `openai_compat` with exponential 429 backoff), and qualitative conflict resolver (`resolve_exit_action`). |
| **History & Outcomes** | `src/analytics/history_store.py` | SQLite (`data/cache/portfolio_history.db`) tracking daily score snapshots (`score_delta`) and post-decision price outcomes (`Avoided Loss` / `Validated HOLD` / `False SELL Risk`). |
| **Report & UI Pipeline** | `src/analytics/reports.py`, `src/web/service.py`, `src/web/views.py`, `src/web/auth.py` | Orchestrates concurrent cached loads & background jobs (`_BG_JOBS`), builds Tab 6 → Tab 7 pipeline (`build_opportunities_data` → `build_mutual_funds_data` → `_build_sip_deployment_plan`), enforces PBKDF2 + HMAC Web UI authentication, and renders 7 responsive HTML views + `/login` with mobile card tables and inline glossary popups. |

---

## 3. Core Decision Algorithms

### 3.1 3-Axis IPS 1.4 Equity Scoring (`0–100`)
Each equity (held or on Tab 6 Watchlist / Market Scan) is evaluated across weighted pillars (`evaluate_pre_exit_quantitatively`):
- **Axis 1 — Quality (`70` pts normalized):**
  - *Capital Efficiency (`25` pts):* Non-financials use `ROCE` (`>= 15%` -> `25`, `12–14.9%` -> `16`, `8–11.9%` -> `8`, `< 8%` -> `0`). Banks/NBFCs (`_is_financial_sector`) are **exempt** from ROCE/D/E and scored on `ROE` (`>= 13%` -> `25`).
  - *Profitability & Earnings (`25` pts):* TTM / 5Y profit CAGR & positive EPS.
  - *Sales & Cash Flow (`20` pts):* 5Y Sales CAGR + TTM FCF / `< 2` negative CFO years in 5Y (banks use financial sector credit-growth handling).
- **Axis 2 — Trajectory (`15` pts + Classification):** `FII + DII` QoQ delta (`8` pts) + `vs 200-DMA` trend (`7` pts) → `IMPROVING / STABLE`, `CYCLICAL WEAKNESS`, `STRUCTURAL DETERIORATION`, or `INSUFFICIENT DATA`.
- **Axis 3 — Valuation (`15` pts):** Sector-relative `P/E <= 1.25x Sector P/E` (or `P/B` tiers for Financials).
- **Data Coverage Gate (`55%`):** If populated weight is `< 55%`, the engine **blocks** automated `BUY` or `SELL` calls (`VERIFY / INSUFFICIENT DATA`) so missing data is never penalized as bad quality.

### 3.2 Consolidated Mutual Fund & Passive Optimization
- **Tax Buckets (`plan_mf_switches`):**
  1. **Immediate Loss Switches:** Exit Regular plans at a loss (`0` tax + capital loss offset).
  2. **FIFO Equity LTCG Switches:** Switch FIFO `> 12-month` Equity/Hybrid units strictly within the remaining `Rs. 1,25,000/yr` LTCG room (adjusted for already realized FY gains from ledger/profile).
  3. **Debt Regular Isolation:** Taxed at marginal income slab (`investor.tax_slab_pct`) — excluded from equity LTCG room.
- **FD vs. Direct Arbitrage Hurdle (`analyze_fd_vs_mf`):**
  - Benchmark Arbitrage MF assumed at `7.00%` gross → **`6.12%`** conservative net (`12.5%` LTCG) to **`7.00%`** (`0%` within Rs. `1.25L` exemption).
  - Low-slab FDs (`eff_slab <= 10%`, `gross >= 6.0%`, `6.12% - fd_post_pct <= 0.50%`) stay **`KEEP FD`** until maturity (`auto_renew` disabled), while excess high-slab cash above `min_emergency_buffer` flags **`SHIFT`** to Arbitrage MF or loan prepayment (`rate > 7.5%`).

### 3.3 One-Direction `Tab 6 → Tab 7` Capital Funnel
1. **Tab 6 (`/opportunities`)** screens Watchlist symbols (`config/watchlist.json`), bulk NSE ETFs (`/api/etf`), and Nifty 50 52W-dip candidates (`/api/equity-stockIndices`). It does **not** allocate rupees itself, avoiding double-counting.
2. **Tab 7 (`/sip-plan`)** consumes Tab 6 outputs once:
   - **ETF iNAV/Liquidity Gate (`_pick_etf`):** Any core ETF showing `premium_pct > +2.0%` or `turnover_cr < Rs. 1.5 Cr/d` in Tab 6 is auto-routed to the matching **Zerodha Coin Direct MF**.
   - **Single Budget Cap:** Monthly SIP (`monthly_planned_rs <= investor.monthly_surplus`) and One-Time Stock Exits (`kids_planned_rs + satellite_planned_rs <= sell_proceeds_est`) use `int(amt // price)` integer share floors for ETFs/stocks, sweeping residuals strictly within budget. Optional Watchlist/Market-Scan stock buys (`0%–40%` via `/api/sip-split`) only pick `BUY / ACCUMULATE` stocks respecting `<= 8%` net-worth concentration and `<= 20` stock count caps.

---

## 4. Storage & Caching (`data/cache/` & `llm_secrets/`)

| Path | Format | Purpose |
| :--- | :--- | :--- |
| `data/cache/latest_prices.json` | JSON | Cached LTPs & AMFI NAVs by symbol/scheme |
| `data/cache/stock_fundamentals.json` | JSON | Screener ratios, quarterly EPS/Sales, NSE P/E & FII/DII SHP |
| `data/cache/sector_kpis.json` | JSON | Extracted banking (`GNPA`, `NNPA`, `NIM`, `CASA`) & order-book KPIs |
| `data/cache/mf_analytics.json` | JSON | Varsity 3Y/5Y rolling returns, Sharpe, Sortino, Up/Down capture, TE |
| `data/cache/etf_liquidity.json` | JSON | Live NSE bulk ETF `ltp`, `inav`, `premium_pct`, `turnover_cr` |
| `data/cache/market_scan.json` | JSON | Nifty 50 dip scan candidates & timestamp |
| `data/cache/pre_exit_verifications.json` | JSON | Timestamped AI verification verdicts (`> 7 days` triggers Re-validate) |
| `data/cache/portfolio_history.db` | SQLite | `score_snapshots` and `decision_history` outcome tracking |
| `llm_secrets/<provider>.key` | Plaintext (`0600`) | Isolated API credentials outside `config/llm_providers.json` |
| `llm_secrets/web_auth.json` | JSON (`0600`) | PBKDF2-SHA256 password hash, 16-byte salt, and rotatable HMAC session secret |

---

## 5. Security & Trade Safety Boundaries
1. **Execution safety:** Kite Publisher / Coin / ICICI action buttons only pre-fill order parameters or copy/open broker order tickets — **zero silent/autonomous order submission**.
2. **Upload safety:** `parse_multipart_and_save_inbox_upload` sanitizes filenames (`_SAFE_NAME_RE`), prevents path traversal, restricts extensions to `.csv`, `.xls`, `.xlsx`, and caps payloads (`25 MiB`).
3. **Secret redaction:** `GET /api/llm-config` and `POST /api/llm-config` strip raw keys and store them separately under `llm_secrets/`.
4. **Web UI & API Authentication (`src/web/auth.py`):** When enabled via `llm_secrets/web_auth.json` (`--set-login` or Tab 5) or `PORTFOLIO_WEB_PASS` env var, all browser pages redirect (`302` → `/login`) and all `/api/*` endpoints return `401` unless authenticated via an `HttpOnly; SameSite=Lax` HMAC-signed `pa_session` cookie (7-day TTL). Failed logins are rate-limited (`5` attempts / `60s` → `429`), and changing/disabling credentials rotates the session secret.
