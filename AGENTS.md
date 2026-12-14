# AGENTS.md — AI Coding Instructions for Daily Brew Take-Home

## Project Overview
This repository implements two parts for the **Daily Brew** (fictional D2C coffee brand) take-home assignment:
1. **`part_b_brew_buddy/` (Part B — Mandatory):** Cost-and-latency optimization of the "Brew Buddy" AI customer assistant, benchmarked against the provided `baseline.py` on 15 evaluation questions.
2. **`part_c_support_tool/` (Part C — Selected Option):** Internal "Where is my order?" support dashboard backed by SQLite, built on 1,000 realistic orders (`orders.csv`) and open/closed support tickets (`tickets.csv`).

## Repository Structure
- `.env.example` — Template for LLM provider (`gemini`, `groq`, `openai`, `anthropic`) and model names. Never commit `.env`.
- `part_b_brew_buddy/kb/` — 18 knowledge base entries (`kb-001.txt` to `kb-018.txt`); `kb-001`..`kb-005` are exact starter entries.
- `part_b_brew_buddy/baseline.py` — Starter naive baseline (sends full KB every prompt). Do not delete or break its interface.
- `part_b_brew_buddy/optimized.py` — Optimized pipeline (cache + deterministic order handoff + BM25 retrieval + model routing).
- `part_b_brew_buddy/evaluate.py` — Runs baseline vs. optimized, calculates token/cost/latency metrics, supports `--dry-run` and `--judge`.
- `part_c_support_tool/generate_data.py` — Expands the 4 starter orders and 2 starter tickets to 1,000 orders and 20 tickets.
- `part_c_support_tool/db.py` — SQLite schema, B-Tree indexes, search, suggested reply templates, and flag detection.
- `part_c_support_tool/server.py` + `static/index.html` — Zero-dependency local web dashboard and `--search` CLI.

## Conventions & Constraints
- **Zero external pip dependencies:** Keep both Part B and Part C runnable with Python 3.10+ standard library only so anyone can run the repo in under 5 minutes.
- **No fabricated numbers:** Never hardcode or invent LLM token counts, latencies, or accuracy scores. All numbers in `README.md` must come from running `evaluate.py` against a real provider API.
- **Preserve starter data:** Keep `kb-001`..`kb-005` in `part_b_brew_buddy/kb/` and the first 4 rows of `orders.csv` / first 2 rows of `tickets.csv` exact.
- **Safety rules in Brew Buddy:** Never give medical advice (pregnancy, heart conditions, medication -> advise consulting a doctor). Never fabricate live order tracking or unsupported store/product facts.
- **Windows compatibility:** Reconfigure stdout to UTF-8 or use ASCII-safe fallbacks in CLI output when printing `₹` on Windows `cp1252` terminals.

## How to Run
- Part B dry-run (no API key): `python part_b_brew_buddy/evaluate.py --dry-run`
- Part B live benchmark: copy `.env.example` to `.env`, add API key, run `python part_b_brew_buddy/evaluate.py`
- Part C dashboard: `python part_c_support_tool/server.py` -> open `http://127.0.0.1:8000`
