"""Command-line interface for pyreadyhome."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import logging
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Sequence

from ._version import __version__
from .client import ReadyHomeClient
from .exceptions import ConnectorNotFoundError, ReadyHomeError
from .kml import charging_points_to_kml
from .models import ChargeLog, ChargingPoint, Connector
from .qr import normalize_evse_id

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


_ANSI_RESET = "\033[0m"
_ANSI_BOLD = "\033[1m"
_ANSI_DIM = "\033[2m"
_ANSI_GREEN = "\033[32m"
_ANSI_BOLD_GREEN = "\033[1;32m"
_ANSI_YELLOW = "\033[33m"
_ANSI_BOLD_YELLOW = "\033[1;33m"
_ANSI_MAGENTA = "\033[35m"
_ANSI_CYAN = "\033[36m"
_ANSI_BOLD_CYAN = "\033[1;36m"

_METAVAR_PATTERN = re.compile(
    r"(<command>|\{[^}]+\}|\b(?:USER|PASS|PATH|EVSE_OR_QR|TAG_ID|SECONDS|COMMAND|LAT|LON|METERS|ID|N)\b)"
)
_FLAG_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])--?[a-z0-9-]+(?![A-Za-z0-9_-])")
_USAGE_TOKEN_PATTERN = re.compile(
    r"(?P<hdr>^usage:)"
    r"|(?P<prog>(?<=usage:\s)readyhome(?:\s+(?:login|connector|status|sessions|cards|start|stop|map|help))?)"
    r"|(?P<flag>(?<![A-Za-z0-9_-])--?[a-z0-9-]+(?![A-Za-z0-9_-]))"
    r"|(?P<metavar><command>|\{[^}]+\}|\b(?:USER|PASS|PATH|EVSE_OR_QR|TAG_ID|SECONDS|COMMAND|LAT|LON|METERS|ID|N)\b)"
)


def _should_use_color(stream: Any = None) -> bool:
    """Return True when ANSI colors should be written to `stream`."""
    target = sys.stdout if stream is None else stream
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR") not in (None, "", "0") or os.environ.get(
        "CLICOLOR_FORCE"
    ) not in (None, "", "0"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    isatty = getattr(target, "isatty", None)
    return bool(isatty()) if callable(isatty) else False


def _colorize_opt_lhs(lhs: str) -> str:
    pattern = re.compile(f"(?P<flag>{_FLAG_PATTERN.pattern})|(?P<meta>{_METAVAR_PATTERN.pattern})")

    def repl(match: re.Match[str]) -> str:
        if match.group("flag"):
            return f"{_ANSI_BOLD_GREEN}{match.group('flag')}{_ANSI_RESET}"
        return f"{_ANSI_YELLOW}{match.group('meta')}{_ANSI_RESET}"

    return pattern.sub(repl, lhs)


def _colorize_opt_rhs(rhs: str) -> str:
    return re.sub(
        r"(\([^)]*(?:default:|same as)[^)]*\))",
        rf"{_ANSI_DIM}\1{_ANSI_RESET}",
        rhs,
    )


def _colorize_usage_line(line: str) -> str:
    def repl(match: re.Match[str]) -> str:
        if match.group("hdr"):
            return f"{_ANSI_BOLD_YELLOW}{match.group('hdr')}{_ANSI_RESET}"
        if match.group("prog"):
            return f"{_ANSI_BOLD_CYAN}{match.group('prog')}{_ANSI_RESET}"
        if match.group("flag"):
            return f"{_ANSI_GREEN}{match.group('flag')}{_ANSI_RESET}"
        return f"{_ANSI_YELLOW}{match.group('metavar')}{_ANSI_RESET}"

    return _USAGE_TOKEN_PATTERN.sub(repl, line)


def _colorize_description_line(line: str, *, is_first: bool) -> str:
    if is_first:
        return f"{_ANSI_BOLD}{line}{_ANSI_RESET}"
    pattern = re.compile(r"(?P<flag>(?<![A-Za-z0-9_-])--[a-z0-9-]+(?![A-Za-z0-9_-]))|(?P<meta><command>)")

    def repl(match: re.Match[str]) -> str:
        if match.group("flag"):
            return f"{_ANSI_GREEN}{match.group('flag')}{_ANSI_RESET}"
        return f"{_ANSI_YELLOW}{match.group('meta')}{_ANSI_RESET}"

    return pattern.sub(repl, line)


def _colorize_help(text: str) -> str:
    """Apply theme-safe ANSI colors to formatted argparse help text."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    section = "usage"
    seen_desc_line = False

    for raw_line in lines:
        ending = "\n" if raw_line.endswith("\n") else ""
        line = raw_line[:-1] if ending else raw_line

        if not line:
            if section == "usage":
                section = "description"
            out.append(raw_line)
            continue

        if section == "usage":
            out.append(_colorize_usage_line(line) + ending)
            continue

        if line in ("positional arguments:", "options:", "commands:", "examples:"):
            section = line[:-1]
            out.append(f"{_ANSI_BOLD_YELLOW}{line}{_ANSI_RESET}{ending}")
            continue

        if section == "description":
            out.append(_colorize_description_line(line, is_first=not seen_desc_line) + ending)
            seen_desc_line = True
            continue

        if section in ("options", "positional arguments"):
            match = re.match(r"^(  \S(?:.*?))(\s{2,}(.*))?$", line)
            if match:
                lhs = _colorize_opt_lhs(match.group(1))
                gap_and_rhs = match.group(2) or ""
                if gap_and_rhs:
                    rhs = _colorize_opt_rhs(gap_and_rhs)
                    out.append(f"{lhs}{rhs}{ending}")
                else:
                    out.append(f"{lhs}{ending}")
            elif line.startswith("    "):
                out.append(_colorize_opt_rhs(line) + ending)
            else:
                out.append(raw_line)
            continue

        if section == "commands":
            meta_match = re.match(r"^(\s+)(<command>)$", line)
            if meta_match:
                out.append(f"{meta_match.group(1)}{_ANSI_DIM}{meta_match.group(2)}{_ANSI_RESET}{ending}")
                continue
            cmd_match = re.match(r"^(    )([a-z]+)(\s+)(.*)$", line)
            if cmd_match:
                desc = cmd_match.group(4)
                desc = re.sub(r"\(anon auth\)", f"{_ANSI_CYAN}(anon auth){_ANSI_RESET}", desc)
                desc = re.sub(r"\(user auth\)", f"{_ANSI_MAGENTA}(user auth){_ANSI_RESET}", desc)
                desc = re.sub(
                    r"(?<![A-Za-z0-9_-])--anonymous(?![A-Za-z0-9_-])",
                    f"{_ANSI_GREEN}--anonymous{_ANSI_RESET}",
                    desc,
                )
                out.append(
                    f"{cmd_match.group(1)}{_ANSI_BOLD_CYAN}{cmd_match.group(2)}{_ANSI_RESET}"
                    f"{cmd_match.group(3)}{desc}{ending}"
                )
                continue
            out.append(raw_line)
            continue

        if section == "examples":
            if line.startswith("  readyhome"):
                ex_pattern = re.compile(
                    r"(?P<prog>(?<=^  )readyhome)"
                    r"|(?P<cmd>(?<=^  readyhome\s)(?:login|connector|status|sessions|cards|start|stop|map|help)\b)"
                    r"|(?P<flag>(?<![A-Za-z0-9_-])--?[a-z0-9-]+(?![A-Za-z0-9_-]))"
                    r'|(?P<q>"[^"]*")'
                )

                def ex_repl(m: re.Match[str]) -> str:
                    if m.group("prog"):
                        return f"{_ANSI_BOLD_CYAN}{m.group('prog')}{_ANSI_RESET}"
                    if m.group("cmd"):
                        return f"{_ANSI_CYAN}{m.group('cmd')}{_ANSI_RESET}"
                    if m.group("flag"):
                        return f"{_ANSI_GREEN}{m.group('flag')}{_ANSI_RESET}"
                    return f"{_ANSI_YELLOW}{m.group('q')}{_ANSI_RESET}"

                out.append(ex_pattern.sub(ex_repl, line) + ending)
                continue
            parts = re.split(r"('[^']+')", line)
            styled = "".join(
                f"{_ANSI_CYAN}{part}{_ANSI_RESET}"
                if part.startswith("'") and part.endswith("'")
                else (f"{_ANSI_DIM}{part}{_ANSI_RESET}" if part else "")
                for part in parts
            )
            out.append(styled + ending)
            continue

        out.append(raw_line)

    return "".join(out)


