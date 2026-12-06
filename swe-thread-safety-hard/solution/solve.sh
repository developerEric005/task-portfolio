#!/bin/bash
cat << 'PY_EOF' > /workspace/bank.py
import threading
import time

class Account:
    def __init__(self, account_id: int, initial_balance: float):
        self.id = account_id
        self.balance = initial_balance
        self.lock = threading.Lock()

def transfer(from_acc: Account, to_acc: Account, amount: float) -> bool:
    first_lock = from_acc if from_acc.id < to_acc.id else to_acc
    second_lock = to_acc if from_acc.id < to_acc.id else from_acc

    with first_lock.lock:
        time.sleep(0.001)
        with second_lock.lock:
            if from_acc.balance >= amount:
                from_acc.balance -= amount
                to_acc.balance += amount
                return True
    return False
PY_EOF
