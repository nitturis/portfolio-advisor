"""SQLite historical score snapshots and post-decision outcome / shadow tracker (₹0 Path A)."""

from datetime import date, datetime
import os
import sqlite3

DEFAULT_HISTORY_DB_PATH = "data/cache/portfolio_history.db"


def _connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_history_db(db_path: str = DEFAULT_HISTORY_DB_PATH) -> None:
    """Create SQLite tables for historical score snapshots and human decision outcomes."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS score_snapshots (
                snapshot_date TEXT NOT NULL,
                symbol TEXT NOT NULL,
                price REAL,
                score INTEGER,
                quality_score INTEGER,
                coverage_pct INTEGER,
                trajectory TEXT,
                valuation_label TEXT,
                final_call TEXT,
                ai_call TEXT,
                PRIMARY KEY (snapshot_date, symbol)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decision_outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                symbol TEXT NOT NULL,
                decision TEXT NOT NULL,
                call TEXT,
                score INTEGER,
                coverage_pct INTEGER,
                entry_price REAL,
                qty INTEGER,
                tax_bucket TEXT,
                note TEXT
            )
            """
        )


def record_score_snapshots(
    db_path: str,
    snapshot_date: date | str,
    pre_exit_prompts: list[dict],
    price_map: dict[str, float] | None = None,
) -> int:
    """Idempotently persist daily quantitative + AI evaluation snapshots into SQLite."""
    if not db_path or not pre_exit_prompts:
        return 0
    init_history_db(db_path)
    snap_str = snapshot_date.isoformat() if isinstance(snapshot_date, date) else str(snapshot_date)
    pmap = price_map or {}
    count = 0
    with _connect(db_path) as conn:
        for item in pre_exit_prompts:
            sym = str(item.get("symbol") or "").strip().upper()
            if not sym:
                continue
            qe = item.get("quant_eval") or {}
            hold = item.get("holding") or {}
            px = float(hold.get("ltp") or pmap.get(sym) or 0.0)
            conn.execute(
                """
                INSERT OR REPLACE INTO score_snapshots
                (snapshot_date, symbol, price, score, quality_score, coverage_pct,
                 trajectory, valuation_label, final_call, ai_call)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_str,
                    sym,
                    px,
                    qe.get("score"),
                    qe.get("quality_score"),
                    qe.get("coverage_pct"),
                    str(qe.get("trajectory") or ""),
                    str(qe.get("valuation_label") or ""),
                    str(qe.get("final_call") or ""),
                    str(qe.get("ai_call") or ""),
                ),
            )
            count += 1
    return count


def get_previous_score_deltas(
    db_path: str,
    current_date: date | str,
    latest_scores: dict[str, int] | None = None,
) -> dict[str, dict]:
    """Fetch each symbol's most recent prior snapshot before `current_date` and compute score delta."""
    if not db_path or not os.path.exists(db_path):
        return {}
    init_history_db(db_path)
    cur_str = current_date.isoformat() if isinstance(current_date, date) else str(current_date)
    curr = latest_scores or {}
    out: dict[str, dict] = {}
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT s.symbol, s.snapshot_date, s.score, s.final_call, s.price
            FROM score_snapshots s
            INNER JOIN (
                SELECT symbol, MAX(snapshot_date) AS max_d
                FROM score_snapshots
                WHERE snapshot_date < ?
                GROUP BY symbol
            ) prev ON s.symbol = prev.symbol AND s.snapshot_date = prev.max_d
            """,
            (cur_str,),
        ).fetchall()
        for r in rows:
            sym = str(r["symbol"]).upper()
            prev_s = r["score"]
            delta = (int(curr[sym]) - int(prev_s)) if (sym in curr and prev_s is not None and curr[sym] is not None) else None
            out[sym] = {
                "prev_score": prev_s,
                "prev_date": r["snapshot_date"],
                "prev_call": r["final_call"],
                "prev_price": r["price"],
                "delta": delta,
            }
    return out


def sync_decision_to_db(db_path: str, entry: dict) -> None:
    if not db_path or not entry:
        return
    init_history_db(db_path)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO decision_outcomes
            (created_at, symbol, decision, call, score, coverage_pct, entry_price, qty, tax_bucket, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(entry.get("as_of") or datetime.now().strftime("%Y-%m-%d %H:%M")),
                str(entry.get("symbol") or "").upper(),
                str(entry.get("decision") or "").upper(),
                str(entry.get("call") or ""),
                entry.get("score"),
                entry.get("coverage_pct"),
                float(entry.get("price") or 0.0),
                int(entry.get("qty") or 0),
                str(entry.get("tax_bucket") or ""),
                str(entry.get("note") or ""),
            ),
        )


def evaluate_decision_outcomes(
    decisions: list[dict],
    current_price_map: dict[str, float],
    ref_date: date | None = None,
) -> tuple[list[dict], dict]:
    """Compare each logged human decision against latest market prices for outcome/shadow tracking."""
    today = ref_date or date.today()
    enriched: list[dict] = []
    avoided_loss = 0
    validated_hold = 0
    false_sell_risk = 0
    ret_samples: list[float] = []

    for d in decisions or []:
        sym = str(d.get("symbol") or "").upper()
        epx = float(d.get("price") or 0.0)
        cpx = float(current_price_map.get(sym) or epx or 0.0)
        call_u = str(d.get("call") or "").upper()
        as_of_raw = str(d.get("as_of") or "")
        days_elapsed = 0
        try:
            dt_part = as_of_raw.split(" ")[0]
            days_elapsed = max(0, (today - date.fromisoformat(dt_part)).days)
        except Exception:
            days_elapsed = 0

        ret_pct = round((cpx - epx) / epx * 100.0, 2) if epx > 0 and cpx > 0 else 0.0
        if epx > 0 and cpx > 0:
            ret_samples.append(ret_pct)

        if ("SELL" in call_u or "TRIM" in call_u) and ret_pct <= -3.0:
            verdict = f"Avoided Loss ({ret_pct:+.1f}%)"
            v_cls = "pos"
            avoided_loss += 1
        elif ("SELL" in call_u or "TRIM" in call_u) and ret_pct >= 10.0 and days_elapsed >= 14:
            verdict = f"False SELL Risk ({ret_pct:+.1f}%)"
            v_cls = "neg"
            false_sell_risk += 1
        elif "HOLD" in call_u and ret_pct >= 3.0:
            verdict = f"Validated HOLD ({ret_pct:+.1f}%)"
            v_cls = "pos"
            validated_hold += 1
        elif "HOLD" in call_u and ret_pct <= -10.0 and days_elapsed >= 14:
            verdict = f"Post-HOLD Drawdown ({ret_pct:+.1f}%)"
            v_cls = "neg"
        else:
            verdict = f"Tracking ({days_elapsed}d · {ret_pct:+.1f}%)"
            v_cls = ""

        enriched.append({
            **d,
            "current_price": round(cpx, 2),
            "return_pct": ret_pct,
            "days_elapsed": days_elapsed,
            "outcome_verdict": verdict,
            "outcome_cls": v_cls,
        })

    summary = {
        "total_decisions": len(enriched),
        "avoided_loss_count": avoided_loss,
        "validated_hold_count": validated_hold,
        "false_sell_risk_count": false_sell_risk,
        "avg_return_pct": round(sum(ret_samples) / len(ret_samples), 2) if ret_samples else 0.0,
    }
    return enriched, summary
