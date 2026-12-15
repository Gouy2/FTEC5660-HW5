# FTEC5660 Homework 5: A Self-Improving Analyst

An equity research desk answers questions about company annual reports in its
own **house style**. For example, it may always answer "the change in revenue"
as a percentage, or "growth over three years" as an average per year. The
house style is **not written down anywhere**. New analysts learn it by being
corrected.

In this homework your LLM analyst learns the house style the same way. You
build a **self-improving loop** (Pattern 16, Learning and Adaptation; Tutorial
11, Part 3):

```
   instructions ──► answer last quarter's questions ──► compare with the desk
        ▲                                                       │
        │ keep the new version only if it scores better         ▼
   new instructions ◄────────── an optimizer LLM reads the mistakes
```

**We grade your loop, not your instructions.** Task 1 runs your `improve()`
on a different desk (also a research desk, with the same kinds of questions)
whose house style is different. Rules you copy by hand from this desk's
answers will not help there: only a loop that really learns will.

## The data

`public_desk/` is the Harbour Equity Research desk:

| File | Questions | What it is for |
| --- | --- | --- |
| `learn.json` | 80 | last quarter's questions **with the desk's answers**: find the mistakes here |
| `check.json` | 100 | more answered questions: test a new version here before you keep it |
| `test.json` | 100 | new questions, used only at the end to print your score |

Each question is about a **real** table and its notes from a company's annual
report (from the TAT-QA dataset, see below). One item looks like this (shortened):

```json
{
  "id": "L000",
  "report": "TABLE\n | 2019 | 2018\nPackaging | 110 | 102\n...\n\nTEXT\n[1] ...",
  "question": "What was the average Packaging over 2018 and 2019?",
  "answer": 106.0
}
```

`answer` is always a number: an amount in the units of the table, or a
percentage written as a number (12.5 means 12.5%). An answer is **correct** if
it is within 0.5% of the desk's number (or within 0.01). So **do not round**:
3.0 for 3.0221 is wrong. Watch for optimizer rules like "round to one decimal".

## Setup

You need **Python 3.10 or newer** (on a Mac, the built-in `python3` may be 3.9:
install a newer Python, e.g. from python.org, and use `python3.12 -m venv .venv`).

```bash
git clone <your fork's url>
cd FTEC5660-HW5
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "DEEPSEEK_API_KEY=your_key_here" > .env
python3 hw5.py --desk public_desk
```

The starter runs as it is, without learning anything. It prints the score of
`INITIAL_INSTRUCTIONS` on `test.json` and writes:

- `best_instructions.txt`: the instructions your loop kept,
- `history.csv`: one row per round of your loop,
- `results.csv`: every test question with your answer and the desk's answer.

A full run with a working loop takes about 5-15 minutes and about US$0.30-0.50
of DeepSeek credit.

## What you write

In `hw5.py`:

