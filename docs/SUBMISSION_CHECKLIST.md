# Submission checklist (operator)

- [ ] Deploy repo (Dockerfile / uvicorn --workers 1) on persistent host
- [ ] GET /health → {"status":"ok"} over public HTTPS
- [ ] POST /decide {} → 400 {"error":"MISSING_FIELD"}
- [ ] replay_night0_http.py --base-url <deploy> → 7/7
- [ ] Submit form: base URL + repo + video link BEFORE 10:00 PM Dhaka
- [ ] No commits/redeploys after the deadline
- [ ] Service stays up through the evaluation window (48h minimum)
