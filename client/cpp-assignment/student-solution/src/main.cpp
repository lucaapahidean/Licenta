// Reference solution — Bank Accounts (OOP: inheritance & polymorphism).
//
// NOTE: this file is a reference only; it is not uploaded to the platform. It
// exists so the pipeline can be verified to award full credit (paste it into a
// workspace's src/main.cpp and submit).
//
// Build: g++ -std=c++17 -Wall -Werror -o solution src/*.cpp

#include <iostream>
#include <map>
#include <memory>
#include <string>

// Abstract base: owns the encapsulated balance; each subclass supplies its own
// interest policy via the pure virtual applyInterest().
class Account {
public:
    explicit Account(int id) : id_(id), balance_(0) {}
    virtual ~Account() = default;

    int id() const { return id_; }
    long long balance() const { return balance_; }

    void deposit(long long amount) { balance_ += amount; }

    // Withdraw amount; returns false and changes nothing if funds are short.
    bool withdraw(long long amount) {
        if (amount > balance_) {
            return false;
        }
        balance_ -= amount;
        return true;
    }

    virtual void applyInterest() = 0;

protected:
    int id_;
    long long balance_;
};

// Checking accounts earn no interest.
class Checking : public Account {
public:
    explicit Checking(int id) : Account(id) {}
    void applyInterest() override {}
};

// Savings accounts earn 5% simple interest, floored to whole units.
class Savings : public Account {
public:
    explicit Savings(int id) : Account(id) {}
    void applyInterest() override { balance_ += balance_ * 5 / 100; }
};

int main() {
    int q;
    if (!(std::cin >> q)) {
        return 0;
    }

    // unique_ptr owns each account, so everything is freed at exit (no leaks —
    // the Valgrind stage stays green).
    std::map<int, std::unique_ptr<Account>> accounts;

    for (int i = 0; i < q; ++i) {
        std::string cmd;
        std::cin >> cmd;

        if (cmd == "OPEN") {
            std::string type;
            int id;
            std::cin >> type >> id;
            if (type == "S") {
                accounts[id] = std::make_unique<Savings>(id);
            } else {
                accounts[id] = std::make_unique<Checking>(id);
            }
        } else if (cmd == "DEPOSIT") {
            int id;
            long long amount;
            std::cin >> id >> amount;
            accounts[id]->deposit(amount);
        } else if (cmd == "WITHDRAW") {
            int id;
            long long amount;
            std::cin >> id >> amount;
            if (!accounts[id]->withdraw(amount)) {
                std::cout << id << " DENIED\n";
            }
        } else if (cmd == "INTEREST") {
            // Polymorphic dispatch: each account applies its own policy.
            for (auto& entry : accounts) {
                entry.second->applyInterest();
            }
        } else if (cmd == "BALANCE") {
            int id;
            std::cin >> id;
            std::cout << id << " " << accounts[id]->balance() << "\n";
        }
    }

    return 0;
}
