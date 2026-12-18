import argparse
from datetime import date
import os
import pandas as pd
from src.analytics.ai_verifier import load_verification_cache
from src.analytics.reports import archive_old_reports, write_all_reports
from src.analytics.transactions import analyze_icici_equity_ledger
from src.ingest.fundamentals import load_fundamentals_cache, refresh_equity_fundamentals
from src.ingest.loaders import (
    load_fixed_deposits,
    load_icici_equity,
    load_icici_equity_transactions,
    load_icici_mf,
    load_json,
    load_other_investments,
    load_zerodha_holdings,
)
from src.ingest.market_data import (
    load_cached_price_metadata,
    refresh_holdings_prices,
    resolve_yahoo_ticker,
)
from src.ingest.mf_analytics import load_mf_analytics_cache, refresh_mf_analytics


def _merge_dma_into_fundamentals(
    fundamentals: dict[str, dict],
    dma_by_ticker: dict[str, dict[str, float]],
    holdings: pd.DataFrame,
    eq_overrides: dict[str, str],
) -> dict[str, dict]:
    if holdings.empty or not dma_by_ticker:
        return fundamentals
    merged = {k: dict(v) for k, v in fundamentals.items()}
    for sym in holdings["symbol"].astype(str).str.upper().unique():
        ticker = resolve_yahoo_ticker(sym, eq_overrides)
        if ticker in dma_by_ticker:
            entry = merged.setdefault(sym, {"symbol": sym})
            entry.update(dma_by_ticker[ticker])
    return merged


