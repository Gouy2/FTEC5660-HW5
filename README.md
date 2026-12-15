# FTEC5660 Homework 5: A Self-Improving Analyst

[Jump to the Homework 5 solution](#homework-5-solution)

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

### 1. How the analyst learns

```mermaid
flowchart TD
    A[Score initial prompt on learn and check] --> B{Stop?}
    B -->|Yes| T[Test the best prompt once]
    B -->|No| C[Sample mistakes and correct examples from learn]
    C --> D[Rewrite the prompt and verify formulas]
    D -->|Verified| E[Score candidate on check]
    D -->|Retries exhausted| F[Keep current prompt]
    E -->|Gain below margin| F
    E -->|Gain meets margin| G[Adopt candidate and refresh learn if needed]
    F --> B
    G --> B
```

I sample up to four mistakes per question kind (18 total), favoring short tables, nonzero targets and negative answers. For each kind scoring at least 90% on `learn`, I include one correct example to preserve working rules. The optimizer proposes general rules and demonstrates each on two distinct mistakes when available. I verify the formulas with `calc()` and allow two corrections before skipping a candidate. I accept a rewrite if `check` accuracy rises by at least 1.5 percentage points, or 1 point once accuracy reaches 95%. Below 95%, I can try a second candidate in the same round. I stop at perfect accuracy on either split, two flat rounds at 90% or higher, five rounds, or insufficient calls. Each answer uses one model call. Python evaluates the proposed formula and falls back to the model’s numeric answer if evaluation fails.

### 2. Public desk results

| Evaluation | Accuracy | Correct |
| :--- | :--- | ---: |
| Check · Round 0 | `██████████████` 56% | 56/100 |
| Check · Round 1 | `█████████████████████████` 100% | 100/100 |
| Held-out test | `█████████████████████████` 100% | 100/100 |

One rewrite raised check accuracy by **44 percentage points**. The [round history](history.csv) records 281 learning calls out of 1,500 allowed. The baseline used 180 calls, the optimizer passed all four formula checks in one call, and validation took 100 calls. The perfect check score ended the loop before another learn pass. The [held-out test](results.csv) used 100 additional calls. The full run took 1.9 minutes.

All 44 initial check errors came from two kinds. The analyst missed 24 of 25 change questions and all 20 growth questions. Even the one correct change answer gave little evidence about the rule. In `C066`, the gearing ratio stayed at 24.9 in both years, so the amount difference and percentage change both give zero. This is why I prioritize nonzero examples. The rewrite fixed all 44 errors while retaining the other 56 correct answers.

### 3. What the final instructions learned

The [full final instructions](best_instructions.txt) distinguish questions that look very similar. In the table below, `a` and `b` are the starting and ending values, `n` is the elapsed number of years, and `s` is a component divided by its total in the same year.

| Question | Learned rule | Check R0 | Check R1 | Test |
| :--- | :--- | ---: | ---: | ---: |
| What was the change in X? | Total percentage change, `100 * (b - a) / a` | 1/25 | 25/25 | 25/25 |
| What was the growth in X? | Compound annual growth, `100 * ((b / a) ** (1 / n) - 1)` | 0/20 | 20/20 | 20/20 |
| How did X as a share of Y change? | Percentage points, `100 * (s_end - s_start)` | 20/20 | 20/20 | 20/20 |
| By how much did X increase or decrease? | Magnitude in table units, `abs(b - a)` | 15/15 | 15/15 | 15/15 |
| What was the average? | Arithmetic mean of the named values | 10/10 | 10/10 | 10/10 |
| What was the ratio of X to Y? | Decimal quotient, `X / Y` | 10/10 | 10/10 | 10/10 |

For example, operating cash flow in `T005` rose from 210,027 in 2017 to 339,096 in 2019. That is a total change of 61.4535%, while the question asks for growth. Subtracting one from the square root of the ratio and multiplying by 100 gives an annual rate of 27.0644%, matching the desk. The analyst kept the full computed value, 27.06436455734531. The prompt explicitly prohibits rounding.

**Limits of the learned rules.** For a decrease, `a - b` agrees with `abs(b - a)` only when the reported values actually fell. The prompt treats those expressions as interchangeable. It also proposes a signed answer for a neutral “by how much did X change?” question, although the public examples in this category use only “increase” or “decrease”. The public score cannot validate that extra rule. The CAGR formula also needs a nonzero starting value and can fail for a negative ratio over a two-year span. Finally, “report a single plain number” could conflict with the JSON format appended by `answer()`. All 100 test rows contain numeric predictions, but the saved outputs cannot reveal how often the numeric fallback was used.

### 4. Error analysis

**There were no incorrect test answers under the official tolerance.** The largest relative discrepancy was on `T018`, where contingent rentals as a share of rent expense changed by `100 * (2221/186327 - 2419/188115)` percentage points. The analyst returned −0.0939251 against −0.0939, a relative discrepancy of about 0.0267%. The largest absolute difference was approximately 0.00004735 on `T084`. All 100 predictions agree with their targets when displayed to four decimals.

A real failure during development involved the sign of a decrease. In [the earlier run](https://github.com/Gouy2/FTEC5660-HW5/blob/f1b7708c533745bccb2d31e1183ac1f61fb45a27/history.csv), the first rewrite specified `b - a` for all directional questions. Applied to the learn example `L049`, this gives `1,799 - 3,463 = -1,664` when the desk expects 1,664. The same rule would give −89 on test item `T003`. The final analyst correctly returned 89 for the fall in interest income from 1,826 to 1,737. The revised loop showed the optimizer `L049` as a correct example alongside mistakes in other categories. This run preserved all 15 directional check answers on its first rewrite. The earlier run needed two rewrites and 462 calls. With only one run per version and a stochastic optimizer, I cannot isolate the effect of adding correct examples.

### 5. A second desk as a robustness check

I generated 280 separate three-year tables with a fixed random seed (566005), varying the year order and keeping the public split sizes and question mix. I changed five conventions. Change and directional questions used signed amounts, growth used total percentage growth divided by elapsed years, shares used relative percentage changes, and ratios were percentages. The generator ran separately from `hw5.py`.

| Version on the same synthetic desk | Initial check | After one rewrite | Held-out test | Learning calls |
| --- | ---: | ---: | ---: | ---: |
| Earlier loop (`f1b7708`) | 36/100 | 100/100 | 100/100 | 281 |
| Revised loop | 36/100 | 100/100 | 100/100 | 281 |

Both versions adapted to this desk. In the revised run, the optimizer verified eight examples across four error categories. The synthetic test shows no measurable accuracy gain between versions. The tables have simpler layouts than annual reports, and this experiment cannot predict private-desk performance.

The [offline tests](tests/test_loop.py) cover cases the successful runs did not exercise, including missing or duplicate checks, failed retries, rejected candidates and low call budgets. Run them with `python -m unittest discover -s tests -b`.
