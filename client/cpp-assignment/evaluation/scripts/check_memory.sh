#!/bin/bash
# Memory check script — demonstrates the 'custom' stage type.
#
# Professors can write any evaluation logic here.
# - Exit code 0 = passed, non-zero = failed
# - If stdout is valid JSON, it gets merged into the stage result
#
# Environment variables available:
#   WORKSPACE   — path to student's code (/workspace)
#   EVALUATION  — path to evaluation bundle (/evaluation)

set -e

cd "$WORKSPACE"

# Check if the solution binary exists (should have been built by the 'build' stage)
if [ ! -f "./solution" ]; then
    echo '{"error": "solution binary not found — build stage may have failed"}'
    exit 1
fi

# A small but representative command stream (open both account types, deposit,
# apply interest, withdraw, query) so Valgrind exercises the class hierarchy.
SAMPLE="6
OPEN S 1
OPEN C 2
DEPOSIT 1 200
INTEREST
WITHDRAW 1 50
BALANCE 1"

# Try valgrind if available, otherwise do a basic check
if command -v valgrind &> /dev/null; then
    echo "Running valgrind memory check..."

    RESULT=$(echo "$SAMPLE" | valgrind --leak-check=full --error-exitcode=42 ./solution 2>&1)
    VALGRIND_EXIT=$?

    if [ $VALGRIND_EXIT -eq 42 ]; then
        # Memory errors / leaks detected
        echo "{\"output\": \"Memory errors detected by valgrind\", \"details\": \"$(echo "$RESULT" | tail -20 | tr '"' "'" | tr '\n' ' ')\"}"
        exit 1
    else
        echo '{"output": "No memory errors detected by valgrind"}'
        exit 0
    fi
else
    # Fallback: basic check — ensure the program doesn't crash on edge cases
    echo "Valgrind not available, running basic crash tests..."

    PASS=0
    TOTAL=3

    # No commands at all
    echo "0" | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))

    # Many accounts + deposits
    python3 -c "
n = 1000
lines = [str(2 * n + 1)]
for i in range(1, n + 1):
    lines.append('OPEN S %d' % i)
    lines.append('DEPOSIT %d 100' % i)
lines.append('INTEREST')
print('\n'.join(lines))
" | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))

    # Insufficient-funds path
    printf '3\nOPEN C 5\nDEPOSIT 5 10\nWITHDRAW 5 999\n' | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))

    if [ $PASS -eq $TOTAL ]; then
        echo "{\"output\": \"All crash tests passed ($PASS/$TOTAL)\"}"
        exit 0
    else
        echo "{\"output\": \"Some crash tests failed ($PASS/$TOTAL)\"}"
        exit 1
    fi
fi
