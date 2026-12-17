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
    load_decision_history,
    load_verification_cache,
    record_decision_action,
    run_ollama_pre_exit_verify,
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
    load_fixed_deposits,
    load_icici_equity,
    load_icici_equity_transactions,
    load_icici_mf,
    load_json,
    load_other_investments,
    load_zerodha_holdings,
)
from src.ingest.market_data import (
    is_mutual_fund_row,
    load_cached_price_metadata,
    refresh_holdings_prices,
    resolve_yahoo_ticker,
)
from src.ingest.mf_analytics import (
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
    reports_dir: str = "reports"


_REFRESH_LOCK = threading.Lock()


def classify_inbox_filename(name: str) -> str:
    lower = name.lower()
    if "portfolioeqtall" in lower and (lower.endswith(".xls") or lower.endswith(".xlsx")):
        return "ICICI Equity Transaction Ledger"
    if "eqportfolio" in lower and lower.endswith(".csv"):
        return "ICICI Direct Equity CSV"
    if "mfportfoliodata" in lower and (lower.endswith(".xls") or lower.endswith(".xlsx")):
        return "ICICI Direct MF Excel"
    if lower.startswith("holdings-") and lower.endswith(".xlsx"):
        return "Zerodha Holdings XLSX"
    if lower == "fixed_deposits.csv":
        return "Fixed Deposits CSV"
    if "other_investment" in lower and lower.endswith(".csv"):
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
    if "portfolioeqtall" in safe_base.lower():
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

    frames = [
        load_icici_equity(cfg.inbox_dir),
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
        if refresh_live and not holdings.empty:
            etf_df = holdings[
                (~holdings.apply(is_mutual_fund_row, axis=1))
                & (holdings["asset_class"].isin(["Equity ETF / Index", "Gold & Silver"]))
            ]
            if not etf_df.empty:
                etf_syms = sorted({str(s).strip().upper() for s in etf_df["symbol"].tolist() if str(s).strip()})
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for sym_e, liq_data in pool.map(lambda s: (s, fetch_nse_etf_liquidity(s)), etf_syms):
                        if liq_data:
                            etf_liquidity[sym_e] = liq_data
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

    watchlist = load_json(cfg.watchlist_path)
    opportunities = build_opportunities_data(
        watchlist,
        holdings,
        summary["investable_net_worth"],
        today,
        fundamentals=fundamentals,
        verifications=cached_verifs,
        sector_kpis=sector_kpis,
        price_map=price_map,
    )
    mutual_funds = build_mutual_funds_data(
        holdings, profile, today, mf_analytics=mf_analytics, ledger_stats=ledger_stats, etf_liquidity=etf_liquidity, fds=fds
    )
    return {
        "summary": summary,
        "stocks": stocks,
        "mutual_funds": mutual_funds,
        "opportunities": opportunities,
        "inbox_files": list_inbox_files(cfg.inbox_dir),
        "refresh_stats": refresh_stats,
        "config": {"profile": profile, "other_assets": other_assets},
    }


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


def verify_pre_exit_symbol(
    cfg: AdvisorConfig,
    symbol: str,
    force: bool = False,
    model: str | None = None,
) -> dict:
    """Run (or fetch cached) IPS [1.3.D] Pre-Exit AI verification via Ollama + Screener/NSE tools."""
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
    return run_ollama_pre_exit_verify(
        symbol=sym,
        prompt=prompt,
        stock_context=context,
        model=model,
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

        syms = [str(it.get("symbol") or "").strip().upper() for it in items if str(it.get("symbol") or "").strip()]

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
