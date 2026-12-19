# Portfolio Advisor (`v1.4.0`)

A local-first, rule-driven **Multi-Asset Wealth, FIFO Tax-Harvesting & IPS 1.4 Portfolio Advisor** for Indian retail investors. Bring exports from **ICICI Direct**, **Zerodha Kite / Coin**, **Bank Fixed Deposits**, **EPF / PPF / NPS**, and **Real Estate / Gold** to get a unified **7-Tab Web Dashboard** and Markdown action reports — with zero cloud uploads of personal financial data.

---

## Key Capabilities

| Tab / Interface | Route / Command | What It Does |
| :--- | :--- | :--- |
| **1. Overview & Inbox** | `/` | Consolidated Net Worth, Equity vs. Age-Glide target, segment breakdown, time-window alerts (`T-24` Purchase Glide, `Feb 1–Mar 15` Rebalance, `Apr 1–May 31` Corporate NPS, FD maturities), drag-and-drop broker upload & CSV templates. |
| **2. Stocks & Brokers** | `/stocks` | Action-prioritized holdings (Full names, hover ISIN, Sector caps, SIP vs. Hold badges, micro-clutter & loss harvesting, 1-click Kite / ICICI order links). |
| **3. Mutual Funds & Tax** | `/mutual-funds` | Reconciles Tax/Switch (`B.1–B.4`), Varsity Rolling/Sharpe/Sortino (`B.5`), Passive Core upgrades (`C`), FD vs. Direct Arbitrage post-tax plan (`D`), and Tax-Saving Playbook (`E`). |
| **4. AI Exit Audit (`1.3.D`)** | `/ai-audit` | Multi-provider LLM tool-calling verification (local Ollama or OpenAI-compat e.g. Gnani/OpenAI), `<55%` missing-data protection, quantitative conflict resolution, and SQLite post-call outcome tracker. |
| **5. Settings & Goals** | `/settings` | No-JSON visual editor for Investor profile, Spouse PAN, Children, Goals, Loans, Broker PAN mapping, Govt Fixed Income, and LLM providers (`llm_secrets/`). |
| **6. Watchlist & Opportunities** | `/opportunities` | **Step 1 of 2:** Screens Watchlist + Live NSE ETF Bulk iNAV scan + Nifty 50 52W-dip scan using 3-Axis IPS (`<=8%` concentration, `15–20` stock cap). |
| **7. SIP & Kids Goal Plan** | `/sip-plan` | **Step 2 of 2:** Receives Tab 6 ETF iNAV gates & qualified BUYs; sizes Monthly SIPs (`<= surplus`) + One-Time Stock Exit deployment (`100% Kids` or `85/75% Kids + Watchlist/Scan` split) + Existing SIP audit + Demat ETF rules. |
| **Markdown CLI** | `portfolio-advisor-cli` | Generates weekly / monthly / yearly `.md` action reports in `reports/`. |

---

## Quickstart for Newcomers

