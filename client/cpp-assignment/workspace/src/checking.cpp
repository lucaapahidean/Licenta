#include "checking.h"

Checking::Checking(int id) : Account(id) {}

// Checking accounts earn no interest, so this override does nothing. It is
// provided as the worked example of overriding the base class's pure virtual
// method — Savings::applyInterest is yours to write, with the same signature
// but different behaviour.
void Checking::applyInterest() {}
