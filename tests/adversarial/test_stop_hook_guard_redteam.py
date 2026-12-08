import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from saarthi.cli import app
from saarthi.guards.models import GateVerdict

runner = CliRunner()


class _ChunkedRawStream(io.RawIOBase):
    """Minimal RawIOBase returning one chunk per read() call (simulates unbuffered `python -u` pipe)."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:
        if not self._chunks:
            return 0
        chunk = self._chunks.pop(0)
        n = min(len(chunk), len(buffer))
        buffer[:n] = chunk[:n]
        if n < len(chunk):
            self._chunks.insert(0, chunk[n:])
        return n


def test_stop_hook_sys_stdin_none_fails_cleanly_without_attribute_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-A: Detached/daemonized `sys.stdin is None` must fail cleanly with exit 1, not AttributeError."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=None))

    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
    assert res.exit_code == 1
    assert isinstance(res.exception, SystemExit)
    assert res.stdout == ""
    assert "Invalid stop-hook input:" in res.stderr
    assert "Traceback" not in res.output


def test_stop_hook_closed_stdin_fails_cleanly_without_value_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-B: Closed stdin streams raise ValueError on `.isatty()`; must fail cleanly with exit 1."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))

    closed_text = io.StringIO('{"stop_hook_active": true}')
    closed_text.close()
    closed_wrapper = io.TextIOWrapper(io.BytesIO(b'{"stop_hook_active": true}'), encoding="utf-8")
    closed_wrapper.close()

    for stream in (closed_text, closed_wrapper):
        monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=stream))
        res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
        assert res.exit_code == 1
        assert isinstance(res.exception, SystemExit)
        assert res.stdout == ""
        assert "Invalid stop-hook input:" in res.stderr
        assert "Traceback" not in res.output


def test_stop_hook_non_callable_or_exploding_isatty_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-C: Non-callable or OSError-raising `isatty` on stdin must fail cleanly with exit 1."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))
    weird_streams: list[object] = [
        SimpleNamespace(isatty=True, read=lambda _n: "{}"),
        SimpleNamespace(
            isatty=lambda: (_ for _ in ()).throw(OSError("tty check failed")),
            read=lambda _n: "{}",
        ),
    ]
    for stream in weird_streams:
        monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=stream))
        res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
        assert res.exit_code == 1
        assert isinstance(res.exception, SystemExit)
        assert res.stdout == ""
        assert "Invalid stop-hook input:" in res.stderr


def test_stop_hook_deeply_nested_json_exits_cleanly_without_recursion_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-D: Deeply nested JSON or RecursionError must exit cleanly without crashing."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))

    res_arr = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input=("[" * 2000) + ("]" * 2000))
    assert res_arr.exit_code == 1 and isinstance(res_arr.exception, SystemExit)

    res_obj = runner.invoke(
        app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input=('{"a":' * 2000) + "1" + ("}" * 2000)
    )
    assert res_obj.exit_code in {0, 1}
    assert res_obj.exception is None or isinstance(res_obj.exception, SystemExit)
    assert "Traceback" not in res_obj.output

    monkeypatch.setattr("saarthi.cli.json.loads", lambda *a, **k: (_ for _ in ()).throw(RecursionError("max depth")))
    res_rec = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input="{}")
    assert res_rec.exit_code == 1
    assert isinstance(res_rec.exception, SystemExit)
    assert res_rec.stdout == ""
    assert "Invalid stop-hook input:" in res_rec.stderr


def test_stop_hook_chunked_raw_buffer_enforces_limit_and_reassembles_valid_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-E: Single-shot buffer.read(n) on RawIOBase must not bypass 64 KiB cap or truncate split JSON."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))

    oversized_stream = SimpleNamespace(
        isatty=lambda: False,
        buffer=_ChunkedRawStream([b'{"stop_hook_active": true}', b" " * 70_000]),
    )
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=oversized_stream))
    res_oversized = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
    assert res_oversized.exit_code == 1
    assert isinstance(res_oversized.exception, SystemExit)
    assert res_oversized.stdout == ""
    assert "exceeds 64 KiB limit" in res_oversized.stderr

    split_valid_stream = SimpleNamespace(
        isatty=lambda: False,
        buffer=_ChunkedRawStream([b'{"stop_hook_active":', b" true}"]),
    )
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=split_valid_stream))
    res_valid = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
    assert res_valid.exit_code == 0
    assert "Stop hook already active; skipping verification." in res_valid.stdout
    assert res_valid.stderr == ""


def test_stop_hook_nonblocking_buffer_returning_none_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-F: Non-blocking RawIOBase returning None from read() must fail with exit 1, not TypeError."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))
    nonblocking_stream = SimpleNamespace(
        isatty=lambda: False,
        buffer=SimpleNamespace(read=lambda _n: None),
    )
    monkeypatch.setattr("saarthi.cli.sys", SimpleNamespace(stdin=nonblocking_stream))

    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)])
    assert res.exit_code == 1
    assert isinstance(res.exception, SystemExit)
    assert res.stdout == ""
    assert "Invalid stop-hook input:" in res.stderr


@pytest.mark.parametrize(
    "payload",
    [
        '{"stop_hook_active": "not-a-bool", "stop_hook_active": true}',
        '{"stop_hook_active": false, "stop_hook_active": true}',
    ],
)
def test_stop_hook_duplicate_keys_cannot_shadow_invalid_or_false_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    """LOGIC-A: Duplicate `stop_hook_active` keys must be rejected instead of silently applying last-wins."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))

    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input=payload)
    assert res.exit_code == 1
    assert isinstance(res.exception, SystemExit)
    assert res.stdout == ""
    assert "Invalid stop-hook input:" in res.stderr


@pytest.mark.parametrize(
    "payload",
    [
        '{"stop_hook_active": true, "extra": NaN}',
        '{"stop_hook_active": true, "extra": Infinity}',
        '{"stop_hook_active": true, "extra": -Infinity}',
    ],
)
def test_stop_hook_rejects_non_standard_nan_and_infinity_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    """LOGIC-B: Non-RFC 8259 JSON constants (NaN/Infinity/-Infinity) must fail with exit 1."""
    monkeypatch.setattr("saarthi.cli.run_all_guards", lambda *a, **k: GateVerdict(passed=True))

    res = runner.invoke(app, ["verify", "--stop-hook", "--repo", str(tmp_path)], input=payload)
    assert res.exit_code == 1
    assert isinstance(res.exception, SystemExit)
    assert res.stdout == ""
    assert "Invalid stop-hook input:" in res.stderr
