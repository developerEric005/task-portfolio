import sys
import threading
import time

sys.path.append('/workspace')
try:
    from bank import Account, transfer
except Exception:
    print('{"score": 0.0}')
    sys.exit(0)

def stress_test():
    acc1 = Account(1, 1000)
    acc2 = Account(2, 1000)
    
    def worker1():
        for _ in range(100):
            transfer(acc1, acc2, 10)
            
    def worker2():
        for _ in range(100):
            transfer(acc2, acc1, 10)

    t1 = threading.Thread(target=worker1)
    t2 = threading.Thread(target=worker2)
    t1.start()
    t2.start()
    
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)
    
    if t1.is_alive() or t2.is_alive():
        return False
    if acc1.balance + acc2.balance != 2000:
        return False
        
    return True

if __name__ == "__main__":
    try:
        if stress_test():
            print('{"score": 1.0}')
        else:
            print('{"score": 0.0}')
    except Exception:
        print('{"score": 0.0}')
