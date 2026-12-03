"""`abb` command-line entry point."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Sequence

from agentblackbox import __version__
from agentblackbox.config import DEFAULT_API_URL, configure, shutdown


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="abb", description="AgentBlackBox CLI")
    parser.add_argument("--version", action="version", version=f"abb {__version__}")
    sub = parser.add_subparsers(dest="command")

    runner = sub.add_parser(
        "runner",
        help="run replay jobs with your agent's entrypoint",
        description="Claim replay jobs from the server and run them with your agent code.",
    )
    runner.add_argument(
        "--entrypoint",
        required=True,
        help="agent entrypoint: 'package.module:function' or 'path/to/file.py:function'",
    )
    runner.add_argument(
        "--api-url", default=None, help=f"default: $ABB_API_URL or {DEFAULT_API_URL}"
    )
    runner.add_argument("--api-key", default=None, help="default: $ABB_API_KEY")
    runner.add_argument("--once", action="store_true", help="run at most one job, then exit")
    runner.add_argument("--max-jobs", type=int, default=None, help="exit after this many jobs")
    runner.add_argument("--poll-interval", type=float, default=2.0, help="seconds between polls")
    runner.add_argument("--lease", type=int, default=600, help="job lease in seconds")
    runner.add_argument("-v", "--verbose", action="store_true")
    return parser


def _runner(args: argparse.Namespace) -> int:
    from agentblackbox.runner import Runner, RunnerAPI, load_entrypoint

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    api_url = args.api_url or os.environ.get("ABB_API_URL") or DEFAULT_API_URL
    api_key = args.api_key or os.environ.get("ABB_API_KEY")
    if not api_key:
        logging.error("an API key is required: pass --api-key or set ABB_API_KEY")
        return 2
    entrypoint = load_entrypoint(args.entrypoint)
    configure(api_url=api_url, api_key=api_key, service_name="abb-runner")
    api = RunnerAPI(api_url, api_key)
    runner = Runner(entrypoint, api, poll_interval=args.poll_interval, lease_seconds=args.lease)
    logging.info("runner %s polling %s for replay jobs", runner.worker_id, api_url)
    try:
        if args.once:
            runner.run_once()
        else:
            runner.run_forever(max_jobs=args.max_jobs)
    except KeyboardInterrupt:
        logging.info("stopped")
    finally:
        api.close()
        shutdown()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "runner":
        return _runner(args)
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
