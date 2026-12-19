# Product Requirements Document (PRD) — Portfolio Advisor (`v1.4.0`)

## 1. Problem Statement
Indian retail investors using multiple brokers (e.g., ICICI Direct + Zerodha Kite/Coin), family PAN accounts (Self + Spouse), Regular + Direct Mutual Funds, Bank FDs, and Stock Baskets struggle with four recurring failure modes:
1. **Hidden Fee & Tax Leakage:** Holding `0.9%/yr` commission Regular Mutual Funds, idle high-tax savings/FDs alongside an `8.5%+` home loan, or missing the annual `Rs. 1.25L` Equity LTCG tax-free switch and tax-loss harvesting windows.
2. **Fragmented Clutter & Emotion-Driven Exits:** Over-diversifying beyond 20 stocks across accounts, accumulating `< Rs. 25,000` micro-positions via baskets, and panic-selling cyclical dips of `ROCE >= 15%` compounders (or blindly holding permanent losers).
3. **Plan Conflict & Double-Counting:** Research watchlists, ETF recommendations, MF switches, and Monthly/Goal SIP budgets computed in silos without respecting exact live prices or single total budgets.
4. **Vendor/Privacy Lock-in:** Commercial portfolio trackers upload sensitive PAN, bank balances, and broker ledgers to third-party clouds.

---

## 2. Target Personas
- **Primary High-Slab DIY Investor (`30%` slab):** Wants consolidated multi-broker analytics, exact FIFO tax switches, debt/arbitrage optimization, and quantitative + AI verification before selling stocks.
- **Family Household Co-Holder (`0%–10%` Spouse PAN):** Needs cross-PAN tax optimization so high-rate FDs (`>= 6%`) are preserved cleanly under the lower tax slab while high-slab excess shifts to equity-taxed Arbitrage MFs or loan prepayment.
- **Newcomer Onboarding Any Portfolio:** Starts cleanly with gitignored `config/*.example.json` templates, downloads FD/Investment CSV templates, uploads exports via Browser Inbox, and configures Goals/Loans/LLMs purely in UI without editing code.

---

## 3. Product Goals & Success Metrics
1. **Zero-Config Generic Onboarding:** Any user sets up profile, children/goals, loans, PAN mappings, and LLM keys via **Tab 5 (`/settings`)** and **Tab 1 (`/`)** within 10 minutes.
2. **Zero Blind Automated Buys/Sells:** Every `SELL`, `TRIM`, `BUY`, and `MF SWITCH` recommendation displays deterministic 3-axis IPS metrics, `>= 55%` data coverage gate, and human confirmation tracking (`Approve / Executed / Defer`).
3. **Budget-Exact One-Direction Execution:** `Tab 6 → Tab 7` ensures **Monthly SIP Planned `<= monthly_surplus`** and **One-Time Buys (`Kids + Watchlist/Scan`) `<= sell_proceeds_est`** at live NSE/AMFI prices with whole-share ETF/stock sizing.
4. **Device & Accessibility Parity:** Clean responsive rendering across mobile viewports, tablets, 27" monitors, and 4K displays, with interactive column glossaries (`?`) and IPS score popups (`ⓘ`).

---

## 4. Functional Requirements (Mapped to Implemented Routes)

### Tab 1 — `1. Overview & Inbox` (`GET /`, `POST /api/upload`, `GET /api/templates/<kind>`)
- Display total Net Worth, Investable Portfolio, Actual vs. Age-Adjusted Target Equity %, segment pie/breakdown table, and time-window alerts (`T-24` Purchase Glide, `Feb 1 – Mar 15` Rebalance, `Apr 1 – May 31` Corporate NPS, `<= 30d` FD Maturity).
- Drag-and-drop Inbox upload for `.csv`, `.xls`, `.xlsx` files plus downloadable CSV templates (`fixed_deposits`, `other_investments`).
- One-click **Refresh Live Prices** (`POST /api/refresh?async=1`) with non-blocking job polling (`GET /api/job/<job_id>`).

### Tab 2 — `2. Stocks & Brokers` (`GET /stocks`)
- Prioritize actionable decisions cleanly: **Tax-Loss / Weak Exits & Quality-Dip Review (`< Rs. 25k, Loss < 0`)**, **Micro-Positions (`< Rs. 25k, P&L >= 0`)**, **Core Positions (`>= Rs. 25k`)**, and low-priority **Cross-Account Consolidations**.
- Display **Full Company Name**, broker code, hover **ISIN**, Sector Concentration table, **SIP Decision vs. Existing Share Action** badges (`Pause SIP` vs. `Hold Shares`), inline AI verdict gist, and 1-click Kite / ICICI Direct pre-filled order hooks.
- Interactive filters (`Action`, `Broker`, `Sector`, `SIP Call`, `Search`), clickable signal explainers, and 1-click copy for IPS `[1.3.D]` prompts.

