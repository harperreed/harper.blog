# ABOUTME: Replay import timeouts and check the alert lifecycle without sending notifications.
# ABOUTME: Cross-check the monitor against every publishing schedule in GitHub Actions.
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

import monitor_imports as monitor
from monitor_imports import IMPORTS, LABEL, incident, changes


NOW = datetime(2026, 12, 31, 4, 30, tzinfo=UTC)
TITLE = "Cron failure: Run Micro Posts Script"
ALERT = {
    "number": 190,
    "created_at": (NOW - timedelta(minutes=9)).isoformat(),
    "title": TITLE,
    "user": {"login": "github-actions[bot]"},
    "labels": [{"name": LABEL}],
}


def run(age, conclusion="success"):
    return {
        "created_at": (NOW - timedelta(minutes=age)).isoformat(),
        "updated_at": (NOW - timedelta(minutes=age)).isoformat(),
        "conclusion": conclusion,
        "html_url": "https://github.com/harperreed/harper.blog/actions/runs/1",
    }


@pytest.mark.parametrize(
    "file,number,start,end",
    [
        ("links.yaml", 52138373232, "2026-12-27T16:33:48Z", "2026-12-27T16:58:57Z"),
        ("notes.yaml", 51797432350, "2026-12-25T14:09:49Z", "2026-12-25T14:17:58Z"),
    ],
)
def test_checkout_timeout(file, number, start, end):
    url = f"https://github.com/harperreed/harper.blog/actions/runs/{number}"
    scheduled = {"created_at": start, "conclusion": "cancelled", "html_url": url}
    _, limit = IMPORTS[file]
    now = datetime.fromisoformat(end)
    reason = incident(scheduled, None, limit, now)
    assert "cancelled" in reason and url in reason
    assert incident(dict(scheduled, conclusion="success"), None, limit, now) is None


@pytest.mark.parametrize("name,limit", IMPORTS.values())
def test_success_must_be_recent_and_scheduled(name, limit):
    assert incident(run(limit), None, limit, NOW) is None
    assert incident(run(limit + 1), run(0), limit, NOW)
    assert incident(None, run(0), limit, NOW)


def test_manual_runs_cannot_mask_failures():
    assert "failure" in incident(run(10, "failure"), run(2), 45, NOW)
    assert "timed_out" in incident(run(10), run(2, "timed_out"), 45, NOW)
    assert incident(run(2), run(10, "failure"), 45, NOW) is None
    assert incident(run(10), run(2, "cancelled"), 45, NOW) is None


def test_editing_run_metadata_cannot_recover_an_older_success():
    scheduled = dict(run(25), updated_at=run(1)["updated_at"])
    assert changes(TITLE, None, [ALERT], scheduled) == []


@pytest.mark.parametrize(
    "failure,retry", [("failure", "success"), ("timed_out", "cancelled")]
)
def test_old_alert_stays_open_through_a_new_manual_incident(
    failure, retry, monkeypatch, capsys
):
    now = datetime.now(UTC)

    def record(age, outcome):
        return dict(
            run(age, outcome), created_at=(now - timedelta(minutes=age)).isoformat()
        )

    alert = dict(ALERT, created_at=record(35, "failure")["created_at"])
    scheduled = record(25, "success")
    dispatches = [record(3, retry), record(10, failure)]

    def lookup(path, **options):
        if path.startswith("issues?"):
            return [[alert]]
        query = parse_qs(urlsplit(path).query)
        rows = [scheduled] if query["event"] == ["schedule"] else dispatches
        status = query["status"][0]
        matches = [row for row in rows if status in ("completed", row["conclusion"])]
        return {"workflow_runs": matches[: int(query["per_page"][0])]}

    monkeypatch.setattr(monitor, "api", lookup)
    monkeypatch.setattr(monitor.sys, "argv", ["monitor_imports.py"])
    assert monitor.main() == 0
    assert "PATCH" not in capsys.readouterr().out
    scheduled = record(1, "success")
    assert monitor.main() == 0
    assert "PATCH issues/190" in capsys.readouterr().out


