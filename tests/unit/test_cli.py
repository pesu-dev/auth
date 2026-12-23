"""Tests for the command line that runs the API: its options, the logging setup and uvicorn."""

from unittest.mock import MagicMock, patch

import pytest

from app.cli import build_arg_parser, main


@patch("app.cli.argparse.ArgumentParser.parse_args")
@patch("app.cli.logging.config.dictConfig")
@patch("app.cli.uvicorn.run")
def test_main_function_default_args(mock_run, mock_dict_config, mock_parse_args):
    mock_args = MagicMock()
    mock_args.host = "0.0.0.0"
    mock_args.port = 5000
    mock_args.debug = False
    mock_parse_args.return_value = mock_args

    main()

    mock_dict_config.assert_called_once()
    applied_config = mock_dict_config.call_args.args[0]
    assert applied_config["root"]["level"] == "INFO"
    assert "request_id" in applied_config["filters"]
    assert applied_config["formatters"]["app"]["format"] == (
        "%(request_id)s - %(asctime)s - %(levelname)s - %(filename)s:%(funcName)s:%(lineno)d - %(message)s"
    )
    mock_run.assert_called_once_with(
        "app.app:app",
        host="0.0.0.0",
        port=5000,
        reload=False,
        log_config=applied_config,
    )


@patch("app.cli.argparse.ArgumentParser.parse_args")
@patch("app.cli.logging.config.dictConfig")
@patch("app.cli.uvicorn.run")
def test_main_function_debug_mode(mock_run, mock_dict_config, mock_parse_args):
    mock_args = MagicMock()
    mock_args.host = "127.0.0.1"
    mock_args.port = 8000
    mock_args.debug = True
    mock_parse_args.return_value = mock_args

    main()

    mock_dict_config.assert_called_once()
    applied_config = mock_dict_config.call_args.args[0]
    assert applied_config["root"]["level"] == "DEBUG"
    assert applied_config["loggers"]["httpcore2"]["level"] == "INFO"
    assert "request_id" in applied_config["filters"]
    assert applied_config["formatters"]["app"]["format"] == (
        "%(request_id)s - %(asctime)s - %(levelname)s - %(filename)s:%(funcName)s:%(lineno)d - %(message)s"
    )
    mock_run.assert_called_once_with(
        "app.app:app",
        host="127.0.0.1",
        port=8000,
        reload=True,
        log_config=applied_config,
    )


def test_parser_default_port(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)

    parser = build_arg_parser()
    args = parser.parse_args([])

    assert args.port == 5000


def test_parser_port_from_env(monkeypatch):
    monkeypatch.setenv("PORT", "8080")

    parser = build_arg_parser()
    args = parser.parse_args([])

    assert args.port == 8080


def test_parser_cli_port_overrides_env(monkeypatch):
    monkeypatch.setenv("PORT", "8080")

    parser = build_arg_parser()
    args = parser.parse_args(["--port", "9000"])

    assert args.port == 9000


def test_parser_invalid_port(monkeypatch):
    monkeypatch.setenv("PORT", "abc")

    parser = build_arg_parser()

    with pytest.raises(SystemExit):
        parser.parse_args([])
