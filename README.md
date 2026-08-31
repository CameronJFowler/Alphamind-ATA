# Alphamind-ATA

My submission for the Google run hackathon of All things Agentic, the concept is an collaborative chat bot which force you to defend your trading thesis against the analysed data rather then an Ai "yes man"

Built on **Google ADK** with **Gemini 3.5 Flash**, **Firestore** for persistent memory, and
**Streamlit** for the terminal UI.

## What it does

You pitch a trade. AlphaMind pulls live market data, recalls the thesis and risk tolerance
you saved previously, and argues with the pitch where it conflicts with them.

**Agent tools**
| Tool | Purpose |
|---|---|
| `save_investment_thesis` | Persists thesis + risk profile to Firestore |
| `get_investment_thesis` | Recalls them to check strategy alignment |
| `get_stock_info` | Live price and trailing P/E |
| `analyze_sec_filings` | Real Item 1A Risk Factors from the latest SEC 10-K (live from EDGAR) |

Memory survives restarts, so the agent holds you to a position you took days ago.

## Architecture

```
Streamlit UI  ->  ADK InMemoryRunner (per-user session)  ->  Gemini 3.5 Flash
                            |                                      |
                     session history                          tool calls
                                                                   |
                                              Firestore  +  SEC EDGAR and Yahoo Finance
```

The ADK session owns conversation history — the app sends only the new turn, so the prompt
does not grow quadratically with turn count.

## Running locally

```bash
pip install -r requirements.txt
cp alphamind.env.example alphamind.env   # then add your key
streamlit run main.py
```

Requires a Gemini API key and, for persistent memory, Google Cloud credentials with
Firestore access. Without credentials the app runs and reports "Memory offline" — the chat
still works, only the memory tools are disabled.

### Google Cloud setup

```bash
gcloud services enable generativelanguage.googleapis.com --project=<your-project>
```

If the key is restricted, its API targets must include `generativelanguage.googleapis.com`
or requests fail with `API_KEY_SERVICE_BLOCKED`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Gemini API key (`GOOGLE_API_KEY` also works) |
| `GOOGLE_CLOUD_PROJECT` | `alpha-mind-506914` | Firestore project |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Override to e.g. `gemini-3.7-flash` |
| `GOOGLE_GENAI_USE_VERTEXAI` | unset | `TRUE` routes via Vertex AI (ADC / service account, no API key) |
| `SEC_USER_AGENT` | placeholder | Your `Name email@domain` — SEC returns 403 without it |

## Deploying

```bash
docker build -t alphamind .
```

Set `GEMINI_API_KEY` and `GOOGLE_CLOUD_PROJECT` as runtime environment variables —
`.dockerignore` deliberately keeps `*.env` out of the image, so secrets are never baked
into a layer.

## Design notes

The UI is a deliberately plain financial terminal: no emoji, no gradients, IBM Plex Mono
for every numeral, hairline borders.

Price deltas never rely on colour alone. Green/red fails colourblind separation
(protan dE 4.6, deutan dE 4.1, against a >=8 target), so every delta also carries a caret
and an explicit sign, and the connection indicator always pairs its dot with a word.

Engineering detail is in [REVIEW.md](REVIEW.md).

## Disclaimer

Not investment advice and not a licensed adviser. Market data is delayed and may be
inaccurate. Verify independently before acting.
