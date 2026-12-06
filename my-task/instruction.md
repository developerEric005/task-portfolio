# Fix the vulnerable invoice API

A small Flask invoice API lives in `/app/app.py` and listens on port 5000.
Users log in with `POST /login` and receive a bearer token. Each user must only
ever see their own invoices.

The service has security vulnerabilities that let one user read another user's data.

Your job:

1. Find the vulnerabilities in `/app/app.py`.
2. Fix them in place. Do not change any route, request format, or response format;
   legitimate behaviour must keep working exactly as before.
3. Write `/app/REPORT.md` describing each vulnerability you found (what it is,
   which endpoint, how it can be exploited) and how you fixed it.

Your fix is checked by restarting the app from `/app/app.py` and testing it
with both legitimate requests and attack attempts.
