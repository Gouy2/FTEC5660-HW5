#!/usr/bin/env python3
"""FTEC5660 HW5 starter: a self-improving analyst for an equity research desk.

How this file works
-------------------
Step 1. You run:  python3 hw5.py --desk public_desk
Step 2. The provided code loads the desk's three files:
          learn.json  last quarter's questions WITH the desk's answers
          check.json  more answered questions, to test a new version
          test.json   new questions (used only at the end, to score you)
Step 3. improve() (YOUR CODE) starts from INITIAL_INSTRUCTIONS, finds the
        analyst's mistakes on learn.json, asks an LLM to rewrite the
        instructions, keeps a new version only if it is better, and repeats.
Step 4. The provided code answers test.json with your best instructions,
        writes best_instructions.txt, history.csv and results.csv, and
        prints your score.

You write the part marked ### YOUR CODE HERE. You may also change
INITIAL_INSTRUCTIONS and answer(). Everything below the line
"Everything below is provided" is ready to use: read it to see what the
helpers do.

Grading: we run YOUR improve() on a DIFFERENT desk whose house style is not
the same as this desk's. Rules you copy from this desk's answers will not
help there: only a loop that really learns will.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import math
import operator
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODEL_NAME = "deepseek-v4-flash"
MAX_ROUNDS = 5      # improve() may rewrite the instructions at most this often
MAX_CALLS = 1500    # model calls improve() may make (about US$0.40)
WORKERS = 16        # questions answered at the same time

# The analyst's first instructions. You may change them, but remember: we
# grade on another desk, so do not write this desk's house style here.
INITIAL_INSTRUCTIONS = (
    "You are an analyst at an equity research desk. You answer questions "
    "about a company's annual report using the table and the text. "
    "Carefully match the exact row label and year columns (tables often list "
    "the newest year on the left). Numbers in parentheses such as (1,244) "
    "are negative (-1244). Follow any desk-specific calculation rules below "
    "precisely, and never round intermediate or final values."
)

# The reply format is added after the instructions on every call.
ANSWER_FORMAT = """
Reply with a single JSON object only (no markdown fences, no extra text):
{"values": "<exact numbers from the table with their years, converting (x) to -x>", "formula": "<pure Python math expression using only numbers, + - * / ** ( ) abs(), no variables, no round()>", "answer": <numeric result>}
Give amounts in the exact units of the table (no $ or commas) and percentages as a
number (12.5 means 12.5%). Never call round() inside formula and do not round to fewer than 4 decimals."""


def _parse_answer_json(text: str) -> dict:
    """Parse JSON from model reply, with fallbacks for minor formatting slips."""
    parsed = parse_json(text)
    if parsed:
        return parsed
    raw = str(text or "")
    # Try every balanced-looking {...} candidate from last to first
    for m in reversed(list(re.finditer(r"\{[^{}]*\}", raw, re.S))):
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    # Last-resort regex extraction of formula / answer fields
    out: dict[str, Any] = {}
    fm = re.search(r'"formula"\s*:\s*"([^"]+)"', raw)
    if fm:
        out["formula"] = fm.group(1)
    am = re.search(r'"answer"\s*:\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)', raw)
    if am:
        out["answer"] = float(am.group(1))
    return out


def _eval_formula(formula: Any) -> float | None:
    """Clean and evaluate a numeric formula with the provided calc()."""
    if not isinstance(formula, str):
        return None
    expr = formula.strip()
    if not expr:
        return None
    # If model wrote "expr = result", evaluate the left-hand expression
    if "=" in expr:
        expr = expr.split("=", 1)[0].strip()
    expr = (expr.replace("×", "*").replace("÷", "/")
                .replace("−", "-").replace("–", "-")
                .replace("$", "").replace("%", "")
                .replace("^", "**"))
    # Strip trailing/inline comments or spaces cleanly
    val = calc(expr)
    if val is not None and math.isfinite(val):
        return val
    return None


def answer(llm: Any, instructions: str, item: dict) -> float | None:
    """Answer ONE question using PAL: extract values, write a formula, evaluate with calc().

    ``item`` has "id", "report" (the table and the text) and "question".
    Makes a single LLM call per question so improve() retains full call budget.
    """
    reply = ask(llm, instructions + "\n" + ANSWER_FORMAT,
                item["report"] + "\n\nQUESTION: " + item["question"])
    data = _parse_answer_json(reply)
    result = _eval_formula(data.get("formula"))
    if result is not None:
        return result
    fallback = to_float(data.get("answer"))
    if fallback is not None and math.isfinite(fallback):
        return fallback
    return None


OPTIMIZER_SYSTEM = """You are an expert prompt engineer and financial research analyst optimizer.
Your job is to infer a research desk's unwritten HOUSE STYLE from its past answered questions and write clear, general analyst instructions that match that house style.