### Tab 3 — `3. Mutual Funds & Tax` (`GET /mutual-funds`)
- **Section A:** Consolidated quantitative MF table reconciling **Study 1 (Tax/Switch)**, **Study 2 (Varsity Risk)**, and **Study 3 (Passive/Fee)** with buy NAV, current NAV, units, P&L, broker/PAN badge, and filterable execution actions.
- **Section B:** Expandable study drill-downs across all 4 tax buckets (`B.1` Loss exits, `B.2` Equity FIFO LTCG, `B.3` Debt slab-taxed, `B.4` Direct zero-trail) + `B.5` Varsity Rolling/Sharpe/Sortino/Capture table.
- **Section C:** Core Passive Mix & Step-by-Step Regular → Direct Index/Gold ETF upgrade plan (with clean handoff link to Tab 7 for ETF execution & SIPs).
- **Section D:** Account-by-account **FD vs. Direct Arbitrage MF** post-tax matrix, Emergency Floor safeguard, DICGC Rs. 5L bank warning, and Auto-Renew warnings.
- **Section E:** Dynamic PAN & regime Tax-Saving Playbook.

### Tab 4 — `4. AI Exit Audit (1.3.D)` (`GET /ai-audit`, `POST /api/verify-exit`, `POST /api/decision`)
- Interactive responsive KPI strip (`EXECUTE SELL`, `TRIM / REVIEW`, `VERIFY / LOW COV`, `HOLD`, `AI VS QUANT CONFLICTS`, `FRESH <= 7d`, `STALE / PENDING`) plus selectable multi-provider LLM dropdown (`Ollama` / `OpenAI-compat`).
- Quantitative conflict resolver (`AI + Quant Aligned` vs. `Overrides Hedged AI`) + SQLite **Decision Outcome Tracker** (`Avoided Loss`, `Validated HOLD`, `False SELL Risk`).

### Tab 5 — `5. Settings & Goals` (`GET /settings`, `POST /api/config`, `POST /api/llm-config`, `POST /api/auth/config`)
- Structured visual forms (with `+ Add` / `Remove`) for Investor Profile, Spouse PAN, Children, Tax Regime/Slabs, Goals, Loans, Broker-to-PAN Mapping, EPF/PPF/NPS, Real Estate, Multi-Provider LLM Credentials (keys isolated in `llm_secrets/`), and **Web Dashboard Login & Security** (`PBKDF2` password protection + `/login` & `/logout`).

### Tab 6 — `6. Watchlist & Investment Opportunities` (`GET /opportunities`, `POST /api/watchlist`, `POST /api/watchlist/scan`)
- **Step 1 of 2 Screening Funnel:** Evaluates manual Watchlist stocks + **Live NSE ETF Bulk Scan** (`iNAV` spread + daily turnover gate) + **Nifty 50 Quality Dip Scan** (`pct_from_52w_high` + 3-Axis IPS scorer) under `15–20` stock count and `<= 8%` concentration caps.
- Feeds qualified `BUY / ACCUMULATE` stocks and ETF liquidity gates into Tab 7 without duplicating rupee allocations.

### Tab 7 — `7. SIP & Kids Goal Plan` (`GET /sip-plan`, `POST /api/sip-split`)
- **Step 2 of 2 Execution Plan:**
  - **Section A:** Goal-prioritized Monthly SIP Deployment (`<= investor.monthly_surplus`) with live NAV/LTP order schedule and exact ETF share floors.
  - **Section B:** One-Time Deployment funded by Stock Exits with 1-click split pills (`100% Kids Goals`, `85% Kids + 15% Watchlist/Scan`, `75% Kids + 25% Watchlist/Scan`), auto-routing gated ETFs to Coin Direct MFs and sizing integer `HDFCBANK` / Watchlist shares within 8% cap.
  - **Section C:** Existing Stock & MF SIP Audit with responsive `Stop / Pause / Continue` KPI tiles.
  - **Section D:** Broker-filterable Demat ETF Execution Rules (Limit orders near `iNAV`).

---

## 5. Non-Functional Requirements
- **Local-First Reliability:** Works offline on cached market data (`data/cache/`); live refresh degrades gracefully on NSE/Screener rate limits (`429` exponential backoff + cached fallbacks).
- **Packaging & Operations:** Installable Python package (`pyproject.toml`) exposing `portfolio-advisor-web` and `portfolio-advisor-cli`, compatible with headless Linux `systemd --user` boot-up hosting on LAN (`0.0.0.0:8780`).
- **Web & LAN Access Security:** Optional/recommended PBKDF2-SHA256 login (`llm_secrets/web_auth.json` or `PORTFOLIO_WEB_USER` / `PORTFOLIO_WEB_PASS`), `HttpOnly; SameSite=Lax` HMAC session cookies, `/login` + `/logout` flows, `401` API protection, and per-IP brute-force lockout (`429`).
- **Automated Verification:** Full `unittest` regression suite covering parsers, FIFO ledger, 3-axis IPS scorer, AI tool-calling & rate-limit retry, Varsity MF/ETF liquidity, Tab 6 → Tab 7 gates/budgets, Web login/session protection, and live HTTP server endpoints.
