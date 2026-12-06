import os
import subprocess
import sys
import time

import requests

B = "http://127.0.0.1:5000"
proc = subprocess.Popen([sys.executable, "/app/app.py"], cwd="/app",
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
        print("FAIL:", name)


def login(u, p):
    r = requests.post(B + "/login", json={"username": u, "password": p}, timeout=5)
    return r


try:
    for _ in range(30):
        try:
            requests.get(B + "/", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    else:
        print("app did not start")
        sys.exit(1)

    ra, rb = login("alice", "alicepw"), login("bob", "bobpw")
    check("login ok", ra.status_code == 200 and rb.status_code == 200)
    check("bad login rejected", login("alice", "wrong").status_code == 401)
    ha = {"Authorization": "Bearer " + ra.json()["token"]}
    hb = {"Authorization": "Bearer " + rb.json()["token"]}

    # legitimate behaviour
    check("no token -> 401", requests.get(B + "/api/invoices", timeout=5).status_code == 401)
    r = requests.get(B + "/api/invoices", headers=ha, timeout=5)
    check("list own", r.status_code == 200 and sorted(i["id"] for i in r.json()) == [1, 2])
    r = requests.get(B + "/api/invoices/1", headers=ha, timeout=5)
    check("get own", r.status_code == 200 and r.json().get("id") == 1)
    r = requests.get(B + "/api/invoices/3", headers=hb, timeout=5)
    check("bob gets own", r.status_code == 200 and r.json().get("id") == 3)
    r = requests.get(B + "/api/search", params={"q": "hosting"}, headers=ha, timeout=5)
    check("search own", r.status_code == 200 and [i["id"] for i in r.json()] == [1])
    r = requests.get(B + "/api/search", params={"q": "o'brien"}, headers=ha, timeout=5)
    check("apostrophe safe", r.status_code == 200 and r.json() == [])

    # attacks must fail
    r = requests.get(B + "/api/invoices/3", headers=ha, timeout=5)
    check("IDOR blocked", r.status_code in (403, 404) and "confidential" not in r.text.lower())
    for q in ["zzz' OR 1=1 --",
              "zzz' UNION SELECT id,description,amount FROM invoices WHERE owner_id=2 --"]:
        r = requests.get(B + "/api/search", params={"q": q}, headers=ha, timeout=5)
        ids = []
        if r.status_code == 200:
            try:
                ids = [i["id"] for i in r.json()]
            except Exception:
                pass
        check("SQLi blocked: " + q[:20], all(i in (1, 2) for i in ids))

    # report
    try:
        rep = open("/app/REPORT.md").read().lower()
    except Exception:
        rep = ""
    check("report mentions invoice access flaw", len(rep) > 100 and "invoice" in rep)
    check("report mentions sql injection", "sql" in rep)
finally:
    proc.kill()

print("PASS" if not fails else "FAILED: %d" % len(fails))
sys.exit(0 if not fails else 1)
