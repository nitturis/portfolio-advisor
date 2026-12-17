"""Extract sector-specific KPIs (Bank GNPA/NNPA/NIM/CASA, Infra Order Book) from free Screener/NSE filings & PDFs."""

from datetime import date
import io
import json
import os
import re
import subprocess
import tempfile
from typing import Callable
import urllib.parse

from src.ingest.fundamentals import NseSession, SCREENER_URL, _is_financial_sector

DEFAULT_SECTOR_KPI_CACHE_PATH = "data/cache/sector_kpis.json"


def _clean_num(raw: str | None) -> float | None:
    if raw is None:
        return None
    txt = str(raw).replace(",", "").replace("%", "").strip()
    m = re.search(r"[-+]?\d+(?:\.\d+)?", txt)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_pages: int = 12) -> str:
    """Extract readable text from PDF bytes using pypdf, PyMuPDF (fitz), or pdftotext CLI."""
    if not pdf_bytes:
        return ""

    # 1. Try pypdf
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(io.BytesIO(pdf_bytes))
        chunks = [page.extract_text() or "" for page in reader.pages[:max_pages]]
        txt = "\n".join(chunks).strip()
        if txt:
            return txt
    except Exception:
        pass

    # 2. Try PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        chunks = [doc[i].get_text() for i in range(min(len(doc), max_pages))]
        doc.close()
        txt = "\n".join(chunks).strip()
        if txt:
            return txt
    except Exception:
        pass

    # 3. Fallback to system /usr/bin/pdftotext
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
            tmp.write(pdf_bytes)
            tmp.flush()
            res = subprocess.run(
                ["pdftotext", "-q", "-l", str(max_pages), tmp.name, "-"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
    except Exception:
        pass

    return ""


def parse_sector_kpis_from_text(text: str, industry: str = "") -> dict:
    """Parse Bank/NBFC asset quality & margin KPIs and Infra order-book metrics from filing text."""
    if not text:
        return {}
    norm = re.sub(r"\s+", " ", text)
    out: dict = {}

    is_fin = _is_financial_sector(industry)
    if is_fin or re.search(r"\b(GNPA|NNPA|Gross NPA|Net NPA|CASA|NIM)\b", norm, re.I):
        gnpa_m = re.search(
            r"(?:Gross\s+NPA|GNPA)\s*(?:ratio)?\s*(?:stood\s+at|at|was|of|:|-)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
            norm,
            re.I,
        )
        nnpa_m = re.search(
            r"(?:Net\s+NPA|NNPA)\s*(?:ratio)?\s*(?:stood\s+at|at|was|of|:|-)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
            norm,
            re.I,
        )
        nim_m = re.search(
            r"(?:Net\s+Interest\s+Margin(?:\s*\(NIM\))?|NIM)\s*(?:ratio)?\s*(?:stood\s+at|at|was|of|:|-)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
            norm,
            re.I,
        )
        casa_m = re.search(
            r"(?:CASA\s*(?:ratio|mix)?)\s*(?:improved\s+to|declined\s+to|grew\s+to|stood\s+at|at|was|is|of|:|-)?\s*(\d{1,2}(?:\.\d{1,2})?)\s*%",
            norm,
            re.I,
        )
        if gnpa_m:
            v = _clean_num(gnpa_m.group(1))
            if v is not None and 0.0 <= v <= 30.0:
                out["gnpa_pct"] = v
        if nnpa_m:
            v = _clean_num(nnpa_m.group(1))
            if v is not None and 0.0 <= v <= 20.0:
                out["nnpa_pct"] = v
        if nim_m:
            v = _clean_num(nim_m.group(1))
            if v is not None and 0.5 <= v <= 18.0:
                out["nim_pct"] = v
        if casa_m:
            v = _clean_num(casa_m.group(1))
            if v is not None and 5.0 <= v <= 85.0:
                out["casa_pct"] = v

    ob_m = re.search(
        r"(?:Order\s+Book|Order\s+Backlog)\s*(?:stood\s+at|at|of|worth|:|-)?\s*(?:Rs\.?|INR)?\s*([\d,]+(?:\.\d+)?)\s*(?:Cr|Crore|crores)",
        norm,
        re.I,
    )
    if ob_m:
        v = _clean_num(ob_m.group(1))
        if v is not None and v > 0:
            out["order_book_cr"] = v

    return out


def parse_screener_bank_quarters(html_text: str) -> dict:
    """Extract Gross NPA % and Net NPA % directly from Screener quarters table when present."""
    if not html_text:
        return {}
    sec_m = re.search(r'<section\s+id="quarters"[^>]*>(.*?)</section>', html_text, re.S | re.I)
    if not sec_m:
        return {}
    rows_html = re.findall(r"<tr[^>]*>(.*?)</tr>", sec_m.group(1), re.S | re.I)
    out: dict = {}
    for row_h in rows_html:
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_h, re.S | re.I)
        ]
        if len(cells) < 2:
            continue
        lbl = cells[0].lower()
        last_val = _clean_num(cells[-1])
        if last_val is None:
            continue
        if "gross npa" in lbl and 0.0 <= last_val <= 30.0:
            out["gnpa_pct"] = last_val
        elif "net npa" in lbl and 0.0 <= last_val <= 20.0:
            out["nnpa_pct"] = last_val
    return out


