# Assignment: Bank Accounts (OOP — inheritance & polymorphism)

Implement a tiny bank that processes commands from standard input. The point of
the exercise is **object-oriented design**: model accounts with a class
hierarchy and use a **virtual method** so different account types apply interest
differently (polymorphism).

You must define at least:

- an abstract base class `Account` that owns the (encapsulated) balance and a
  **pure virtual** `applyInterest()`;
- a `Checking` account whose interest policy does nothing;
- a `Savings` account that adds **5% simple interest, floored to whole units**.

## Input Format

- Line 1: an integer `Q` — the number of commands.
- Each of the next `Q` lines is one command:

| Command | Meaning |
|---|---|
| `OPEN C <id>` | open a **Checking** account with integer `id` |
| `OPEN S <id>` | open a **Savings** account with integer `id` |
| `DEPOSIT <id> <amount>` | add `amount` (a non-negative integer) to the account |
| `WITHDRAW <id> <amount>` | subtract `amount` **if** the balance is sufficient |
| `INTEREST` | apply each account's interest policy to **every** account |
| `BALANCE <id>` | report the account's balance |

You may assume every `id` referenced by `DEPOSIT` / `WITHDRAW` / `INTEREST` /
`BALANCE` was already opened.

## Output Format

- `BALANCE <id>` prints `<id> <balance>` on its own line.
- `WITHDRAW <id> <amount>` with **insufficient funds** prints `<id> DENIED` and
  leaves the balance unchanged. A successful withdrawal prints nothing.
- All other commands print nothing.

## Example

```
Input:
7
OPEN S 1
OPEN C 2
DEPOSIT 1 200
DEPOSIT 2 200
INTEREST
BALANCE 1
BALANCE 2

Output:
1 210
2 200
```

Savings account `1` earned `200 * 5 / 100 = 10`; checking account `2` earned
nothing.

## How to Build & Test Locally

```bash
g++ -std=c++17 -Wall -Werror -o solution src/*.cpp
./solution < input.txt
```

## Submission

When you are ready, submit your solution using the client tool. Your code is
compiled with `-Wall -Werror` and evaluated against a set of hidden test cases,
plus a style check and a Valgrind memory check — so free all resources you
allocate (or use RAII / smart pointers).