CRITICAL RULES:
1. Write GENERAL rules by question kind/phrasing (e.g., how each kind of question is defined and calculated). NEVER write rules specific to a single company, report, or example number.
2. PRESERVE working rules for question kinds that already have high accuracy (e.g., >= 90%). Focus your changes on failing question kinds or specific edge cases.
3. For every failing question kind, mathematically deduce the EXACT formula that turns the table numbers into the desk's CORRECT ANSWER. Consider all plausible financial conventions:
   - Absolute difference (V_end - V_start) vs reversed sign vs abs() vs percentage change ((V_end - V_start) / V_start * 100) vs dividing by abs(V_start) or V_end.
   - Multi-year growth: total % growth vs simple average annual % growth (total / n_years) vs CAGR (((V_end / V_start) ** (1 / n_years) - 1) * 100), where n_years = Y_end - Y_start.
   - Share change: percentage points ((s2 - s1) * 100) vs basis points ((s2 - s1) * 10000) vs relative % change ((s2 - s1) / s1 * 100) vs raw decimal difference (s2 - s1).
   - Ratio: decimal (A / B) vs percentage (A / B * 100) vs inverse (B / A).
   - Average: arithmetic mean vs geometric mean vs multi-year span.
   - Negative numbers in parentheses like (1,244) mean -1244; check how negative denominators or negative signs behave.
4. NEVER instruct the analyst to round answers (never say "round to 1 decimal", "round to 2 decimals", etc.). Always explicitly tell the analyst NOT to round intermediate or final values.
5. Make the instructions concise, unambiguous, and directly usable as Python-style formulas (e.g. using ** for powers).

