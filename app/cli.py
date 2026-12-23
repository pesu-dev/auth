"""The command line that runs the API: its options, the logging setup and uvicorn."""

import argparse
import copy
import logging
import logging.config
import os

import uvicorn


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the command line parser for running the API.

    Returns:
        argparse.ArgumentParser: The parser, with --host, --port and --debug.
    """
    parser = argparse.ArgumentParser(
        description="PESUAuth API - A simple API to authenticate PESU credentials using PESU Academy.",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Host to run the FastAPI application on. Default is 0.0.0.0",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=os.environ.get("PORT", "5000"),
        help=(
            "Port to run the FastAPI application on. Can also be set with the "
            "PORT environment variable. Default is 5000."
        ),
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Run the application in debug mode with detailed logging.",
    )

    return parser


def main() -> None:
    """Main function to run the FastAPI application with command line arguments."""
    parser = build_arg_parser()
    args = parser.parse_args()

    logging_level = logging.DEBUG if args.debug else logging.INFO
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config.setdefault("filters", {})["request_id"] = {"()": "app.request_id.RequestIdFilter"}
    log_config["formatters"]["app"] = {
        "format": "%(request_id)s - %(asctime)s - %(levelname)s - %(filename)s:%(funcName)s:%(lineno)d - %(message)s",
    }
    log_config["handlers"]["app"] = {
        "class": "logging.StreamHandler",
        "formatter": "app",
        "filters": ["request_id"],
    }
    log_config["root"] = {
        "level": logging.getLevelName(logging_level),
        "handlers": ["app"],
    }
    # Keep upstream transport diagnostics out of application debug logs.
    log_config["loggers"]["httpcore2"] = {"level": "INFO"}
    logging.config.dictConfig(log_config)

    # By import string: --debug's reload needs one, and importing app.app here would be circular, since it imports
    # this module
    uvicorn.run("app.app:app", host=args.host, port=args.port, reload=args.debug, log_config=log_config)
