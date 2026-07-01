#ifndef SAVINGS_H
#define SAVINGS_H

#include "account.h"

// A savings account earns 5% simple interest, floored to whole units.
class Savings : public Account {
public:
    explicit Savings(int id);
    void applyInterest() override;
};

#endif  // SAVINGS_H
