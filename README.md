# Daily Brew — Tech Intern Take-Home Assignment

This repository implements **Part B (Mandatory: Brew Buddy Cost & Quality Optimization)** and **Part C (Internal "Where Is My Order?" Support Tool)** for the fictional D2C coffee brand **Daily Brew**.

Both parts are built with **zero external Python dependencies** (Python 3.10+ standard library only) so you can clone and run everything in under 5 minutes.

---

## Quick Start (Under 5 Minutes)

### 1. Clone & Configure API Key (for Part B live run)
```bash
git clone https://github.com/urvisshhhh/gutbasket_urvish.git
cd gutbasket_urvish
cp .env.example .env
```
Edit `.env` and add one free-tier API key (e.g., `GEMINI_API_KEY` or `GROQ_API_KEY`) and set `LLM_PROVIDER=gemini` (or `groq`, `openai`, `anthropic`).

### 2. Run Part B — Brew Buddy Benchmark
```bash
cd part_b_brew_buddy

# Optional: inspect retrieval, routing, and cache behavior with 0 API calls
python evaluate.py --dry-run

# Run both baseline.py and optimized.py on all 15 questions and print the comparison table
python evaluate.py
```
*(Optional LLM-as-a-judge bonus: `python evaluate.py --judge`)*

### 3. Run Part C — Support "Where Is My Order?" Dashboard
```bash
cd part_c_support_tool
python server.py
```
Open **`http://127.0.0.1:8000`** in your browser.
- **CLI lookup mode** is also supported: `python server.py --search DB10231`
- **Regenerate CSVs / reset SQLite DB**: `python generate_data.py && python server.py --reset-db`

---

## Part B: Making "Brew Buddy" Cheaper and Better

### What Was Changed (and Why)
[`baseline.py`](part_b_brew_buddy/baseline.py) sends **all 18 KB files** in every system prompt to the primary model, even for simple FAQs, repeated questions, or live order-status checks that require a human handoff anyway.

[`optimized.py`](part_b_brew_buddy/optimized.py) stacks four lightweight techniques:
1. **BM25 Retrieval + Hinglish Synonym Expansion (`top_k=3`):** Indexes `kb/*.txt` in memory with stopword removal and common Hinglish-to-English coffee/order mappings (e.g., `kitne din chalega` → `days shelf life finish`, `kholne ke baad` → `opened`, `banate` → `prepare make`). Only the 3 most relevant KB entries are sent instead of all 18 (~80% smaller KB context). Off-topic queries with zero keyword overlap send no irrelevant KB text.
2. **Deterministic Order-Status Bypass (0 tokens):** Pure live-tracking queries (`"Where is my order DB10231?"`, `"My order hasn't arrived"`) cannot be answered from static KB files anyway. A guarded intent detector (`is_order_status_query` with exclusions for `refund`, `leaking`, `damaged`, `cancel`, `how long`) returns the exact support handoff template in `<1 ms` with **0 LLM tokens**.
3. **Model Routing (`FAST_MODEL` vs `STRONG_MODEL`):** Straightforward single-topic FAQs route to a fast, cheap model (e.g., `gemini-2.5-flash-lite` or `llama-3.1-8b-instant`), while medical safety questions (pregnancy/heart/medication), angry complaints, multi-part comparisons, and zero-hit queries route to the stronger model (`gemini-2.5-flash` / `llama-3.3-70b-versatile`).
4. **Normalized Question Cache:** Lowercases and strips punctuation before lookup so repeated or near-identical questions return immediately with **0 tokens**.

### Results: Baseline vs. Optimized (15 Questions)

Measured on all 15 questions in [`part_b_brew_buddy/eval/questions.txt`](part_b_brew_buddy/eval/questions.txt) using **Gemini** (`BASELINE_MODEL=gemini-3-flash-preview`, `STRONG_MODEL=gemini-3-flash-preview`, `FAST_MODEL=gemini-3.5-flash-lite`), verified manually against [`eval/expected.md`](part_b_brew_buddy/eval/expected.md):

| Version | Avg input tokens | Avg output tokens | Est. cost per 1,000 questions (₹) | Avg latency (s) | Good answers (out of 15) |
|---|---:|---:|---:|---:|---:|
| Baseline | 1251.7 | 363.5 | ₹147.61 | 2.76 | 15 / 15 |
| Mine | 213.7 | 126.7 | ₹32.1 | 1.22 | 15 / 15 |

**Impact Summary:**
- **82.9% fewer input tokens** (`1251.7` → `213.7`) via BM25 top-3 retrieval, deterministic order-status bypass, and caching.
- **78.3% lower cost per 1,000 questions** (`₹147.61` → `₹32.1`) via smaller prompts + routing simple FAQs to `gemini-3.5-flash-lite` + 0-token bypass/cache hits.
- **55.8% lower average latency** (`2.76s` → `1.22s`) while preserving **15 / 15** answer quality.

