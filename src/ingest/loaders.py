import os
import glob
import json
import pandas as pd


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
    """Load ICICI Direct `*PortFolioEqtSummary*.csv` containing short Stock Symbol, Company Name & ISIN."""
    files = sorted(glob.glob(os.path.join(inbox_dir, "*PortFolioEqtSummary*.csv")))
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


def load_icici_equity(inbox_dir: str) -> pd.DataFrame:
    files = sorted(glob.glob(os.path.join(inbox_dir, "*Eqportfolio*.csv")))
    sum_df = load_icici_equity_summary(inbox_dir)
    if not files:
        if sum_df.empty:
            return pd.DataFrame()
        return pd.DataFrame({
            "broker": "ICICI Direct",
            "symbol": sum_df["icici_code"],
            "broker_symbol": sum_df["icici_code"],
            "name": sum_df["company_name"].where(sum_df["company_name"] != "", sum_df["icici_code"]),
            "isin": sum_df["isin"].replace("", None),
            "asset_class": sum_df["icici_code"].apply(lambda s: classify_etf_or_stock(s, "Direct Equity")),
            "plan_type": "N/A",
            "qty": sum_df["qty"],
            "avg_price": sum_df["avg_price"],
            "current_price": sum_df["current_price"],
            "invested_value": sum_df["invested_value"],
            "current_value": sum_df["current_value"],
            "unrealized_pnl": sum_df["unrealized_pnl"],
            "xirr_pct": None,
        })

    df = pd.read_csv(files[-1])
    df.columns = df.columns.str.strip()
    syms = df["Symbol"].astype(str).str.strip().str.upper()

    broker_syms: list[str] = list(syms)
    full_names: list[str] = list(syms)
    isins: list[str | None] = [None] * len(syms)

    if not sum_df.empty:
        used_idx: set[int] = set()
        if len(df) == len(sum_df):
            # ICICI exports both Eqportfolio and PortFolioEqtSummary sorted identically by Company Name
            for idx in range(len(syms)):
                sr = sum_df.iloc[idx]
                broker_syms[idx] = str(sr["icici_code"]).strip().upper() or syms.iloc[idx]
                full_names[idx] = str(sr["company_name"]).strip() or syms.iloc[idx]
                isin_v = str(sr["isin"]).strip().upper()
                isins[idx] = isin_v if isin_v else None
                used_idx.add(idx)
        else:
            code_to_idx = {str(r["icici_code"]).upper(): i for i, r in sum_df.iterrows()}
            for idx, sym in enumerate(syms):
                match_i = code_to_idx.get(sym)
                if match_i is None:
                    q_row = float(pd.to_numeric(df["Qty"].iloc[idx], errors="coerce") or 0)
                    cands = [
                        i for i, r in sum_df.iterrows()
                        if i not in used_idx and q_row > 0 and abs(float(r["qty"]) - q_row) < 1e-3
                    ]
                    if len(cands) == 1:
                        match_i = cands[0]
                    elif len(cands) > 1:
                        a_row = float(pd.to_numeric(df["Avg.Price"].iloc[idx], errors="coerce") or 0)
                        match_i = min(cands, key=lambda i: abs(float(sum_df.iloc[i]["avg_price"]) - a_row))
                if match_i is not None:
                    used_idx.add(match_i)
                    sr = sum_df.iloc[match_i]
                    broker_syms[idx] = str(sr["icici_code"]).strip().upper() or sym
                    full_names[idx] = str(sr["company_name"]).strip() or sym
                    isin_v = str(sr["isin"]).strip().upper()
                    isins[idx] = isin_v if isin_v else None

    out = pd.DataFrame({
        "broker": "ICICI Direct",
        "symbol": syms,
        "broker_symbol": broker_syms,
        "name": full_names,
        "isin": isins,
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
    return out


def load_icici_mf(inbox_dir: str) -> pd.DataFrame:
    files = sorted(glob.glob(os.path.join(inbox_dir, "*MFPortfolioData*.xls*")))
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
    files = sorted(glob.glob(os.path.join(inbox_dir, "holdings-*.xlsx")))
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
    path = os.path.join(inbox_dir, "fixed_deposits.csv")
    if not os.path.exists(path):
        return pd.DataFrame()
    df = pd.read_csv(path)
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
    files = sorted(glob.glob(os.path.join(inbox_dir, "*other_investment*.csv")))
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
    candidates: list[str] = []
    for pattern in [
        os.path.join(inbox_dir, "transcations", "*PortFolioEqtAll*.xls*"),
        os.path.join(inbox_dir, "transactions", "*PortFolioEqtAll*.xls*"),
        os.path.join(inbox_dir, "*PortFolioEqtAll*.xls*"),
    ]:
        candidates.extend(glob.glob(pattern))
    files = sorted(set(candidates))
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
