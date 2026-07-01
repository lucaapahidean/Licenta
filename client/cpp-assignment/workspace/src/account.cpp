#include "account.h"

Account::Account(int id) : id_(id), balance_(0) {}

int Account::id() const { return id_; }

long long Account::balance() const { return balance_; }

void Account::deposit(long long amount) {
    balance_ += amount;
}

bool Account::withdraw(long long amount) {
    // TODO: enforce the account invariant "you cannot withdraw more than you
    // have":
    //   - if `amount` is greater than the current balance, change nothing and
    //     return false;
    //   - otherwise subtract `amount` from the balance and return true.
    (void)amount;  // remove this line once you use `amount`
    return false;
}