def _run_help_command(
    root_parser: argparse.ArgumentParser,
    subparsers_map: dict[str, argparse.ArgumentParser],
    command_name: str | None = None,
) -> int:
    """Print help for the root CLI or a specific subcommand and return exit code."""
    if command_name is None:
        target = root_parser
    elif command_name in subparsers_map:
        target = subparsers_map[command_name]
    else:
        print(f"Error: Unknown command for help: {command_name}", file=sys.stderr)
        return 2

    text = target.format_help()
    if _should_use_color(sys.stdout):
        text = _colorize_help(text)
    sys.stdout.write(text)
    return 0


class _HelpCommandAction(argparse.Action):
    """Argparse action routing `-h` / `--help` directly to `_run_help_command`."""

    def __init__(
        self,
        option_strings: Sequence[str],
        dest: str = argparse.SUPPRESS,
        default: str = argparse.SUPPRESS,
        *,
        root_parser: argparse.ArgumentParser,
        subparsers_map: dict[str, argparse.ArgumentParser],
        command_name: str | None = None,
        help: str | None = None,
    ) -> None:
        self._root_parser = root_parser
        self._subparsers_map = subparsers_map
        self._command_name = command_name
        super().__init__(
            option_strings=option_strings,
            dest=dest,
            default=default,
            nargs=0,
            help=help,
        )

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        code = _run_help_command(self._root_parser, self._subparsers_map, self._command_name)
        parser.exit(code)


