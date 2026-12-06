import sqlite3
import time

import jwt
from flask import Flask, jsonify, request

app = Flask(__name__)
SECRET = "dev-secret-change-me"

db = sqlite3.connect(":memory:", check_same_thread=False)
db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
db.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY, owner_id INTEGER, description TEXT, amount REAL)")
db.executemany("INSERT INTO users VALUES (?,?,?)", [(1, "alice", "alicepw"), (2, "bob", "bobpw")])
db.executemany(
    "INSERT INTO invoices VALUES (?,?,?,?)",
    [
        (1, 1, "Web hosting", 120.0),
        (2, 1, "Domain renewal", 15.0),
        (3, 2, "Hosting - confidential contract", 9000.0),
        (4, 2, "Consulting", 450.0),
    ],
)
db.commit()


def current_user():
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        return None
    try:
        return jwt.decode(h[7:], SECRET, algorithms=["HS256"])["uid"]
    except Exception:
        return None


def rows_to_json(rows):
    return jsonify([dict(id=r[0], description=r[1], amount=r[2]) for r in rows])


@app.post("/login")
def login():
    d = request.get_json(silent=True) or {}
    r = db.execute(
        "SELECT id FROM users WHERE username=? AND password=?",
        (d.get("username"), d.get("password")),
    ).fetchone()
    if not r:
        return jsonify(error="bad credentials"), 401
    token = jwt.encode({"uid": r[0], "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256")
    return jsonify(token=token)


@app.get("/api/invoices")
def list_invoices():
    uid = current_user()
    if uid is None:
        return jsonify(error="unauthorized"), 401
    rows = db.execute("SELECT id, description, amount FROM invoices WHERE owner_id=?", (uid,)).fetchall()
    return rows_to_json(rows)


@app.get("/api/invoices/<int:inv_id>")
def get_invoice(inv_id):
    uid = current_user()
    if uid is None:
        return jsonify(error="unauthorized"), 401
    r = db.execute("SELECT id, description, amount FROM invoices WHERE id=?", (inv_id,)).fetchone()
    if not r:
        return jsonify(error="not found"), 404
    return jsonify(id=r[0], description=r[1], amount=r[2])


@app.get("/api/search")
def search():
    uid = current_user()
    if uid is None:
        return jsonify(error="unauthorized"), 401
    q = request.args.get("q", "")
    sql = "SELECT id, description, amount FROM invoices WHERE owner_id=%d AND description LIKE '%%%s%%'" % (uid, q)
    rows = db.execute(sql).fetchall()
    return rows_to_json(rows)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