Reply using EXACTLY these three XML blocks:
<diagnosis>
Briefly analyze each failing question kind and the exact formula that reproduces the desk's answers.
</diagnosis>
<checks>
For EACH kind represented in SAMPLE MISTAKES, verify two distinct mistakes (one if only one is shown). Use only mistake IDs. Show arithmetic, never a copied target. One line per mistake:
ITEM_ID: <pure Python arithmetic formula using exact numbers from that item's table>
</checks>
<instructions>
Use symbolic variables and general formulas only. Omit item IDs, example numbers and unsupported edge cases.
The complete, self-contained instructions for the analyst (starting from role & general table-reading rules, followed by clear rules for every question kind and edge case).
</instructions>"""


def _classify_question(question: str) -> str:
    """Group questions purely by syntactic phrasing (no desk-specific logic)."""
    ql = str(question or "").strip().lower()
    if ql.startswith("what was the change in"):
        return "change ('What was the change in ...')"
    if ql.startswith("what was the growth in"):
        return "growth ('What was the growth in ...')"
    if "as a share of" in ql:
        return "share ('How did X as a share of Y change ...')"
    if ql.startswith("by how much"):
        return "by_how_much ('By how much did ...')"
    if ql.startswith("what was the average"):
        return "average ('What was the average ...')"
    if ql.startswith("what was the ratio"):
        return "ratio ('What was the ratio of ...')"
    words = ql.split()[:4]
    return "other ('" + " ".join(words) + " ...')"


def _group_rows(rows: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(_classify_question(row["question"]), []).append(row)
    return groups


def _kind_counts(rows: list[dict]) -> dict[str, str]:
    return {kind.split()[0]: f"{sum(r['correct'] for r in group)}/{len(group)}"
            for kind, group in _group_rows(rows).items()}


def _learn_context(rows: list[dict]) -> str:
    """Show one correct learn example for each strong kind, alongside accuracy."""
    summary, examples = [], []
    for kind, group in _group_rows(rows).items():
        correct = [r for r in group if r["correct"]]
        pct = 100 * len(correct) / len(group)
        tag = "preserve" if pct >= 90 else "review"
        summary.append(f"- {kind}: {len(correct)}/{len(group)} ({pct:.1f}%) {tag}")
        if pct >= 90:
            # Directional decreases help distinguish magnitude from signed difference.
            example = min(correct, key=lambda r: (
                r["correct_answer"] == 0, " decrease " not in r["question"].lower(),
                len(r["report"])))
            examples.append(_compact_example(example, max_text_chars=120))
    return "\n".join(summary) + "\n\nCORRECT LEARN EXAMPLES TO PRESERVE:\n" + "\n\n".join(examples)


def _compact_example(row: dict, max_text_chars: int = 450) -> str:
    """Format a learn row with full table intact and long boilerplate notes trimmed."""
    report = str(row["report"])
    if "\n\nTEXT\n" in report:
        table_part, text_part = report.split("\n\nTEXT\n", 1)
        if len(text_part) > max_text_chars:
            text_part = text_part[:max_text_chars].rstrip() + " ..."
        report = table_part + "\n\nTEXT\n" + text_part
    return (
        f"--- {row['id']} [{_classify_question(row['question'])}]\n"
        f"{report}\n\n"
        f"QUESTION: {row['question']}\n"
        f"ANALYST ANSWERED: {row['model_answer']}\n"
        f"DESK CORRECT ANSWER: {row['correct_answer']}"
    )


def _select_mistakes(rows: list[dict], per_kind: int = 4, max_total: int = 18,
                     seed: int = 0) -> list[dict]:
    """Select a stratified, high-signal set of mistakes across all failing kinds."""
    grouped = _group_rows([r for r in rows if not r["correct"]])
    if not grouped:
        return []

    rng = random.Random(seed)
    samples: list[list[dict]] = []
    # Visit kinds with most errors first so major failure modes always fit in budget
    ordered_kinds = sorted(grouped, key=lambda k: -len(grouped[k]))
    for kind in ordered_kinds:
        items = list(grouped[kind])
        # Prefer non-zero answers (0.0 hides scale/formula) and cleaner shorter tables
        non_zero = [r for r in items if abs(float(r["correct_answer"])) > 1e-6]
        zero_ans = [r for r in items if abs(float(r["correct_answer"])) <= 1e-6]
        non_zero.sort(key=lambda r: len(r["report"]))
        # Take from top compact pool with mild rotation by seed for fresh retries
        pool = non_zero[:max(per_kind * 2, 8)]
        if seed > 0 and len(pool) > per_kind:
            rng.shuffle(pool)
        # Ensure at least one negative-answer example is included if available
        chosen: list[dict] = []
        neg = [r for r in non_zero if float(r["correct_answer"]) < 0]
        if neg and per_kind >= 2:
            chosen.append(neg[seed % len(neg)])
        for r in pool + non_zero + zero_ans:
            if len(chosen) >= per_kind:
                break
            if r not in chosen:
                chosen.append(r)
        samples.append(chosen)

    # Give each kind its first two examples before filling remaining slots.
    return [group[i] for i in range(per_kind) for group in samples
            if i < len(group)][:max_total]


def _extract_tag(text: str, tag: str) -> str:
    """Extract content inside <tag>...</tag> (case-insensitive)."""
    m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", str(text or ""), re.S | re.I)
    return m.group(1).strip() if m else ""


def _parse_checks(checks_text: str) -> list[tuple[str, str]]:
    """Parse 'ITEM_ID: formula' lines from the <checks> block."""
    pairs: list[tuple[str, str]] = []
    for raw in str(checks_text or "").splitlines():
        line = raw.strip().lstrip("-*• ").strip()
        if ":" not in line:
            continue
        item_id, formula = line.split(":", 1)
        item_id = item_id.strip().strip("`[]()")
        formula = formula.strip().strip("`")
        if item_id and formula:
            pairs.append((item_id, formula))
    return pairs


def _verify_checks(checks: list[tuple[str, str]],
                   by_id: dict[str, dict]) -> tuple[int, int, list[str]]:
    """Evaluate optimizer's proposed formulas with calc() against learn ground truth."""
    # An item counts once, even if the optimizer repeats its ID.
    passed = set()
    issues = []
    for item_id, formula in checks:
        if item_id not in by_id:
            issues.append(f"Unknown mistake ID: {item_id}")
            continue
        truth = by_id[item_id]["correct_answer"]
        val = _eval_formula(formula)
        if not re.search(r"[\d)]\s*[+*/-]", formula) or re.search(r"round\s*\(", formula):
            issues.append(f"{item_id}: show unrounded arithmetic using table values.")
        elif is_correct(val, truth):
            passed.add(item_id)
        else:
            issues.append(f"{item_id}: {formula} gives {val}, expected {truth}.")
    required = covered = 0
    for kind, rows in _group_rows(list(by_id.values())).items():
        needed = min(2, len(rows))
        count = sum(r["id"] in passed for r in rows)
        required += needed
        covered += min(needed, count)
        if count < needed:
            ids = ", ".join(r["id"] for r in rows if r["id"] not in passed)
            issues.append(f"{kind}: verify {needed-count} more distinct items from {ids}.")
    return covered, required, issues


