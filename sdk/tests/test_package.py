from __future__ import annotations

import pytest

import agentblackbox
from agentblackbox.cli import main


def test_version_is_exposed() -> None:
    assert agentblackbox.__version__ == "0.1.0"


def test_cli_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "AgentBlackBox CLI" in capsys.readouterr().out


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "abb 0.1.0" in capsys.readouterr().out
