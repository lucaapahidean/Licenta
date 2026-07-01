#include "savings.h"

Savings::Savings(int id) : Account(id) {}

void Savings::applyInterest() {
    // TODO: add 5% simple interest to the balance, floored to whole units.
    // Integer arithmetic already floors, so:  balance_ += balance_ * 5 / 100;
    //
    // Note how this override differs from Checking::applyInterest — same
    // signature, different behaviour. That is polymorphism: Bank::applyInterest
    // calls applyInterest() on each Account* without knowing the concrete type.
}
