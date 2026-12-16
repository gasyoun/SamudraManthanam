"""The scheduled monitor must still report both probes when storage fails (#329)."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "health_monitor.py"


@pytest.fixture
def monitor(tmp_path, monkeypatch):
    monkeypatch.setenv("SAMUDRA_LOG_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("health_monitor", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_http_get", lambda _: (200, {"status": "ok"}))
    monkeypatch.setattr(module, "_http_post_json", lambda *_: (200, {"total": 1}))
    return module


def test_log_failure_preserves_recovery_and_resets_counter(monitor, capsys):
    Path(monitor.LOG_FILE).mkdir()  # an unopenable log, even under an admin account
    state = Path(monitor.STATE_FILE)
    state.write_text('{"consecutive_failures": 2}', encoding="utf-8")
    monitor.main()
    out, err = capsys.readouterr()
    assert "PASS | health ok" in out and "search ok" in out
    assert "PASS | health ok" in err and "RECOVERY after 2" in err
    assert "RECOVERY after 2" in Path(monitor.JOURNAL_FILE).read_text(encoding="utf-8")
    assert json.loads(state.read_text(encoding="utf-8"))["consecutive_failures"] == 0


def test_alert_survives_journal_failure_once(monitor, monkeypatch, capsys):
    Path(monitor.JOURNAL_FILE).mkdir()
    state = Path(monitor.STATE_FILE)
    state.write_text('{"consecutive_failures": 4}', encoding="utf-8")
    monkeypatch.setattr(monitor, "_http_post_json", lambda *_: (503, None))
    monitor.main()
    out, err = capsys.readouterr()
    assert "FAIL" in out and "search HTTP 503" in out
    assert monitor.JOURNAL_FILE in err and err.count("CRITICAL: 5") == 1
    assert json.loads(state.read_text(encoding="utf-8"))["consecutive_failures"] == 5


@pytest.mark.parametrize("mode", ["r", "w"])
def test_unavailable_state_does_not_hide_probes_or_overwrite_history(
    monitor, monkeypatch, capsys, mode
):
    state = Path(monitor.STATE_FILE)
    previous = '{"consecutive_failures": 2}'
    state.write_text(previous, encoding="utf-8")

    def fail_state(path, access="r", **kwargs):
        if path == monitor.STATE_FILE and access == mode:
            raise PermissionError("denied")
        return open(path, access, **kwargs)

    monkeypatch.setattr(monitor, "open", fail_state, raising=False)
    monitor.main()
    out, err = capsys.readouterr()
    assert "PASS | health ok" in out and "search ok" in out
    assert monitor.STATE_FILE in err and "denied" in err
    assert state.read_text(encoding="utf-8") == previous


def test_read_only_log_directory_keeps_both_probe_results(monitor, monkeypatch, capsys):
    def read_only(path, mode="r", **kwargs):
        if mode in {"a", "w"}:
            raise PermissionError("read-only logs")
        return open(path, mode, **kwargs)

    monkeypatch.setattr(monitor, "open", read_only, raising=False)
    monkeypatch.setattr(monitor, "_http_get", lambda _: (503, None))
    monitor.main()
    out, err = capsys.readouterr()
    assert "FAIL | health HTTP 503" in out and "search ok" in out
    assert out in err and monitor.STATE_FILE in err and "read-only logs" in err


def test_healthy_monitor_writes_normally(monitor, capsys):
    monitor.main()
    out, err = capsys.readouterr()
    assert not err and "PASS | health ok" in out
    assert Path(monitor.LOG_FILE).read_text(encoding="utf-8") == out
    assert not Path(monitor.JOURNAL_FILE).exists()


def test_healthy_storage_records_threshold_then_recovery(monitor, monkeypatch, capsys):
    with monkeypatch.context() as probe:
        probe.setattr(monitor, "_http_post_json", lambda *_: (200, {"total": 0}))
        for _ in range(4):
            monitor.main()
        assert not capsys.readouterr().err
        assert not Path(monitor.JOURNAL_FILE).exists()
        monitor.main()
        assert capsys.readouterr().err.count("CRITICAL: 5") == 1
    monitor.main()
    assert not capsys.readouterr().err
    alerts = Path(monitor.JOURNAL_FILE).read_text(encoding="utf-8").splitlines()
    assert len(alerts) == 2 and "CRITICAL: 5" in alerts[0] and "RECOVERY after 5" in alerts[1]
