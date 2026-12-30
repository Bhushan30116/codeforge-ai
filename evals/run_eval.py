"""Benchmark evaluation script for CodeForge AI.

Runs 15 diverse feature requirements end-to-end through the LangGraph pipeline
(auto-approving at the HITL pause), then prints pass rate, average retries,
average time, and a Markdown table ready for README.md.

Usage:
    python -m evals.run_eval
    python -m evals.run_eval --limit 5
"""

import argparse
import time
import uuid

from backend.graph import codeforge_graph

BENCHMARK_PROMPTS: list[tuple[str, str]] = [
    ("LRU Cache", "Build an LRU cache class with get(key) and put(key, value) in O(1) time, capacity eviction, and ValueError on non-positive capacity."),
    ("Token Bucket", "Implement a token bucket rate limiter class with capacity, refill_rate, and allow_request(tokens=1) returning bool."),
    ("Password Validator", "Create a password strength validator returning a score (0-100) and a list of missing rules (length >= 8, upper, lower, digit, special char)."),
    ("CSV Parser", "Write a lightweight CSV parser supporting quoted fields, escaped quotes, custom delimiters, and returning a list of dicts."),
    ("Interval Merger", "Implement a function merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]] that merges overlapping intervals."),
    ("MinStack", "Build a MinStack class supporting push(val), pop(), top(), and get_min() all in O(1) time, raising IndexError on empty stack."),
    ("Trie Prefix Tree", "Implement a Trie class with insert(word), search(word), and starts_with(prefix) methods."),
    ("JSON Flattener", "Write a function flatten_json(data: dict, sep: str = '.') -> dict that flattens nested dicts and lists into dot-separated keys."),
    ("Roman Numerals", "Implement int_to_roman(num: int) -> str and roman_to_int(s: str) -> int for values 1..3999 with ValueError on invalid input."),
    ("Balanced Brackets", "Write is_balanced(expr: str) -> bool checking (), [], {} nesting while ignoring non-bracket characters."),
    ("Run-Length Encoding", "Implement rle_encode(text: str) -> str and rle_decode(encoded: str) -> str for run-length compression."),
    ("Anagram Grouper", "Write group_anagrams(words: list[str]) -> list[list[str]] grouping anagrams case-insensitively."),
    ("Binary Search Variants", "Implement lower_bound(nums: list[int], target: int) -> int and upper_bound(nums: list[int], target: int) -> int."),
    ("URL Query Parser", "Write parse_query_string(url: str) -> dict[str, list[str]] that parses query parameters without using urllib."),
    ("Topological Sort", "Implement topo_sort(num_nodes: int, edges: list[tuple[int, int]]) -> list[int] using Kahn's algorithm, raising ValueError on cycles."),
]


def run_benchmark(limit: int | None = None) -> None:
    prompts = BENCHMARK_PROMPTS[:limit] if limit else BENCHMARK_PROMPTS
    results = []

    print(f"Running CodeForge AI benchmark on {len(prompts)} prompt(s)...\n")

    for name, requirement in prompts:
        thread_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}
        t0 = time.perf_counter()

        try:
            # Phase 1: Guardrail + Architect (pauses after architect)
            gen = codeforge_graph.invoke({"requirement": requirement}, config=config)
            if not gen.get("guardrail_passed"):
                elapsed = round(time.perf_counter() - t0, 2)
                results.append((name, False, 0, elapsed, "Guardrail blocked"))
                print(f"[FAIL] {name}: Guardrail blocked")
                continue

            # Phase 2: Auto-approve HITL -> Coder <-> Sandbox -> Documenter
            final = codeforge_graph.invoke(None, config=config)
            elapsed = round(time.perf_counter() - t0, 2)
            passed = bool(final.get("tests_passed", False))
            iters = int(final.get("iterations", 0))
            status = "PASS" if passed else "FAIL"
            results.append((name, passed, iters, elapsed, status))
            print(f"[{status}] {name} | attempts={iters}/3 | time={elapsed}s")
        except Exception as exc:
            elapsed = round(time.perf_counter() - t0, 2)
            results.append((name, False, 0, elapsed, f"Error: {exc}"))
            print(f"[ERROR] {name}: {exc}")

    total = len(results)
    passed_count = sum(1 for r in results if r[1])
    avg_retries = sum(r[2] for r in results) / total if total else 0.0
    avg_time = sum(r[3] for r in results) / total if total else 0.0

    print("\n=== Summary ===")
    print(f"Pass Rate:   {passed_count}/{total} ({(passed_count / total * 100):.1f}%)")
    print(f"Avg Retries: {avg_retries:.2f}")
    print(f"Avg Time:    {avg_time:.2f}s\n")

    print("### Benchmark Table (copy into README.md)\n")
    print("| Task | Result | Attempts | Time (s) |")
    print("| :--- | :---: | :---: | :---: |")
    for name, passed, iters, elapsed, note in results:
        badge = "✅ Pass" if passed else f"❌ {note}"
        print(f"| {name} | {badge} | {iters}/3 | {elapsed:.2f} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run CodeForge AI benchmark evaluation.")
    parser.add_argument("--limit", type=int, default=None, help="Run only the first N prompts.")
    args = parser.parse_args()
    run_benchmark(limit=args.limit)
