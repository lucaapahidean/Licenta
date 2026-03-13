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

# Try valgrind if available, otherwise do a basic check
if command -v valgrind &> /dev/null; then
    echo "Running valgrind memory check..."
    
    # Run with the first test case
    RESULT=$(echo "3
1 2 3" | valgrind --leak-check=full --error-exitcode=42 ./solution 2>&1)
    VALGRIND_EXIT=$?
    
    if [ $VALGRIND_EXIT -eq 42 ]; then
        # Memory errors detected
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
    
    # Test with empty input
    echo "0" | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))
    
    # Test with large input
    python3 -c "print(1000); print(' '.join(['1']*1000))" | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))
    
    # Test with negative numbers
    echo "3
-1 -2 -3" | timeout 5 ./solution > /dev/null 2>&1 && PASS=$((PASS + 1))
    
    if [ $PASS -eq $TOTAL ]; then
        echo "{\"output\": \"All crash tests passed ($PASS/$TOTAL)\"}"
        exit 0
    else
        echo "{\"output\": \"Some crash tests failed ($PASS/$TOTAL)\"}"
        exit 1
    fi
fi