def _build_parser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    subparsers_map: dict[str, argparse.ArgumentParser] = {}
    parser = argparse.ArgumentParser(
        prog="readyhome",
        add_help=False,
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
            "  readyhome status\n"
            "  readyhome sessions --status started\n"
            '  readyhome start --evse-id "CH*WWZ*E123456"\n'
            "  readyhome stop --all\n\n"
            "Run 'readyhome help <command>' (or 'readyhome <command> -h') for command details."
        ),
    )
    parser.add_argument(
        "-h",
        "--help",
        action=_HelpCommandAction,
        root_parser=parser,
        subparsers_map=subparsers_map,
        command_name=None,
        help="Show help message and exit (same as 'help')",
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
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=False,
        title="commands",
        metavar="<command>",
    )

    def add_subcommand(name: str, **kwargs: Any) -> argparse.ArgumentParser:
        sub = subparsers.add_parser(name, add_help=False, **kwargs)
        sub.add_argument(
            "-h",
            "--help",
            action=_HelpCommandAction,
            root_parser=parser,
            subparsers_map=subparsers_map,
            command_name=name,
            help="Show help for this command and exit",
        )
        subparsers_map[name] = sub
        return sub

    login_p = add_subcommand(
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

    connector_p = add_subcommand(
        "connector",
        help="Inspect connector specs and live status (anon auth)",
        description=(
            "Fetch connector specifications, charge-point details, and live availability "
            "by internal connector ID, EVSE-ID, or scanned QR URL. Pass --connector-id or "
            "--evse-id multiple times to batch them into a single GraphQL request. Uses "
            "anonymous auth only (auto-acquires an anonymous token if needed)."
        ),
    )
    connector_p.add_argument(
        "--connector-id",
        action="append",
        default=[],
        metavar="ID",
        help="Internal connector ID (repeatable)",
    )
    connector_p.add_argument(
        "--evse-id",
        action="append",
        default=[],
        metavar="EVSE_OR_QR",
        help="EVSE-ID or scanned QR code text/URL (repeatable)",
    )

    add_subcommand(
        "status",
        help="Show your active charging status (user auth)",
        description=(
            "Show your currently active charging session(s), if any. "
            "Requires user authentication."
        ),
    )

    sessions_p = add_subcommand(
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

    cards_p = add_subcommand(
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

    start_p = add_subcommand(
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

    stop_p = add_subcommand(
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

    map_p = add_subcommand(
        "map",
        help="Export nearby charge points as KML/text (anon auth)",
        description=(
            "Query charging points around a location using ignoreMarketingConfiguration=true "
            "by default (both hidden INTERNAL and public chargers), or pass --public-only "
            "for ignoreMarketingConfiguration=false. Exports KML for Google My Maps, text, "
            "or JSON (--json). Uses anonymous auth only."
        ),
    )
    map_p.add_argument("--lat", metavar="LAT", type=float, required=True, help="Center latitude")
    map_p.add_argument("--lon", metavar="LON", type=float, required=True, help="Center longitude")
    map_p.add_argument(
        "--radius",
        metavar="METERS",
        type=float,
        default=5000.0,
        help="Search radius in meters (default: 5000)",
    )
    map_p.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=200,
        help="Results per page (default: 200)",
    )
    map_p.add_argument(
        "--offset",
        metavar="N",
        type=int,
        default=0,
        help="Pagination offset (default: 0)",
    )
    map_p.add_argument(
        "--all-pages",
        action="store_true",
        help="Fetch all pages instead of a single page",
    )
    map_filter_grp = map_p.add_mutually_exclusive_group()
    map_filter_grp.add_argument(
        "--hidden-only",
        action="store_true",
        help="Only include INTERNAL chargers hidden by the app",
    )
    map_filter_grp.add_argument(
        "--public-only",
        action="store_true",
        help="Pass ignoreMarketingConfiguration=false (matches official app map)",
    )
    map_p.add_argument(
        "--format",
        choices=["kml", "text"],
        default="kml",
        help="Output format when --json is not set (default: kml)",
    )
    map_p.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        type=Path,
        help="Write output to file instead of stdout",
    )

    help_p = add_subcommand(
        "help",
        help="Show help for readyhome or a specific command",
        description=(
            "Show general CLI help or detailed usage for a specific command. "
            "Running 'readyhome' with no arguments or '-h' invokes this command."
        ),
    )
    help_p.add_argument(
        "help_command",
        nargs="?",
        metavar="COMMAND",
        choices=tuple(subparsers_map.keys()) + ("help",),
        help="Command to show detailed help for",
    )

    return parser, subparsers_map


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


def _format_connector(conn: Connector) -> str:
    parts = [f"{conn.evse_id or conn.id} (id={conn.id})", conn.status or "unknown"]
    if conn.cp:
        station = conn.cp.public_name or conn.cp.label or conn.cp.id
        parts.append(station)
    return " | ".join(parts)


def _format_charging_point(cp: ChargingPoint) -> str:
    parts = [cp.public_name or cp.label or cp.id]
    if cp.access_type:
        parts.append(cp.access_type)
    if cp.status:
        parts.append(cp.status)
    if cp.latitude is not None and cp.longitude is not None:
        parts.append(f"{cp.latitude:.6f},{cp.longitude:.6f}")
    if cp.address or cp.city:
        parts.append(", ".join(x for x in (cp.address, cp.city) if x))
    parts.append(f"connectors={len(cp.connectors)}")
    parts.append(f"id={cp.id}")
    return " | ".join(parts)


def _print_result(result: Any, *, as_json: bool, empty_message: str = "No items found.") -> None:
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
            print(empty_message)
            return
        for item in result:
            if isinstance(item, ChargeLog):
                print(_format_charge_log(item))
            elif isinstance(item, Connector):
                print(_format_connector(item))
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
    parser, subparsers_map = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        return _run_help_command(parser, subparsers_map, None)
    if args.command == "help":
        return _run_help_command(parser, subparsers_map, args.help_command)
    with _verbose_logging(args.verbose):
        return _execute_command(args, parser)


def _execute_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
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
                connector_ids: list[str] = args.connector_id
                evse_ids: list[str] = args.evse_id
                if not connector_ids and not evse_ids:
                    parser.error("connector requires at least one --connector-id or --evse-id")
                    return 2
                if len(connector_ids) + len(evse_ids) == 1:
                    if connector_ids:
                        result: Any = client.get_connector(connector_ids[0])
                    else:
                        result = client.get_connector_by_evse_id(evse_ids[0])
                else:
                    batch_map = client.get_connectors_batch(
                        connector_ids=connector_ids,
                        evse_ids=evse_ids,
                    )
                    wanted_ids = set(connector_ids)
                    wanted_evses = {normalize_evse_id(e) for e in evse_ids}
                    found_ids = set(batch_map.keys())
                    found_evses = {c.evse_id for c in batch_map.values() if c.evse_id}
                    missing = [cid for cid in connector_ids if cid not in found_ids] + [
                        evse
                        for raw_e in evse_ids
                        if (evse := normalize_evse_id(raw_e)) not in found_evses
                    ]
                    matched = [
                        c
                        for c in batch_map.values()
                        if c.id in wanted_ids or (c.evse_id and c.evse_id in wanted_evses)
                    ]
                    if not matched:
                        raise ConnectorNotFoundError(
                            f"Could not find connector(s): {', '.join(missing)}"
                        )
                    if missing:
                        _print_result(matched, as_json=args.as_json)
                        print(
                            f"Error: Could not find connector(s): {', '.join(missing)}",
                            file=sys.stderr,
                        )
                        return 1
                    result = matched
            elif args.command == "map":
                cps = client.get_charging_points(
                    args.lat,
                    args.lon,
                    args.radius,
                    limit=args.limit,
                    offset=args.offset,
                    ignore_marketing_configuration=not args.public_only,
                    hidden_only=args.hidden_only,
                    fetch_all=args.all_pages,
                )
                if args.as_json:
                    output_text = json.dumps(_serialize(cps), indent=2) + "\n"
                elif args.format == "text":
                    output_text = (
                        "\n".join(_format_charging_point(cp) for cp in cps) + "\n"
                        if cps
                        else "No items found.\n"
                    )
                else:
                    output_text = charging_points_to_kml(cps)

                if args.output:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(output_text, encoding="utf-8")
                    print(f"Wrote {len(cps)} charging point(s) to {args.output}")
                else:
                    sys.stdout.write(output_text)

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
                return 0
            else:
                _ensure_authenticated(client, args)

                if args.command == "status":
                    result = client.get_active_sessions()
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

            _print_result(
                result,
                as_json=args.as_json,
                empty_message=(
                    "Not charging (no active sessions)."
                    if args.command == "status"
                    else "No items found."
                ),
            )
            return 0
    except ReadyHomeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
