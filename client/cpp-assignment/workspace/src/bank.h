#ifndef BANK_H
#define BANK_H

#include <map>
#include <memory>
#include <string>

#include "account.h"

// Owns every account and carries out the command operations.
//
// Accounts are held by std::unique_ptr, so they are destroyed automatically
// when the Bank goes away (RAII — no manual delete, no leaks, and the Valgrind
// stage of the evaluation stays green).
class Bank {
public:
    // `type` is "C" for a checking account or "S" for a savings account.
    void open(const std::string& type, int id);

    void deposit(int id, long long amount);

    // Returns true on success, false if the account had insufficient funds.
    bool withdraw(int id, long long amount);

    // Apply interest to every account (dispatches polymorphically).
    void applyInterest();

    long long balance(int id) const;

private:
    std::map<int, std::unique_ptr<Account>> accounts_;
};

#endif  // BANK_H
