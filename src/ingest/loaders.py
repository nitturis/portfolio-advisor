import glob
import io
import json
import os
import re

import pandas as pd
import requests

DEFAULT_ISIN_CACHE_PATH = "data/cache/isin_nse_map.json"
NSE_EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_ETF_LIST_URL = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"

INBOX_FILE_REGEXES: dict[str, re.Pattern[str]] = {
    "icici_eqt_summary": re.compile(
        r"^(?:\d+_)?portfolio_?eqt_?summary(?:[._-][a-z0-9_-]+)?\.csv$", re.I
    ),
    "icici_eqportfolio": re.compile(
        r"^(?:\d+_)?eqportfolio(?:[._-][a-z0-9_-]+)?\.csv$", re.I
    ),
    "icici_eqt_all": re.compile(
        r"^(?:\d+_)?portfolio_?eqt_?all(?:[._-][a-z0-9_-]+)?\.xlsx?$", re.I
    ),
    "icici_mf": re.compile(
        r"^(?:\d+_)?mf_?portfolio_?data(?:[._-][a-z0-9_-]+)?\.xlsx?$", re.I
    ),
    "zerodha_holdings": re.compile(
        r"^holdings-[a-z0-9_-]+\.xlsx$", re.I
    ),
    "fixed_deposits": re.compile(r"^fixed_deposits\.csv$", re.I),
    "other_investments": re.compile(
        r"^other_investments?(?:[._-][a-z0-9_-]+)?\.csv$", re.I
    ),
}


def find_inbox_files(
    inbox_dir: str,
    pattern: re.Pattern[str],
    subdirs: tuple[str, ...] = ("",),
) -> list[str]:
    """Find files in `inbox_dir` (and optional subdirs) matching regex `pattern`, oldest-to-newest."""
    matched: list[str] = []
    if not inbox_dir:
        return matched
    for sub in subdirs:
        folder = os.path.join(inbox_dir, sub) if sub else inbox_dir
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            fpath = os.path.join(folder, name)
            if os.path.isfile(fpath) and pattern.match(name):
                matched.append(fpath)
    matched.sort(key=lambda p: (round(os.path.getmtime(p), 3), os.path.basename(p).lower()))
    return matched


def refresh_isin_nse_map(
    cache_path: str = DEFAULT_ISIN_CACHE_PATH,
    timeout: int = 12,
) -> dict[str, str]:
    """Fetch NSE official equity & ETF ISIN master CSVs and persist `ISIN -> NSE SYMBOL` cache."""
    mapping: dict[str, str] = {}
    if cache_path and os.path.exists(cache_path):
        loaded = load_json(cache_path)
        if isinstance(loaded, dict):
            mapping.update({str(k).upper(): str(v).upper() for k, v in loaded.items() if k and v})

    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0"})
    for url, isin_col, sym_col in (
        (NSE_EQUITY_LIST_URL, "ISIN NUMBER", "SYMBOL"),
        (NSE_ETF_LIST_URL, "ISINNumber", "Symbol"),
    ):
        try:
            resp = sess.get(url, timeout=timeout)
            if resp.status_code != 200 or not resp.text:
                continue
            df = pd.read_csv(io.StringIO(resp.text))
            df.columns = [str(c).strip() for c in df.columns]
            if isin_col not in df.columns or sym_col not in df.columns:
                continue
            for _, row in df.iterrows():
                isin_v = str(row[isin_col] or "").strip().upper()
                sym_v = str(row[sym_col] or "").strip().upper()
                if isin_v.startswith("IN") and sym_v and sym_v != "NAN":
                    mapping[isin_v] = sym_v
        except Exception:
            continue

    if mapping and cache_path:
        os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f, indent=2, sort_keys=True)
    return mapping


