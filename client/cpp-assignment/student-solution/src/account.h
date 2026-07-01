#ifndef ACCOUNT_H
#define ACCOUNT_H

// Abstract base class for every bank account.
//
// It owns the *encapsulated* balance (subclasses touch it only through the
// protected member) and declares a pure virtual interest policy, so each
// concrete account type decides how interest applies to it (polymorphism).
class Account {
public:
    explicit Account(int id);
    virtual ~Account() = default;

    int id() const;
    long long balance() const;

    // Add `amount` to the balance.
    void deposit(long long amount);

    // Withdraw `amount` only when the balance is sufficient.
    // Returns true on success, false (leaving the balance unchanged) otherwise.
    bool withdraw(long long amount);

    // Apply this account's interest policy. Pure virtual: a concrete subclass
    // MUST override it (that is what makes Account abstract).
    virtual void applyInterest() = 0;

protected:
    int id_;
    long long balance_;
};

#endif  // ACCOUNT_H
