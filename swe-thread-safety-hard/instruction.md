# Thread-Safe Banking

You are provided with `bank.py` in your workspace. It contains an `Account` class and a `transfer(from_acc, to_acc, amount)` function.

Currently, the `transfer` function uses naive nested locking. When multiple threads process transfers simultaneously (e.g., A -> B and B -> A), it deadlocks.

**Your Task:**
Modify the `transfer` function in `bank.py` so that it is thread-safe and **never deadlocks** under concurrency.

**Constraints:**
1. You MUST use fine-grained locking (`Account.lock`).
2. You MAY NOT introduce a global lock.
3. Total balance must remain consistent.