def load_isin_nse_map(
    inbox_dir: str = "",
    symbol_map: dict | None = None,
    cache_path: str = DEFAULT_ISIN_CACHE_PATH,
) -> dict[str, str]:
    """Build offline ISIN -> NSE symbol lookup from cache, fundamentals cache, Zerodha, and overrides."""
    mapping: dict[str, str] = {}
    if cache_path and os.path.exists(cache_path):
        cached = load_json(cache_path)
        if isinstance(cached, dict):
            mapping.update({str(k).strip().upper(): str(v).strip().upper() for k, v in cached.items() if k and v})

    fund_sibling = os.path.join(os.path.dirname(cache_path) or ".", "stock_fundamentals.json")
    if os.path.exists(fund_sibling):
        f_cache = load_json(fund_sibling)
        syms_block = f_cache.get("symbols") if isinstance(f_cache, dict) and "symbols" in f_cache else f_cache
        if isinstance(syms_block, dict):
            for sym_k, fd in syms_block.items():
                if isinstance(fd, dict):
                    isin_v = str(fd.get("isin") or "").strip().upper()
                    if isin_v.startswith("IN"):
                        mapping.setdefault(isin_v, str(sym_k).strip().upper())

    if inbox_dir:
        for fpath in find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["zerodha_holdings"]):
            try:
                xls = pd.ExcelFile(fpath)
                if "Equity" in xls.sheet_names:
                    eq = pd.read_excel(xls, sheet_name="Equity", skiprows=22).dropna(subset=["Symbol"])
                    for _, row in eq.iterrows():
                        isin_v = str(row.get("ISIN") or "").strip().upper()
                        sym_v = str(row.get("Symbol") or "").strip().upper()
                        if isin_v.startswith("IN") and sym_v:
                            mapping.setdefault(isin_v, sym_v)
            except Exception:
                continue

    if isinstance(symbol_map, dict):
        for k, v in (symbol_map.get("isin_to_nse") or {}).items():
            isin_v = str(k).strip().upper()
            sym_v = str(v).strip().upper()
            if isin_v and sym_v:
                mapping[isin_v] = sym_v
    return mapping


def load_json(path: str) -> dict:
    target = path
    if not os.path.exists(target) and path.endswith(".json"):
        example_path = f"{path[:-5]}.example.json"
        if os.path.exists(example_path):
            target = example_path
    if not os.path.exists(target):
        return {}
    with open(target, "r", encoding="utf-8") as f:
        return json.load(f) or {}


def classify_etf_or_stock(symbol: str, asset_type: str = "Stock") -> str:
    sym = str(symbol).strip().upper()
    if any(k in sym for k in ["GOLD", "SILVER"]):
        return "Gold & Silver"
    if "IETF" in sym or "BEES" in sym or "ETF" in sym:
        return "Equity ETF / Index"
    return asset_type


def load_icici_equity_summary(inbox_dir: str) -> pd.DataFrame:
    """Load newest ICICI Direct `*PortFolioEqtSummary*.csv` matching regex (short code, Name & ISIN)."""
    files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["icici_eqt_summary"])
    if not files:
        return pd.DataFrame()
    df = pd.read_csv(files[-1])
    df.columns = [str(c).strip() for c in df.columns]
    if "Stock Symbol" not in df.columns:
        return pd.DataFrame()
    df = df.dropna(subset=["Stock Symbol"]).copy()
    return pd.DataFrame({
        "icici_code": df["Stock Symbol"].astype(str).str.strip().str.upper(),
        "company_name": df.get("Company Name", "").fillna("").astype(str).str.strip(),
        "isin": df.get("ISIN Code", "").fillna("").astype(str).str.strip().str.upper(),
        "qty": pd.to_numeric(df.get("Qty", 0), errors="coerce").fillna(0.0),
        "avg_price": pd.to_numeric(df.get("Average Cost Price", 0), errors="coerce").fillna(0.0),
        "current_price": pd.to_numeric(df.get("Current Market Price", 0), errors="coerce").fillna(0.0),
        "invested_value": pd.to_numeric(df.get("Value At Cost", 0), errors="coerce").fillna(0.0),
        "current_value": pd.to_numeric(df.get("Value At Market Price", 0), errors="coerce").fillna(0.0),
        "unrealized_pnl": pd.to_numeric(df.get("Unrealized Profit/Loss", 0), errors="coerce").fillna(0.0),
    }).reset_index(drop=True)


