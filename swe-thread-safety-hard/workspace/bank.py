import threading
import time

class Account:
    def __init__(self, account_id: int, initial_balance: float):
        self.id = account_id
        self.balance = initial_balance
        self.lock = threading.Lock()

def transfer(from_acc: Account, to_acc: Account, amount: float) -> bool:
    with from_acc.lock:
        time.sleep(0.001) 
        with to_acc.lock:
            if from_acc.balance >= amount:
                from_acc.balance -= amount
                to_acc.balance += amount
                return True
    return False
