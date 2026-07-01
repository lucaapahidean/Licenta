// Assignment: Bank Accounts (OOP — inheritance & polymorphism)
//
// This driver is already written for you: it reads Q commands from stdin and
// calls into the Bank class. Your job is to complete the two TODOs in
// account.cpp (Account::withdraw) and savings.cpp (Savings::applyInterest).
//
// See README.md for the full specification and input/output format.
//
// Build: g++ -std=c++17 -Wall -Werror -o solution src/*.cpp
// Run:   ./solution < input.txt

#include <iostream>
#include <string>

#include "bank.h"

int main() {
    int q;
    if (!(std::cin >> q)) {
        return 0;
    }

    Bank bank;

    for (int i = 0; i < q; ++i) {
        std::string cmd;
        std::cin >> cmd;

        if (cmd == "OPEN") {
            std::string type;
            int id;
            std::cin >> type >> id;
            bank.open(type, id);
        } else if (cmd == "DEPOSIT") {
            int id;
            long long amount;
            std::cin >> id >> amount;
            bank.deposit(id, amount);
        } else if (cmd == "WITHDRAW") {
            int id;
            long long amount;
            std::cin >> id >> amount;
            if (!bank.withdraw(id, amount)) {
                std::cout << id << " DENIED\n";
            }
        } else if (cmd == "INTEREST") {
            bank.applyInterest();
        } else if (cmd == "BALANCE") {
            int id;
            std::cin >> id;
            std::cout << id << " " << bank.balance(id) << "\n";
        }
    }

    return 0;
}
