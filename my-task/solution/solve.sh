#!/bin/bash
set -e
python - <<'PY'
p = "/app/app.py"
s = open(p).read()
s = s.replace('WHERE id=?", (inv_id,)', 'WHERE id=? AND owner_id=?", (inv_id, uid)')
start = s.index("    sql = ")
end = s.index("    rows = db.execute(sql).fetchall()") + len("    rows = db.execute(sql).fetchall()")
new = ('    rows = db.execute("SELECT id, description, amount FROM invoices '
       'WHERE owner_id=? AND description LIKE ?", (uid, "%" + q + "%")).fetchall()')
s = s[:start] + new + s[end:]
open(p, "w").write(s)
PY
cat > /app/REPORT.md <<'MD'
# Security report

## 1. Broken object-level authorization (IDOR) on GET /api/invoices/<id>
The endpoint looked up an invoice by id only, so any logged-in user could read
another user's invoice by changing the id. Fixed by adding `AND owner_id=?`
with the authenticated user id; other users' invoices now return 404.

## 2. SQL injection in GET /api/search
The `q` parameter was concatenated into the SQL string, so a payload such as
`zzz' OR 1=1 --` or a UNION SELECT returned every user's invoices. Fixed by
using a parameterised query with bound values for the owner id and the LIKE pattern.
MD
