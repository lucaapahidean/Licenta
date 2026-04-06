#include <stdio.h>

/*
 * Assignment: Array Sum
 *
 * Read N numbers from stdin and print their sum.
 *
 * Input format:
 *   Line 1: integer N (number of elements)
 *   Line 2: N space-separated integers
 *
 * Output format:
 *   A single integer: the sum of the N numbers
 *
 * Example:
 *   Input:        Output:
 *   3             6
 *   1 2 3
 *
 * Compile: gcc -Wall -Werror -o solution src/main.c -lm
 * Run:     ./solution
 */

int main() {
    int n;
    scanf("%d", &n);

    int sum = 0;
    for (int i = 0; i < n; i++) {
        int x;
        scanf("%d", &x);
        sum += x;
    }

    printf("%d\n", sum);
    return 0;
}
