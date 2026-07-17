# Assignment: Standard Deviation

Read **N** real numbers from standard input and print their **population
standard deviation**, rounded to two decimals.

The population standard deviation of the values `x₀ … x₋₁` is

```
        ┌─────────────────────────┐
σ =  √  │ (1/N) · Σ (xᵢ − mean)²   │
        └─────────────────────────┘
```

where `mean` is the arithmetic average of the values.

## What's provided vs. what to implement

The program is **partially solved** — a single `src/main.c` file:

| Function | Status |
|---|---|
| `mean()` | fully implemented (the worked helper — use it) |
| `main()` | fully implemented — reads the input, allocates the array, prints the result, and frees the memory |
| `standard_deviation()` | **your job** — returns `0.0` for now |

You only fill the body of `standard_deviation()`. Call the provided `mean()`
helper, accumulate the squared differences, and return `sqrt(...)`
(`sqrt` comes from `<math.h>`, already included).

> This workspace ships with the **AI Learning** tutor. Put the cursor on the
> marker line inside `standard_deviation()` and press `Ctrl+Shift+Space` to get
> three Socratic variants + a probing question. The marker is the only comment
> in the file — it shows exactly where to trigger the extension.

## Input Format

- Line 1: an integer `N` — the number of values (`1 ≤ N ≤ 1000`)
- Line 2: `N` space-separated real numbers

## Output Format

A single line: the population standard deviation, formatted with `%.2f`.

## Example

```
Input:
8
2 4 4 4 5 5 7 9

Output:
2.00
```

The mean is `5`; the squared differences sum to `32`; `32 / 8 = 4`; `√4 = 2.00`.

## How to Build & Test Locally

```bash
gcc -Wall -Werror -o solution src/main.c -lm
echo "8
2 4 4 4 5 5 7 9" | ./solution
```

Expected output: `2.00`

## Submission

When you are ready, submit your solution using the client tool. Your code is
compiled with `-Wall -Werror` and evaluated against a set of hidden test cases,
plus a style check and a Valgrind memory check — so free everything you allocate
(the provided `main()` already does).
