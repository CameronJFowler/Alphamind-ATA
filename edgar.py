"""SEC EDGAR access: resolve a ticker to a CIK, find its latest 10-K, and pull the
real Item 1A Risk Factors text out of the filing.

This replaces the previous behaviour of returning a Yahoo Finance profile blurb and
calling it "10-K risks". Everything here comes from the filing itself.

Stdlib only, so it adds no dependency. SEC asks that automated clients identify
themselves and stay under 10 requests/second; set SEC_USER_AGENT to your own
contact string.
"""

import os
import re
import json
import gzip
import time
import html as _html
import urllib.request
import urllib.error

# SEC rejects (403) anything that is not roughly "Name contact@domain". Set
# SEC_USER_AGENT to your own name and email before running this in anger.
SEC_USER_AGENT = os.environ.get(
    "SEC_USER_AGENT", "AlphaMind Research alphamind@example.com"
)

_TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

_last_call = [0.0]


def _get(url: str, timeout: int = 30) -> bytes:
    """Fetch with the SEC-required UA, gzip support, and simple rate limiting."""
    wait = 0.12 - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": SEC_USER_AGENT,
            "Accept-Encoding": "gzip, deflate",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw


def ticker_to_cik(ticker: str):
    """Returns a zero-padded 10-digit CIK string, or None if the ticker is unknown."""
    data = json.loads(_get(_TICKER_MAP_URL).decode("utf-8", "replace"))
    want = ticker.strip().upper()
    for row in data.values():
        if row.get("ticker", "").upper() == want:
            return str(row["cik_str"]).zfill(10)
    return None


def latest_10k(cik: str):
    """Returns metadata for the most recent 10-K, or None."""
    data = json.loads(_get(_SUBMISSIONS_URL.format(cik=cik)).decode("utf-8", "replace"))
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    for i, form in enumerate(forms):
        if form.strip().upper() == "10-K":
            acc = recent["accessionNumber"][i].replace("-", "")
            return {
                "company": data.get("name", ""),
                "form": form,
                "filing_date": recent["filingDate"][i],
                "report_date": recent.get("reportDate", [""] * len(forms))[i],
                "accession": recent["accessionNumber"][i],
                "url": _ARCHIVE_URL.format(
                    cik=str(int(cik)), acc=acc, doc=recent["primaryDocument"][i]
                ),
            }
    return None


_TAG_RE = re.compile(rb"<[^>]+>")
_SCRIPT_RE = re.compile(rb"<(script|style)[^>]*>.*?</\1>", re.I | re.S)


def html_to_text(raw: bytes) -> str:
    raw = _SCRIPT_RE.sub(b" ", raw)
    raw = _TAG_RE.sub(b" ", raw)
    text = raw.decode("utf-8", "replace")
    text = _html.unescape(text)
    text = text.replace("\xa0", " ")
    return re.sub(r"[ \t\r\f\v]+", " ", text)


_ITEM_END = re.compile(
    r"item\s*1b\.?\s*[-–—:]?\s*unresolved|item\s*2\.?\s*[-–—:]?\s*propert", re.I
)
# Tried in order: the canonical heading, then "Item 1A" with anything short between
# it and "Risk Factors" (filers interleave tags and page furniture), then a bare
# "Risk Factors" heading, which is how some filers (e.g. Berkshire) format it.
_STARTS = [
    re.compile(r"item\s*1a\.?\s*[-–—:]?\s*risk\s*factors", re.I),
    re.compile(r"item\s*1a\b.{0,200}?risk\s*factors", re.I | re.S),
    re.compile(r"\brisk\s*factors\b", re.I),
]


def extract_risk_factors(text: str) -> str:
    """Returns the longest heading -> Item 1B/2 span. Taking the longest span skips
    the table-of-contents entry and lands on the real section."""
    for pattern in _STARTS:
        best = ""
        for m in pattern.finditer(text):
            start = m.end()
            end_m = _ITEM_END.search(text, start)
            span = text[start : end_m.start()] if end_m else text[start : start + 120_000]
            if len(span) > len(best):
                best = span
        if len(best) >= 500:
            return best.strip()
    return ""


def get_risk_factors(ticker: str, max_chars: int = 4000):
    """Returns (payload_dict, error_string). Network and parsing errors are returned,
    never raised, so the agent tool can degrade gracefully."""
    try:
        cik = ticker_to_cik(ticker)
        if not cik:
            return None, f"No SEC CIK found for ticker {ticker.upper()}."
        meta = latest_10k(cik)
        if not meta:
            return None, f"No 10-K on file for {ticker.upper()}."
        text = html_to_text(_get(meta["url"], timeout=60))
        risks = extract_risk_factors(text)
        if len(risks) < 500:
            return None, (
                f"Found {meta['company']}'s 10-K filed {meta['filing_date']} but could "
                "not isolate the Risk Factors section."
            )
        meta["risk_factors"] = risks[:max_chars]
        meta["risk_chars_total"] = len(risks)
        return meta, None
    except urllib.error.HTTPError as e:
        return None, f"SEC EDGAR HTTP {e.code}."
    except Exception as e:
        return None, f"SEC EDGAR error: {type(e).__name__}: {e}"


if __name__ == "__main__":
    import sys

    t = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    payload, err = get_risk_factors(t)
    if err:
        print("ERROR:", err)
    else:
        print("company :", payload["company"])
        print("form    :", payload["form"], "filed", payload["filing_date"])
        print("url     :", payload["url"])
        print("risk len:", payload["risk_chars_total"], "chars total")
        print("-" * 70)
        print(payload["risk_factors"][:700])