| Part | Must you change it? | What it is |
| --- | --- | --- |
| `improve(llm, llm_creative, learn, check, max_rounds)` | **yes** (`### YOUR CODE HERE`) | your self-improving loop; returns `(best_instructions, history)` |
| `INITIAL_INSTRUCTIONS` | optional | where the loop starts (do **not** write this desk's house style here) |
| `answer(llm, instructions, item)` | optional | how the analyst answers one question; e.g. ask for a formula and compute it with `calc()` |

`llm` (temperature 0) answers the questions. `llm_creative` (temperature 0.8)
is for your optimizer, which writes new instructions. Useful helpers, all
provided:

| Helper | What it does |
| --- | --- |
| `score(llm, instructions, items)` | answers every item, returns `(accuracy %, rows)`; each row has `id`, `question`, `report`, `model_answer`, `correct_answer`, `correct` |
| `mistake_text(row)` | one wrong row as text, ready for your optimizer prompt |
| `ask(llm, system, user)` | one model call, returns the reply text |
| `parse_json(text)`, `to_float(x)` | read the model's JSON reply / a number |
| `calc(formula)` | a safe calculator: `calc("(169.8 - 157.5) / 157.5 * 100")` |

Limits (set in `hw5.py`, the same when we grade): at most **5 rounds** and
**1,500 model calls** in `improve()`. After 1,500 calls the model returns empty
replies, so stop before that. One `score()` on `check.json` is 100 calls.

## Data source

The tables and their notes come from TAT-QA (Zhu et al., "TAT-QA: A Question
Answering Benchmark on a Hybrid of Tabular and Textual Content in Finance",
ACL 2021, <https://github.com/NExTplusplus/TAT-QA>), licence CC BY 4.0. The
questions and the desks' answers were written for this course.

## Homework 5 solution

### 1. Self-Improving Loop Design

![Self-Improving Equity Research Analyst Loop](figures/loop_architecture.svg)

Our self-improving loop in `hw5.py` starts from a desk-neutral `INITIAL_INSTRUCTIONS` prompt (Round 0), evaluates it on both `check.json` (100 questions) and `learn.json` (80 questions), and then runs up to `max_rounds = 5` rewrite iterations within the shared `MAX_CALLS = 1,500` budget. To decide **which mistakes to show**, `_classify_question()` groups `learn` rows purely by syntactic phrasing across the six question kinds, `_kind_summary()` builds a per-kind accuracy breakdown distinguishing failing kinds (`< 90%`) from already-working kinds (`>= 90%`), and `_select_mistakes()` draws a stratified sample of up to 4 mistakes per failing kind (at most 18 total), prioritizing non-zero answers, compact tables (full `TABLE` intact with `TEXT` notes trimmed to 450 characters via `_compact_mistake()`), and negative-answer cases. The **optimizer prompt** (`OPTIMIZER_SYSTEM`, run on `llm_creative` at temperature `0.8`) asks the model to preserve high-accuracy question kinds, infer general mathematical formulas for failing kinds (explicitly forbidding company-specific rules and forbidding any rounding), and reply in three XML blocks (`<diagnosis>`, `<checks>`, `<instructions>`); before spending 100 calls on `check.json`, `_propose_instructions()` pre-verifies the `<checks>` formulas against `learn` ground truth using exact `calc()` and allows up to 2 low-cost correction retries if any check disagrees. Candidate instructions are evaluated on `check.json` and kept under an **adaptive keep-if-better margin** (`+1.5%` when `best_check < 95%`, `+1.0%` when `best_check >= 95%`); if the first candidate is rejected while `best_check < 95%`, the loop tries a second candidate with the rejection feedback, and `learn.json` is re-scored lazily only when `best` improves and another round will run (saving 80 calls on rejected rounds). The loop **stops early** when `learn` has zero mistakes, `best_check == 100.0%`, two consecutive rounds fail to improve at `best_check >= 90%`, remaining calls drop below `len(check) + 5`, or 5 rounds complete. Each question is answered in a single `llm` (`temperature = 0`) call via PAL (`answer()`): the model outputs `{"values", "formula", "answer"}` JSON, and `_eval_formula()` sanitizes and evaluates `formula` with `calc()` at full floating-point precision, falling back to `to_float(data["answer"])` only if formula evaluation fails.

---

### 2. Check Score per Round & Test Score

![Check Score per Round and Final Test Score](figures/check_score_curve.svg)

All numbers below match [`history.csv`](history.csv) and [`results.csv`](results.csv) from our run on `public_desk` (Harbour Equity Research, total runtime **2.3 min**):

| Round | `check_score` (`check.json`, 100 Qs) | `best_check` | `kept` | Cumulative `improve()` Calls | Key Change |
| :---: | :---: | :---: | :---: | :---: | --- |
| **0** (Baseline) | 56.0% | 56.0% | `True` | 180 | Desk-neutral `INITIAL_INSTRUCTIONS` (`learn` = 57.5%) |
| **1** | 91.0% | 91.0% | `True` | 361 | Learned `change` (% change) and `growth` (CAGR); re-scored `learn` = 97.5% |
| **2** | **100.0%** | **100.0%** | `True` | **462** | Fixed `by_how_much` directional `"decrease"` magnitude; triggered early stop |

* **Final held-out `test.json` score (`results.csv`)**: **100 / 100 (100.0%)**
  * Breakdown by question kind: `average` 10/10, `by_how_much` 15/15, `change` 25/25, `growth` 20/20, `ratio` 10/10, `share` 20/20.
  * Budget efficiency: **462 / 1,500** calls in `improve()` (30.8% of limit), zero `None`/parse failures.

---

### 3. Analysis of Final `best_instructions.txt`

#### What house-style rules the loop discovered
Across two rounds, the loop recovered every convention of Harbour Equity Research directly from `learn.json` without any hardcoded rules:

| Question Kind | Learned Rule in `best_instructions.txt` | Status |
| --- | --- | --- |
| `change` | Percentage change `(V_end - V_start) / V_start * 100` (not absolute difference, not annualized) | Exact match (learned Round 1) |
| `growth` | Compound annual growth rate `((V_end / V_start) ** (1 / n) - 1) * 100`, where `n = Y_end - Y_start` | Exact match (learned Round 1) |
| `by_how_much` | Absolute difference in table units: `abs(V_end - V_start)` for directional verbs (`increase`/`decrease`), signed `V_end - V_start` for neutral `change` | Exact match (refined Round 2) |
| `average` | Arithmetic mean of the named years/items | Preserved accurately |
| `ratio` | Direct decimal ratio `A / B` (not multiplied by 100) | Preserved accurately |
| `share` | Percentage-point change `(X_end / Y_end - X_start / Y_start) * 100` (not relative % change) | Preserved accurately |
| Precision / Rounding | Explicitly forbids rounding intermediate or final values | Clean — avoided the rounding trap |

#### Minor imperfections & edge cases in `best_instructions.txt`
Although the learned instructions score 100/100 on both `check.json` and `test.json`, inspecting [`best_instructions.txt`](best_instructions.txt) reveals two subtle areas that are slightly imperfect:
1. **Negative-base clause in Rule 2 (`growth`)**: Line 18 states *"If `V_start` is negative, use `abs(V_start)` as the base so the ratio is well-defined."* While this prevents a complex-number error when taking `(V_end / V_start) ** (1 / n)` across a sign change, CAGR is not economically well-defined when a metric switches from negative to positive, so dividing by `abs(V_start)` is a heuristic rather than a true financial convention. (Similarly, Rule 1's `abs(V_start)` denominator for negative starting values is a standard convention, though some desks use signed `V_start`.)
2. **Concrete example numbers & unconditional `abs()` in Rule 3 (`by_how_much`)**: Line 24 quotes two concrete numerical examples from `learn.json` (`3,463`→`1,799` from `L049` and `0.37`→`0.35` from `L026`). While harmless here as illustrations of a general rule, purely abstract notation is cleaner. In addition, applying `abs(V_end - V_start)` unconditionally whenever the verb `"increase"` or `"decrease"` appears assumes the question verb always agrees with the actual direction of change (true throughout this benchmark, but it would hide a sign flip if a question asked *"By how much did X increase"* when `X` declined).

<details>
<summary><strong>Click to view full final <code>best_instructions.txt</code></strong></summary>

```text
You are an analyst at an equity research desk. You answer questions about a company's annual report using the table and the text. Carefully match the exact row label and year columns (tables often list the newest year on the left, and some rows/columns may be blank). Numbers in parentheses such as (1,244) are negative (-1244). Strip currency symbols, $ signs, commas and footnote markers before computing. Follow the desk-specific calculation rules below precisely, and never round intermediate or final values.

GENERAL CONVENTIONS
- Identify the row matching the exact label in the question, and the column for each year named.
- If the question names a period ("from 2017 to 2018", "from 2017 to 2019"), V_start is the EARLIER year's value and V_end is the LATER year's value, regardless of the left-to-right column order in the table.
- Compute with full precision; never round intermediate or final values.
- Where a value is missing/blank in the table, treat it as 0 only if the question clearly requires a number; otherwise flag it.

QUESTION-KIND RULES

1) "What was the change in X from Y1 to Y2?" (percent change)
   change = (V_end - V_start) / V_start * 100
   This is the percentage change relative to the starting-year value — NOT the absolute difference. Do not multiply by anything else and do not annualize, even when the two years are not adjacent. If V_start is negative, use abs(V_start) in the denominator so the sign of the result follows the direction of change. If V_start is 0, report that the percent change is undefined.

2) "What was the growth in X from Y1 to Y2?" (compound annual growth rate)
   n = Y_end - Y_start  (number of years between the two column years)
   growth = ((V_end / V_start) ** (1 / n) - 1) * 100
   This is the annualized (CAGR) growth rate in percent — NOT the total percent change over the span. For a two-year span (e.g., 2017 to 2019) n = 2 and you take the square root of the ratio. If V_start is negative, use abs(V_start) as the base so the ratio is well-defined.

3) "By how much did X change / increase / decrease from Y1 to Y2?"
   Absolute difference in the table's own units — never convert to a percentage.
   - If the question uses a DIRECTIONAL verb — "By how much did X decrease from Y1 to Y2?" or "By how much did X increase from Y1 to Y2?" — report the positive magnitude of the move, i.e. the verb already states the direction:
        answer = abs(V_end - V_start)
     Examples: 2018 value 3,463 and 2019 value 1,799 asked as "how much did it decrease" -> abs(1799 - 3463) = 1664 (not -1664). 2018 value 0.37 and 2019 value 0.35 asked as "how much did it decrease" -> abs(0.35 - 0.37) = 0.02 (not -0.02).
   - If the question uses the NEUTRAL verb "change" ("By how much did X change from Y1 to Y2?"), report the signed difference:
        answer = V_end - V_start
     (negative means a decrease, positive means an increase).
   In both cases use the earlier year as V_start and the later year as V_end regardless of column order.

4) "What was the average ...?"
   Arithmetic mean of the applicable values (sum of the values divided by the count of the values included). Include exactly the years/items the question names.

5) "What was the ratio of A to B?"
   ratio = A / B, taken directly from the named rows/columns in the same period. Report the decimal ratio as computed; do not multiply by 100 unless the question explicitly asks for a percentage.

6) "How did X as a share of Y change from Y1 to Y2?"
   Share in each year = X / Y. Report the change in percentage points:
   change = (X_end / Y_end - X_start / Y_start) * 100
   (If the table already reports the share as a percentage, subtract the two percentages directly.) Do not report a relative percent change of the share.

7) Any other comparison
   Use the literal wording of the question; if it asks for a percentage or percent change, divide by the starting value and multiply by 100; if it asks "by how much", apply rule 3 (magnitude for "increase"/"decrease", signed difference for "change").
```

</details>

---

### 4. Remaining Mistake Analysis (`test.json`)

* **Final `test.json` errors**: **0 / 100**. Every prediction in [`results.csv`](results.csv) is marked `correct = 1` and agrees with the desk's ground truth to four decimal places. The largest numerical discrepancy across the entire test set is **`T018`** (*"How did Contingent rentals as a share of Total rent expense change from 2017 to 2018?"*), where our PAL `calc()` output was `-0.0939251...` vs. the stored ground truth `-0.0939` (relative difference `0.0267%`, well within the `0.5%` tolerance and caused purely by the dataset rounding ground-truth numbers to 4 decimal places).
* **Most instructive mistake during optimization (Round 1 → Round 2)**: Because no mistakes remain on `test.json`, the most revealing failure mode to examine is the regression introduced in Round 1 and fixed in Round 2 on `"By how much did X decrease ...?"` questions—for example **`L049`** in `learn.json` (*"By how much did Other liabilities, non-current decrease from 2018 to 2019?"*, values `3,463 → 1,799`, correct answer `1664.0`) and its test-set counterparts such as **`T003`** (*"By how much did Interest income decrease from 2018 to 2019?"*, correct answer `89.0`).
  * **Why it happened**: In Round 0, the baseline answered all `by_how_much` items correctly by linguistic intuition, so Round 1's error set contained only `change` and `growth` mistakes. While codifying all six rules in Round 1, the optimizer over-specified Rule 3 as signed `V_end - V_start`, causing the analyst to output `-1664.0` on `L049` (and `-89.0` on `T003` had Round 1 been used) and dropping `check.json` accuracy by 9 percentage points (`91.0%` instead of `100.0%`).
  * **Why the loop recovered**: Re-scoring `learn.json` after Round 1 surfaced those exact two `decrease` errors (`L026` and `L049`), allowing Round 2's optimizer to distinguish directional verbs (`increase`/`decrease` → `abs(V_end - V_start)`) from neutral `change` (`V_end - V_start`), raising both `check.json` and `test.json` to **100.0%**.