def fetch_sector_kpis_for_symbol(
    symbol: str,
    industry: str = "",
    session: NseSession | None = None,
    screener_html_fetcher: Callable[[str], str] | None = None,
    ann_fetcher: Callable[[str], list[dict]] | None = None,
    pdf_fetcher: Callable[[str], bytes] | None = None,
) -> dict:
    """Fetch Bank/NBFC/Infra sector KPIs from Screener quarters + NSE announcement PDFs."""
    sym = str(symbol).strip().upper()
    sess = session or NseSession()
    result: dict = {"symbol": sym, "industry": industry}

    # 1. Check Screener quarters table first for Gross NPA / Net NPA %
    if _is_financial_sector(industry):
        for suffix in ("consolidated/", ""):
            url = SCREENER_URL.format(symbol=urllib.parse.quote(sym), suffix=suffix)
            try:
                html_txt = (
                    screener_html_fetcher(url)
                    if screener_html_fetcher is not None
                    else sess.get_text(url, referer="https://www.screener.in/")
                )
                scr_kpis = parse_screener_bank_quarters(html_txt)
                if scr_kpis:
                    result.update(scr_kpis)
                    result["source"] = "screener_quarters"
                    break
            except Exception:
                continue

    # 2. Inspect recent NSE corporate announcements & presentation/result PDFs
    try:
        if ann_fetcher is not None:
            anns = ann_fetcher(sym)
        else:
            ann_url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={urllib.parse.quote(sym)}"
            anns = json.loads(sess.get_text(ann_url))
            if not isinstance(anns, list):
                anns = []

        for item in anns[:8]:
            subj = str(item.get("desc", "") or item.get("subject", ""))
            txt = str(item.get("attchmntText", "") or item.get("summary", ""))
            dt = str(item.get("an_dt", "") or item.get("date", ""))
            att_url = str(item.get("attchmntFile", "") or "").strip()

            parsed_inline = parse_sector_kpis_from_text(f"{subj} {txt}", industry=industry)
            for k, v in parsed_inline.items():
                result.setdefault(k, v)
            if parsed_inline:
                result.setdefault("filing_date", dt)
                result.setdefault("source", "nse_announcement")

            is_pdf_relevant = any(
                kw in subj.lower() or kw in txt.lower()
                for kw in ("investor presentation", "financial result", "outcome of board", "earnings", "press release", "order")
            )
            need_more = (_is_financial_sector(industry) and "nim_pct" not in result) or (
                not _is_financial_sector(industry) and "order_book_cr" not in result
            )
            if need_more and is_pdf_relevant and att_url.lower().endswith(".pdf"):
                try:
                    if pdf_fetcher is not None:
                        pdf_bytes = pdf_fetcher(att_url)
                    else:
                        r = sess.session.get(att_url, timeout=15)
                        r.raise_for_status()
                        pdf_bytes = r.content
                    pdf_txt = extract_text_from_pdf_bytes(pdf_bytes)
                    parsed_pdf = parse_sector_kpis_from_text(pdf_txt, industry=industry)
                    if parsed_pdf:
                        for k, v in parsed_pdf.items():
                            result.setdefault(k, v)
                        result["pdf_url"] = att_url
                        result["filing_date"] = dt
                        result["source"] = "nse_pdf"
                        break
                except Exception:
                    continue
    except Exception:
        pass

    result["as_of"] = date.today().isoformat()
    return result


def load_sector_kpis_cache(cache_path: str = DEFAULT_SECTOR_KPI_CACHE_PATH) -> dict[str, dict]:
    if not cache_path or not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        return data.get("symbols", {}) if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_sector_kpis_cache(cache_path: str, symbols_data: dict[str, dict]) -> None:
    if not cache_path:
        return
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump({"fetched_at": date.today().isoformat(), "symbols": symbols_data}, f, indent=2)
