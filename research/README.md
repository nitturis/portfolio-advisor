# Research & Policy Materials (`research/`)

This directory holds the investment policy frameworks, passive investing studies, and architectural review blueprints that drive Portfolio Advisor's deterministic engines and AI prompts.

| Document | Focus | Where Implemented in Codebase |
| :--- | :--- | :--- |
| [IPS_1.3_Entry_Hold_Exit_Framework.md](./IPS_1.3_Entry_Hold_Exit_Framework.md) | Coffee Can (`ROCE >= 15%`), Varsity Risk (`Sharpe`, `Sortino`, `Down Capture`), 15–20 Stock Cap, 8% Single-Stock Cap, T-24 Purchase Glide, `Feb 1 – Mar 15` Rebalance, `Apr 1 – May 31` Corporate NPS, and Mutual Fund LTCG Switch rules | `src/analytics/engine.py`, `src/analytics/reports.py` (`plan_mf_switches`, `build_stocks_data`, `_allocate_goal_sips`) |
| [IPS_1.4_Portfolio_Advisor_Blueprint.txt](./IPS_1.4_Portfolio_Advisor_Blueprint.txt) | 3-Axis IPS Scoring (`Quality` 70% + `Trajectory` 15% + `Valuation` 15%), `< 55%` Data Coverage Gate, Banking/NBFC Sector Exemptions (`ROE`, `P/B`, `GNPA`, `NNPA`, `NIM`, `CASA`), Multi-LLM Conflict Resolver, SQLite Score Snapshots & Decision Outcomes, Watchlist Screener | `src/analytics/ai_verifier.py`, `src/analytics/history_store.py`, `src/ingest/sector_filings.py` |
| [Passive_Investing_Framework.txt](./Passive_Investing_Framework.txt) | Core (`Nifty 50` / `Midcap 150` / `Next 50`) vs. Satellite split, ETF `iNAV` spread & daily turnover checks (`LIQUIDCASE`, `NIFTYBEES`, `MID150BEES`, `JUNIORBEES`), Index Fund vs. ETF execution selection, and Arbitrage vs. FD post-tax yield hurdle (`12.5%` LTCG vs. slab) | `src/ingest/mf_analytics.py` (`fetch_nse_etf_bulk_map`), `src/analytics/engine.py` (`analyze_fd_vs_mf`), `src/analytics/reports.py` (`classify_mf_passive_profile`, `build_opportunities_data`) |
