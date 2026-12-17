================================================================================
GENERIC MULTI-ASSET & GOAL-BASED WEALTH ENGINE 
================================================================================

1. SYSTEM PURPOSE
-----------------
A generic, rule-driven personal wealth & portfolio engine that accepts any
user's Age, Retirement Target, Life Goals/Purchases, Liabilities, Bank Fixed
Deposits, Land/Real Estate, EPF/PPF/NPS, and Broker Exports (ICICI Direct +
Zerodha Kite/Coin), and automatically outputs:
  - WEEKLY ACTION BRIEF  : Tail-stock pruning, duplicate alerts, FD maturities,
                           and upcoming purchase liquidity checks.
  - MONTHLY DEPLOYMENT   : Goal-by-goal SIP & stock allocation split for the
                           user's monthly investable surplus.
  - YEARLY TAX & GLIDE   : Tax-free Regular-to-Direct MF switch plan (up to
                           Rs. 1.25L LTCG/yr), tax-loss harvesting, and
                           age-based equity-to-debt glide-path shifts.

2. DIRECTORY LAYOUT
-------------------
portfolio-advisor/
├── README.txt                      # This specification
├── requirements.txt                # pandas, openpyxl, xlrd
├── config/
│   ├── user_profile.example.json    # Sample profile, goals, liabilities, tax buckets (copy or configure via Web UI Tab 5)
│   ├── other_assets.example.json    # Sample FDs, EPF/PPF/NPS, Land/Real Estate, Planned Purchases
│   ├── watchlist.example.json       # Sample watchlist for Tab 6 Opportunities Screener
│   └── symbol_map.json              # Optional AMFI scheme codes & NSE/BSE ticker overrides
├── data/
│   ├── inbox/                       # Gitignored user data directory
│   │   ├── <ACCOUNT>_Eqportfolio.csv   # ICICI Direct Equity summary
│   │   ├── MFPortfolioData.xls          # ICICI Direct Mutual Funds summary
│   │   ├── holdings-<CLIENT_ID>.xlsx    # Zerodha Kite + Coin holdings (single or multiple accounts)
│   │   ├── fixed_deposits.csv           # Bank FDs with maturity dates & rates
│   │   ├── other_investments.csv        # Optional EPF/PPF/NPS/SSY/SGB/Land rows
│   │   └── transactions/                # Optional full tradebook CSV/XLS logs
│   └── cache/                       # Local market price & AI audit caches (gitignored)
├── src/
│   ├── ingest/                      # Parsers, market data, Screener/NSE fundamentals, sector filing KPIs, MF analytics
│   ├── analytics/                   # Allocator engine, FIFO tax ledger, 3-axis IPS scorer, SQLite history tracker, reports
│   ├── web/                         # 6-tab Web UI (Overview, Stocks, MFs, AI Exit Audit, Settings, Opportunities)
│   └── main.py                      # CLI entrypoint (--cadence weekly|monthly|yearly|all)
└── reports/
    └── YYYY-MM-DD_*.md              # Generated markdown action plans (gitignored)

3. GENERIC INPUT CONFIGURATIONS
-------------------------------
A. config/user_profile.json
   - investor.dob                   : YYYY-MM-DD (engine computes exact current age)
   - investor.retirement_age        : Target retirement age (e.g., 60)
   - investor.glide_path_lead_years : Years before retirement to start de-risking (default: 5)
   - investor.monthly_surplus       : Monthly investable cash flow (INR)
   - investor.tax_regime            : "new" or "old"
   - investor.tax_slab_pct          : Marginal tax rate (e.g., 30)
   - goals[]                        : Dynamic list of life goals (name, target_year,
                                      target_amount, priority, assigned_existing_corpus)
   - liabilities[]                  : Loans (lender, principal, interest_rate_pct,
                                      planned_part_payment)

B. config/other_assets.json & data/inbox/fixed_deposits.csv
   - fixed_deposits.csv             : fd_id, bank, principal, interest_rate,
                                      start_date, maturity_date, auto_renew, purpose
   - fixed_income_govt              : epf_balance, epf_monthly_contrib, ppf_balance, nps_balance
   - real_estate_and_land[]         : name, type (self_occupied|investment_land),
                                      purchase_date, purchase_value, current_est_value,
                                      target_exit_year
   - planned_purchases[]            : name, target_date, estimated_cost, funding_source

4. DYNAMIC CALCULATION & TRIGGER RULES (WHEN-NEEDED SUGGESTIONS)
----------------------------------------------------------------
1. Dynamic Goal Horizon & Asset Mix Engine:
   - Years_Left = Target_Year - Current_Year
   - <= 2 Years : 100% Liquid / Arbitrage / Short-Term Debt (Capital Protection)
   - 3 - 5 Years: 60% Hybrid/Equity + 40% Debt (Moderate Growth + Glide Path)
   - 6 - 9 Years: 85% Flexi/Multi-Cap Equity + 15% Debt
   - 10+ Years  : 95% Equity (Flexi/Mid/Small) + 5% Gold/Debt
   - Automatically calculates Required Monthly SIP using future-value math; if total
     required SIP exceeds monthly_surplus, flags funding gap and prioritizes by goal rank.

2. Age-Based Retirement Glide Path:
   - Target Equity % = clamp(100 - Current_Age, min=35, max=80) before glide_path_lead_years.
   - Within 5 years of retirement_age, shifts 5% per year from Equity into Corporate Bond /
     Money Market debt until Debt covers 4-5 years of post-retirement living expenses.

3. Event-Driven ("When-Needed") Smart Alerts:
   - FD_MATURITY_ALERT      : Fires when any FD matures within 30 days. Checks emergency
                              buffer; recommends loan prepayment or Arbitrage/Debt MF if
                              emergency reserve is already funded.
   - IDLE_LIQUIDITY_ALERT   : Fires when Liquid Cash + FDs > min_emergency_buffer +
                              18-month planned purchases, and an active loan has rate > 7.5%.
   - REGULAR_MF_DRAG_ALERT  : Detects non-Direct mutual funds, estimates annual commission
                              loss (~0.9%), and calculates exact units to switch within the
                              Rs. 1.25L tax-free LTCG annual limit.
   - PURCHASE_GLIDE_ALERT   : Fires 18 months before any planned purchase or child college
                              milestone to shift required amount out of volatile equities.
   - STOCK_CLUTTER_ALERT    : Flags duplicate stocks across brokers, micro-positions (< Rs. 25k),
                              and loss-making tail positions for tax-loss harvesting before Mar 31.
   - ILLIQUIDITY_CAP_ALERT  : Warns if Land/Real Estate exceeds 60% of total net worth.

5. HOW TO RUN
-------------
pip install -r requirements.txt
# CLI report generation:
python -m src.main --cadence all
# Start 5-tab interactive Web Dashboard (configure profile/goals on Tab 5: /settings):
python -m src.web.server --host 127.0.0.1 --port 8780
# Run tests:
python -m unittest discover -s tests
================================================================================
