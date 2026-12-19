"""Portfolio loading, inbox upload handling, and live market refresh service for the web UI."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
import json
import os
import re
import threading

import pandas as pd

from src.analytics.ai_verifier import (
    enrich_verifications_with_freshness,
    latest_decisions_by_symbol,
    list_llm_providers,
    load_decision_history,
    load_verification_cache,
    record_decision_action,
    run_pre_exit_verify,
    save_llm_config,
    test_llm_provider_connection,
)
from src.analytics.history_store import (
    evaluate_decision_outcomes,
    get_previous_score_deltas,
    record_score_snapshots,
    sync_decision_to_db,
)
from src.analytics.reports import (
    build_mutual_funds_data,
    build_opportunities_data,
    build_stocks_data,
    build_summary_data,
    write_all_reports,
)
from src.analytics.transactions import analyze_icici_equity_ledger
from src.ingest.fundamentals import (
    NseSession,
    _is_financial_sector,
    fetch_nse_index_constituents,
    fetch_symbol_fundamentals,
    load_fundamentals_cache,
    refresh_equity_fundamentals,
    save_fundamentals_cache,
)
from src.ingest.sector_filings import (
    fetch_sector_kpis_for_symbol,
    load_sector_kpis_cache,
    save_sector_kpis_cache,
)
from src.ingest.loaders import (
    INBOX_FILE_REGEXES,
    load_fixed_deposits,
    load_icici_equity,
    load_icici_equity_transactions,
    load_icici_mf,
    load_json,
    load_other_investments,
    load_zerodha_holdings,
    refresh_isin_nse_map,
)
from src.ingest.market_data import (
    _fetch_yahoo_single_with_dma,
    is_mutual_fund_row,
    load_cached_price_metadata,
    refresh_holdings_prices,
    resolve_yahoo_ticker,
)
from src.ingest.mf_analytics import (
    fetch_nse_etf_bulk_map,
    fetch_nse_etf_liquidity,
    load_mf_analytics_cache,
    refresh_mf_analytics,
)

ALLOWED_INBOX_EXTS = {".csv", ".xls", ".xlsx"}
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class AdvisorConfig:
    inbox_dir: str = "data/inbox"
    profile_path: str = "config/user_profile.json"
    assets_path: str = "config/other_assets.json"
    symbol_map_path: str = "config/symbol_map.json"
    price_cache_path: str = "data/cache/latest_prices.json"
    fundamentals_cache_path: str = "data/cache/stock_fundamentals.json"
    mf_analytics_cache_path: str = "data/cache/mf_analytics.json"
    verifications_cache_path: str = "data/cache/pre_exit_verifications.json"
    decision_history_path: str = "data/cache/decision_history.json"
    sector_kpis_cache_path: str = "data/cache/sector_kpis.json"
    history_db_path: str = "data/cache/portfolio_history.db"
    watchlist_path: str = "config/watchlist.json"
    market_scan_cache_path: str = "data/cache/market_scan.json"
    isin_cache_path: str = "data/cache/isin_nse_map.json"
    llm_config_path: str = "config/llm_providers.json"
    llm_secrets_dir: str = "llm_secrets"
    auth_config_path: str = "llm_secrets/web_auth.json"
    reports_dir: str = "reports"


_REFRESH_LOCK = threading.Lock()


def classify_inbox_filename(name: str) -> str:
    base = os.path.basename(str(name or ""))
    if INBOX_FILE_REGEXES["icici_eqt_summary"].match(base):
        return "ICICI Direct Equity Summary (Names & ISIN)"
    if INBOX_FILE_REGEXES["icici_eqt_all"].match(base):
        return "ICICI Equity Transaction Ledger"
    if INBOX_FILE_REGEXES["icici_eqportfolio"].match(base):
        return "ICICI Direct Equity CSV"
    if INBOX_FILE_REGEXES["icici_mf"].match(base):
        return "ICICI Direct MF Excel"
    if INBOX_FILE_REGEXES["zerodha_holdings"].match(base):
        return "Zerodha Holdings XLSX"
    if INBOX_FILE_REGEXES["fixed_deposits"].match(base):
        return "Fixed Deposits CSV"
    if INBOX_FILE_REGEXES["other_investments"].match(base):
        return "Other Investments CSV (EPF/PPF/NPS/SSY/Gold/Land)"
    return "Other Inbox File"


CSV_TEMPLATES: dict[str, str] = {
    "fixed_deposits.csv": (
        "fd_id,holder,bank,principal,interest_rate,start_date,maturity_date,auto_renew,purpose\n"
        "FD001,Self,Sample Bank A,500000,7.10,2025-04-10,2027-04-10,No,Emergency Buffer\n"
        "FD002,Spouse,Sample Bank B,300000,7.25,2026-01-15,2027-07-15,No,Spouse Reserve\n"
    ),
    "other_investments.csv": (
        "investment_id,holder,category,name,invested_amount,current_value,annual_contrib,monthly_contrib,interest_rate,maturity_date,notes\n"
        "INV001,Self,EPF,Employer EPF Account,0,0,0,0,8.25,,Employer + Employee PF\n"
        "INV002,Self,PPF,Public Provident Fund Self,0,0,0,0,7.10,2035-03-31,EEE tax-free\n"
        "INV003,Self,NPS,Corporate NPS Tier 1,0,0,0,0,10.00,,Sec 80CCD(2)\n"
        "INV004,Spouse,PPF,Public Provident Fund Spouse,0,0,0,0,7.10,2036-03-31,Separate PAN PPF\n"
        "INV005,Child_1,SSY,Sukanya Samriddhi Account,0,0,0,0,8.20,2041-03-31,EEE Daughter under 10\n"
        "INV006,Self,SGB,Sovereign Gold Bond,0,0,0,0,2.50,2031-06-15,Tax-free at maturity\n"
        "INV007,Self,Real Estate - Invest,Investment Property,0,0,0,0,0,,Optional land valuation\n"
    ),
}


def list_inbox_files(inbox_dir: str) -> list[dict]:
    """Return metadata for CSV/XLS/XLSX files currently in inbox and transaction subfolders."""
    if not os.path.isdir(inbox_dir):
        return []
    scan_dirs = [(inbox_dir, "")]
    for sub in ("transcations", "transactions"):
        sub_path = os.path.join(inbox_dir, sub)
        if os.path.isdir(sub_path):
            scan_dirs.append((sub_path, f"{sub}/"))

    out: list[dict] = []
    for folder, prefix in scan_dirs:
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in ALLOWED_INBOX_EXTS:
                continue
            stat = os.stat(path)
            out.append({
                "name": f"{prefix}{name}",
                "kind": classify_inbox_filename(name),
                "size_kb": round(stat.st_size / 1024.0, 1),
                "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            })
    return out


def save_inbox_upload(inbox_dir: str, filename: str, content: bytes) -> str:
    """Validate and save an uploaded broker/FD export into `inbox_dir` safely."""
    base = os.path.basename(str(filename or "").replace("\\", "/")).strip()
    if not base:
        raise ValueError("Empty filename.")
    ext = os.path.splitext(base)[1].lower()
    if ext not in ALLOWED_INBOX_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Upload .csv, .xls, or .xlsx files only.")
    safe_base = _SAFE_NAME_RE.sub("_", base).lstrip(".")
    if not safe_base:
        raise ValueError("Invalid filename.")
    if not content:
        raise ValueError(f"File '{safe_base}' is empty.")

    target_dir = inbox_dir
    if INBOX_FILE_REGEXES["icici_eqt_all"].match(safe_base):
        target_dir = os.path.join(inbox_dir, "transcations")
    os.makedirs(target_dir, exist_ok=True)
    target_path = os.path.join(target_dir, safe_base)
    with open(target_path, "wb") as f:
        f.write(content)
    return target_path


def _merge_dma(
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


def load_portfolio_dashboard(
    cfg: AdvisorConfig,
    refresh_live: bool = False,
    write_reports: bool = False,
    ref_date: date | None = None,
) -> dict:
    """Load inbox files + caches (or live refresh), returning view data for all 3 web pages."""
    today = ref_date or date.today()
    profile = load_json(cfg.profile_path)
    other_assets = load_json(cfg.assets_path)
    symbol_map = load_json(cfg.symbol_map_path)
    eq_overrides = {
        str(k).upper(): str(v).upper() for k, v in symbol_map.get("equity_overrides", {}).items()
    }

    if refresh_live:
        refresh_isin_nse_map(cache_path=cfg.isin_cache_path)

    frames = [
        load_icici_equity(
            cfg.inbox_dir,
            symbol_map=symbol_map,
            isin_cache_path=cfg.isin_cache_path,
        ),
        load_icici_mf(cfg.inbox_dir),
        load_zerodha_holdings(cfg.inbox_dir, profile=profile),
    ]
    non_empty = [df for df in frames if not df.empty]
    holdings = pd.concat(non_empty, ignore_index=True) if non_empty else pd.DataFrame()
    fds = load_fixed_deposits(cfg.inbox_dir)
    other_investments = load_other_investments(cfg.inbox_dir)

    refresh_stats: dict = {}
    fundamentals: dict[str, dict] = {}
    mf_analytics: dict[str, dict] = {}

    with _REFRESH_LOCK:
        if refresh_live and not holdings.empty:
            holdings, price_stats = refresh_holdings_prices(
                holdings,
                symbol_map=symbol_map,
                cache_path=cfg.price_cache_path,
                use_cache_only=False,
            )
            fundamentals, fund_stats = refresh_equity_fundamentals(
                holdings,
                equity_overrides=eq_overrides,
                cache_path=cfg.fundamentals_cache_path,
            )
            mf_analytics, mf_stats = refresh_mf_analytics(
                holdings,
                symbol_map=symbol_map,
                isin_to_code=price_stats.get("isin_to_code"),
                cache_path=cfg.mf_analytics_cache_path,
            )
            fundamentals = _merge_dma(
                fundamentals, price_stats.get("dma_by_ticker", {}), holdings, eq_overrides
            )
            refresh_stats = {
                "mode": "live",
                "price": price_stats,
                "fundamentals": fund_stats,
                "mf_analytics": mf_stats,
            }
        else:
            if not holdings.empty:
                holdings, price_stats = refresh_holdings_prices(
                    holdings,
                    symbol_map=symbol_map,
                    cache_path=cfg.price_cache_path,
                    use_cache_only=True,
                )
            else:
                price_stats = {}
            fundamentals = load_fundamentals_cache(cfg.fundamentals_cache_path)
            _, cached_dma = load_cached_price_metadata(cfg.price_cache_path)
            fundamentals = _merge_dma(fundamentals, cached_dma, holdings, eq_overrides)
            mf_analytics = load_mf_analytics_cache(cfg.mf_analytics_cache_path)
            refresh_stats = {"mode": "cached", "price": price_stats}

        cached_verifs = enrich_verifications_with_freshness(
            load_verification_cache(cfg.verifications_cache_path)
        )
        sector_kpis = load_sector_kpis_cache(cfg.sector_kpis_cache_path)
        etf_liq_path = os.path.join(os.path.dirname(cfg.mf_analytics_cache_path) or ".", "etf_liquidity.json")
        etf_liquidity: dict[str, dict] = load_json(etf_liq_path) if os.path.exists(etf_liq_path) else {}
        if refresh_live:
            try:
                bulk_etf = fetch_nse_etf_bulk_map()
                if bulk_etf:
                    etf_liquidity.update(bulk_etf)
            except Exception:
                pass
            if not holdings.empty:
                etf_df = holdings[
                    (~holdings.apply(is_mutual_fund_row, axis=1))
                    & (holdings["asset_class"].isin(["Equity ETF / Index", "Gold & Silver"]))
                ]
                if not etf_df.empty:
                    missing_etf = [
                        str(s).strip().upper()
                        for s in etf_df["symbol"].tolist()
                        if str(s).strip() and str(s).strip().upper() not in etf_liquidity
                    ]
                    if missing_etf:
                        with ThreadPoolExecutor(max_workers=4) as pool:
                            for sym_e, liq_data in pool.map(lambda s: (s, fetch_nse_etf_liquidity(s)), missing_etf):
                                if liq_data:
                                    etf_liquidity[sym_e] = liq_data
            if etf_liquidity:
                os.makedirs(os.path.dirname(etf_liq_path) or ".", exist_ok=True)
                with open(etf_liq_path, "w", encoding="utf-8") as f:
                    json.dump(etf_liquidity, f, indent=2)
        if refresh_live and not holdings.empty and fundamentals:
            target_syms = [
                (sym_k, str(fdata.get("industry") or ""))
                for sym_k, fdata in fundamentals.items()
                if sym_k not in sector_kpis
                and (
                    _is_financial_sector(fdata.get("industry"))
                    or any(k in str(fdata.get("industry") or "").lower() for k in ("infra", "capital goods", "engineering", "construction"))
                )
            ][:16]
            if target_syms:
                shared_sess = NseSession()

                def _fetch_sk_pair(pair: tuple[str, str]) -> tuple[str, dict | None]:
                    s_name, ind = pair
                    try:
                        return s_name, fetch_sector_kpis_for_symbol(s_name, industry=ind, session=shared_sess)
                    except Exception:
                        return s_name, None

                with ThreadPoolExecutor(max_workers=4) as pool:
                    for s_name, sk in pool.map(_fetch_sk_pair, target_syms):
                        if sk and any(k in sk for k in ("gnpa_pct", "nnpa_pct", "nim_pct", "casa_pct", "order_book_cr")):
                            sector_kpis[s_name] = sk
                if sector_kpis:
                    save_sector_kpis_cache(cfg.sector_kpis_cache_path, sector_kpis)

        if write_reports and not holdings.empty:
            tx_df = load_icici_equity_transactions(cfg.inbox_dir)
            ledger_stats = analyze_icici_equity_ledger(holdings, tx_df, today)
            write_all_reports(
                cfg.reports_dir,
                holdings,
                fds,
                profile,
                other_assets,
                today,
                cadence="all",
                fundamentals=fundamentals,
                mf_analytics=mf_analytics,
                ledger_stats=ledger_stats,
                other_investments=other_investments,
                verifications=cached_verifs,
                sector_kpis=sector_kpis,
            )
        else:
            tx_df = load_icici_equity_transactions(cfg.inbox_dir)
            ledger_stats = analyze_icici_equity_ledger(holdings, tx_df, today)

    summary = build_summary_data(
        holdings,
        fds,
        profile,
        other_assets,
        today,
        cadence="all",
        fundamentals=fundamentals,
        ledger_stats=ledger_stats,
        other_investments=other_investments,
    )
    stocks = build_stocks_data(
        holdings,
        profile,
        today,
        fundamentals=fundamentals,
        investable_net_worth=summary["investable_net_worth"],
        ledger_stats=ledger_stats,
        verifications=cached_verifs,
        sector_kpis=sector_kpis,
    )
    stocks["verifications"] = cached_verifs

    price_map: dict[str, float] = {}
    if not holdings.empty:
        for _, hrow in holdings.iterrows():
            s_k = str(hrow.get("symbol") or "").upper()
            px_v = float(hrow.get("current_price") or 0.0)
            if s_k and px_v > 0:
                price_map[s_k] = px_v
    for s_k, fdata in (fundamentals or {}).items():
        if s_k not in price_map and fdata.get("last_price"):
            price_map[s_k] = float(fdata["last_price"])

    prompts_list = stocks.get("pre_exit_prompts") or []
    record_score_snapshots(cfg.history_db_path, today, prompts_list, price_map=price_map)
    latest_scores = {
        str(p["symbol"]).upper(): int((p.get("quant_eval") or {}).get("score") or 0)
        for p in prompts_list
    }
    deltas = get_previous_score_deltas(cfg.history_db_path, today, latest_scores=latest_scores)
    for p in prompts_list:
        p["score_delta"] = deltas.get(str(p["symbol"]).upper())

    raw_dec_hist = load_decision_history(cfg.decision_history_path)
    dec_hist, outcome_summary = evaluate_decision_outcomes(raw_dec_hist, price_map, ref_date=today)
    stocks["decision_history"] = dec_hist
    stocks["outcome_summary"] = outcome_summary
    stocks["latest_decisions"] = latest_decisions_by_symbol(dec_hist)

    sell_proceeds_est = 0.0
    for grp_k in ("loss_tails", "micro_gains", "core_positions", "cross_accounts"):
        for r in (stocks.get(grp_k) or []):
            if str(r.get("action_kind") or "").upper() in ("SELL", "TRIM") and float(r.get("sell_qty") or 0) > 0:
                sell_proceeds_est += float(r.get("sell_amt") or 0.0)
    stocks["sell_proceeds_est"] = round(sell_proceeds_est, 0)

    watchlist = load_json(cfg.watchlist_path)
    market_scan = load_json(cfg.market_scan_cache_path) if os.path.exists(cfg.market_scan_cache_path) else {}
    opportunities = build_opportunities_data(
        watchlist,
        holdings,
        summary["investable_net_worth"],
        today,
        fundamentals=fundamentals,
        verifications=cached_verifs,
        sector_kpis=sector_kpis,
        price_map=price_map,
        etf_liquidity=etf_liquidity,
        sell_proceeds_est=sell_proceeds_est,
        actual_eq_pct=summary.get("actual_eq_pct"),
        target_eq_pct=summary.get("target_eq_pct"),
        market_scan=market_scan,
    )
    mutual_funds = build_mutual_funds_data(
        holdings,
        profile,
        today,
        mf_analytics=mf_analytics,
        ledger_stats=ledger_stats,
        etf_liquidity=etf_liquidity,
        fds=fds,
        stocks_data=stocks,
        price_map=price_map,
        sell_proceeds_est=sell_proceeds_est,
        opportunities=opportunities,
    )
    summary["segment_details"] = _build_segment_details(
        holdings=holdings,
        summary=summary,
        stocks=stocks,
        mutual_funds=mutual_funds,
        other_assets=other_assets,
        profile=profile,
    )
    return {
        "summary": summary,
        "stocks": stocks,
        "mutual_funds": mutual_funds,
        "opportunities": opportunities,
        "inbox_files": list_inbox_files(cfg.inbox_dir),
        "refresh_stats": refresh_stats,
        "config": {"profile": profile, "other_assets": other_assets},
        "llm": list_llm_providers(
            config_path=cfg.llm_config_path,
            secrets_dir=cfg.llm_secrets_dir,
            check_ollama=True,
        ),
    }


def _build_segment_details(
    holdings: pd.DataFrame,
    summary: dict,
    stocks: dict,
    mutual_funds: dict,
    other_assets: dict,
    profile: dict,
) -> dict[str, list[dict]]:
    """Build per-segment Stock, Mutual Fund, ETF, FD, and Govt/Property holding details for Overview."""
    details: dict[str, list[dict]] = {}

    stock_act_by_key: dict[tuple[str, str], tuple[str, str, str, dict]] = {}
    stock_act_by_sym: dict[str, tuple[str, str, str, dict]] = {}
    quant_by_sym = {
        str(p.get("symbol") or "").upper(): (p.get("quant_eval") or {})
        for p in (stocks.get("pre_exit_prompts") or [])
    }
    for lst_key in ("loss_tails", "micro_gains", "core_positions"):
        for r in (stocks.get(lst_key) or []):
            sym = str(r.get("symbol") or "").upper()
            brk = str(r.get("broker") or "")
            ak = str(r.get("action_kind") or "HOLD")
            qe = quant_by_sym.get(sym)
            if qe and ak in ("SELL", "TRIM"):
                ak = str(qe.get("action_kind") or ak)
                lbl = str(qe.get("final_call") or ak)
            elif ak == "INVEST":
                ak = "BUY"
                lbl = "HOLD / TOP-UP <25k"
            elif ak == "SELL":
                lbl = f"SELL {r.get('sell_qty', r.get('qty', 0))}"
            elif ak == "TRIM":
                lbl = f"TRIM {r.get('sell_qty', 0)}"
            else:
                lbl = "HOLD"
            href = f"/ai-audit?symbol={sym}#ai-res-{sym}" if sym in quant_by_sym else f"/stocks?action={'INVEST' if ak == 'BUY' else ak}"
            meta = {
                "company_name": str(r.get("company_name") or sym),
                "isin": str(r.get("isin") or ""),
                "broker_symbol": str(r.get("broker_symbol") or sym),
            }
            stock_act_by_key[(sym, brk)] = (ak, lbl, href, meta)
            stock_act_by_sym.setdefault(sym, (ak, lbl, href, meta))

    for ca in (stocks.get("cross_accounts") or []):
        sym = str(ca.get("symbol") or "").upper()
        ak = str(ca.get("action_kind") or "HOLD")
        lbl = str(ca.get("action") or "HOLD")
        href = f"/ai-audit?symbol={sym}#ai-res-{sym}" if sym in quant_by_sym else "/stocks#cross-account"
        meta = {
            "company_name": str(ca.get("company_name") or sym),
            "isin": str(ca.get("isin") or ""),
            "broker_symbol": str(ca.get("broker_codes_str") or ca.get("broker_symbol") or sym),
        }
        stock_act_by_sym.setdefault(sym, (ak, lbl, href, meta))

    mf_by_key = {
        (str(m.get("name") or "").upper(), str(m.get("broker") or "")): m
        for m in (mutual_funds.get("consolidated_mfs") or [])
    }
    mf_by_name = {
        str(m.get("name") or "").upper(): m
        for m in (mutual_funds.get("consolidated_mfs") or [])
    }

    if not holdings.empty:
        for _, r in holdings.iterrows():
            ac = str(r.get("asset_class") or "Other")
            sym = str(r.get("symbol") or "").upper()
            name = str(r.get("name") or sym)
            brk = str(r.get("broker") or "")
            plan = str(r.get("plan_type") or "")
            qty = float(r.get("qty") or 0.0)
            ltp = float(r.get("current_price") or 0.0)
            val = float(r.get("current_value") or 0.0)
            pnl = float(r.get("unrealized_pnl") or 0.0)
            inv_v = float(r.get("invested_value") or max(0.0, val - pnl))
            avg_px = float(r.get("avg_price") or ((inv_v / qty) if qty > 0 and inv_v > 0 else ltp))
            pnl_pct = round((pnl / inv_v * 100.0), 1) if inv_v > 0 else 0.0
            is_mf = bool(is_mutual_fund_row(r))

            if is_mf:
                mm = mf_by_key.get((name.upper(), brk)) or mf_by_name.get(name.upper()) or {}
                ak = str(mm.get("final_kind") or "HOLD")
                rec_lbl = str(mm.get("final_call") or "HOLD")
                href = f"/mutual-funds?action={ak}"
                sub = f"{plan} · {brk}" if plan else brk
                disp_name = name
                kind_tag = "MF"
                isin_v = str(r.get("isin") or "").strip().upper()
                bsym_v = sym
            else:
                ak, rec_lbl, href, meta = stock_act_by_key.get((sym, brk)) or stock_act_by_sym.get(sym) or ("HOLD", "HOLD", "/stocks", {})
                if ac in ("Equity ETF / Index", "Gold & Silver"):
                    href = "/mutual-funds" if ac == "Gold & Silver" or "ETF" in ac else "/stocks"
                    kind_tag = "ETF"
                else:
                    kind_tag = "Stock"
                isin_v = str(meta.get("isin") or r.get("isin") or "").strip().upper()
                bsym_v = str(meta.get("broker_symbol") or r.get("broker_symbol") or sym)
                disp_name = str(meta.get("company_name") or (name if name.upper() != sym else sym))
                code_info = f"NSE: {sym}" + (f" · Broker: {bsym_v}" if bsym_v and bsym_v != sym and ":" not in bsym_v else (f" · {bsym_v}" if ":" in bsym_v else ""))
                sub = f"{brk} · {code_info}"

            details.setdefault(ac, []).append({
                "name": disp_name,
                "symbol": sym,
                "broker_symbol": bsym_v if not is_mf else "",
                "isin": isin_v if isin_v not in ("NONE", "NAN") else "",
                "sub": sub,
                "kind": kind_tag,
                "qty": round(qty, 3 if is_mf else 0),
                "avg_price": round(avg_px, 2),
                "ltp": round(ltp, 2),
                "invested": round(inv_v, 0),
                "val": round(val, 0),
                "pnl": round(pnl, 0),
                "pnl_pct": pnl_pct,
                "action_kind": ak,
                "rec": rec_lbl,
                "href": href,
            })

    # Fixed Deposits & Cash
    fd_rows = (summary.get("fd_vs_mf") or {}).get("rows") or []
    for fr in fd_rows:
        rk = str(fr.get("rec_kind") or "KEEP")
        ak = "SELL" if rk == "PREPAY" else ("TRIM" if rk == "SHIFT" else "HOLD")
        details.setdefault("Fixed Deposits & Cash", []).append({
            "name": f"{fr['fd_id']} · {fr['bank']}",
            "sub": f"{fr['holder']} ({fr['eff_slab_pct']:.0f}% slab) · Net {fr['post_tax_pct']:.2f}%",
            "kind": "FD",
            "qty": 1,
            "avg_price": fr["principal"],
            "ltp": fr["principal"],
            "invested": fr["principal"],
            "val": fr["principal"],
            "pnl": 0.0,
            "pnl_pct": fr["gross_pct"],
            "action_kind": ak,
            "rec": fr["recommendation"],
            "href": "/mutual-funds",
        })
    inv_prof = profile.get("investor", {})
    sp_prof = profile.get("spouse", {})
    liq_cash = float(inv_prof.get("liquid_cash_and_savings", 0) or 0) + float(sp_prof.get("liquid_cash_and_savings", 0) or 0)
    if liq_cash > 0:
        details.setdefault("Fixed Deposits & Cash", []).append({
            "name": "Savings & Liquid Cash",
            "sub": "Self + Spouse bank balance",
            "kind": "Cash",
            "qty": 1,
            "avg_price": liq_cash,
            "ltp": liq_cash,
            "invested": liq_cash,
            "val": liq_cash,
            "pnl": 0.0,
            "pnl_pct": 0.0,
            "action_kind": "HOLD",
            "rec": "Emergency / Liquidity Pool",
            "href": "#fd-other-card",
        })

    # Non-broker EPF / PPF / NPS / Gold / Bonds / Real Estate
    govt = other_assets.get("fixed_income_govt", {}) or {}
    for k, lbl in [("epf_balance", "EPF"), ("ppf_balance", "PPF"), ("nps_balance", "NPS"), ("ssy_balance", "SSY")]:
        v = float(govt.get(k, 0) or 0)
        if v > 0:
            details.setdefault("EPF / PPF / NPS", []).append({
                "name": lbl,
                "sub": "Config fixed_income_govt",
                "kind": "Govt",
                "qty": 1,
                "avg_price": v,
                "ltp": v,
                "invested": v,
                "val": v,
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "action_kind": "HOLD",
                "rec": "KEEP (EEE / Retirement)",
                "href": "/settings",
            })

    for oi in (summary.get("other_investments_rows") or []):
        cat = str(oi.get("category") or "").upper()
        val_o = float(oi.get("current_value") or 0.0)
        if val_o <= 0:
            continue
        inv_o = float(oi.get("invested_amount") or val_o)
        pnl_o = val_o - inv_o
        if cat in ("EPF", "PPF", "NPS", "SSY"):
            bucket = "EPF / PPF / NPS"
        elif cat in ("SGB", "GOLD", "PHYSICAL GOLD"):
            bucket = "Gold & Silver"
        elif "INVEST" in cat or "LAND" in cat or "PLOT" in cat or "PROPERTY" in cat:
            bucket = "Investment Land / Property"
        elif cat in ("BONDS", "BOND", "DEBT", "NSC", "POST OFFICE"):
            bucket = "Bonds & Other Fixed Income"
        else:
            continue
        details.setdefault(bucket, []).append({
            "name": f"{oi['category']} · {oi['name']}",
            "sub": str(oi.get("holder") or "Self"),
            "kind": cat,
            "qty": 1,
            "avg_price": inv_o,
            "ltp": val_o,
            "invested": inv_o,
            "val": val_o,
            "pnl": pnl_o,
            "pnl_pct": round((pnl_o / inv_o * 100.0), 1) if inv_o > 0 else 0.0,
            "action_kind": "HOLD",
            "rec": "HOLD / TRACK",
            "href": "#fd-other-card",
        })

    for re_item in (other_assets.get("real_estate_and_land") or []):
        if re_item.get("type") != "self_occupied":
            v_re = float(re_item.get("current_est_value", 0) or 0)
            p_re = float(re_item.get("purchase_value", 0) or v_re)
            if v_re > 0:
                details.setdefault("Investment Land / Property", []).append({
                    "name": str(re_item.get("name") or "Investment Property"),
                    "sub": f"Target Exit: {re_item.get('target_exit_year', '-')}",
                    "kind": "Real Estate",
                    "qty": 1,
                    "avg_price": p_re,
                    "ltp": v_re,
                    "invested": p_re,
                    "val": v_re,
                    "pnl": v_re - p_re,
                    "pnl_pct": round(((v_re - p_re) / p_re * 100.0), 1) if p_re > 0 else 0.0,
                    "action_kind": "HOLD",
                    "rec": "TRACK ILLIQUIDITY <= 60%",
                    "href": "/settings",
                })

    for bucket_list in details.values():
        bucket_list.sort(key=lambda x: -float(x.get("val") or 0.0))
    return details


def save_user_config(
    cfg: AdvisorConfig,
    profile: dict | None = None,
    other_assets: dict | None = None,
) -> dict:
    """Validate and persist updated user_profile and other_assets JSON files."""
    if profile is not None:
        if not isinstance(profile, dict) or not isinstance(profile.get("investor"), dict):
            raise ValueError("Profile JSON must include an 'investor' object.")
        dob_str = str(profile["investor"].get("dob", "")).strip()
        try:
            datetime.strptime(dob_str, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Investor 'dob' must use YYYY-MM-DD format.") from exc
    if other_assets is not None and not isinstance(other_assets, dict):
        raise ValueError("Other assets payload must be a JSON object.")

    with _REFRESH_LOCK:
        if profile is not None:
            os.makedirs(os.path.dirname(cfg.profile_path) or ".", exist_ok=True)
            with open(cfg.profile_path, "w", encoding="utf-8") as f:
                json.dump(profile, f, indent=2)
        if other_assets is not None:
            os.makedirs(os.path.dirname(cfg.assets_path) or ".", exist_ok=True)
            with open(cfg.assets_path, "w", encoding="utf-8") as f:
                json.dump(other_assets, f, indent=2)

    return {"ok": True}


def get_llm_settings(cfg: AdvisorConfig, check_ollama: bool = True) -> dict:
    """Return UI-safe LLM providers and readiness status (never raw secrets)."""
    return list_llm_providers(
        config_path=cfg.llm_config_path,
        secrets_dir=cfg.llm_secrets_dir,
        check_ollama=check_ollama,
    )


def save_llm_settings(cfg: AdvisorConfig, payload: dict) -> dict:
    """Persist LLM provider configs and any submitted API keys into `llm_secrets/`."""
    with _REFRESH_LOCK:
        res = save_llm_config(
            payload,
            config_path=cfg.llm_config_path,
            secrets_dir=cfg.llm_secrets_dir,
        )
    return {"ok": True, **res}


def test_llm_settings(cfg: AdvisorConfig, provider: str, model: str | None = None) -> dict:
    """Test connectivity/auth for a configured LLM provider without modifying caches."""
    return test_llm_provider_connection(
        provider_id=provider,
        model=model,
        llm_config_path=cfg.llm_config_path,
        secrets_dir=cfg.llm_secrets_dir,
    )


def verify_pre_exit_symbol(
    cfg: AdvisorConfig,
    symbol: str,
    force: bool = False,
    model: str | None = None,
    provider: str | None = None,
) -> dict:
    """Run (or fetch cached) IPS [1.3.D] Pre-Exit AI verification via selected Online/Ollama LLM + Screener/NSE tools."""
    sym = str(symbol or "").strip().upper()
    if not sym:
        raise ValueError("Missing equity symbol.")

    dash = load_portfolio_dashboard(cfg, refresh_live=False, write_reports=False)
    st = dash["stocks"]
    prompt_entry = next((p for p in st.get("pre_exit_prompts", []) if p["symbol"] == sym), None)
    prompt = (
        prompt_entry["prompt"]
        if prompt_entry
        else (
            f"Is {sym}'s weakness caused by a temporary industry cycle (with ROCE > 15% and intact market share) "
            f"or permanent business deterioration? List the 2 quarterly KPIs to verify on Screener/BSE before exiting."
        )
    )
    fundamentals = load_fundamentals_cache(cfg.fundamentals_cache_path).get(sym, {})
    context = {
        "symbol": sym,
        "action_summary": prompt_entry["act"] if prompt_entry else "MANUAL CHECK",
        "signals_summary": prompt_entry["sig_sum"] if prompt_entry else "",
        "fundamentals": fundamentals,
    }
    return run_pre_exit_verify(
        symbol=sym,
        prompt=prompt,
        stock_context=context,
        provider_id=provider,
        model=model,
        llm_config_path=cfg.llm_config_path,
        secrets_dir=cfg.llm_secrets_dir,
        cache_path=cfg.verifications_cache_path,
        force=force,
    )


def record_portfolio_decision(cfg: AdvisorConfig, payload: dict) -> dict:
    """Persist an explicit human approval / execution / deferral decision for a symbol."""
    with _REFRESH_LOCK:
        entry = record_decision_action(
            history_path=cfg.decision_history_path,
            symbol=str(payload.get("symbol") or ""),
            decision=str(payload.get("decision") or ""),
            call=str(payload.get("call") or ""),
            score=payload.get("score"),
            coverage_pct=payload.get("coverage_pct"),
            price=float(payload.get("price") or 0.0),
            qty=int(payload.get("qty") or 0),
            tax_bucket=str(payload.get("tax_bucket") or ""),
            note=str(payload.get("note") or ""),
        )
        sync_decision_to_db(cfg.history_db_path, entry)
    return {"ok": True, "entry": entry}


def update_watchlist(cfg: AdvisorConfig, payload: dict) -> dict:
    """Add, update, or remove a watchlist opportunity symbol in config/watchlist.json."""
    action = str(payload.get("action") or "add").strip().lower()
    sym = str(payload.get("symbol") or "").strip().upper()
    if not sym:
        raise ValueError("Missing watchlist symbol.")

    with _REFRESH_LOCK:
        wl = load_json(cfg.watchlist_path) or {}
        items = list(wl.get("items") or [])
        if action == "remove":
            items = [x for x in items if str(x.get("symbol") or "").strip().upper() != sym]
        elif action in ("add", "update"):
            t_px = float(payload.get("target_price") or 0.0)
            thesis = str(payload.get("thesis") or "").strip()
            updated = False
            for x in items:
                if str(x.get("symbol") or "").strip().upper() == sym:
                    x["target_price"] = t_px
                    x["thesis"] = thesis
                    updated = True
                    break
            if not updated:
                items.append({"symbol": sym, "target_price": t_px, "thesis": thesis})
        else:
            raise ValueError(f"Unsupported watchlist action: {action}")

        os.makedirs(os.path.dirname(cfg.watchlist_path) or ".", exist_ok=True)
        with open(cfg.watchlist_path, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, indent=2)
    return {"ok": True, "items": items}


def refresh_watchlist_metrics(
    cfg: AdvisorConfig,
    fetcher=None,
    sector_fetcher=None,
) -> dict:
    """Fetch live NSE/Screener fundamentals and Sector KPIs for all watchlist symbols concurrently."""
    with _REFRESH_LOCK:
        wl = load_json(cfg.watchlist_path) or {}
        items = list(wl.get("items") or [])
        fund_map = load_fundamentals_cache(cfg.fundamentals_cache_path)
        sk_map = load_sector_kpis_cache(cfg.sector_kpis_cache_path)
        shared_sess = NseSession()
        etf_liq_path = os.path.join(os.path.dirname(cfg.mf_analytics_cache_path) or ".", "etf_liquidity.json")
        etf_liq: dict[str, dict] = load_json(etf_liq_path) if os.path.exists(etf_liq_path) else {}
        try:
            bulk_etf = fetch_nse_etf_bulk_map()
            if bulk_etf:
                etf_liq.update(bulk_etf)
                os.makedirs(os.path.dirname(etf_liq_path) or ".", exist_ok=True)
                with open(etf_liq_path, "w", encoding="utf-8") as f:
                    json.dump(etf_liq, f, indent=2)
        except Exception:
            pass

        syms = [
            str(it.get("symbol") or "").strip().upper()
            for it in items
            if str(it.get("symbol") or "").strip()
            and not any(k in str(it.get("symbol") or "").upper() for k in ("BEES", "IETF", "ETF", "LIQUIDCASE"))
        ]

        def _fetch_one(sym: str) -> tuple[str, dict | None, dict | None]:
            try:
                fdata = (
                    fetcher(sym, fund_map.get(sym))
                    if fetcher is not None
                    else fetch_symbol_fundamentals(sym, cached_entry=fund_map.get(sym), session=shared_sess)
                )
            except Exception:
                fdata = None
            sk = None
            try:
                ind = str((fdata or fund_map.get(sym) or {}).get("industry") or "")
                sk = (
                    sector_fetcher(sym, ind)
                    if sector_fetcher is not None
                    else fetch_sector_kpis_for_symbol(sym, industry=ind, session=shared_sess)
                )
            except Exception:
                sk = None
            return sym, fdata, sk

        refreshed = 0
        if syms:
            workers = min(4, len(syms))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for sym, fdata, sk in pool.map(_fetch_one, syms):
                    if fdata:
                        fund_map[sym] = fdata
                        refreshed += 1
                    if sk and any(k in sk for k in ("gnpa_pct", "nnpa_pct", "nim_pct", "casa_pct", "order_book_cr")):
                        sk_map[sym] = sk

        save_fundamentals_cache(cfg.fundamentals_cache_path, fund_map)
        save_sector_kpis_cache(cfg.sector_kpis_cache_path, sk_map)
    return {"ok": True, "refreshed": refreshed, "total": len(items)}


def scan_market_opportunities(
    cfg: AdvisorConfig,
    max_stocks: int = 12,
    index_fetcher=None,
    fund_fetcher=None,
    etf_fetcher=None,
) -> dict:
    """Scan live NSE ETFs and Nifty 50 quality-dip candidates to feed Tab 6 -> Tab 7."""
    with _REFRESH_LOCK:
        etf_liq_path = os.path.join(os.path.dirname(cfg.mf_analytics_cache_path) or ".", "etf_liquidity.json")
        etf_liq: dict[str, dict] = load_json(etf_liq_path) if os.path.exists(etf_liq_path) else {}
        shared_sess = NseSession()

        etf_updated = 0
        try:
            bulk_etf = etf_fetcher() if etf_fetcher is not None else fetch_nse_etf_bulk_map()
            if bulk_etf:
                etf_liq.update(bulk_etf)
                etf_updated = len(bulk_etf)
                os.makedirs(os.path.dirname(etf_liq_path) or ".", exist_ok=True)
                with open(etf_liq_path, "w", encoding="utf-8") as f:
                    json.dump(etf_liq, f, indent=2)
        except Exception:
            pass

        candidates = (
            index_fetcher()
            if index_fetcher is not None
            else fetch_nse_index_constituents("NIFTY 50", session=shared_sess)
        )
        cand_list = list(candidates or [])
        need_px = [c for c in cand_list if not float(c.get("last_price") or 0) or c.get("pct_from_52w_high") is None]
        yahoo_dma_map: dict[str, dict] = {}
        if need_px and index_fetcher is None:
            def _enrich_yahoo_cand(c: dict) -> tuple[str, tuple[float, str] | None, dict[str, float] | None]:
                s_y = str(c.get("symbol") or "").strip().upper()
                try:
                    q_y, d_y = _fetch_yahoo_single_with_dma(f"{s_y}.NS", timeout=10)
                    return s_y, q_y, d_y
                except Exception:
                    return s_y, None, None
            with ThreadPoolExecutor(max_workers=min(8, len(need_px))) as pool:
                for s_y, q_y, d_y in pool.map(_enrich_yahoo_cand, need_px):
                    c_obj = next((x for x in cand_list if str(x.get("symbol") or "").upper() == s_y), None)
                    if c_obj is None:
                        continue
                    if q_y:
                        c_obj["last_price"] = round(float(q_y[0]), 2)
                    if d_y:
                        if d_y.get("high_52w"):
                            c_obj["year_high"] = float(d_y["high_52w"])
                        if d_y.get("pct_from_52w_high") is not None:
                            c_obj["pct_from_52w_high"] = float(d_y["pct_from_52w_high"])
                        yahoo_dma_map[s_y] = d_y
        cand_list.sort(key=lambda x: (x["pct_from_52w_high"] if x.get("pct_from_52w_high") is not None else 999.0, str(x.get("symbol") or "")))
        picks = cand_list[:max(1, int(max_stocks))]

        fund_map = load_fundamentals_cache(cfg.fundamentals_cache_path)
        sk_map = load_sector_kpis_cache(cfg.sector_kpis_cache_path)

        def _fetch_cand(c: dict) -> tuple[str, dict | None, dict | None]:
            sym = str(c.get("symbol") or "").strip().upper()
            try:
                fdata = (
                    fund_fetcher(sym, fund_map.get(sym))
                    if fund_fetcher is not None
                    else fetch_symbol_fundamentals(sym, cached_entry=fund_map.get(sym), session=shared_sess)
                )
            except Exception:
                fdata = None
            sk = None
            try:
                ind = str((fdata or fund_map.get(sym) or c).get("industry") or "")
                sk = fetch_sector_kpis_for_symbol(sym, industry=ind, session=shared_sess) if fund_fetcher is None else None
            except Exception:
                sk = None
            return sym, fdata, sk

        stocks_refreshed = 0
        if picks:
            with ThreadPoolExecutor(max_workers=min(4, len(picks))) as pool:
                for sym, fdata, sk in pool.map(_fetch_cand, picks):
                    if fdata:
                        if sym in yahoo_dma_map:
                            fdata.update(yahoo_dma_map[sym])
                        fund_map[sym] = fdata
                        stocks_refreshed += 1
                    elif sym in yahoo_dma_map and sym in fund_map:
                        fund_map[sym].update(yahoo_dma_map[sym])
                    if sk and any(k in sk for k in ("gnpa_pct", "nnpa_pct", "nim_pct", "casa_pct", "order_book_cr")):
                        sk_map[sym] = sk

        save_fundamentals_cache(cfg.fundamentals_cache_path, fund_map)
        save_sector_kpis_cache(cfg.sector_kpis_cache_path, sk_map)

        scan_doc = {
            "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "index": "NIFTY 50",
            "etf_count": etf_updated,
            "candidates": picks,
        }
        os.makedirs(os.path.dirname(cfg.market_scan_cache_path) or ".", exist_ok=True)
        with open(cfg.market_scan_cache_path, "w", encoding="utf-8") as f:
            json.dump(scan_doc, f, indent=2)
    return {"ok": True, "etf_count": etf_updated, "stocks_scanned": len(picks), "stocks_refreshed": stocks_refreshed}


def update_one_time_satellite_split(cfg: AdvisorConfig, satellite_pct: float) -> dict:
    """Persist Tab 7 One-Time Kids vs Watchlist/Market-Scan Satellite split % into profile config."""
    try:
        val = max(0.0, min(40.0, float(satellite_pct)))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid satellite_pct") from exc
    with _REFRESH_LOCK:
        prof = load_json(cfg.profile_path) or {}
        inv = prof.setdefault("investor", {})
        inv["one_time_satellite_pct"] = round(val, 1)
        os.makedirs(os.path.dirname(cfg.profile_path) or ".", exist_ok=True)
        with open(cfg.profile_path, "w", encoding="utf-8") as f:
            json.dump(prof, f, indent=2)
    return {"ok": True, "one_time_satellite_pct": round(val, 1)}
