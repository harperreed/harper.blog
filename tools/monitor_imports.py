# ABOUTME: Reconcile bot-owned import alerts with completed GitHub Actions runs.
# ABOUTME: Run from this repository with uv run --no-project tools/monitor_imports.py.
import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

# Allow for delayed schedules, especially near the top of the hour.
# Each limit is the maximum age in minutes of a completed scheduled run.
IMPORTS = {
    "notes.yaml": ("Run Micro Posts Script", 45),
    "links.yaml": ("Run Starred Links Script", 90),
    "grab_goodreads.yaml": ("Run Goodreads Read Script", 30 * 60),
    "grab_spotify_saved_tracks.yaml": ("Run Spotify Tracks Script", 30 * 60),
}
LABEL = "automation-failure"


def incident(scheduled, manual, limit, now):
    """Only a recent scheduled success proves the schedule is working."""
    if scheduled is None:
        return "No completed scheduled run found on main."
    if scheduled["conclusion"] != "success":
        return (
            f"Scheduled run ended as {scheduled['conclusion']}. {scheduled['html_url']}"
        )
    # GitHub can change updated_at months after the job finished.
    started = datetime.fromisoformat(scheduled["created_at"])
    if now - started > timedelta(minutes=limit):
        return f"No recent scheduled success within {limit} minutes. Last success: {scheduled['html_url']}"
    if (
        manual
        and manual["conclusion"] in ("failure", "timed_out")
        and datetime.fromisoformat(manual["created_at"]) > started
    ):
        return f"Manual run ended as {manual['conclusion']}. {manual['html_url']}"
    return None


def owns(issue, title):
    return (
        "pull_request" not in issue
        and issue["title"] == title
        and (issue.get("user") or {}).get("login") == "github-actions[bot]"
        and any(label["name"] == LABEL for label in issue["labels"])
    )


def changes(title, reason, issues, scheduled):
    alerts = [issue for issue in issues if owns(issue, title)]
    if reason:
        if alerts:
            return []
        body = (
            f"{reason}\n\nCheck the workflow logs and gotchas.md for recovery steps. "
            "The monitor closes this issue after a fresh scheduled success."
        )
        return [("POST", "issues", {"title": title, "labels": [LABEL], "body": body})]
    # A manual retry can hide a failed dispatch in the run list. Its success
    # cannot resolve that alert until the next scheduled import succeeds.
    recovered = datetime.fromisoformat(scheduled["created_at"])
    return [
        ("PATCH", f"issues/{issue['number']}", {"state": "closed"})
        for issue in alerts
        if recovered > datetime.fromisoformat(issue["created_at"])
    ]


def api(path, *, method="GET", payload=None, paginate=False):
    command = ["gh", "api", f"repos/{{owner}}/{{repo}}/{path}", "--method", method]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    if payload is not None:
        command.extend(["--input", "-"])
    output = subprocess.run(
        command,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=30,
        input=json.dumps(payload) if payload is not None else None,
    ).stdout
    return json.loads(output)


def latest(file, event, status="completed"):
    # Filter before limiting so a pending run cannot hide a completed failure.
    runs = api(
        f"actions/workflows/{file}/runs?branch=main&status={status}&event={event}&per_page=1"
    )["workflow_runs"]
    return runs[0] if runs else None


def latest_manual_failure(file):
    # A later manual retry must not hide a failure newer than the scheduled success.
    failures = (
        latest(file, "workflow_dispatch", status) for status in ("failure", "timed_out")
    )
    return max(filter(None, failures), key=lambda run: run["created_at"], default=None)


def apply_change(title, method, path, payload):
    if method == "PATCH" and not owns(api(path), title):
        raise RuntimeError(f"Alert changed before recovery: {path}")
    result = api(path, method=method, payload=payload)
    number = result["number"]
    print(f"{method} {result['html_url']}", flush=True)
    saved = api(f"issues/{number}")
    if saved["state"] != payload.get("state", "open") or not owns(saved, title):
        raise RuntimeError(f"Could not verify alert #{number}")


def main():
    parser = argparse.ArgumentParser(
        description="Preview import alerts. Reads GitHub through gh."
    )
    parser.add_argument(
        "--apply", action="store_true", help="Open or close bot alerts in Actions."
    )
    args = parser.parse_args()
    if args.apply and os.getenv("GITHUB_ACTIONS") != "true":
        parser.error("Only GitHub Actions may apply changes")
    errors = (subprocess.SubprocessError, OSError, ValueError, KeyError, RuntimeError)
    try:
        pages = api(f"issues?labels={LABEL}&state=open&per_page=100", paginate=True)
        issues = [issue for page in pages for issue in page]
    except errors as error:
        print(f"Cannot read alerts: {error}", file=sys.stderr)
        return 1

    failed = False
    for file, (name, limit) in IMPORTS.items():
        try:
            scheduled = latest(file, "schedule")
            reason = incident(
                scheduled,
                latest_manual_failure(file),
                limit,
                datetime.now(UTC),
            )
            print(f"{file}: {reason or 'healthy'}")
            title = f"Cron failure: {name}"
            for method, path, payload in changes(title, reason, issues, scheduled):
                if args.apply:
                    apply_change(title, method, path, payload)
                else:
                    print(f"Dry run: {method} {path} for {name}")
        except errors as error:
            print(f"{file}: cannot reconcile alerts: {error}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