### 1. Prerequisites
- **Python `>= 3.11`** (tested with Python 3.12)
- Optional: [`uv`](https://docs.astral.sh/uv/) for fast isolated execution
- Optional: Local **Ollama** (`ollama pull qwen2.5:14b`) or an OpenAI-compatible API key for Tab 4 AI Exit Audits

### 2. Clone & Install Package

#### Option A — Standard `pip` Editable Install (Recommended for local use & development)
```bash
git clone https://github.com/nitturis/portfolio-advisor.git
cd portfolio-advisor

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
# Optional Yahoo Finance extra:
# python -m pip install -e ".[yahoo]"
```

#### Option B — Using `uv` (Zero global environment changes)
```bash
git clone https://github.com/nitturis/portfolio-advisor.git
cd portfolio-advisor

uv run --no-project --with pandas --with openpyxl --with xlrd --with requests portfolio-advisor-web --help
```

*(You can still run directly without installing via `pip install -r requirements.txt` followed by `python -m src.web.server`.)*

---

### 3. Initialize Your Local Config (Gitignored)

All personal configs are gitignored. Start from the shipped `*.example.json` templates (or configure directly inside **Tab 5 `/settings`** once the server starts):

```bash
cp config/user_profile.example.json config/user_profile.json
cp config/other_assets.example.json config/other_assets.json
cp config/watchlist.example.json config/watchlist.json
cp config/llm_providers.example.json config/llm_providers.json
```

Edit `config/user_profile.json` (or use **Tab 5 `/settings`** in your browser) to set:
- Date of birth, retirement age, monthly investable surplus, emergency buffer, tax regime & marginal slab (`30%` / `0%` spouse)
- Life goals (child education years, target amounts today, priority, assigned corpus)
- Loans (e.g., Home Loan rate) & Broker-to-PAN mapping (`ICICI Direct` / `Zerodha`)

---

### 4. Add Broker Exports & FDs to `data/inbox/`

Drop your exported files into `data/inbox/` (or upload them via **Tab 1: Overview → Inbox Upload**). Expected filenames (case-insensitive regex patterns in `src/ingest/loaders.py`):

| Source | Accepted Filename Pattern | Notes |
| :--- | :--- | :--- |
| **ICICI Direct Equity Summary** *(preferred if both exist)* | `*_PortFolioEqtSummary*.csv` | Carries full company names + ISINs |
| **ICICI Direct Equity Raw Export** | `*_Eqportfolio*.csv` | Used automatically if no Summary CSV exists |
| **ICICI Direct Trade Ledger** *(optional)* | `*_PortFolioEqtAll*.xls` / `.xlsx` / `.csv` | Enables exact FIFO STCG/LTCG calculations & SIP cadence detection |
| **ICICI Direct Mutual Funds** | `*MFPortfolioData*.xls` / `.xlsx` | Regular/Direct mutual fund holdings |
| **Zerodha Kite + Coin Holdings** | `holdings*.xlsx` / `.csv` (e.g. `holdings-XX1234.xlsx`) | Supports multiple PANs mapped via prefix in `broker_tax_buckets` |
| **Fixed Deposits** | `*fixed_deposits*.csv` | Download starter template on Tab 1 (`/api/templates/fixed_deposits`) |
| **EPF / PPF / NPS / SGB / Land** *(optional)* | `*other_investments*.csv` | Download starter template on Tab 1 (`/api/templates/other_investments`) |

> **Privacy:** `data/inbox/`, `data/cache/`, `config/user_profile.json`, `config/other_assets.json`, `config/watchlist.json`, `config/llm_providers.json`, `llm_secrets/`, and `reports/` are all **`.gitignore`d** so personal balances and secrets are never pushed to Git.

---

### 5. Run the Web Dashboard & CLI

#### Start the 7-Tab Web Dashboard
Using the installed package script:
```bash
portfolio-advisor-web --host 127.0.0.1 --port 8780
```
Or module execution:
```bash
python -m src.web.server --host 127.0.0.1 --port 8780
```
Open **[http://127.0.0.1:8780](http://127.0.0.1:8780)** in your browser, then click **Refresh Live Prices** on Tab 1 (or **Scan Market (ETFs + Nifty 50)** on Tab 6) to fetch live NSE prices, iNAV spreads, AMFI NAVs, and Screener/NSE fundamentals.

#### Access on Local Network (Phone / Tablet)
Bind to `0.0.0.0`:
```bash
portfolio-advisor-web --host 0.0.0.0 --port 8780
```
Then visit `http://<YOUR_PC_LAN_IP>:8780` from any device on your Wi-Fi.

#### Generate Markdown Action Reports (CLI)
```bash
portfolio-advisor-cli --cadence all --refresh-prices --archive-old
# Equivalent:
python -m src.main --cadence all --refresh-prices --archive-old
```
Outputs dated reports into `reports/` (`weekly`, `monthly`, `yearly`, or `all`).

---

### 6. Optional: Run as a Linux Boot-Up Service (`systemd --user`)

Create `~/.config/systemd/user/portfolio-advisor-web.service`:
```ini
[Unit]
Description=Portfolio Advisor 7-Tab Web UI
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/path/to/portfolio-advisor
ExecStart=/path/to/portfolio-advisor/.venv/bin/portfolio-advisor-web --host 0.0.0.0 --port 8780
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=default.target
```
Enable and start:
```bash
systemctl --user daemon-reload
systemctl --user enable --now portfolio-advisor-web.service
# Keep running after logout if needed:
# loginctl enable-linger "$USER"
```

---

### 7. Secure the Web UI with Login (Recommended for LAN Hosting)

When exposing the dashboard on your local network (`--host 0.0.0.0`), enable password protection:

1. **Via CLI (Headless / First-Time Setup):**
   ```bash
   portfolio-advisor-web --set-login admin:YourStrongPassword
   # Or: python -m src.web.server --set-login admin:YourStrongPassword
   ```
   This writes a PBKDF2-SHA256 salted hash (`0600`) to gitignored `llm_secrets/web_auth.json`.
2. **Via Web UI:** Open **Tab 5 (`/settings`) → Web Dashboard Login & Security** to set, update, or disable your username and password anytime.
3. **Via Environment Variables (Containers / CI):** Set `PORTFOLIO_WEB_USER` and `PORTFOLIO_WEB_PASS`.

Once enabled, unauthenticated requests redirect to `/login` (or return `401` for `/api/*`), sessions use `HttpOnly; SameSite=Lax` HMAC cookies (`7` days), and repeated bad passwords trigger a 60-second `429` lockout. Use **Sign Out** in the top bar (`/logout`) to clear your session.

---

### 8. Optional: Multi-LLM Setup for Tab 4 Pre-Exit Audits
1. Open **Tab 5 (`/settings`) → Multi-Provider LLM Configuration**.
2. Add or enable **Ollama (Local)** or any **OpenAI-Compatible API** (custom endpoint URL, model name, header name such as `Authorization` or `X-API-Key-ID`, optional extra JSON like `{"reasoning_effort": "none"}`).
3. API keys are saved cleanly inside `llm_secrets/<provider>.key` with `0600` permissions — never inside `config/llm_providers.json`.

---

## Running Tests & Packaging Verification

Run the complete automated test suite:
```bash
python -m unittest discover -s tests -v
```
Or with `uv`:
```bash
UV_CACHE_DIR=~/.cache/uv uv run --no-project --offline --with pandas --with openpyxl --with xlrd --with requests python -m unittest discover -s tests -v
```

---

## Project Layout & Documentation

```text
portfolio-advisor/
├── pyproject.toml              # Package metadata & CLI/Web entrypoints
├── requirements.txt            # Runtime dependencies
├── README.md                   # This quickstart guide
├── docs/
│   ├── DESIGN.md               # Architecture, IPS 1.4 formulas, data & security model
│   └── PRD.md                  # Product requirements mapped across Tabs 1–7, APIs & CLI
├── research/
│   ├── README.md               # Research corpus index & code mapping
│   ├── IPS_1.3_Entry_Hold_Exit_Framework.md
│   ├── IPS_1.4_Portfolio_Advisor_Blueprint.txt
│   └── Passive_Investing_Framework.txt
├── config/                     # *.example.json templates & config/symbol_map.json
├── src/
│   ├── ingest/                 # Broker/FD CSV parsers, AMFI, MFAPI, NSE, Screener
│   ├── analytics/              # Glide path, FIFO ledger, 3-axis IPS scorer, AI auditor, SQLite history
│   ├── web/                    # HTTP server, background jobs & 7-tab responsive UI
│   └── main.py                 # Batch CLI entrypoint
└── tests/                      # Unit & integration test suite
```
