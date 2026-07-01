#include "savings.h"

Savings::Savings(int id) : Account(id) {}

void Savings::applyInterest() {
    // 5% simple interest, floored to whole units (integer arithmetic floors).
    balance_ += balance_ * 5 / 100;
}
