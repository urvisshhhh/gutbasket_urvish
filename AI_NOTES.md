# AI_NOTES.md — Mistakes Caught & Independent Design Decisions

> **Note before submission:** Review each item below and make sure you can explain it clearly in your 5-minute video walkthrough and 60-minute live round. Add any additional bugs you catch during your live API run!

## 3 Places Where the AI Got Something Wrong or Sub-Optimal (and How It Was Caught & Fixed)

### 1. Naive English BM25 Retrieval Missed Hinglish Questions & Matched Stopwords on Off-Topic Queries
- **What went wrong:** In the first version of `part_b_brew_buddy/optimized.py`, BM25 tokenized raw English words without stopword removal or Hinglish synonym expansion. During `evaluate.py --dry-run`:
  - Q03 (`"Who won the IPL?"`) matched `kb-004`, `kb-002`, and `kb-003` solely because of the stopword `"the"`.
  - Q05 (`"cold brew kitne din chalega kholne ke baad?"`) and Q06 (`"instant coffee kaise banate hain..."`) relied only on `"cold"` / `"brew"` / `"instant"` / `"coffee"` and missed `"storage"` / `"opened"` / `"7 days"` clues.
- **How it was caught and fixed:** Inspected every question's retrieved KB IDs via `python evaluate.py --dry-run`. Added a `STOPWORDS` filter and `HINGLISH_AND_SYNONYM_MAP` expansion in `tokenize()` inside [`optimized.py`](part_b_brew_buddy/optimized.py). After the fix, Q03 cleanly returned `kb=[]` and Q05/Q06 ranked `kb-001` and `kb-005`/`kb-006` at `#1`.

### 2. Deterministic Order-Status Bypass Risked Swallowing Damaged-Bottle / Refund Complaints
- **What went wrong:** An overly broad regex like `order` or `not arrived` for skipping the LLM (`is_order_status_query`) would also intercept angry complaints such as Q04 (`"My cold brew bottle arrived leaking in the box..."`) or cancellation/refund requests, replying with a generic "share your order number to check tracking" instead of the 48-hour photo replacement/refund policy (`kb-016`).
- **How it was caught and fixed:** Tested Q04 and general shipping-policy questions against `is_order_status_query()` and added an explicit `ORDER_EXCLUSIONS` guard (`cancel`, `refund`, `leaking`, `leaked`, `damaged`, `broken`, `how long`, `take`) so only pure live-tracking requests bypass the LLM.

### 3. Windows Console `cp1252` `UnicodeEncodeError` on `₹` Symbol
- **What went wrong:** Printing the Indian Rupee symbol (`₹`) in CLI output (`server.py --search` and `evaluate.py`) raised `UnicodeEncodeError: 'charmap' codec can't encode character '\u20b9'` on Windows PowerShell's default `cp1252` encoding.
- **How it was caught and fixed:** Caught immediately when running `python server.py --search DB10231` on Windows. Fixed by switching CLI terminal output in [`server.py`](part_c_support_tool/server.py) to `Rs.` and adding `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` in [`evaluate.py`](part_b_brew_buddy/evaluate.py).

---

## 1 Decision Made Against the AI's Suggestion (and Why)

- **Decision:** Used **zero-dependency Python stdlib (`urllib.request`, `sqlite3`, `http.server`, and pure-Python BM25)** instead of installing `langchain`, `chromadb` / `sentence-transformers`, and `fastapi` + `uvicorn`.
- **Why:**
  1. Our knowledge base has 18 short entries (~3 KB total). Spinning up an embedding model or vector database adds hundreds of MB of dependencies, cold-start latency, and extra cost/complexity for virtually zero retrieval gain over BM25 + domain synonyms.
  2. Zero third-party dependencies guarantees any reviewer can clone the repo and run both Part B and Part C in under 60 seconds with only Python 3 installed—directly matching the assignment goal (*"how to run it in under 5 minutes"* and *"A small thing done well beats a big thing half done"*).
