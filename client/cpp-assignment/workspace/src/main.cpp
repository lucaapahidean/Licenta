// Assignment: Bank Accounts (OOP — inheritance & polymorphism)
//
// Model bank accounts with a class hierarchy and process commands from stdin.
// See README.md for the full specification and the input/output format.
//
// Suggested design:
//   class Account {            // abstract base — owns the encapsulated balance
//       ...
//       virtual void applyInterest() = 0;   // polymorphic interest policy
//   };
//   class Checking : public Account { ... }; // no interest
//   class Savings  : public Account { ... }; // 5% simple interest, floored
//
// Build: g++ -std=c++17 -Wall -Werror -o solution src/*.cpp
// Run:   ./solution < input.txt

#include <iostream>

int main() {
    // TODO: read Q, then process each command and print the required output.
    return 0;
}