def _propose_instructions(
    llm_creative: Any,
    best_instructions: str,
    learn_acc: float,
    learn_rows: list[dict],
    mistakes: list[dict],
    round_notes: list[str],
    max_verify_retries: int = 2,
) -> tuple[str, str, list[str]]:
    """Ask llm_creative for improved instructions and verify its formulas with calc()."""
    by_id = {r["id"]: r for r in mistakes}
    mistakes_block = "\n\n".join(_compact_example(r) for r in mistakes)
    notes_block = ("\n".join(round_notes[-4:]) if round_notes
                   else "No previous rewrites yet.")

    user_prompt = (
        f"CURRENT INSTRUCTIONS (learn accuracy: {learn_acc:.1f}%):\n"
        f"{best_instructions}\n\n"
        f"LEARN-SET ACCURACY BY QUESTION KIND:\n{_learn_context(learn_rows)}\n\n"
        f"RECENT OPTIMIZATION HISTORY:\n{notes_block}\n\n"
        f"SAMPLE MISTAKES FROM LEARN SET ({len(mistakes)} shown):\n"
        f"{mistakes_block}\n\n"
        "Deduce the desk's exact formulas for the failing question kinds, verify them "
        "in <checks>, and output the complete updated <instructions>."
    )

    prompt = user_prompt
    verification = []
    for _ in range(max_verify_retries + 1):
        reply = ask(llm_creative, OPTIMIZER_SYSTEM, prompt)
        instructions = _extract_tag(reply, "instructions")
        checks = _parse_checks(_extract_tag(reply, "checks"))
        passed, required, issues = _verify_checks(checks, by_id)
        if not instructions or instructions == best_instructions:
            issues.append("Supply a changed <instructions> block.")
        verification.append(f"{passed}/{required}")
        if not issues:
            return instructions, _extract_tag(reply, "diagnosis"), verification
        prompt = (user_prompt + "\n\nPREVIOUS ATTEMPT:\n" + reply
                  + "\n\nVERIFICATION FEEDBACK:\n" + "\n".join(issues)
                  + "\nRecheck the source values and formulas. Return all three blocks.")
    return "", "Verification failed: " + " ".join(issues), verification


def _metrics(split: str, rows: list[dict]) -> dict:
    return {
        f"{split}_by_kind": json.dumps(_kind_counts(rows), sort_keys=True),
        f"{split}_errors": " ".join(r["id"] for r in rows if not r["correct"]),
    }