**Cost Formula Used in [`evaluate.py`](part_b_brew_buddy/evaluate.py):**
```text
cost_per_question_usd = (input_tokens * price_in_per_1M + output_tokens * price_out_per_1M) / 1_000_000
est_cost_per_1000_inr = avg(cost_per_question_usd) * 1000 * USD_TO_INR   # USD_TO_INR = 86.0
```
- `gemini-3-flash-preview`: `$0.50` / 1M input tokens, `$3.00` / 1M output tokens
- `gemini-3.5-flash-lite`: `$0.10` / 1M input tokens, `$0.40` / 1M output tokens
- Cached hits (`Q15`) and deterministic order-status handoffs (`Q09`, `Q10`): `0` tokens (`₹0`)

### Bonus: Supporting a Dubai Launch (AED, New Delivery SLAs, English/Arabic) Without Copy-Pasting
Instead of duplicating prompts, code, and all KB files for a second country:
1. **Split the KB into shared vs. market overlays:** Keep universal entries (`kb/shared/` — brewing ratios, storage temps, caffeine amounts, medical safety disclaimer) in one place, and store only country-specific facts (`kb/regions/in/` and `kb/regions/ae/` — AED pricing, 1–2 day Dubai courier SLAs, local offers, COD rules) separately.
2. **Use a lightweight `regions.json` config** keyed by `country` (`IN`, `AE`):
   ```json
   {
     "AE": {
       "currency": "AED",
       "languages": ["en", "ar"],
       "support_channel": "WhatsApp UAE Support",
       "kb_dirs": ["kb/shared", "kb/regions/ae"],
       "system_lang_instruction": "Reply in the customer's language (English or Arabic)."
     }
   }
   ```
3. **Pass `region` into retrieval & prompt formatting:** The retriever filters `kb/shared` + `kb/regions/{region}`, while for Arabic queries we either add an Arabic→English glossary to `tokenize()` or swap BM25 for multilingual embeddings (`text-embedding-004` / `bge-m3`), keeping one codebase for both markets.

---

## Part C: "Where Is My Order?" Support Tool

### What Was Built
- **Data (`part_c_support_tool/data/`):** [`generate_data.py`](part_c_support_tool/generate_data.py) preserves the exact 4 sample rows in `orders.csv` (`DB10231`–`DB10234`) and 2 sample rows in `tickets.csv` (`T501`–`T502`), growing `orders.csv` to **1,000 rows** and `tickets.csv` to **20 realistic tickets**.
- **SQLite + B-Tree Indexes ([`db.py`](part_c_support_tool/db.py)):** Loads CSVs into `support.db` with indexes on `order_id` (`PRIMARY KEY`), `awb` (`idx_orders_awb`), `(customer_phone, created_at DESC)` (`idx_orders_phone_date`), and `(customer_phone, status)` (`idx_tickets_phone_status`).
- **Web Dashboard & CLI ([`server.py`](part_c_support_tool/server.py) + [`index.html`](part_c_support_tool/static/index.html)):**
  1. **Search:** Look up by phone number, order ID, or AWB and display **all orders for that customer, newest first**, highlighting the matched order.
  2. **Suggested Reply:** Shows each open ticket alongside the customer's latest order and a status-aware editable reply (`packed` / `shipped` / `delivered` / `returned`), plus "Send & Mark Resolved".
  3. **Flags:** Highlights orders `shipped` more than 7 days ago and still not delivered, and customers with more than 1 open ticket.

### Scaling Question: If We Had 1 Lakh (100,000) Orders, Would Search Still Be Fast?
**Yes — because we used SQLite with targeted B-Tree indexes rather than scanning `orders.csv` on every request.**
- Scanning a 1,00,000-row CSV linearly is $O(N)$ per search and slows down noticeably under concurrent support agents.
- In [`db.py`](part_c_support_tool/db.py), we maintain three B-Tree indexes:
  1. `order_id` (`PRIMARY KEY`) → $O(\log N)$ exact order lookup.
  2. `idx_orders_awb (awb)` → $O(\log N)$ AWB lookup.
  3. Composite index `idx_orders_phone_date (customer_phone, created_at DESC)` → $O(\log N)$ lookup of a customer's phone **and** returns their orders already sorted newest-first without a full sort step.
- *(Note: Exact prefix/equality lookups use these indexes directly; if we needed arbitrary `%substring%` search across 1 lakh rows, we would add SQLite FTS5 or restrict partial matches to prefix queries `LIKE 'DB102%'`.)*

---

## What I Would Do Next With Another Week
1. **Connect Brew Buddy directly to Part C's order API:** Instead of handing off every `"Where is my order?"` message, verify phone + OTP / order ID and let Brew Buddy return real-time courier/AWB status automatically for non-delayed orders, escalating only `>7d` delays or damaged-item claims.
2. **Semantic + Hybrid Cache & Retrieval:** Upgrade exact-normalized caching to a lightweight embedding similarity cache (so `"how do I brew cold brew?"` hits the same cache entry as `"how to make cold brew at home"`) and expand the eval set from 15 to 100+ anonymized production tickets.
3. **Support Tool Polish:** Add courier webhook status sync, bulk SLA breach export, and persistent audit logging when support agents edit and send replies.
