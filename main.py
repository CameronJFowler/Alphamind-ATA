import os
import re
import html
import asyncio

import yfinance as yf
import edgar
import streamlit as st
from dotenv import load_dotenv
from google.cloud import firestore
from google.adk import Agent
from google.adk.runners import InMemoryRunner
from google.genai import types

# ==========================================
# 0. SETUP & STREAMLIT CONFIGURATION
# ==========================================
# The local secrets file is named "alphamind.env", not ".env", so a bare
# load_dotenv() silently finds nothing. Load it explicitly, then fall back to a
# standard .env. In Cloud Run neither file exists and real env vars are used.
load_dotenv("alphamind.env")
load_dotenv()

APP_NAME = "alphamind"

# NOTE: Gemini 3.x is served from the "global" Vertex location, not us-central1.
# Gemini 3.5 Flash: near-Pro reasoning with parallel agentic execution at Flash
# cost, which is what this agent's tool-calling loop needs. Override with the
# GEMINI_MODEL env var (e.g. "gemini-3.7-flash", the current newest Flash) without
# touching code.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")

# Two supported backends, both allowed by the hackathon rules:
#   Vertex AI   - GOOGLE_GENAI_USE_VERTEXAI=TRUE, billed to the Cloud project,
#                 authenticated by ADC locally and by the service account on
#                 Cloud Run (no API key in the environment at all).
#   Gemini API  - an API key, billed to AI Studio prepay credits.
# google-genai reads these env vars directly; setting them is all that is needed.
USE_VERTEX = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").strip().upper() in ("1", "TRUE", "YES")
if USE_VERTEX:
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "global")
BACKEND = "Vertex AI" if USE_VERTEX else "Gemini API"

