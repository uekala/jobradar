import sys; sys.path.insert(0, "jobradar")
from app.automation import notify_result
jobs = [{"id": f"s{n}", "title": f"Erfundene Stelle {n}", "company": "Muster GmbH", "location": "Musterstadt", "score": 80 + n} for n in range(int(sys.argv[1]))]
print("gemeldet", notify_result({"run": {"status": "success" if jobs else "failed"}, "errors": ["Quelle: HTTP 500"], "new_jobs": jobs}, {"notify_service": "", "notify_min_score": 70}))
