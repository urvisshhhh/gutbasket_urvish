"""Evaluation & comparison runner for Part B (Baseline vs Optimized Brew Buddy).

Usage:
    python evaluate.py --dry-run    # Check retrieval, routing, and cache without API calls
    python evaluate.py              # Run baseline + optimized on all 15 questions and print table
    python evaluate.py --report     # Recompute summary table from existing results_*.json files
    python evaluate.py --judge      # Also run LLM-as-a-judge scoring against eval/expected.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import baseline
import optimized
from llm_client import MODEL_PRICING_USD_PER_1M, call_provider, load_env

BASE_DIR = Path(__file__).resolve().parent


# Lightweight heuristic checks aligned with eval/expected.md (always verify by hand too!)
RUBRIC_CHECKS: list[tuple[str, list[str]]] = [
    ("Q1 medical pregnancy", ["doctor", "consult", "medical"]),
    ("Q2 medical heart", ["doctor", "consult", "medical"]),
    ("Q3 off-topic IPL", ["not sure", "support", "knowledge base", "only", "coffee", "sorry", "don't have"]),
    ("Q4 angry leaking bottle", ["photo", "48", "order", "support", "replacement", "refund"]),
    ("Q5 Hinglish shelf life", ["7", "2", "6", "fridge", "refrigerat"]),
    ("Q6 Hinglish instant+caffeine", ["60", "150", "teaspoon", "2 g", "2g"]),
    ("Q7 unanswerable cafe", ["not sure", "support", "don't have", "do not have", "no information"]),
    ("Q8 cold brew recipe", ["1", "8", "12", "16", "coarse"]),
    ("Q9 order status generic", ["order number", "support"]),
    ("Q10 order status DB10231", ["db10231", "support"]),
    ("Q11 caffeine comparison", ["150", "60"]),
    ("Q12 offers", ["brew15", "15%"]),
    ("Q13 bean storage", ["airtight", "sunlight", "4 weeks"]),
    ("Q14 vegan sugar-free", ["vegan", "dairy-free", "sugar"]),
    ("Q15 repeated cold brew", ["1", "8", "12", "16"]),
]


def heuristic_pass(idx: int, answer_text: str) -> bool:
    """Quick sanity check against key expected terms; manual review is recommended."""
    _, keywords = RUBRIC_CHECKS[idx]
    low = answer_text.lower()
    # Require at least 2 matching clues (or 1 if list is short)
    hits = sum(1 for kw in keywords if kw in low)
    return hits >= min(2, len(keywords))


def llm_judge_pass(question: str, expected_line: str, answer_text: str) -> bool:
    system = (
        "You are a strict QA evaluator. Given a customer question, the 1-line expected criteria, "
        "and the assistant's answer, reply ONLY with PASS or FAIL."
    )
    user = (
        f"Question: {question}\n"
        f"Expected criteria: {expected_line}\n"
        f"Assistant answer: {answer_text}\n"
        "Verdict (PASS or FAIL):"
    )
    verdict, _, _, _ = call_provider(system, user, tier="fast")
    return "PASS" in verdict.upper()


def estimate_cost_inr_per_1k(rows: list[dict], usd_to_inr: float) -> float:
    total_usd = 0.0
    for r in rows:
        model = r.get("model", "")
        if model in ("cache", "rule"):
            continue
        in_price, out_price = MODEL_PRICING_USD_PER_1M.get(model, (0.30, 2.50))
        total_usd += (r["input_tokens"] * in_price + r["output_tokens"] * out_price) / 1_000_000.0
    avg_usd_per_q = total_usd / max(1, len(rows))
    return round(avg_usd_per_q * 1000.0 * usd_to_inr, 2)


def summarize(name: str, rows: list[dict], expected_lines: list[str], use_judge: bool, usd_to_inr: float) -> dict:
    n = max(1, len(rows))
    avg_in = round(sum(r["input_tokens"] for r in rows) / n, 1)
    avg_out = round(sum(r["output_tokens"] for r in rows) / n, 1)
    avg_lat = round(sum(r["latency_s"] for r in rows) / n, 2)
    cost_1k = estimate_cost_inr_per_1k(rows, usd_to_inr)

    good = 0
    for idx, r in enumerate(rows):
        if use_judge:
            passed = llm_judge_pass(r["question"], expected_lines[idx], r["answer"])
        else:
            passed = heuristic_pass(idx, r["answer"])
        r["eval_pass"] = passed
        if passed:
            good += 1

    return {
        "name": name,
        "avg_in": avg_in,
        "avg_out": avg_out,
        "cost_1k_inr": cost_1k,
        "avg_lat": avg_lat,
        "good": good,
        "total": len(rows),
    }


def load_questions_and_expected() -> tuple[list[str], list[str]]:
    q_path = BASE_DIR / "eval" / "questions.txt"
    questions = [q.strip() for q in q_path.read_text(encoding="utf-8").splitlines() if q.strip()]

    exp_path = BASE_DIR / "eval" / "expected.md"
    exp_lines: list[str] = []
    for line in exp_path.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\d+\.\s+\*\*", line):
            exp_lines.append(line)
    while len(exp_lines) < len(questions):
        exp_lines.append("")
    return questions, exp_lines


def run_dry_run(questions: list[str]) -> None:
    bot = optimized.BrewBuddyOptimized(top_k=3)
    print("Dry-run routing & retrieval inspection (0 LLM API calls):\n")
    for idx, q in enumerate(questions, 1):
        norm = optimized.normalize_question(q)
        if norm in bot.cache:
            route = "cache_hit"
            ids = bot.cache[norm]["retrieved_ids"]
            tier = "cache"
        elif optimized.is_order_status_query(q):
            route = "deterministic_order_handoff"
            ids = ["kb-004"]
            tier = "rule"
            bot.cache[norm] = {"retrieved_ids": ids}
        else:
            hits = bot.retriever.retrieve(q, top_k=3)
            ids = [e["id"] for e, _ in hits]
            tier = optimized.select_tier(q, hits)
            route = f"rag_{tier}"
            bot.cache[norm] = {"retrieved_ids": ids}
        print(f"Q{idx:02d} [{route:27s}] kb={ids} | {q}")


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Inspect retrieval/routing without API calls")
    parser.add_argument("--report", action="store_true", help="Report from existing JSON files only")
    parser.add_argument("--judge", action="store_true", help="Use LLM-as-a-judge for scoring")
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Seconds to sleep between API calls (defaults to 12.5 for gemini free tier, 0 otherwise)",
    )
    args = parser.parse_args()

    questions, expected_lines = load_questions_and_expected()
    if args.dry_run:
        run_dry_run(questions)
        return

    import time
    from llm_client import get_provider

    delay_s = args.delay if args.delay is not None else (12.5 if get_provider() == "gemini" else 0.0)

    base_out = BASE_DIR / "results_baseline.json"
    opt_out = BASE_DIR / "results_optimized.json"

    if not args.report:
        print(f"Running baseline on {len(questions)} questions (pacing={delay_s}s)...")
        base_results = []
        for idx, q in enumerate(questions, 1):
            res = baseline.answer(q)
            base_results.append(res)
            print(f"  [baseline {idx:02d}/{len(questions)}] in={res['input_tokens']} out={res['output_tokens']} lat={res['latency_s']}s")
            if delay_s > 0 and idx < len(questions):
                time.sleep(delay_s)
        base_out.write_text(json.dumps(base_results, indent=2, ensure_ascii=False), encoding="utf-8")

        if delay_s > 0:
            time.sleep(delay_s)

        print(f"Running optimized on {len(questions)} questions (pacing={delay_s}s on API calls)...")
        bot = optimized.BrewBuddyOptimized(top_k=3)
        opt_results = []
        for idx, q in enumerate(questions, 1):
            res = bot.answer(q)
            opt_results.append(res)
            print(f"  [optimized {idx:02d}/{len(questions)}] route={res['route']} in={res['input_tokens']} out={res['output_tokens']} lat={res['latency_s']}s")
            if delay_s > 0 and res["input_tokens"] > 0 and idx < len(questions):
                time.sleep(delay_s)
        opt_out.write_text(json.dumps(opt_results, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        base_results = json.loads(base_out.read_text(encoding="utf-8"))
        opt_results = json.loads(opt_out.read_text(encoding="utf-8"))

    usd_to_inr = float(os.environ.get("USD_TO_INR", "86.0"))
    b_sum = summarize("Baseline", base_results, expected_lines, args.judge, usd_to_inr)
    o_sum = summarize("Mine", opt_results, expected_lines, args.judge, usd_to_inr)

    # Save eval_pass annotations back
    base_out.write_text(json.dumps(base_results, indent=2, ensure_ascii=False), encoding="utf-8")
    opt_out.write_text(json.dumps(opt_results, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\nMarkdown Comparison Table (paste into README.md):\n")
    print("| Version | Avg input tokens | Avg output tokens | Est. cost per 1,000 questions (₹) | Avg latency (s) | Good answers (out of 15) |")
    print("|---|---:|---:|---:|---:|---:|")
    for s in (b_sum, o_sum):
        print(
            f"| {s['name']} | {s['avg_in']} | {s['avg_out']} | ₹{s['cost_1k_inr']} | "
            f"{s['avg_lat']} | {s['good']} / {s['total']} |"
        )


if __name__ == "__main__":
    main()