def _legacy_eqportfolio_symbol_hints(eq_df: pd.DataFrame, sum_df: pd.DataFrame) -> dict[str, str]:
    """Extract only `icici_code -> NSE symbol` hints from legacy Eqportfolio CSV without using its stale values."""
    hints: dict[str, str] = {}
    if eq_df.empty or sum_df.empty:
        return hints
    eq_syms = eq_df["Symbol"].astype(str).str.strip().str.upper().tolist()
    if len(eq_df) == len(sum_df):
        for idx, sym in enumerate(eq_syms):
            icici_c = str(sum_df["icici_code"].iloc[idx]).strip().upper()
            if icici_c and sym:
                hints[icici_c] = sym
        return hints

    used: set[int] = set()
    for _, sr in sum_df.iterrows():
        icici_c = str(sr["icici_code"]).strip().upper()
        if not icici_c:
            continue
        if icici_c in eq_syms:
            hints[icici_c] = icici_c
            continue
        s_qty = float(sr.get("qty") or 0.0)
        s_avg = float(sr.get("avg_price") or 0.0)
        cands = [
            i for i in range(len(eq_syms))
            if i not in used and s_qty > 0 and abs(float(pd.to_numeric(eq_df["Qty"].iloc[i], errors="coerce") or 0) - s_qty) < 1e-3
        ]
        if cands:
            best_i = min(
                cands,
                key=lambda i: abs(float(pd.to_numeric(eq_df["Avg.Price"].iloc[i], errors="coerce") or 0) - s_avg),
            )
            used.add(best_i)
            hints[icici_c] = eq_syms[best_i]
    return hints


def load_icici_equity(
    inbox_dir: str,
    symbol_map: dict | None = None,
    isin_cache_path: str = DEFAULT_ISIN_CACHE_PATH,
) -> pd.DataFrame:
    """Load ICICI equity holdings with `*PortFolioEqtSummary*.csv` as primary (resolved via ISIN -> NSE)."""
    sum_df = load_icici_equity_summary(inbox_dir)
    eq_files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["icici_eqportfolio"])

    if not sum_df.empty:
        isin_map = load_isin_nse_map(
            inbox_dir=inbox_dir,
            symbol_map=symbol_map,
            cache_path=isin_cache_path,
        )
        icici_overrides = {
            str(k).strip().upper(): str(v).strip().upper()
            for k, v in ((symbol_map or {}).get("icici_to_nse") or {}).items()
            if k and v
        }
        eq_hints: dict[str, str] = {}
        if eq_files:
            try:
                eq_df = pd.read_csv(eq_files[-1])
                eq_df.columns = eq_df.columns.str.strip()
                if "Symbol" in eq_df.columns:
                    eq_hints = _legacy_eqportfolio_symbol_hints(eq_df, sum_df)
            except Exception:
                eq_hints = {}

        resolved_syms: list[str] = []
        for _, row in sum_df.iterrows():
            icici_code = str(row["icici_code"]).strip().upper()
            isin_v = str(row["isin"]).strip().upper()
            nse_sym = (
                isin_map.get(isin_v)
                or icici_overrides.get(icici_code)
                or eq_hints.get(icici_code)
                or icici_code
            )
            resolved_syms.append(nse_sym)

        sym_series = pd.Series(resolved_syms, index=sum_df.index)
        return pd.DataFrame({
            "broker": "ICICI Direct",
            "symbol": sym_series,
            "broker_symbol": sum_df["icici_code"],
            "name": sum_df["company_name"].where(sum_df["company_name"] != "", sym_series),
            "isin": sum_df["isin"].replace("", None),
            "asset_class": sym_series.apply(lambda s: classify_etf_or_stock(s, "Direct Equity")),
            "plan_type": "N/A",
            "qty": sum_df["qty"],
            "avg_price": sum_df["avg_price"],
            "current_price": sum_df["current_price"],
            "invested_value": sum_df["invested_value"],
            "current_value": sum_df["current_value"],
            "unrealized_pnl": sum_df["unrealized_pnl"],
            "xirr_pct": None,
        })

    if not eq_files:
        return pd.DataFrame()

    df = pd.read_csv(eq_files[-1])
    df.columns = df.columns.str.strip()
    syms = df["Symbol"].astype(str).str.strip().str.upper()

    return pd.DataFrame({
        "broker": "ICICI Direct",
        "symbol": syms,
        "broker_symbol": syms,
        "name": syms,
        "isin": None,
        "asset_class": syms.apply(lambda s: classify_etf_or_stock(s, "Direct Equity")),
        "plan_type": "N/A",
        "qty": pd.to_numeric(df["Qty"], errors="coerce").fillna(0),
        "avg_price": pd.to_numeric(df["Avg.Price"], errors="coerce").fillna(0),
        "current_price": pd.to_numeric(df["LTP"], errors="coerce").fillna(0),
        "invested_value": pd.to_numeric(df["Invested Value"], errors="coerce").fillna(0),
        "current_value": pd.to_numeric(df["Market Value"], errors="coerce").fillna(0),
        "unrealized_pnl": pd.to_numeric(df["Unrealized Profit / Loss"], errors="coerce").fillna(0),
        "xirr_pct": None,
    })


