"""Command-line interface for pyreadyhome."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import logging
import os
import sys
from collections.abc import Iterator
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Sequence

from .client import ReadyHomeClient
from .exceptions import ReadyHomeError
from .models import ChargeLog, Connector

DEFAULT_TOKEN_FILE = Path(".readyhome.json")


def _serialize(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return asdict(obj)
    if isinstance(obj, list):
        return [_serialize(item) for item in obj]
    return obj


def _load_tokens(
    token_file: Path | None,
) -> tuple[str | None, str | None, str | None, str | None]:
    if not token_file or not token_file.exists():
        return None, None, None, None
    data = json.loads(token_file.read_text(encoding="utf-8"))
    return (
        data.get("session_token"),
        data.get("refresh_token"),
        data.get("anon_session_token"),
        data.get("anon_refresh_token"),
    )


def _save_tokens(token_file: Path | None, client: ReadyHomeClient) -> None:
    if not token_file:
        return
    payload: dict[str, str] = {}
    if client.session_token:
        payload["session_token"] = client.session_token
    if client.refresh_token:
        payload["refresh_token"] = client.refresh_token
    if client.anon_session_token:
        payload["anon_session_token"] = client.anon_session_token
    if client.anon_refresh_token:
        payload["anon_refresh_token"] = client.anon_refresh_token
    if not payload:
        return

    token_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="readyhome",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "CLI client for WWZ readyhome+ (be.ENERGISED) EV chargers.\n\n"
            "Global options must be placed before <command>. Session tokens are stored\n"
            "in --token-file (default: ./.readyhome.json, mode 0600) with user and\n"
            "anonymous tokens kept side by side."
        ),
        epilog=(
            "examples:\n"
            "  readyhome login\n"
            '  readyhome connector --evse-id "CH*WWZ*E123456"\n'
            '  readyhome status --evse-id "https://qr.wwz.ch/CH*WWZ*E123456"\n'
            "  readyhome sessions --status started\n"
            '  readyhome start --evse-id "CH*WWZ*E123456"\n'
            "  readyhome stop --all\n\n"
            "Run 'readyhome <command> --help' for details on a specific command."
        ),
    )
    parser.add_argument(
        "--username",
        metavar="USER",
        default=os.environ.get("READYHOME_USERNAME"),
        help="Account email/username (or READYHOME_USERNAME env var)",
    )
    parser.add_argument(
        "--password",
        metavar="PASS",
        default=os.environ.get("READYHOME_PASSWORD"),
        help="Account password (or READYHOME_PASSWORD env var)",
    )
    parser.add_argument(
        "--ask-password",
        action="store_true",
        help="Prompt for account password on the terminal without echoing",
    )
    parser.add_argument(
        "--token-file",
        metavar="PATH",
        type=Path,
        default=Path(os.environ.get("READYHOME_TOKEN_FILE") or DEFAULT_TOKEN_FILE),
        help=(
            "JSON file to load/persist session and refresh tokens "
            "(default: ./.readyhome.json, or READYHOME_TOKEN_FILE env var, mode 0600)"
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output JSON instead of human-readable text",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Log raw HTTP requests and responses to stderr",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        title="commands",
        metavar="<command>",
    )

    login_p = subparsers.add_parser(
        "login",
        help="Sign in (user or --anonymous) and save session tokens",
        description=(
            "Authenticate with WWZ readyhome+ and save tokens to --token-file (mode 0600). "
            "Prompts interactively when --username or --password is omitted; use --anonymous "
            "to acquire an anonymous (ANYM) session without user credentials."
        ),
    )
    login_p.add_argument(
        "--username",
        metavar="USER",
        default=argparse.SUPPRESS,
        help="Account email/username (or READYHOME_USERNAME env var)",
    )
    login_p.add_argument(
        "--password",
        metavar="PASS",
        default=argparse.SUPPRESS,
        help="Account password (or READYHOME_PASSWORD env var)",
    )
    login_p.add_argument(
        "--ask-password",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Prompt for account password on the terminal without echoing",
    )
    login_p.add_argument(
        "--anonymous",
        action="store_true",
        help="Acquire and save an anonymous (ANYM) session without user credentials",
    )

    connector_p = subparsers.add_parser(
        "connector",
        help="Inspect connector specs and live status (anon auth)",
        description=(
            "Fetch connector specifications, charge-point details, and live availability "
            "by internal connector ID, EVSE-ID, or scanned QR URL. Uses anonymous auth only "
            "(auto-acquires an anonymous token if needed)."
        ),
    )
    connector_grp = connector_p.add_mutually_exclusive_group(required=True)
    connector_grp.add_argument("--connector-id", metavar="ID", help="Internal connector ID")
    connector_grp.add_argument(
        "--evse-id",
        metavar="EVSE_OR_QR",
        help="EVSE-ID or scanned QR code text/URL",
    )

    status_p = subparsers.add_parser(
        "status",
        help="Show connector status and active session (user auth)",
        description=(
            "Fetch connector details alongside any active charging session for that connector. "
            "Requires user authentication for active session lookup."
        ),
    )
    status_grp = status_p.add_mutually_exclusive_group(required=True)
    status_grp.add_argument("--connector-id", metavar="ID", help="Internal connector ID")
    status_grp.add_argument(
        "--evse-id",
        metavar="EVSE_OR_QR",
        help="EVSE-ID or scanned QR code text/URL",
    )

    sessions_p = subparsers.add_parser(
        "sessions",
        help="List active and past charging sessions (user auth)",
        description=(
            "List your charging sessions (active and historical), with energy consumption "
            "and cost when available. Requires user authentication."
        ),
    )
    sessions_p.add_argument(
        "--status",
        choices=["all", "started", "stopped"],
        default="all",
        help="Filter by session status (default: all)",
    )
    sessions_p.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=50,
        help="Maximum number of sessions to return (default: 50)",
    )
    sessions_p.add_argument(
        "--offset",
        metavar="N",
        type=int,
        default=0,
        help="Pagination offset (default: 0)",
    )

    cards_p = subparsers.add_parser(
        "cards",
        help="List active payment cards and RFID tags (user auth)",
        description=(
            "List active, non-expired payment cards and RFID tags available on your account, "
            "optionally filtered to a specific connector or EVSE-ID. Requires user authentication."
        ),
    )
    cards_grp = cards_p.add_mutually_exclusive_group(required=False)
    cards_grp.add_argument("--connector-id", metavar="ID", help="Filter cards for a connector ID")
    cards_grp.add_argument(
        "--evse-id",
        metavar="EVSE_OR_QR",
        help="Filter cards for an EVSE-ID or QR code",
    )

    start_p = subparsers.add_parser(
        "start",
        help="Start charging on a connector or EVSE-ID (user auth)",
        description=(
            "Start a charging session on a known connector ID, EVSE-ID, or scanned QR URL. "
            "Automatically picks the first active non-preauth payment tag unless --tag-id is "
            "given, and polls until charging starts unless --no-wait is set. Requires user "
            "authentication."
        ),
    )
    start_grp = start_p.add_mutually_exclusive_group(required=True)
    start_grp.add_argument("--connector-id", metavar="ID", help="Internal connector ID")
    start_grp.add_argument(
        "--evse-id",
        metavar="EVSE_OR_QR",
        help="EVSE-ID or scanned QR code text/URL",
    )
    start_p.add_argument(
        "--tag-id",
        metavar="TAG_ID",
        help="Payment tagId (defaults to first active non-preauth card)",
    )
    start_p.add_argument("--no-wait", action="store_true", help="Return immediately after starting")
    start_p.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=float,
        default=60.0,
        help="Polling timeout in seconds (default: 60.0s)",
    )
    start_p.add_argument(
        "--poll-interval",
        metavar="SECONDS",
        type=float,
        default=2.0,
        help="Polling interval in seconds (default: 2.0s)",
    )

    stop_p = subparsers.add_parser(
        "stop",
        help="Stop active session(s) by ID or charger (user auth)",
        description=(
            "Stop an active charging session by ChargeLog ID, connector ID, EVSE-ID/QR URL, "
            "or --all active sessions. Requires user authentication."
        ),
    )
    stop_grp = stop_p.add_mutually_exclusive_group(required=True)
    stop_grp.add_argument("--charge-log-id", metavar="ID", help="Active ChargeLog ID to stop")
    stop_grp.add_argument(
        "--connector-id",
        metavar="ID",
        help="Stop active session on connector ID",
    )
    stop_grp.add_argument(
        "--evse-id",
        metavar="EVSE_OR_QR",
        help="Stop active session on EVSE-ID or QR code",
    )
    stop_grp.add_argument("--all", action="store_true", help="Stop all active sessions")

    return parser


def _prompt_username() -> str:
    try:
        username = input("Username: ").strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise ReadyHomeError("Login prompt cancelled.") from exc
    if not username:
        raise ReadyHomeError("Username cannot be empty.")
    return username


def _prompt_password() -> str:
    try:
        password = getpass.getpass("Password: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise ReadyHomeError("Password prompt cancelled.") from exc
    if not password:
        raise ReadyHomeError("Password cannot be empty.")
    return password


def _ensure_authenticated(client: ReadyHomeClient, args: argparse.Namespace) -> None:
    if client.session_token:
        return
    if args.ask_password:
        if not args.username:
            raise ReadyHomeError(
                "Username required: provide --username or READYHOME_USERNAME when using --ask-password."
            )
        password = _prompt_password()
    else:
        password = args.password

    if args.username and password:
        client.login(args.username, password)
        _save_tokens(args.token_file, client)
        return
    raise ReadyHomeError(
        "Authentication required: run `readyhome login`, provide --username/--password "
        "(or --ask-password, READYHOME_USERNAME/READYHOME_PASSWORD), or use a valid --token-file."
    )


def _format_charge_log(log: ChargeLog) -> str:
    parts = [f"[{log.status or 'unknown'}]"]
    if log.date_start and log.date_end:
        parts.append(f"{log.date_start} -> {log.date_end}")
    elif log.date_start:
        parts.append(log.date_start)

    if log.energy_consumption is not None:
        parts.append(f"{log.energy_consumption:.3f} kWh")
    if log.gross_amount is not None:
        cost = f"{log.gross_amount:.2f}"
        if log.currency:
            cost = f"{cost} {log.currency}"
        parts.append(cost)

    if log.connector:
        if log.connector.cp:
            station = log.connector.cp.public_name or log.connector.cp.label or log.connector.cp.id
            parts.append(station)
        parts.append(f"connector={log.connector.evse_id or log.connector.id}")

    parts.append(f"id={log.id}")
    return " | ".join(parts)


def _print_result(result: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_serialize(result), indent=2))
        return

    if hasattr(result, "connector") and hasattr(result, "active_session"):
        conn = result.connector
        print(f"Connector: {conn.evse_id or conn.id} (id={conn.id})")
        print(f"Status:    {conn.status}")
        if result.active_session:
            s = result.active_session
            print(
                f"Session:   id={s.id} status={s.status} "
                f"energy={s.energy_consumption} start={s.date_start}"
            )
        else:
            print("Session:   none")
        return

    if isinstance(result, Connector):
        print(f"Connector: {result.evse_id or result.id} (id={result.id})")
        print(f"Status:    {result.status}")
        if result.cp:
            print(f"Station:   {result.cp.public_name or result.cp.label or result.cp.id}")
        return

    if isinstance(result, ChargeLog):
        print(_format_charge_log(result))
        return

    if isinstance(result, list):
        if not result:
            print("No items found.")
            return
        for item in result:
            if isinstance(item, ChargeLog):
                print(_format_charge_log(item))
            else:
                print(item)
        return

    print(result)


@contextlib.contextmanager
def _verbose_logging(enabled: bool) -> Iterator[None]:
    """Attach a temporary stderr debug handler for `pyreadyhome` when enabled."""
    if not enabled:
        yield
        return

    pkg_logger = logging.getLogger("pyreadyhome")
    prev_level = pkg_logger.level
    prev_propagate = pkg_logger.propagate
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter("%(message)s"))
    pkg_logger.addHandler(handler)
    pkg_logger.setLevel(logging.DEBUG)
    pkg_logger.propagate = False
    try:
        yield
    finally:
        pkg_logger.removeHandler(handler)
        pkg_logger.setLevel(prev_level)
        pkg_logger.propagate = prev_propagate


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the `readyhome` CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    with _verbose_logging(args.verbose):
        return _execute_command(args)


def _execute_command(args: argparse.Namespace) -> int:
    try:
        session_token, refresh_token, anon_session_token, anon_refresh_token = _load_tokens(
            args.token_file
        )
        with ReadyHomeClient(
            session_token=session_token,
            refresh_token=refresh_token,
            anon_session_token=anon_session_token,
            anon_refresh_token=anon_refresh_token,
        ) as client:
            if args.command == "login":
                if args.anonymous:
                    client.login_anonymous()
                    _save_tokens(args.token_file, client)
                    if args.as_json:
                        print(
                            json.dumps(
                                {
                                    "authenticated": True,
                                    "anonymous": True,
                                    "token_file": str(args.token_file),
                                },
                                indent=2,
                            )
                        )
                    else:
                        print(f"Logged in anonymously; tokens saved to {args.token_file}")
                    return 0

                username = args.username or _prompt_username()
                password = _prompt_password() if (args.ask_password or not args.password) else args.password
                client.login(username, password)
                _save_tokens(args.token_file, client)
                if args.as_json:
                    print(
                        json.dumps(
                            {"authenticated": True, "token_file": str(args.token_file)},
                            indent=2,
                        )
                    )
                else:
                    print(f"Logged in; tokens saved to {args.token_file}")
                return 0

            if args.command == "connector":
                if args.connector_id:
                    result: Any = client.get_connector(args.connector_id)
                else:
                    result = client.get_connector_by_evse_id(args.evse_id)
            else:
                _ensure_authenticated(client, args)

                if args.command == "status":
                    result = client.get_charger_status(
                        connector_id=args.connector_id,
                        evse_id=args.evse_id,
                    )
                elif args.command == "sessions":
                    result = client.get_charge_history(
                        limit=args.limit,
                        offset=args.offset,
                        status=None if args.status == "all" else args.status,
                    )
                elif args.command == "cards":
                    if args.connector_id:
                        result = client.get_available_cards(args.connector_id)
                    elif args.evse_id:
                        connector = client.get_connector_by_evse_id(args.evse_id)
                        result = client.get_available_cards(connector.id)
                    else:
                        result = client.get_cards()
                elif args.command == "start":
                    result = client.start_charging(
                        connector_id=args.connector_id,
                        evse_id=args.evse_id,
                        tag_id=args.tag_id,
                        wait=not args.no_wait,
                        poll_interval=args.poll_interval,
                        timeout=args.timeout,
                    )
                elif args.command == "stop":
                    if args.charge_log_id:
                        result = client.stop_charging(args.charge_log_id)
                    elif args.all:
                        result = client.stop_charger()
                    else:
                        result = client.stop_charger(
                            connector_id=args.connector_id,
                            evse_id=args.evse_id,
                        )
                else:
                    parser.error(f"Unknown command: {args.command}")
                    return 2

            current_tokens = (
                client.session_token,
                client.refresh_token,
                client.anon_session_token,
                client.anon_refresh_token,
            )
            if current_tokens != (
                session_token,
                refresh_token,
                anon_session_token,
                anon_refresh_token,
            ):
                _save_tokens(args.token_file, client)

            _print_result(result, as_json=args.as_json)
            return 0
    except ReadyHomeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