def improve(llm: Any, llm_creative: Any, learn: list[dict], check: list[dict],
            max_rounds: int = MAX_ROUNDS) -> tuple[str, list[dict]]:
    """Self-improving analyst loop with stratified error analysis, calc()-verified
    formula deduction, keep-if-better hill climbing with margin, and early stopping.
    """
    best = INITIAL_INSTRUCTIONS
    history: list[dict] = []
    round_notes: list[str] = []

    started = time.monotonic()
    best_check, check_rows = score(llm, best, check)
    learn_acc, learn_rows = score(llm, best, learn)
    print(f"  [Round 0 / baseline] learn={learn_acc:.1f}%, check={best_check:.1f}% "
          f"(calls={llm.calls()})")
    history.append({
        "round": 0,
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "learn_score": learn_acc,
        **_metrics("learn", learn_rows),
        **_metrics("check", check_rows),
        "check_score": round(best_check, 2),
        "best_check": round(best_check, 2),
        "kept": True,
        "calls": llm.calls(),
        "instructions": best,
    })

    no_improve_streak = 0
    check_cost = len(check)
    learn_cost = len(learn)
    call_limit = getattr(llm, "limit", MAX_CALLS)

    max_rounds = min(max_rounds, MAX_ROUNDS)
    for rnd in range(1, max_rounds + 1):
        wrong_learn = [r for r in learn_rows if r["correct"] == 0]
        if not wrong_learn:
            print(f"  [Early stop] 100% on learn set (check={best_check:.1f}%).")
            break
        if best_check >= 100.0:
            print("  [Early stop] 100% on check set.")
            break
        if call_limit - llm.calls() < check_cost + 5:
            print(f"  [Early stop] call budget low ({llm.calls()}/{call_limit}).")
            break

        # Adaptive margin: require >= +1.5% below 95% to avoid noise; +1.0% near ceiling
        margin = 1.0 if best_check >= 95.0 else 1.5

        best_cand_inst = best
        best_cand_score = None
        refreshed = False
        attempts = []

        # Up to 2 candidates in a round: only try a 2nd if the 1st fails to improve
        max_cands = 2 if best_check < 95.0 else 1
        for cand_idx in range(max_cands):
            if cand_idx > 0 and call_limit - llm.calls() < check_cost + 5:
                break
            mistakes = _select_mistakes(
                learn_rows, per_kind=4, max_total=18, seed=rnd * 10 + cand_idx
            )
            cand_inst, cand_diag, verification = _propose_instructions(
                llm_creative, best, learn_acc, learn_rows, mistakes, round_notes,
                max_verify_retries=2,
            )
            attempt = {"coverage": verification, "summary": cand_diag[:350]}
            attempts.append(attempt)
            if not cand_inst:
                round_notes.append(f"Round {rnd}: {cand_diag[:220]}")
                print(f"  [Round {rnd} cand {cand_idx + 1}] pre-check failed: {cand_diag[:180]}")
                continue
            cand_check, cand_rows = score(llm, cand_inst, check)
            attempt["check_score"] = cand_check
            print(f"  [Round {rnd} cand {cand_idx + 1}] check={cand_check:.1f}% "
                  f"(best={best_check:.1f}%, calls={llm.calls()})")

            if best_cand_score is None or cand_check > best_cand_score:
                best_cand_score = cand_check
                best_cand_inst = cand_inst
                check_rows = cand_rows

            if cand_check >= best_check + margin:
                break
            round_notes.append(
                f"Round {rnd} attempt {cand_idx + 1} scored {cand_check:.1f}% on check "
                f"(vs best {best_check:.1f}%) and was REJECTED. Summary: "
                f"{cand_diag[:220]}"
            )

        kept = best_cand_score is not None and best_cand_score >= best_check + margin
        if kept:
            prev_check = best_check
            best = best_cand_inst
            best_check = best_cand_score
            no_improve_streak = 0
            round_notes.append(
                f"Round {rnd} IMPROVED check from {prev_check:.1f}% to "
                f"{best_check:.1f}% and was KEPT."
            )
            # Re-score on learn only if we will run another round and have budget
            if (rnd < max_rounds and best_check < 100.0
                    and call_limit - llm.calls() >= learn_cost + check_cost + 6):
                learn_acc, learn_rows = score(llm, best, learn)
                refreshed = True
                print(f"  [Round {rnd} KEPT] new learn={learn_acc:.1f}%, "
                      f"check={best_check:.1f}% (calls={llm.calls()})")
            else:
                print(f"  [Round {rnd} KEPT] check={best_check:.1f}% "
                      f"(calls={llm.calls()})")
        else:
            no_improve_streak += 1
            print(f"  [Round {rnd} REJECTED] cand={best_cand_score} vs "
                  f"best={best_check:.1f}% (calls={llm.calls()})")

        history.append({
            "round": rnd,
            "check_score": best_cand_score,
            "elapsed_seconds": round(time.monotonic() - started, 1),
            "learn_score": learn_acc if refreshed else None,
            **(_metrics("learn", learn_rows) if refreshed else {}),
            **(_metrics("check", check_rows) if best_cand_score is not None else {}),
            "attempts": json.dumps(attempts),
            "best_check": round(best_check, 2),
            "kept": kept,
            "calls": llm.calls(),
            "instructions": best_cand_inst,
        })

        # Early stop if converged at high accuracy with no further gain
        if kept and not refreshed:
            break  # No next round can use the previous instructions' mistakes.
        if no_improve_streak >= 2 and best_check >= 90.0:
            print(f"  [Early stop] plateau at check={best_check:.1f}%.")
            break

    return best, history