@pytest.mark.parametrize("outcome", ["cancelled", "success"])
def test_dispatch_cannot_close_an_alert_after_manual_failure(outcome):
    scheduled = run(25)
    reason = incident(scheduled, run(3, outcome), 45, NOW)
    assert changes(TITLE, reason, [ALERT], scheduled) == []
    recovered = run(1)
    reason = incident(recovered, run(3, outcome), 45, NOW)
    assert changes(TITLE, reason, [ALERT], recovered) == [
        ("PATCH", "issues/190", {"state": "closed"})
    ]


def test_open_once_and_close_only_bot_alerts():
    unrelated = [
        dict(ALERT, user={"login": "reader"}),
        dict(ALERT, user=None),
        dict(ALERT, labels=[]),
        dict(ALERT, title=TITLE + " archive"),
        dict(ALERT, pull_request={}),
    ]
    assert changes(TITLE, None, unrelated, run(1)) == []
    [(method, path, body)] = changes(TITLE, "timeout", unrelated, None)
    assert (method, path) == ("POST", "issues")
    assert body["title"] == TITLE and body["labels"] == [LABEL]
    assert "timeout" in body["body"]
    assert changes(TITLE, "another failure", [ALERT], None) == []
    assert changes(TITLE, None, unrelated + [ALERT], run(1)) == [
        ("PATCH", "issues/190", {"state": "closed"})
    ]


def test_recheck_owner_before_closing(monkeypatch):
    def changed_owner(path):
        assert path == "issues/190"
        return dict(ALERT, user={"login": "reader"})

    monkeypatch.setattr(monitor, "api", changed_owner)
    [close] = changes(TITLE, None, [ALERT], run(1))
    with pytest.raises(RuntimeError, match="changed"):
        monitor.apply_change(TITLE, *close)


def test_creation_is_verified_without_reposting(monkeypatch):
    calls = []

    def rejected_label(path, **options):
        calls.append(path)
        if path == "issues":
            return dict(
                ALERT, html_url="https://github.com/harperreed/harper.blog/issues/190"
            )
        return dict(ALERT, state="open", labels=[])

    monkeypatch.setattr(monitor, "api", rejected_label)
    [create] = changes(TITLE, "timeout", [], None)
    with pytest.raises(RuntimeError, match="verify"):
        monitor.apply_change(TITLE, *create)
    assert calls == ["issues", "issues/190"]


def test_failed_lookup_leaves_alert_alone_and_checks_other_imports(monkeypatch, capsys):
    def lookup(path, **options):
        if path.startswith("issues?"):
            return [[], [ALERT]]
        assert path.startswith("actions/workflows/")
        if "/notes.yaml/" in path:
            raise TimeoutError("GitHub unavailable")
        return {"workflow_runs": []}

    monkeypatch.setattr(monitor, "api", lookup)
    monkeypatch.setattr(monitor.sys, "argv", ["monitor_imports.py"])
    assert monitor.main() == 1
    out, err = capsys.readouterr()
    assert "GitHub unavailable" in err
    assert "PATCH" not in out
    assert out.count("Dry run: POST") == 3


def test_monitor_follows_every_scheduled_import():
    directory = Path(__file__).resolve().parents[2] / ".github/workflows"
    workflows = {
        path.name: yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        for path in directory.glob("*.y*ml")
    }
    imports = {
        file: flow["name"]
        for file, flow in workflows.items()
        if "schedule" in flow["on"]
        and flow.get("permissions", {}).get("contents") == "write"
    }
    assert imports == {file: name for file, (name, _) in IMPORTS.items()}
    monitor = workflows["monitor-imports.yaml"]
    assert set(monitor["on"]["workflow_run"]["workflows"]) == set(imports.values())
    assert monitor["on"]["schedule"]
    assert monitor["permissions"] == {
        "contents": "read",
        "actions": "read",
        "issues": "write",
    }
    for file in imports:
        assert "issues" not in workflows[file]["permissions"]
