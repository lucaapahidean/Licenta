#include <stdio.h>
#include <stdlib.h>
#include <math.h>

double mean(const double *values, int n) {
    double sum = 0.0;
    for (int i = 0; i < n; i++) {
        sum += values[i];
    }
    return sum / n;
}

double standard_deviation(const double *values, int n) {
    double m = mean(values, n);
    double sum_sq = 0.0;
    for (int i = 0; i < n; i++) {
        double diff = values[i] - m;
        sum_sq += diff * diff;
    }
    return sqrt(sum_sq / n);
}

int main() {
    int n;
    if (scanf("%d", &n) != 1 || n <= 0) {
        return 0;
    }

    double *values = malloc((size_t)n * sizeof(double));
    if (values == NULL) {
        return 1;
    }

    for (int i = 0; i < n; i++) {
        if (scanf("%lf", &values[i]) != 1) {
            free(values);
            return 0;
        }
    }

    printf("%.2f\n", standard_deviation(values, n));

    free(values);
    return 0;
}
