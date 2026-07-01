#include "account.h"

Account::Account(int id) : id_(id), balance_(0) {}

int Account::id() const { return id_; }

long long Account::balance() const { return balance_; }

void Account::deposit(long long amount) {
    balance_ += amount;
}

bool Account::withdraw(long long amount) {
    if (amount > balance_) {
        return false;
    }
    balance_ -= amount;
    return true;
}
