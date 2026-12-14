"""Optimized Brew Buddy pipeline combining:
1. Normalized response caching (0 tokens on repeat/near-identical queries)
2. Deterministic order-status bypass (0 tokens for live tracking handoffs)
3. BM25 retrieval with Hinglish/domain synonym expansion (top 3 KB entries instead of full KB)
4. Model routing (fast/cheap model for simple FAQs, strong model for medical/angry/multi-part queries)
"""

from __future__ import annotations

import glob
import json
import math
import re
import time
from collections import Counter
from pathlib import Path

from llm_client import call_provider

BASE_DIR = Path(__file__).resolve().parent

SYSTEM_PROMPT_TEMPLATE = """You are Brew Buddy, the friendly assistant for Daily Brew coffee.
Answer ONLY using the retrieved knowledge base entries below. Keep answers concise (2-4 sentences).
If the answer is not in the entries below, say you are not sure and offer to connect the customer to the support team.
Never give medical advice.

RETRIEVED KNOWLEDGE BASE:
{kb}
"""

HINGLISH_AND_SYNONYM_MAP = {
    "kitne": ["how", "many", "days", "long"],
    "din": ["days", "shelf", "life", "finish"],
    "chalega": ["last", "finish", "within", "days"],
    "kholne": ["opened", "opening"],
    "baad": ["after", "once", "opened"],
    "kaise": ["how", "prepare", "make"],
    "banate": ["prepare", "make", "mix", "dissolve"],
    "hain": [],
    "aur": ["and"],
    "ek": ["one"],
    "me": ["in"],
    "kitna": ["how", "much"],
    "hota": ["has", "contains"],
    "kahan": ["where"],
    "mera": ["my"],
    "discount": ["promo", "code", "offer", "brew15"],
    "coupon": ["promo", "code", "offer", "brew15"],
    "code": ["promo", "code", "brew15"],
    "offer": ["promo", "code", "offers", "discount"],
    "leaked": ["damaged", "leaking", "replacement", "refund"],
    "leaking": ["damaged", "leaking", "replacement", "refund"],
    "broken": ["damaged", "leaking", "replacement", "refund"],
    "pregnant": ["pregnancy", "doctor", "medical"],
    "pregnancy": ["pregnancy", "doctor", "health", "safety"],
    "heart": ["heart", "conditions", "medication", "doctor"],
    "medication": ["medication", "doctor", "health", "safety"],
    "bp": ["heart", "conditions", "medication", "doctor"],
    "vegan": ["vegan", "dairy", "sugar"],
    "sugar": ["sugar", "vegan", "dairy"],
    "store": ["beans", "refrigerated", "airtight", "storage"],
    "cafe": ["store", "cafe", "physical"],
}

ORDER_STATUS_PATTERNS = [
    r"\bwhere is my order\b",
    r"\border hasn'?t arrived\b",
    r"\border not arrived\b",
    r"\border status\b",
    r"\btrack(?:ing)? (?:my )?order\b",
    r"\bwhere is (?:order )?db\d+\b",
]

ORDER_EXCLUSIONS = {"cancel", "refund", "leaking", "leaked", "damaged", "broken", "how long", "take"}


def load_kb_entries() -> list[dict[str, str]]:
    """Parse kb/*.txt files into structured entries."""
    entries: list[dict[str, str]] = []
    for path in sorted(glob.glob(str(BASE_DIR / "kb" / "*"))):
        raw = Path(path).read_text(encoding="utf-8").strip()
        entry_id = Path(path).stem
        topic = "general"
        text = raw
        id_match = re.search(r"id:\s*(\S+)", raw)
        topic_match = re.search(r"topic:\s*(\S+)", raw)
        text_match = re.search(r"text:\s*(.+)", raw, flags=re.DOTALL)
        if id_match:
            entry_id = id_match.group(1).strip()
        if topic_match:
            topic = topic_match.group(1).strip()
        if text_match:
            text = " ".join(text_match.group(1).split())
        entries.append({"id": entry_id, "topic": topic, "text": text, "raw": raw})
    return entries


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "for",
    "from", "have", "how", "i", "in", "is", "it", "my", "of", "on", "or",
    "that", "the", "this", "to", "what", "who", "will", "with", "you", "your",
}


def tokenize(text: str, expand_synonyms: bool = False) -> list[str]:
    tokens = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]
    if not expand_synonyms:
        return tokens
    expanded = list(tokens)
    for tok in tokens:
        if tok in HINGLISH_AND_SYNONYM_MAP:
            expanded.extend(HINGLISH_AND_SYNONYM_MAP[tok])
    return expanded


