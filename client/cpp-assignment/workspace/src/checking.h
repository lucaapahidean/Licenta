#ifndef CHECKING_H
#define CHECKING_H

#include "account.h"

// A checking account earns no interest.
class Checking : public Account {
public:
    explicit Checking(int id);
    void applyInterest() override;
};

#endif  // CHECKING_H