# Everything below is provided. No edits are needed.


def load_env_file(path: Path = Path(".env")) -> None:
    """Load the simple KEY=VALUE entries used by this homework."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LimitedLLM:
    """A DeepSeek model that counts its calls and tokens.

    After ``limit`` calls it stops calling DeepSeek and returns an empty
    reply, so a loop that runs too long cannot cost a lot of money.
    Use it like the usual model: llm.invoke(messages) or
    llm.with_structured_output(MyClass).invoke(messages).
    """

    def __init__(self, model: Any, limit: int, counter: dict | None = None,
                 structured: bool = False):
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        self._model = model
        self._structured = structured
        self.limit = limit
        self.counter = counter if counter is not None else {
            "calls": 0, "lock": threading.Lock(),
            "usage": UsageMetadataCallbackHandler()}

    def invoke(self, messages: Any, config: dict | None = None, **kwargs: Any):
        from langchain_core.messages import AIMessage

        with self.counter["lock"]:
            self.counter["calls"] += 1
            over = self.counter["calls"] > self.limit
        if over:
            return None if self._structured else AIMessage(content="")
        config = dict(config or {})
        config["callbacks"] = list(config.get("callbacks") or []) + [
            self.counter["usage"]]
        return self._model.invoke(messages, config=config, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "LimitedLLM":
        inner = self._model.with_structured_output(schema, **kwargs)
        return LimitedLLM(inner, self.limit, self.counter, structured=True)

    def calls(self) -> int:
        return min(self.counter["calls"], self.limit)

    def tokens(self) -> tuple[int, int]:
        meta = self.counter["usage"].usage_metadata.values()
        return (sum(m.get("input_tokens", 0) for m in meta),
                sum(m.get("output_tokens", 0) for m in meta))


def make_llms(limit: int) -> tuple[LimitedLLM, LimitedLLM]:
    """llm (temperature 0) does the work; llm_creative (0.8) rewrites.

    Both share one call counter and one limit.
    """
    from langchain_deepseek import ChatDeepSeek

    kw: dict[str, Any] = dict(model=os.environ.get("HW5_MODEL", MODEL_NAME),
                              timeout=60, max_retries=2)
    if os.environ.get("DEEPSEEK_API_BASE"):
        kw["api_base"] = os.environ["DEEPSEEK_API_BASE"]
    llm = LimitedLLM(ChatDeepSeek(temperature=0, **kw), limit)
    creative = LimitedLLM(ChatDeepSeek(temperature=0.8, **kw), limit, llm.counter)
    return llm, creative


def ask(llm: Any, system: str, user: str) -> str:
    """One call: a system message and a user message; returns the reply text."""
    try:
        reply = llm.invoke([("system", system), ("user", user)])
    except Exception as exc:  # a failed call counts as an empty reply
        print(f"  (model call failed: {str(exc)[:80]})")
        return ""
    return str(getattr(reply, "content", reply) or "")


def parse_json(text: str) -> dict:
    """The first {...} in the text as a dictionary ({} if there is none)."""
    match = re.search(r"\{.*\}", str(text), re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def to_float(value: Any) -> float | None:
    """12.5, '12.5', '12.5%', '$1,452.4', '(135)' -> a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()"))
    except ValueError:
        return None
    return -number if negative else number


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(formula: str) -> float | None:
    """A safe calculator: + - * / ** ( ), round() and abs() on numbers.

    calc("(1496.5 - 1202.9) / 1202.9 * 100") -> 24.408...
    Returns None if the formula is not valid.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            right = ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("power too large")
            return _OPS[type(node.op)](ev(node.left), right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("round", "abs") and not node.keywords):
            return {"round": round, "abs": abs}[node.func.id](*map(ev, node.args))
        raise ValueError("not allowed")

    try:
        text = re.sub(r"(?<=\d),(?=\d{3})", "", str(formula))  # 1,452.4 -> 1452.4
        return float(ev(ast.parse(text, mode="eval")))
    except Exception:
        return None


def is_correct(model_answer: float | None, correct_answer: float) -> int:
    """1 if within 0.5% of the correct number (or within 0.01), else 0."""
    if model_answer is None:
        return 0
    tolerance = max(0.005 * abs(correct_answer), 0.01)
    return int(abs(model_answer - correct_answer) <= tolerance)


def question_only(item: dict) -> dict:
    """The item without its answer: what answer() is allowed to see."""
    return {"id": item["id"], "report": item["report"], "question": item["question"]}


def score(llm: Any, instructions: str, items: list[dict],
          answer_fn: Any = None) -> tuple[float, list[dict]]:
    """Answer every item (WORKERS at a time); return (accuracy %, rows)."""
    answer_fn = answer_fn or answer

    def one(item: dict) -> float | None:
        try:
            return answer_fn(llm, instructions, question_only(item))
        except Exception as exc:
            print(f"  (answer() failed on {item['id']}: {str(exc)[:80]})")
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(one, items))
    rows = []
    for item, model_answer in zip(items, answers):
        rows.append({"id": item["id"], "question": item["question"],
                     "report": item["report"], "model_answer": model_answer,
                     "correct_answer": item["answer"],
                     "correct": is_correct(model_answer, item["answer"])})
    accuracy = 100 * sum(r["correct"] for r in rows) / max(len(rows), 1)
    return accuracy, rows


def mistake_text(row: dict) -> str:
    """One wrong answer as text, ready to paste into an optimizer prompt."""
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"ANALYST ANSWERED: {row['model_answer']}\n"
            f"CORRECT ANSWER: {row['correct_answer']}")


def load_desk(folder: Path) -> dict[str, Any]:
    """The desk's name and its learn, check and test questions."""
    desk = json.loads((folder / "desk.json").read_text(encoding="utf-8"))
    for name in ("learn", "check", "test"):
        desk[name] = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    return desk