def load_icici_mf(inbox_dir: str) -> pd.DataFrame:
    files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["icici_mf"])
    if not files:
        return pd.DataFrame()
    df = pd.read_excel(files[-1], sheet_name="excelTable")
    df = df[~df["Fund"].isin(["SubTotal", "Grand Total"])].dropna(subset=["Scheme"]).copy()

    def map_mf_class(row):
        cat = str(row.get("Category", "")).strip()
        scheme = str(row.get("Scheme", "")).upper()
        if "GOLD" in scheme or "SILVER" in scheme:
            return "Gold & Silver"
        if cat == "Hybrid":
            return "Hybrid MF"
        if cat == "Debt":
            return "Debt MF"
        return "Equity MF"

    out = pd.DataFrame({
        "broker": "ICICI Direct",
        "symbol": df["Scheme"].astype(str).str.strip().str.upper(),
        "name": df["Scheme"].astype(str).str.strip(),
        "isin": None,
        "asset_class": df.apply(map_mf_class, axis=1),
        "plan_type": df["Scheme"].apply(
            lambda s: "Direct" if "DIRECT" in str(s).upper() else "Regular"
        ),
        "qty": pd.to_numeric(df["Units Held"], errors="coerce").fillna(0),
        "avg_price": pd.to_numeric(df["Average Cost Price"], errors="coerce").fillna(0),
        "current_price": pd.to_numeric(df["Last Recorded NAV"], errors="coerce").fillna(0),
        "invested_value": pd.to_numeric(df["Value At Cost"], errors="coerce").fillna(0),
        "current_value": pd.to_numeric(df["Value at NAV"], errors="coerce").fillna(0),
        "unrealized_pnl": pd.to_numeric(df["Profit/ Loss"], errors="coerce").fillna(0),
        "xirr_pct": pd.to_numeric(df["XIRR %"], errors="coerce"),
    })
    return out


def _resolve_zerodha_broker_label(
    filepath: str, total_files: int, profile: dict | None
) -> str:
    """Resolve Zerodha account broker label cleanly across single or multiple Zerodha exports."""
    base = os.path.basename(filepath)
    acct_id = os.path.splitext(base)[0].replace("holdings-", "").strip()
    buckets = (profile or {}).get("broker_tax_buckets", {})
    if acct_id and f"Zerodha ({acct_id})" in buckets:
        return f"Zerodha ({acct_id})"
    if total_files == 1:
        return "Zerodha"
    return f"Zerodha ({acct_id})" if acct_id else "Zerodha"