def main():
    parser = argparse.ArgumentParser(description="Generic Multi-Asset & Goal-Based Wealth Engine")
    parser.add_argument("--inbox", default="data/inbox", help="Directory containing broker CSV/XLS/XLSX & FD CSV")
    parser.add_argument("--profile", default="config/user_profile.json", help="User profile & goals JSON")
    parser.add_argument("--assets", default="config/other_assets.json", help="Other assets (EPF, Land, Purchases) JSON")
    parser.add_argument("--symbol-map", default="config/symbol_map.json", help="Broker symbol/MF scheme override JSON")
    parser.add_argument("--price-cache", default="data/cache/latest_prices.json", help="Local market price cache path")
    parser.add_argument(
        "--fundamentals-cache",
        default="data/cache/stock_fundamentals.json",
        help="Local NSE fundamentals & FII/DII cache path",
    )
    parser.add_argument(
        "--mf-analytics-cache",
        default="data/cache/mf_analytics.json",
        help="Local Varsity MF rolling & risk analytics cache path",
    )
    parser.add_argument(
        "--verifications-cache",
        default="data/cache/pre_exit_verifications.json",
        help="Local IPS [1.3.D] Pre-Exit AI verification cache path",
    )
    parser.add_argument(
        "--refresh-prices",
        action="store_true",
        help="Fetch latest AMFI MF NAVs, NSE/BSE closing prices, 200-DMA, NSE P/E & FII/DII, and MF Varsity stats",
    )
    parser.add_argument(
        "--skip-fundamentals",
        action="store_true",
        help="Skip fetching NSE P/E, FII/DII, and Varsity MF analytics during --refresh-prices",
    )
    parser.add_argument("--outdir", default="reports", help="Output report folder")
    parser.add_argument(
        "--archive-old",
        action="store_true",
        help="Move previous dated reports in --outdir into --outdir/archive/",
    )
    parser.add_argument("--cadence", choices=["weekly", "monthly", "yearly", "all"], default="all", help="Plan cadence")
    args = parser.parse_args()

    profile = load_json(args.profile)
    other_assets = load_json(args.assets)
    symbol_map = load_json(args.symbol_map)

    frames = [
        load_icici_equity(args.inbox, symbol_map=symbol_map),
        load_icici_mf(args.inbox),
        load_zerodha_holdings(args.inbox, profile=profile),
    ]
    non_empty = [df for df in frames if not df.empty]
    holdings = pd.concat(non_empty, ignore_index=True) if non_empty else pd.DataFrame()
    fds = load_fixed_deposits(args.inbox)
    other_investments = load_other_investments(args.inbox)

    eq_overrides = {
        str(k).upper(): str(v).upper() for k, v in symbol_map.get("equity_overrides", {}).items()
    }
    fundamentals: dict[str, dict] = {}
    mf_analytics: dict[str, dict] = {}

    if args.refresh_prices and not holdings.empty:
        holdings, refresh_stats = refresh_holdings_prices(
            holdings,
            symbol_map=symbol_map,
            cache_path=args.price_cache,
        )
        print(
            f"[Market Refresh] MF NAVs: {refresh_stats['updated_mf']}/{refresh_stats['total_mf']} | "
            f"Stocks/ETFs: {refresh_stats['updated_eq']}/{refresh_stats['total_eq']}"
        )
        if refresh_stats["errors"]:
            print("[Market Refresh Warnings]", "; ".join(refresh_stats["errors"]))
        if refresh_stats["unmatched"]:
            print(
                f"[Market Refresh Fallback to Export ({len(refresh_stats['unmatched'])})]: "
                + ", ".join(refresh_stats["unmatched"][:10])
            )
        if not args.skip_fundamentals:
            fundamentals, fund_stats = refresh_equity_fundamentals(
                holdings,
                equity_overrides=eq_overrides,
                cache_path=args.fundamentals_cache,
            )
            print(
                f"[Fundamentals Refresh] NSE P/E & FII/DII: "
                f"{fund_stats['fetched']}/{fund_stats['total']} equities"
            )
            mf_analytics, mf_stats = refresh_mf_analytics(
                holdings,
                symbol_map=symbol_map,
                isin_to_code=refresh_stats.get("isin_to_code"),
                cache_path=args.mf_analytics_cache,
            )
            print(
                f"[Varsity MF Audit] Rolling & Risk Metrics: "
                f"{mf_stats['fetched']}/{mf_stats['total']} MFs"
            )
        else:
            fundamentals = load_fundamentals_cache(args.fundamentals_cache)
            mf_analytics = load_mf_analytics_cache(args.mf_analytics_cache)

        fundamentals = _merge_dma_into_fundamentals(
            fundamentals, refresh_stats.get("dma_by_ticker", {}), holdings, eq_overrides
        )
    else:
        fundamentals = load_fundamentals_cache(args.fundamentals_cache)
        _, cached_dma = load_cached_price_metadata(args.price_cache)
        fundamentals = _merge_dma_into_fundamentals(
            fundamentals, cached_dma, holdings, eq_overrides
        )
        mf_analytics = load_mf_analytics_cache(args.mf_analytics_cache)

    today = date.today()
    tx_df = load_icici_equity_transactions(args.inbox)
    ledger_stats = analyze_icici_equity_ledger(holdings, tx_df, today)
    if ledger_stats.get("available"):
        ls = ledger_stats["summary"]
        print(
            f"[ICICI Ledger] {ls['total_txns']} txns ({ls['min_date']}..{ls['max_date']}) | "
            f"{ledger_stats['fy_label']} LTCG: Rs. {ls['fy_realized_ltcg']:+,.0f} · "
            f"STCG: Rs. {ls['fy_realized_stcg']:+,.0f} | SIPs: {', '.join(ls['sip_stocks']) or 'None'}"
        )
    if args.archive_old:
        archived = archive_old_reports(args.outdir, today)
        if archived:
            print(f"[Archive] Moved {len(archived)} old report(s) to {os.path.join(args.outdir, 'archive')}")
    verifications = load_verification_cache(args.verifications_cache)
    outputs = write_all_reports(
        args.outdir,
        holdings,
        fds,
        profile,
        other_assets,
        today,
        cadence=args.cadence,
        fundamentals=fundamentals,
        mf_analytics=mf_analytics,
        ledger_stats=ledger_stats,
        other_investments=other_investments,
        verifications=verifications,
    )

    print(outputs["summary_text"])
    print(f"\nSaved summary report      : {outputs['summary_path']}")
    print(f"Saved stocks plan         : {outputs['stocks_path']}")
    print(f"Saved mutual funds plan   : {outputs['mf_path']}")


if __name__ == "__main__":
    main()
