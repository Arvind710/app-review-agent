"""One pulse per week: once a week is delivered, later runs for it stop."""
from typer.testing import CliRunner

from app_review_insights.publish.idempotency import IdempotencyManager, already_delivered, mark_delivered
from app_review_insights.storage.db import Storage


def test_marker_makes_a_week_delivered(tmp_path):
    s = Storage(db_path=str(tmp_path / "t.db"))
    assert not already_delivered(s, "2026-W51")
    mark_delivered(s, "2026-W51", "run_1", "2026-12-21T06:20:00+00:00")
    assert already_delivered(s, "2026-W51")
    assert not already_delivered(s, "2026-W52")


def test_weeks_delivered_before_the_marker_count_when_doc_and_draft_exist(tmp_path):
    s = Storage(db_path=str(tmp_path / "t.db"))
    ids = IdempotencyManager(s)
    ids.save_published_id("google_doc_id", "2026-W50", "run_1", "doc")
    assert not already_delivered(s, "2026-W50")  # Doc only: the email still has to go out
    ids.save_published_id("gmail_draft_id", "2026-W50", "run_1", "r-1")
    assert already_delivered(s, "2026-W50")


def test_run_stops_for_a_delivered_week_unless_forced(tmp_path, monkeypatch, caplog):
    import logging
    import cli
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("GROQ_API_KEY", "test_key")
    monkeypatch.setenv("MCP_API_KEY", "test_key")
    monkeypatch.setenv("RECIPIENT_EMAIL", "test@example.com")
    db = str(tmp_path / "t.db")
    mark_delivered(Storage(db_path=db), "2026-W50", "run_1", "2026-12-14T07:19:00+00:00")
    monkeypatch.setattr(cli, "Storage", lambda *a, **k: Storage(db_path=db))
    ran = []
    monkeypatch.setattr(cli.Pipeline, "run", lambda self, **kw: ran.append(kw))

    runner = CliRunner()
    result = runner.invoke(cli.app, ["run", "--week", "2026-W50"])
    assert result.exit_code == 0 and ran == []
    assert "already delivered" in caplog.text

    assert runner.invoke(cli.app, ["delivered", "--week", "2026-W50"]).output.strip() == "true"
    assert runner.invoke(cli.app, ["delivered", "--week", "2026-W51"]).output.strip() == "false"

    runner.invoke(cli.app, ["run", "--week", "2026-W50", "--force"])
    assert len(ran) == 1
