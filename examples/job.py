"""Submit one job, print the ID immediately and check for a final reply.

python examples/job.py demo 'hello'
python examples/job.py --resume job_...
"""

import argparse
import os
import time
import uuid

import httpx
from dotenv import dotenv_values

parser = argparse.ArgumentParser(description="Ask an agent asynchronously, or resume polling.")
parser.add_argument("agent", nargs="?")
parser.add_argument("prompt", nargs="?")
parser.add_argument("--resume", metavar="JOB_ID")
args = parser.parse_args()
if args.resume:
    if (
        args.agent
        or args.prompt
        or not args.resume.startswith("job_")
        or not args.resume[4:].isalnum()
    ):
        parser.error("Use --resume with an existing job ID only.")
elif not (args.agent and args.prompt):
    parser.error("Specify an agent and prompt, or --resume JOB_ID.")

key = os.getenv("PAA_API_KEY") or dotenv_values(".env", interpolate=False)["PAA_API_KEY"]
with httpx.Client(
    base_url="http://127.0.0.1:8787/v1/",
    headers={"Authorization": f"Bearer {key}"},
    trust_env=False,
) as client:
    job_id = args.resume
    if not job_id:
        response = client.post(
            "jobs",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            json={"agent": args.agent, "prompt": args.prompt},
        )
        response.raise_for_status()
        job_id = response.json()["id"]
    print(f"Checking {job_id}. Press Ctrl+C to stop polling.", flush=True)
    while True:
        job = client.get("jobs/" + job_id).raise_for_status().json()
        if job["status"] == "completed":
            print(job["reply"])
            break
        if job["status"] in ("expired", "failed"):
            raise SystemExit(
                f"{job_id} ended with {job['error']}. Check the agent before retrying."
            )
        time.sleep(2)