def load_zerodha_holdings(inbox_dir: str, profile: dict | None = None) -> pd.DataFrame:
    files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["zerodha_holdings"])
    if not files:
        return pd.DataFrame()
    frames = []
    for fpath in files:
        broker_label = _resolve_zerodha_broker_label(fpath, len(files), profile)
        xls = pd.ExcelFile(fpath)

        if "Equity" in xls.sheet_names:
            eq = pd.read_excel(xls, sheet_name="Equity", skiprows=22).dropna(subset=["Symbol"])
            eq = eq.loc[:, ~eq.columns.str.contains("^Unnamed")]
            qty = pd.to_numeric(eq["Quantity Available"], errors="coerce").fillna(0)
            avg = pd.to_numeric(eq["Average Price"], errors="coerce").fillna(0)
            ltp = pd.to_numeric(eq["Previous Closing Price"], errors="coerce").fillna(0)
            frames.append(pd.DataFrame({
                "broker": broker_label,
                "symbol": eq["Symbol"].astype(str).str.strip().str.upper(),
                "broker_symbol": eq["Symbol"].astype(str).str.strip().str.upper(),
                "name": eq["Symbol"].astype(str).str.strip(),
                "isin": eq["ISIN"].astype(str).str.strip().str.upper(),
                "asset_class": eq["Symbol"].apply(lambda s: classify_etf_or_stock(s, "Direct Equity")),
                "plan_type": "N/A",
                "qty": qty,
                "avg_price": avg,
                "current_price": ltp,
                "invested_value": qty * avg,
                "current_value": qty * ltp,
                "unrealized_pnl": pd.to_numeric(eq["Unrealized P&L"], errors="coerce").fillna(0),
                "xirr_pct": None,
            }))

        if "Mutual Funds" in xls.sheet_names:
            mf = pd.read_excel(xls, sheet_name="Mutual Funds", skiprows=22).dropna(subset=["Symbol"])
            mf = mf.loc[:, ~mf.columns.str.contains("^Unnamed")]
            qty = pd.to_numeric(mf["Quantity Available"], errors="coerce").fillna(0)
            avg = pd.to_numeric(mf["Average Price"], errors="coerce").fillna(0)
            ltp = pd.to_numeric(mf["Previous Closing Price"], errors="coerce").fillna(0)

            def map_z_mf_class(inst):
                val = str(inst).lower()
                if "hybrid" in val:
                    return "Hybrid MF"
                if "debt" in val:
                    return "Debt MF"
                return "Equity MF"

            frames.append(pd.DataFrame({
                "broker": broker_label,
                "symbol": mf["Symbol"].astype(str).str.strip().str.upper(),
                "name": mf["Symbol"].astype(str).str.strip(),
                "isin": mf["ISIN"].astype(str).str.strip().str.upper(),
                "asset_class": mf["Instrument Type"].apply(map_z_mf_class),
                "plan_type": mf["Symbol"].apply(
                    lambda s: "Direct" if "DIRECT" in str(s).upper() else "Regular"
                ),
                "qty": qty,
                "avg_price": avg,
                "current_price": ltp,
                "invested_value": qty * avg,
                "current_value": qty * ltp,
                "unrealized_pnl": pd.to_numeric(mf["Unrealized P&L"], errors="coerce").fillna(0),
                "xirr_pct": None,
            }))

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def load_fixed_deposits(inbox_dir: str) -> pd.DataFrame:
    files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["fixed_deposits"])
    if not files:
        return pd.DataFrame()
    df = pd.read_csv(files[-1])
    df.columns = [str(c).strip() for c in df.columns]
    df["principal"] = pd.to_numeric(df["principal"], errors="coerce").fillna(0)
    df["interest_rate"] = pd.to_numeric(df["interest_rate"], errors="coerce").fillna(0)
    df["maturity_date"] = pd.to_datetime(df["maturity_date"], errors="coerce")
    if "holder" not in df.columns:
        df["holder"] = "Self"
    else:
        df["holder"] = df["holder"].fillna("Self").astype(str).str.strip().replace("", "Self")
    return df