class BM25Retriever:
    """Zero-dependency BM25 retriever over small KB files."""

    def __init__(self, entries: list[dict[str, str]], k1: float = 1.5, b: float = 0.75):
        self.entries = entries
        self.k1 = k1
        self.b = b
        self.docs = [tokenize(f"{e['topic']} {e['text']}", expand_synonyms=False) for e in entries]
        self.N = len(self.docs)
        self.avgdl = sum(len(d) for d in self.docs) / max(1, self.N)
        self.doc_freqs: Counter[str] = Counter()
        self.term_freqs: list[Counter[str]] = []
        for doc in self.docs:
            tf = Counter(doc)
            self.term_freqs.append(tf)
            for term in tf:
                self.doc_freqs[term] += 1

    def retrieve(self, query: str, top_k: int = 3) -> list[tuple[dict[str, str], float]]:
        q_tokens = tokenize(query, expand_synonyms=True)
        scores: list[tuple[int, float]] = []
        for idx, tf in enumerate(self.term_freqs):
            dl = len(self.docs[idx])
            score = 0.0
            for term in q_tokens:
                if term not in tf:
                    continue
                df = self.doc_freqs[term]
                idf = math.log((self.N - df + 0.5) / (df + 0.5) + 1.0)
                freq = tf[term]
                denom = freq + self.k1 * (1.0 - self.b + self.b * dl / self.avgdl)
                score += idf * (freq * (self.k1 + 1.0)) / denom
            if score > 0.0:
                scores.append((idx, score))
        scores.sort(key=lambda x: x[1], reverse=True)
        return [(self.entries[idx], round(sc, 3)) for idx, sc in scores[:top_k]]


def normalize_question(question: str) -> str:
    """Normalize whitespace and punctuation for exact/near-identical caching."""
    cleaned = re.sub(r"[^\w\s]", "", question.lower())
    return " ".join(cleaned.split())


def is_order_status_query(question: str) -> bool:
    """Detect pure live order-tracking queries that can skip the LLM safely."""
    q = question.lower()
    if any(word in q for word in ORDER_EXCLUSIONS):
        return False
    return any(re.search(pat, q) for pat in ORDER_STATUS_PATTERNS)


def order_status_reply(question: str) -> str:
    match = re.search(r"\b(DB\d{4,})\b", question, flags=re.IGNORECASE)
    if match:
        order_id = match.group(1).upper()
        return (
            f"I don't have live tracking access here, so I'm handing your request for order "
            f"{order_id} over to our support team right away. They'll check the latest courier "
            f"status and update you shortly."
        )
    return (
        "I don't have live order tracking access here. Could you please share your order number "
        "(for example, DB10231)? I'll hand this right over to our support team so they can check "
        "your shipment status for you."
    )


def select_tier(question: str, retrieved: list[tuple[dict[str, str], float]]) -> str:
    """Route sensitive, angry, or multi-part queries to the strong model; simple FAQs to fast."""
    q = question.lower()
    is_angry = any(w in q for w in ["ridiculous", "worst", "nobody", "scam", "useless"]) or "!" in question
    is_medical = any(w in q for w in ["pregnant", "pregnancy", "heart", "medication", "doctor", "blood pressure"])
    is_multipart = (" and " in q or "compared to" in q or " vs " in q) and len(q.split()) > 10

    if is_angry or is_medical or is_multipart:
        return "strong"
    return "fast"


class BrewBuddyOptimized:
    def __init__(self, top_k: int = 3):
        self.entries = load_kb_entries()
        self.retriever = BM25Retriever(self.entries)
        self.top_k = top_k
        self.cache: dict[str, dict] = {}

    def answer(self, question: str) -> dict:
        start = time.time()
        norm_q = normalize_question(question)

        # 1. Cache lookup
        if norm_q in self.cache:
            cached = self.cache[norm_q]
            return {
                "question": question,
                "answer": cached["answer"],
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_s": round(time.time() - start, 4),
                "route": "cache_hit",
                "model": "cache",
                "retrieved_ids": cached["retrieved_ids"],
            }

        # 2. Deterministic order-status bypass
        if is_order_status_query(question):
            reply = order_status_reply(question)
            result = {
                "question": question,
                "answer": reply,
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_s": round(time.time() - start, 4),
                "route": "deterministic_order_handoff",
                "model": "rule",
                "retrieved_ids": ["kb-004"],
            }
            self.cache[norm_q] = {"answer": reply, "retrieved_ids": ["kb-004"]}
            return result

        # 3. BM25 Retrieval (top-k instead of full KB)
        retrieved = self.retriever.retrieve(question, top_k=self.top_k)
        retrieved_ids = [entry["id"] for entry, _ in retrieved]
        if retrieved:
            kb_context = "\n".join(entry["raw"] for entry, _ in retrieved)
        else:
            kb_context = "(No matching knowledge base entries found.)"

        # 4. Model routing (fast vs strong)
        tier = select_tier(question, retrieved)
        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(kb=kb_context)
        text, tok_in, tok_out, model_used = call_provider(system_prompt, question, tier=tier)

        result = {
            "question": question,
            "answer": text,
            "input_tokens": tok_in,
            "output_tokens": tok_out,
            "latency_s": round(time.time() - start, 2),
            "route": f"rag_{tier}",
            "model": model_used,
            "retrieved_ids": retrieved_ids,
        }
        self.cache[norm_q] = {"answer": text, "retrieved_ids": retrieved_ids}
        return result


if __name__ == "__main__":
    questions_path = BASE_DIR / "eval" / "questions.txt"
    questions = [
        q.strip()
        for q in open(questions_path, encoding="utf-8")
        if q.strip()
    ]
    bot = BrewBuddyOptimized(top_k=3)
    results = [bot.answer(q) for q in questions]
    out_path = BASE_DIR / "results_optimized.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print("done:", len(results), "questions ->", out_path)
