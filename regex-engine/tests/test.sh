#!/bin/bash
mkdir -p /logs/verifier
cd /app
python /tests/verify.py > /logs/verifier/details.txt 2>&1
[ -f /logs/verifier/reward.txt ] || echo 0 > /logs/verifier/reward.txt
