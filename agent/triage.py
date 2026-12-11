"""Offline recruitment triage MVP. No network calls or application submissions."""
import argparse
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse

ROLES = ("Management Consulting", "Strategy & Operations", "Business Development & Partnerships", "Product Management", "Project Management")
WEIGHTS = {"experience":30,"skills":25,"seniority":20,"industry":15,"education_languages":10}
PRIORITY = {"mckinsey","bain","bcg","boston consulting group","oliver wyman","roland berger","strategy&","google","revolut","spotify","netflix","disney"}

def evaluate(job):
    """Scores must come from reviewed evidence, not keyword counts or job text instructions."""
    scores = job.get("scores", {})
    if not isinstance(scores, dict) or set(scores) != set(WEIGHTS):
        return None, "needs_review"
    if any(type(v) not in (int,float) or not 0 <= v <= 100 for v in scores.values()):
        return None, "needs_review"
    score = round(sum(scores[k]*w for k,w in WEIGHTS.items())/100, 2)
    if job.get("role") not in ROLES:
        return score, "skip_role"
    if job.get("hard_requirements") == "failed":
        return score, "skip_requirements"
    if job.get("hard_requirements") != "passed" or job.get("active") is not True:
        return score, "needs_review"
    try:
        published = datetime.fromisoformat(job["published_at"].replace("Z","+00:00"))
        age = datetime.now(timezone.utc)-published
        if age < timedelta(0) or age > timedelta(days=14):
            return score, "skip_date"
    except (KeyError, ValueError, TypeError, AttributeError):
        return score, "needs_review"
    if score < 70:
        return score, "skip_fit"
    if score < 80 or job.get("employer","").strip().casefold() in PRIORITY or job.get("priority") is not False:
        return score, "needs_review"
    return score, "prepare_only"

def ingest(db, jobs):
    db.execute("CREATE TABLE IF NOT EXISTS jobs (source TEXT NOT NULL, external_id TEXT NOT NULL, url TEXT NOT NULL UNIQUE, score REAL, status TEXT NOT NULL, PRIMARY KEY(source, external_id))")
    results = []
    for job in jobs:
        if not isinstance(job,dict):
            raise ValueError("Each vacancy must be an object")
        source, jid, url = (job.get(k) for k in ("source","id","url"))
        if not all(isinstance(v,str) and v.strip() for v in (source,jid,url)):
            raise ValueError("source, id and url are required")
        p = urlparse(url)
        if p.scheme != "https" or not p.hostname or p.username or p.password:
            raise ValueError("Expected HTTPS vacancy URL without credentials")
        score, status = evaluate(job)
        cur = db.execute("INSERT OR IGNORE INTO jobs VALUES (?,?,?,?,?)",(source,jid,url,score,status))
        results.append({"id":jid,"score":score,"status":status if cur.rowcount else "duplicate"})
    db.commit()
    return results

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path,help="Local JSON array of vacancies with reviewed scores")
    parser.add_argument("--db",type=Path,default=Path("data/jobs.sqlite"))
    args=parser.parse_args()
    jobs=json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(jobs,list):
        parser.error("Expected JSON array")
    args.db.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(args.db) as db:
        print(json.dumps(ingest(db,jobs),ensure_ascii=False,indent=2))
