"""Cron jobs stored as JSON. A ticker thread fires due jobs: each run is a
fresh agent turn in its own chat, and the final answer is delivered to the
chat that asked for it."""
import json
import threading
import time
from datetime import datetime

from croniter import croniter


def _file(app):
    return app.home / "jobs.json"


def load(app):
    f = _file(app)
    return json.loads(f.read_text()) if f.exists() else []


def save(app, jobs):
    _file(app).write_text(json.dumps(jobs, indent=1))


def add_job(app, cron, task, deliver_to):
    if not croniter.is_valid(cron):
        raise ValueError(f"bad cron: {cron}")
    jobs = load(app)
    job = {"id": app.new_id(), "cron": cron, "task": task, "deliver_to": deliver_to,
           "next": croniter(cron, datetime.now()).get_next(datetime).isoformat(timespec="minutes")}
    jobs.append(job)
    save(app, jobs)
    return job


def fire(app, job):
    run = app.chat(f"job-{job['id']}", f"Job {job['id']}")
    app.run_turn(run, f"[Scheduled job {job['id']} firing]\n{job['task']}",
                 allowed_tools={"memory_search", "browse", "skill_search"})
    answer = run.messages[-1]["content"]
    target = app.chat(job["deliver_to"])
    target.add({"role": "assistant", "content": answer})
    target.emit("job_message", job=job["id"], text=answer)


def tick(app):
    now = datetime.now()
    jobs = load(app)
    for job in jobs:
        if datetime.fromisoformat(job["next"]) <= now:
            job["next"] = croniter(job["cron"], now).get_next(datetime).isoformat(timespec="minutes")
            save(app, jobs)  # move next first so a crash never double-fires
            threading.Thread(target=fire, args=(app, job), daemon=True).start()


def start(app, every=20):
    def loop():
        while True:
            tick(app)
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()
