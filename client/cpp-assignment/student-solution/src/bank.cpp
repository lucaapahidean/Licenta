#include "bank.h"

#include "checking.h"
#include "savings.h"

void Bank::open(const std::string& type, int id) {
    if (type == "S") {
        accounts_[id] = std::make_unique<Savings>(id);
    } else {
        accounts_[id] = std::make_unique<Checking>(id);
    }
}

void Bank::deposit(int id, long long amount) {
    accounts_[id]->deposit(amount);
}

bool Bank::withdraw(int id, long long amount) {
    return accounts_[id]->withdraw(amount);
}

void Bank::applyInterest() {
    // Polymorphic dispatch: we hold Account pointers and call applyInterest()
    // without caring whether each one is a Checking or a Savings.
    for (auto& entry : accounts_) {
        entry.second->applyInterest();
    }
}

long long Bank::balance(int id) const {
    return accounts_.at(id)->balance();
}