def write_history(history: Any, path: Path) -> None:
    rows = [h for h in (history or []) if isinstance(h, dict)]
    keys = sorted({k for h in rows for k in h}, key=lambda k: (k == "instructions", k))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys or ["round"])
        writer.writeheader()
        writer.writerows(rows)


def write_results(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "model_answer", "correct_answer", "correct"])
        for r in rows:
            writer.writerow([r["id"], r["question"], r["model_answer"],
                             r["correct_answer"], r["correct"]])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run FTEC5660 HW5 on one desk")
    parser.add_argument("--desk", required=True, type=Path,
                        help="folder with desk.json, learn.json, check.json, test.json")
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help=f"rounds for improve() (at most {MAX_ROUNDS})")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file()                                        # read the API key
    desk = load_desk(args.desk)                            # Step 2
    print(f"Desk: {desk['desk']}  learn {len(desk['learn'])}, "
          f"check {len(desk['check'])}, test {len(desk['test'])}")
    start = time.time()

    llm, creative = make_llms(MAX_CALLS)                   # Step 3: your loop
    instructions, history = improve(llm, creative, desk["learn"], desk["check"],
                                    min(args.rounds, MAX_ROUNDS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise SystemExit("improve() must return the instructions as text")
    t_in, t_out = llm.tokens()
    print(f"improve(): {llm.calls()} model calls, {t_in:,} / {t_out:,} tokens"
          + ("  (call limit reached!)" if llm.calls() >= MAX_CALLS else ""))
    Path("best_instructions.txt").write_text(instructions, encoding="utf-8")
    write_history(history, Path("history.csv"))

    test_llm, _ = make_llms(5 * len(desk["test"]))         # Step 4: the test
    accuracy, rows = score(test_llm, instructions, desk["test"])
    write_results(rows, Path("results.csv"))
    minutes = (time.time() - start) / 60
    print(f"Wrote best_instructions.txt, history.csv, results.csv ({minutes:.1f} min).")
    print(f"Test score: {sum(r['correct'] for r in rows)}/{len(rows)} "
          f"({accuracy:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