def load_other_investments(inbox_dir: str) -> pd.DataFrame:
    """Load non-broker investments CSV (EPF, PPF, NPS, SSY, Bonds, SGB, Land) for Self/Spouse/Kids."""
    files = find_inbox_files(inbox_dir, INBOX_FILE_REGEXES["other_investments"])
    if not files:
        return pd.DataFrame()
    df = pd.read_csv(files[-1])
    df.columns = [str(c).strip() for c in df.columns]
    if df.empty or "category" not in df.columns:
        return pd.DataFrame()
    out = pd.DataFrame({
        "investment_id": df.get("investment_id", "").fillna("").astype(str).str.strip(),
        "holder": df.get("holder", "Self").fillna("Self").astype(str).str.strip().replace("", "Self"),
        "category": df["category"].fillna("").astype(str).str.strip(),
        "name": df.get("name", df["category"]).fillna("").astype(str).str.strip(),
        "invested_amount": pd.to_numeric(df.get("invested_amount", 0), errors="coerce").fillna(0.0),
        "current_value": pd.to_numeric(df.get("current_value", 0), errors="coerce").fillna(0.0),
        "annual_contrib": pd.to_numeric(df.get("annual_contrib", 0), errors="coerce").fillna(0.0),
        "monthly_contrib": pd.to_numeric(df.get("monthly_contrib", 0), errors="coerce").fillna(0.0),
        "interest_rate": pd.to_numeric(df.get("interest_rate", 0), errors="coerce").fillna(0.0),
        "maturity_date": df.get("maturity_date", "").fillna("").astype(str).str.strip(),
        "notes": df.get("notes", "").fillna("").astype(str).str.strip(),
    })
    return out[(out["current_value"] > 0) | (out["invested_amount"] > 0) | (out["annual_contrib"] > 0) | (out["monthly_contrib"] > 0)].reset_index(drop=True)


def load_icici_equity_transactions(inbox_dir: str) -> pd.DataFrame:
    """Load ICICI Direct equity buy/sell transaction ledger from inbox or inbox/transcations."""
    files = find_inbox_files(
        inbox_dir,
        INBOX_FILE_REGEXES["icici_eqt_all"],
        subdirs=("transcations", "transactions", ""),
    )
    if not files:
        return pd.DataFrame()

    path = files[-1]
    try:
        df = pd.read_csv(path, sep="\t")
        if "Stock Symbol" not in [str(c).strip() for c in df.columns]:
            raise ValueError("Not TSV")
    except Exception:
        df = pd.read_excel(path)

    df.columns = [str(c).strip() for c in df.columns]
    if "Stock Symbol" not in df.columns:
        return pd.DataFrame()

    df = df.dropna(subset=["Stock Symbol"]).copy()
    out = pd.DataFrame({
        "icici_code": df["Stock Symbol"].astype(str).str.strip().str.upper(),
        "company_name": df.get("Company Name", "").astype(str).str.strip(),
        "isin": df.get("ISIN Code", "").astype(str).str.strip().str.upper(),
        "action": df["Action"].astype(str).str.strip().str.title(),
        "qty": pd.to_numeric(df["Quantity"], errors="coerce").fillna(0.0),
        "price": pd.to_numeric(df["Transaction Price"], errors="coerce").fillna(0.0),
        "brokerage": pd.to_numeric(df.get("Brokerage", 0), errors="coerce").fillna(0.0),
        "txn_charges": pd.to_numeric(df.get("Transaction Charges", 0), errors="coerce").fillna(0.0),
        "stamp_duty": pd.to_numeric(df.get("StampDuty", 0), errors="coerce").fillna(0.0),
        "tx_date": pd.to_datetime(df["Transaction Date"], format="%d-%b-%Y", errors="coerce"),
        "exchange": df.get("Exchange", "NSE").astype(str).str.strip().str.upper(),
    })
    return out[out["qty"] > 0].reset_index(drop=True)