st.set_page_config(
    page_title="AlphaMind Terminal",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ==========================================
# 1. DESIGN SYSTEM
# ==========================================
# Neutral financial-terminal surface. No gradients, no emoji, no decorative
# color. Accent blue is the only chart hue (single series, validated >=3:1 on
# both surfaces). Up/down use green/red by financial convention, but that pair
# fails colorblind separation (protan dE 4.6 / deutan dE 4.1), so a delta is
# NEVER color alone: it always carries a sign and a caret glyph as well.
STYLES = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500;600&display=swap');

:root {
  --page:#f7f8f9;
  --surface:#ffffff;
  --surface-2:#f2f4f6;
  --border:#e6e8ec;
  --border-strong:#d3d7de;
  --ink:#0b0d11;
  --ink-2:#4d525b;
  --muted:#858b96;
  --accent:#2563eb;
  --accent-soft:#eef3fd;
  --pos:#006300;
  --neg:#d03b3b;
  --shadow:0 1px 2px rgba(11,13,17,.04), 0 1px 1px rgba(11,13,17,.03);
  --radius:8px;
  --ui:'Geist',ui-sans-serif,-apple-system,'Segoe UI',sans-serif;
  --mono:'IBM Plex Mono',ui-monospace,Menlo,Consolas,monospace;
}

html, body, [class*="css"] { font-family: var(--ui); }
.stApp { background: var(--page); }

/* Kill Streamlit's default chrome */
#MainMenu, header[data-testid="stHeader"], footer,
[data-testid="stToolbar"], [data-testid="stDecoration"],
[data-testid="stStatusWidget"] { display: none; }

/* Alerts, on-system: hairline block, not a saturated slab.
   The tinted background sits on stAlertContainer, not stAlert. */
[data-testid="stAlert"] { margin-bottom:18px; }
[data-testid="stAlertContainer"] {
  background:var(--surface) !important;
  border:1px solid var(--border) !important;
  border-left:2px solid var(--neg) !important;
  border-radius:5px !important;
  padding:11px 14px !important;
}
[data-testid="stAlertContainer"],
[data-testid="stAlertContainer"] p,
[data-testid="stAlertContainer"] div {
  font-family:var(--mono) !important; font-size:11.5px !important;
  line-height:1.6 !important; color:var(--ink-2) !important;
}
[data-testid="stAlertContainer"] a { color:var(--accent) !important; }
[data-testid="stAlertContainer"] svg { display:none !important; }
[data-testid="stAppViewContainer"] > .main .block-container {
  padding: 0 2.25rem 7rem 2.25rem;
  max-width: 1180px;
}

/* ---------- masthead ---------- */
.am-masthead {
  display:flex; align-items:center; justify-content:space-between;
  gap:16px; padding:18px 0 14px 0;
  border-bottom:1px solid var(--border); margin-bottom:22px;
}
.am-brand { display:flex; align-items:center; gap:11px; }
.am-mark { width:15px; height:15px; background:var(--accent); border-radius:3px; }
.am-word {
  font-size:13px; font-weight:600; letter-spacing:.16em;
  text-transform:uppercase; color:var(--ink);
}
.am-sub {
  font-family:var(--mono); font-size:10.5px; letter-spacing:.13em;
  text-transform:uppercase; color:var(--muted);
  padding-left:11px; margin-left:11px; border-left:1px solid var(--border);
}
.am-status { display:flex; align-items:center; gap:7px; }
.am-dot { width:6px; height:6px; border-radius:50%; flex:0 0 6px; }
.am-status-label {
  font-family:var(--mono); font-size:10.5px; letter-spacing:.1em;
  text-transform:uppercase; color:var(--ink-2);
}

/* ---------- stat tiles ---------- */
.am-tiles { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:1px;
  background:var(--border); border:1px solid var(--border);
  border-radius:var(--radius) var(--radius) 0 0; overflow:hidden;
  box-shadow:var(--shadow); }
@media (max-width:760px){ .am-tiles{grid-template-columns:repeat(2,minmax(0,1fr))} }
.am-tile { background:var(--surface); padding:13px 15px 14px 15px; }
.am-tile-k {
  font-family:var(--mono); font-size:10px; letter-spacing:.11em;
  text-transform:uppercase; color:var(--muted); margin-bottom:7px;
}
.am-tile-v { font-family:var(--mono); font-size:19px; font-weight:500; color:var(--ink); line-height:1.15; }
.am-tile-d { font-family:var(--mono); font-size:11.5px; margin-top:5px; letter-spacing:.01em; }
.am-pos { color:var(--pos); }
.am-neg { color:var(--neg); }

.am-spark { background:var(--surface); border:1px solid var(--border);
  border-top:none; border-radius:0 0 var(--radius) var(--radius);
  padding:12px 15px 10px; margin-bottom:24px; box-shadow:var(--shadow); }
.am-spark-k {
  font-family:var(--mono); font-size:10px; letter-spacing:.11em;
  text-transform:uppercase; color:var(--muted); margin-bottom:8px;
}

/* ---------- section label ---------- */
.am-section {
  font-family:var(--mono); font-size:10px; letter-spacing:.13em;
  text-transform:uppercase; color:var(--muted);
  padding-bottom:8px; margin:4px 0 12px 0; border-bottom:1px solid var(--border);
}

/* ---------- chat ---------- */
[data-testid="stChatMessage"] {
  background:transparent; padding:0; margin:0 0 20px 0; gap:0;
}
[data-testid="stChatMessage"] > div:first-child { display:none; }   /* avatar */
[data-testid="stChatMessageContent"] { padding:0; }
[data-testid="stChatMessage"] p { font-size:14px; line-height:1.62; color:var(--ink); }

.am-role {
  font-family:var(--mono); font-size:10px; letter-spacing:.13em;
  text-transform:uppercase; margin-bottom:7px;
}
.am-role-user { color:var(--muted); }
.am-role-agent { color:var(--accent); }

[data-testid="stChatMessage"]:has(.am-role-agent) [data-testid="stChatMessageContent"] {
  border-left:2px solid var(--border);
  padding-left:15px;
}

/* ---------- chat input ---------- */
[data-testid="stChatInput"] { border:1px solid var(--border-strong); border-radius:6px; background:var(--surface); }
/* Streamlit sizes this textarea to its max-height, so it opens ~195px tall.
   height:auto alone fixes that but pins it to one row (a textarea sizes to its
   `rows`, not its content), so long messages scroll inside a single line.
   field-sizing:content makes it track the content instead. Where that is
   unsupported it degrades to a one-row box that scrolls - never lost text. */
/* Height is left entirely to Streamlit's autosize JS. Overriding it (height:auto,
   or field-sizing:content) kills the growth and turns a long message into a
   two-line scrolling window - verified by typing into it, not by reading the CSS. */
[data-testid="stChatInput"] textarea { font-family:var(--ui); font-size:14px; }
[data-testid="stBottomBlockContainer"] { background:var(--page); padding-bottom:14px; }

/* ---------- sidebar ---------- */
[data-testid="stSidebar"] { background:var(--surface); border-right:1px solid var(--border); }
[data-testid="stSidebar"] .block-container { padding-top:26px; }
[data-testid="stSidebar"] label {
  font-family:var(--mono) !important; font-size:10px !important; letter-spacing:.11em !important;
  text-transform:uppercase !important; color:var(--muted) !important; font-weight:400 !important;
}
[data-testid="stSidebar"] input { font-family:var(--mono) !important; font-size:12.5px !important; }

.stButton > button {
  width:100%; border:1px solid var(--border-strong); background:var(--surface);
  color:var(--ink-2); border-radius:6px; font-family:var(--mono);
  font-size:10px; letter-spacing:.11em; text-transform:uppercase;
  font-weight:500; padding:8px 12px; margin-top:10px;
  transition:border-color .12s ease, color .12s ease, background .12s ease;
}
.stButton > button:hover { border-color:var(--accent); color:var(--accent); background:var(--accent-soft); }
.stButton > button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
[data-testid="stSidebar"] input:focus { border-color:var(--accent) !important; }
@media (prefers-reduced-motion:reduce){ *{transition:none !important} }

/* ---------- memory card ---------- */
.am-card {
  border:1px solid var(--border); border-radius:var(--radius);
  background:var(--surface); box-shadow:var(--shadow);
  padding:14px 15px 15px;
}
.am-card-top {
  display:flex; align-items:center; justify-content:space-between;
  gap:8px; margin-bottom:13px;
}
.am-chip {
  font-family:var(--mono); font-size:9px; font-weight:600; letter-spacing:.11em;
  text-transform:uppercase; color:var(--accent); background:var(--accent-soft);
  border-radius:4px; padding:3px 7px;
}
.am-stamp {
  font-family:var(--mono); font-size:9.5px; color:var(--muted);
  letter-spacing:.03em; text-align:right;
}
.am-risk {
  font-family:var(--mono); font-size:13.5px; font-weight:500;
  color:var(--ink); text-transform:capitalize; margin-top:3px;
}

/* ---------- memory readout ---------- */
.am-kv { border:1px solid var(--border); border-radius:6px; overflow:hidden; }
.am-kv-row { padding:10px 13px; border-bottom:1px solid var(--border); }
.am-kv-row:last-child { border-bottom:none; }
.am-kv-k {
  font-family:var(--mono); font-size:9.5px; letter-spacing:.11em;
  text-transform:uppercase; color:var(--muted); margin-bottom:5px;
}
.am-kv-v { font-size:12.5px; line-height:1.5; color:var(--ink); }
.am-kv-v-mono { font-family:var(--mono); font-size:12px; color:var(--ink); }

.am-empty {
  font-size:12px; line-height:1.55; color:var(--muted);
  background:var(--surface-2); border:1px solid var(--border);
  border-radius:var(--radius); padding:13px 14px;
}

/* ---------- disclaimer ---------- */
.am-disclaimer {
  border-top:1px solid var(--border); margin-top:26px; padding-top:13px;
  font-family:var(--mono); font-size:10px; line-height:1.65;
  letter-spacing:.04em; color:var(--muted);
}
</style>
"""
st.markdown(STYLES, unsafe_allow_html=True)

# ==========================================
# 2. INITIALIZE MEMORY (FIRESTORE)
# ==========================================
PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "alpha-mind-506914")


@st.cache_resource
def get_db():
    """Returns (client, error). Cached, so the connection is attempted once."""
    try:
        return firestore.Client(project=PROJECT_ID), None
    except Exception as e:
        return None, str(e)


db, db_error = get_db()

TICKER_RE = re.compile(r'^[A-Z]{1,6}([.-][A-Z]{1,2})?$')
USER_ID_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')


def valid_user_id(user_id: str) -> bool:
    """Firestore document IDs cannot be empty, '.', '..', or contain '/'."""
    return bool(USER_ID_RE.match(user_id)) and user_id not in (".", "..")


# ==========================================
# 3. AGENT TOOLS
# ==========================================
def save_investment_thesis(user_id: str, thesis: str, risk_profile: str) -> str:
    """Saves or updates the user's long-term investment thesis and risk profile in memory."""
    if db is None: return "Error: Database disconnected."
    if not valid_user_id(user_id): return "Error: Invalid user_id."
    doc_ref = db.collection("user_theses").document(user_id)
    doc_ref.set({
        "thesis_summary": thesis,
        "risk_tolerance": risk_profile,
        "last_updated": firestore.SERVER_TIMESTAMP
    }, merge=True)
    return "Thesis saved successfully to persistent memory."


def get_investment_thesis(user_id: str) -> str:
    """Retrieves the user's active investment thesis to verify strategy alignment."""
    if db is None: return "Error: Database disconnected."
    if not valid_user_id(user_id): return "Error: Invalid user_id."
    doc = db.collection("user_theses").document(user_id).get()
    if doc.exists:
        data = doc.to_dict()
        return f"User Risk Profile: {data.get('risk_tolerance')} | Active Thesis: {data.get('thesis_summary')}"
    return "No thesis found."


def get_stock_info(ticker: str) -> str:
    """Fetches current financial metrics for a given stock ticker."""
    if not TICKER_RE.match(ticker.upper()): return "Error: Invalid ticker format."
    try:
        info = yf.Ticker(ticker.upper()).info
        return f"Ticker: {ticker.upper()}\nPrice: ${info.get('currentPrice', 'N/A')}\nP/E: {info.get('trailingPE', 'N/A')}"
    except Exception as e: return f"Error fetching stock data: {str(e)}"


@st.cache_data(ttl=86400, show_spinner=False)
def _cached_risk_factors(ticker: str):
    """Cached a day - a 10-K does not change, and the filing is a multi-MB fetch."""
    return edgar.get_risk_factors(ticker, max_chars=4000)


def analyze_sec_filings(ticker: str) -> str:
    """Retrieves the Risk Factors section (Item 1A) from the company's most recent
    SEC 10-K filing, fetched live from the SEC EDGAR full-text archive. This is the
    actual filed disclosure language, so it IS valid evidence of the specific risks
    a company has formally disclosed. Cite the filing date when you use it."""
    if not TICKER_RE.match(ticker.upper()): return "Error: Invalid ticker format."
    payload, err = _cached_risk_factors(ticker.upper())
    if payload:
        shown = len(payload["risk_factors"])
        return (
            f"SEC 10-K RISK FACTORS - {payload['company']} ({ticker.upper()})\n"
            f"Filed {payload['filing_date']} | Source: {payload['url']}\n"
            f"Showing {shown:,} of {payload['risk_chars_total']:,} characters "
            f"of the filed Item 1A section.\n\n"
            f"{payload['risk_factors']}"
        )
    # EDGAR unavailable: fall back, but label the source honestly so the model
    # cannot present a marketing blurb as filed risk disclosure.
    try:
        summary = yf.Ticker(ticker.upper()).info.get(
            "longBusinessSummary", "No business summary available."
        )
        return (
            f"NOTE: Could not retrieve the SEC 10-K ({err}). The text below is a "
            f"Yahoo Finance business description, NOT filed risk disclosure - do not "
            f"cite it as 10-K risks.\n\n{summary[:1500]}"
        )
    except Exception as e:
        return f"Could not retrieve SEC filing ({err}) or fallback summary ({e})."


# ==========================================
# 4. ADK AGENT + RUNNER
# ==========================================
@st.cache_resource
def get_runner():
    alphamind_agent = Agent(
        name="alphamind",
        model=GEMINI_MODEL,
        instruction=(
            "You are AlphaMind, a ruthless financial mastermind. "
            "1. ALWAYS evaluate the user's pitch against their stored risk profile. "
            "2. Use analyze_sec_filings to pull real Item 1A Risk Factors from the latest 10-K; cite the filing date. "
            "3. Challenge weak assumptions aggressively using hard data. "
            "Write in plain prose. Do not use emoji. "
            "Every user message is prefixed with the active user_id; pass that exact "
            "value as the user_id argument whenever you call a memory tool."
        ),
        tools=[save_investment_thesis, get_investment_thesis, get_stock_info, analyze_sec_filings]
    )
    return InMemoryRunner(agent=alphamind_agent, app_name=APP_NAME)


runner = get_runner()


def get_session_id(user_id: str) -> str:
    """Creates an ADK session once per user_id and reuses it across Streamlit reruns."""
    if st.session_state.get("adk_user_id") != user_id:
        session = asyncio.run(
            runner.session_service.create_session(app_name=APP_NAME, user_id=user_id)
        )
        st.session_state.adk_user_id = user_id
        st.session_state.adk_session_id = session.id
        st.session_state.messages = []
    return st.session_state.adk_session_id


def ask_agent(user_id: str, session_id: str, text: str) -> str:
    """Runs one turn through the ADK Runner and returns the final response text."""
    message = types.Content(role="user", parts=[types.Part(text=text)])
    chunks = []
    for event in runner.run(user_id=user_id, session_id=session_id, new_message=message):
        if event.error_message:
            return f"Agent error: {event.error_message}"
        if event.is_final_response() and event.content and event.content.parts:
            chunks.extend(p.text for p in event.content.parts if p.text)
    return "".join(chunks) or "(no response)"


# ==========================================
# 5. MEMORY READOUT
# ==========================================
@st.cache_data(ttl=20, show_spinner=False)
def load_thesis(user_id: str):
    """Returns (doc_dict|None, state) where state is ok|empty|offline|invalid.
    Cached briefly because Streamlit reruns the whole script on every keystroke."""
    if not valid_user_id(user_id):
        return None, "invalid"
    if db is None:
        return None, "offline"
    try:
        doc = db.collection("user_theses").document(user_id).get()
    except Exception:
        return None, "offline"
    if not doc.exists:
        return None, "empty"
    return doc.to_dict(), "ok"


def fmt_stamp(ts) -> str:
    """Firestore returns a timezone-aware datetime; render it as a short UTC stamp."""
    try:
        return ts.strftime("%d %b %Y, %H:%M UTC")
    except Exception:
        return "just now"


# ==========================================
# 6. MARKET DATA PANEL
# ==========================================
@st.cache_data(ttl=300, show_spinner=False)
def load_quote(ticker: str):
    """Returns (metrics_dict, closes_list, error). Cached 5 min to limit API calls."""
    if not TICKER_RE.match(ticker.upper()):
        return None, None, "Invalid ticker format."
    try:
        t = yf.Ticker(ticker.upper())
        info = t.info or {}
        hist = t.history(period="3mo", interval="1d")
        closes = [float(c) for c in hist["Close"].tolist()] if not hist.empty else []
        price = info.get("currentPrice") or (closes[-1] if closes else None)
        prev = info.get("previousClose") or (closes[-2] if len(closes) > 1 else None)
        if price is None:
            return None, None, "No data returned for this ticker."
        return (
            {
                "price": price,
                "prev": prev,
                "pe": info.get("trailingPE"),
                "mcap": info.get("marketCap"),
                "name": info.get("shortName") or ticker.upper(),
            },
            closes,
            None,
        )
    except Exception as e:
        return None, None, str(e)


def fmt_mcap(v):
    if not isinstance(v, (int, float)): return "--"
    for cut, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(v) >= cut:
            return f"{v / cut:.2f}{suf}"
    return f"{v:,.0f}"


def fmt_num(v, prefix="", dp=2):
    if not isinstance(v, (int, float)): return "--"
    return f"{prefix}{v:,.{dp}f}"


def sparkline_svg(values, w=1080, h=46):
    """Single-series sparkline. One accent hue, 2px line, flat fill - no gradient."""
    if not values or len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    n = len(values)
    pad = 3
    pts = [
        (i / (n - 1) * w, pad + (1 - (v - lo) / span) * (h - 2 * pad))
        for i, v in enumerate(values)
    ]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"0,{h} {line} {w},{h}"
    return (
        f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" '
        f'style="width:100%;height:{h}px;display:block" role="img" '
        f'aria-label="Three month daily close trend">'
        f'<polygon points="{area}" fill="#2563eb" opacity="0.06"/>'
        f'<polyline points="{line}" fill="none" stroke="#2563eb" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        f"</svg>"
    )


# ==========================================
# 6. LAYOUT
# ==========================================
if "messages" not in st.session_state:
    st.session_state.messages = []

# ---- Sidebar: session, memory, watch ----
with st.sidebar:
    st.markdown('<div class="am-section">Session</div>', unsafe_allow_html=True)
    user_id = st.text_input("User ID", value="demo_user_01").strip()

    st.markdown('<div class="am-section">Market Watch</div>', unsafe_allow_html=True)
    ticker = st.text_input("Ticker", value="AAPL").strip().upper()

    st.markdown('<div class="am-section">Persistent Memory</div>', unsafe_allow_html=True)

    # Loaded automatically on every render - the memory is the product, so it
    # should never be behind a button. Cached briefly so reruns (every keystroke
    # in a text box) don't each hit Firestore.
    thesis, thesis_state = load_thesis(user_id)

    if thesis_state == "invalid":
        st.markdown('<div class="am-empty">Enter a valid user ID.</div>', unsafe_allow_html=True)
    elif thesis_state == "offline":
        st.markdown('<div class="am-empty">Memory offline.</div>', unsafe_allow_html=True)
    elif thesis_state == "empty":
        st.markdown(
            '<div class="am-empty">Nothing stored yet. Tell AlphaMind your thesis '
            "and risk tolerance and it will persist here.</div>",
            unsafe_allow_html=True,
        )
    else:
        risk = html.escape(str(thesis.get("risk_tolerance", "--")))
        summary = html.escape(str(thesis.get("thesis_summary", "--")))
        st.markdown(
            '<div class="am-card">'
            '<div class="am-card-top">'
            '<span class="am-chip">Active</span>'
            f'<span class="am-stamp">{html.escape(fmt_stamp(thesis.get("last_updated")))}</span>'
            "</div>"
            '<div class="am-kv-k">Risk tolerance</div>'
            f'<div class="am-risk">{risk}</div>'
            '<div class="am-kv-k" style="margin-top:13px">Active thesis</div>'
            f'<div class="am-kv-v">{summary}</div>'
            "</div>",
            unsafe_allow_html=True,
        )

    if st.button("Refresh memory"):
        load_thesis.clear()
        st.rerun()

# ---- Masthead ----
if db is None:
    dot, status = "var(--neg)", "Memory offline"
else:
    dot, status = "var(--pos)", "Memory online"

st.markdown(
    '<div class="am-masthead">'
    '<div class="am-brand"><div class="am-mark"></div>'
    '<div class="am-word">AlphaMind</div>'
    f'<div class="am-sub">{BACKEND} &middot; {GEMINI_MODEL}</div></div>'
    f'<div class="am-status"><span class="am-dot" style="background:{dot}"></span>'
    f'<span class="am-status-label">{status}</span></div>'
    "</div>",
    unsafe_allow_html=True,
)

if db_error:
    # Rendered outside the cached function so it survives reruns.
    st.error(f"Firestore not initialized. {db_error}")

# ---- Market data tiles ----
if ticker:
    metrics, closes, quote_err = load_quote(ticker)
    if quote_err:
        st.markdown(
            f'<div class="am-empty">{html.escape(ticker)} &mdash; {html.escape(quote_err)}</div>',
            unsafe_allow_html=True,
        )
    elif metrics:
        price, prev = metrics["price"], metrics["prev"]
        if isinstance(prev, (int, float)) and prev:
            diff = price - prev
            pct = diff / prev * 100
            # Colorblind-unsafe pair: caret + explicit sign carry the direction,
            # color is only reinforcement.
            caret = "▲" if diff >= 0 else "▼"
            cls = "am-pos" if diff >= 0 else "am-neg"
            delta = (
                f'<div class="am-tile-d {cls}">{caret} {diff:+,.2f} ({pct:+.2f}%)</div>'
            )
        else:
            delta = '<div class="am-tile-d" style="color:var(--muted)">No prior close</div>'

        st.markdown(
            '<div class="am-tiles">'
            f'<div class="am-tile"><div class="am-tile-k">{html.escape(ticker)} Last</div>'
            f'<div class="am-tile-v">{fmt_num(price, "$")}</div>{delta}</div>'
            f'<div class="am-tile"><div class="am-tile-k">Prev Close</div>'
            f'<div class="am-tile-v">{fmt_num(prev, "$")}</div></div>'
            f'<div class="am-tile"><div class="am-tile-k">Trailing P/E</div>'
            f'<div class="am-tile-v">{fmt_num(metrics["pe"])}</div></div>'
            f'<div class="am-tile"><div class="am-tile-k">Market Cap</div>'
            f'<div class="am-tile-v">{fmt_mcap(metrics["mcap"])}</div></div>'
            "</div>",
            unsafe_allow_html=True,
        )
        spark = sparkline_svg(closes)
        if spark:
            st.markdown(
                '<div class="am-spark"><div class="am-spark-k">'
                "Daily close &middot; 3 months</div>" + spark + "</div>",
                unsafe_allow_html=True,
            )

def render_disclaimer():
    """Rendered in every exit path - it must never be dropped by an early stop."""
    st.markdown(
        '<div class="am-disclaimer">'
        "AlphaMind is a research and idea-stress-testing tool, not a licensed investment "
        "adviser. Nothing it produces is investment advice, and figures shown are delayed "
        "market data from Yahoo Finance that may be inaccurate or stale. Verify "
        "independently before acting."
        "</div>",
        unsafe_allow_html=True,
    )


# ---- Conversation ----
if not valid_user_id(user_id):
    st.markdown(
        '<div class="am-empty">Enter a valid user ID '
        "(letters, digits, dot, dash, underscore) to begin a session.</div>",
        unsafe_allow_html=True,
    )
    render_disclaimer()
    st.stop()

session_id = get_session_id(user_id)

# Read the input first so the empty state knows about a turn that is about to be
# rendered; st.chat_input stays pinned to the bottom regardless of call order.
prompt = st.chat_input("Pitch your trade")

st.markdown('<div class="am-section">Conversation</div>', unsafe_allow_html=True)

if not st.session_state.messages and not prompt:
    st.markdown(
        '<div class="am-empty">No messages yet. Pitch a trade to open the session.</div>',
        unsafe_allow_html=True,
    )

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        label = "You" if msg["role"] == "user" else "AlphaMind"
        cls = "am-role-user" if msg["role"] == "user" else "am-role-agent"
        st.markdown(f'<div class="am-role {cls}">{label}</div>', unsafe_allow_html=True)
        st.markdown(msg["content"])

if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown('<div class="am-role am-role-user">You</div>', unsafe_allow_html=True)
        st.markdown(prompt)

    # The ADK session owns conversation history, so only the new turn is sent.
    # The user_id prefix tells the agent which key to use for the memory tools.
    turn_text = f"[user_id: {user_id}]\n{prompt}"

    with st.chat_message("assistant"):
        st.markdown('<div class="am-role am-role-agent">AlphaMind</div>', unsafe_allow_html=True)
        with st.spinner("Cross-referencing thesis"):
            try:
                response_text = ask_agent(user_id, session_id, turn_text)
            except Exception as e:
                response_text = f"Agent error: {type(e).__name__}: {e}"
        st.markdown(response_text)
        st.session_state.messages.append({"role": "assistant", "content": response_text})
        # The turn may have written a new thesis; drop the cache and repaint the
        # sidebar so saved memory appears immediately rather than 20s later.
        load_thesis.clear()
        st.rerun()

render_disclaimer()
