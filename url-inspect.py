#!/usr/bin/python3

"""
Name: url-inspect.py
Author: Nikita Neverov (BMTLab)
Version: 1.1.0
Date: 2025-11-21
License: MIT

Description
-----------
Small CLI tool to inspect and pretty-print components of an absolute URL.

It prints:

- A single normalized URL line
  (lowercased scheme/host, default ports removed,
  compacted path without redundant trailing slashes, etc.).
- Individual parts (scheme, user, password, host, port, path, query, fragment).
- Parsed query parameters (key/value pairs).

Notes
-----
- The tool intentionally accepts only *absolute* URLs
  with a non-empty scheme and network location
  (for example ``"https://example.com/..."``).
- Relative references like ``"/foo/bar"`` or bare hosts like
  ``"example.com"`` are treated as "not a URL" for safety and simplicity.

Usage
-----
URL as an argument (quoted or without special characters)::
    url "https://user:pass@example.com:443/foo/bar?x=1&y=2#frag"

URL from stdin (safe, shell does not interpret it)::
    past | url -
    echo 'https://example.com/path?a=1&b=2#frag' | url -

Options
-------
- ``url URL``          - parse URL from argument.
- ``url -``            - read URL from stdin.
- ``url --color MODE`` - color the output: ``auto`` (default), ``always`` or ``never``.
- ``url --no-color``   - the same as ``--color never``.

Without ``-``, the tool never reads stdin, and never from a terminal:
in cron or CI, stdin may never end, and a read of it would wait forever.

Under ``auto``, colors go to a terminal only, and a non-empty ``NO_COLOR`` turns them off.
``always`` and ``never`` win over ``NO_COLOR``.

Exit codes
----------
  0  Success.
  1  Usage error: a wrong command line, or no input URL.
  2  Input is not considered a valid absolute URL.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any, NoReturn
from urllib.parse import SplitResult, parse_qsl, urlsplit, urlunsplit


class TerminalColorScheme:
    """Container for ANSI color escape sequences.

    The actual values depend on whether colors are enabled.
    If colors are disabled, all attributes are set to an empty string
    so that formatted output remains readable without color support.
    """

    __slots__ = ("reset", "bold", "dim", "cyan", "green", "yellow", "magenta")

    def __init__(self, enabled: bool) -> None:
        """Set each color to its escape sequence, or to an empty string.

        Parameters
        ----------
        enabled : bool
            Whether to color the output.
        """
        if enabled:
            self.reset: str = "\033[0m"
            self.bold: str = "\033[1m"
            self.dim: str = "\033[2m"
            self.cyan: str = "\033[36m"
            self.green: str = "\033[32m"
            self.yellow: str = "\033[33m"
            self.magenta: str = "\033[35m"
        else:
            self.reset = ""
            self.bold = ""
            self.dim = ""
            self.cyan = ""
            self.green = ""
            self.yellow = ""
            self.magenta = ""


@dataclass(frozen=True, slots=True)
class UrlInspectionModel:
    """View model describing a parsed and normalized URL.

    Attributes
    ----------
    raw : str
        Original URL string as provided by the user.
    parsed : SplitResult
        Parsed URL components.
    normalized : str
        Normalized and compact textual representation of the URL.
    query_params : list[tuple[str, str]]
        Sequence of query parameters in (key, value) form.
    """

    raw: str
    parsed: SplitResult
    normalized: str
    query_params: list[tuple[str, str]]


_DEFAULT_PORTS: dict[str, int] = {
    "http": 80,
    "https": 443,
}

EXIT_OK: int = 0
EXIT_USAGE: int = 1
EXIT_NOT_URL: int = 2

# Maximum number of URL characters to show in error messages.
ERROR_URL_PREVIEW_LEN: int = 15


def print_stderr(*args: Any) -> None:
    """Print the given arguments to stderr.

    Parameters
    ----------
    *args : Any
        Objects to print. They are passed directly to :func:`print`.
    """
    # noinspection PyTypeChecker
    print(*args, file=sys.stderr)


def generate_error_preview(text: str, max_len: int = ERROR_URL_PREVIEW_LEN) -> str:
    """Return a shortened preview of the text (URL) for error messages.

    Parameters
    ----------
    text : str
        Full string to preview.
    max_len : int
        Maximum number of characters to include in the preview
        before appending ``"..."``. Defaults to ``ERROR_URL_PREVIEW_LEN``.

    Returns
    -------
    str
        Preview string suitable for use in error messages.
    """
    if len(text) <= max_len:
        return text

    return f"{text[:max_len]}..."


def validate_and_parse_url(url: str) -> SplitResult:
    """Parse and validate an absolute URL.

    Validation rules (heuristic but strict for CLI use)
    ---------------------------------------------------
    - Whitespace at both ends is cut off, and none is allowed inside.
    - Parsed scheme must be non-empty.
    - Parsed netloc must be non-empty.
    - Parsed hostname must be non-empty.
    - A port, if given, must be a number from 0 to 65535.

    Parameters
    ----------
    url : str
        Input URL string.

    Returns
    -------
    SplitResult
        Parsed URL components.

    Raises
    ------
    ValueError
        If the input does not satisfy the conditions for an absolute URL.
    """
    if not url:
        raise ValueError("URL is empty")
        
    url = url.strip()

    # Single-pass check; short-circuits as soon as whitespace is found
    for char in url:
        if char.isspace():
            raise ValueError("URL must not contain whitespace")

    parsed: SplitResult = urlsplit(url)

    if not parsed.scheme:
        raise ValueError("URL must have a non-empty scheme")

    if not parsed.netloc:
        raise ValueError("URL must have a network location (host[:port])")

    if parsed.hostname is None or parsed.hostname == "":
        raise ValueError("URL must have a hostname")

    # urllib parses the port only when it is read, and raises ValueError on one that is wrong.
    _ = parsed.port

    return parsed


def construct_network_location(
        username: str,
        password: str,
        host: str,
        port: int | None,
) -> str:
    """Build the ``netloc`` component from userinfo, host and port.

    Parameters
    ----------
    username : str
        Username part, or an empty string if not present.
    password : str
        Password part, or an empty string if not present.
    host : str
        Hostname (already normalized if needed); an IPv6 address has no brackets.
    port : int | None
        Port number if present, otherwise ``None``.

    Returns
    -------
    str
        Netloc string in the form ``"user:pass@host:port"``
        with individual parts omitted if not present.
    """
    user_info: str = ""

    if username:
        user_info = username
        if password:
            user_info += f":{password}"
        user_info += "@"

    # urllib takes the brackets off an IPv6 address, and a URL needs them back:
    # else the colons of the address read as the colon before a port.
    host_port: str = f"[{host}]" if ":" in host else host

    if port is not None:
        host_port = f"{host_port}:{port}"

    return user_info + host_port


def extract_normalized_components(
        parsed: SplitResult
) -> tuple[str, str, str, str, str]:
    """Return normalized URL components suitable for ``urlunsplit``.

    Normalization rules
    -------------------
    - Scheme is lowercased.
    - Hostname is lowercased.
    - Default ports (80 for http, 443 for https) are stripped.
    - Empty path is replaced with ``"/"``.
    - Query and fragment are preserved as-is.

    Parameters
    ----------
    parsed : SplitResult
        Parsed URL components.

    Returns
    -------
    tuple[str, str, str, str, str]
        Tuple ``(scheme, netloc, path, query, fragment)`` ready
        to be passed to :func:`urllib.parse.urlunsplit`.
    """
    scheme: str = parsed.scheme.lower()

    username: str = parsed.username or ""
    password: str = parsed.password or ""
    host: str = (parsed.hostname or "").lower()
    port: int | None = parsed.port

    default_port: int | None = _DEFAULT_PORTS.get(scheme)

    if default_port is not None and port == default_port:
        port = None

    netloc: str = construct_network_location(
        username=username,
        password=password,
        host=host,
        port=port
    )

    path: str = parsed.path or "/"
    query: str = parsed.query
    fragment: str = parsed.fragment

    return scheme, netloc, path, query, fragment


def create_normalized_url_string(parsed: SplitResult) -> str:
    """Return a normalized and compact representation of a URL.

    Combined behavior
    -----------------
    - First normalizes components
      (scheme/host lowercased, default ports stripped, path defaulting to ``"/"``).
    - If path is empty or ``"/"``, and query and fragment are empty,
      returns only the origin: ``"scheme://netloc"``.
    - Otherwise, uses the normalized URL but removes a trailing ``"/"`` from the path,
      except for the root ``"/"``.

    Parameters
    ----------
    parsed : SplitResult
        Parsed URL components.

    Returns
    -------
    str
        Normalized and compact URL string.
    """
    scheme, netloc, path, query, fragment = extract_normalized_components(parsed)

    # Common fast path for origin-only URLs.
    if (path == "" or path == "/") and not query and not fragment:
        return f"{scheme}://{netloc}"

    if path.endswith("/") and path != "/":
        path = path[:-1]

    return urlunsplit((scheme, netloc, path, query, fragment))


def parse_query_parameters(parsed: SplitResult) -> list[tuple[str, str]]:
    """Extract query parameters as ``(key, value)`` pairs.

    Parameters
    ----------
    parsed : SplitResult
        Parsed URL components.

    Returns
    -------
    list[tuple[str, str]]
        List of query parameters in the order they appear in the query string.
        Blank values are preserved.
    """
    return parse_qsl(parsed.query, keep_blank_values=True)


def create_url_inspection_model(
        raw_url: str,
        parsed: SplitResult
) -> UrlInspectionModel:
    """Create a :class:`UrlInspectionModel` from the raw URL and parsed components.

    Parameters
    ----------
    raw_url : str
        Original URL string as provided by the user.
    parsed : SplitResult
        Parsed URL components.

    Returns
    -------
    UrlInspectionModel
        View model with normalized URL and parsed query parameters.
    """
    normalized: str = create_normalized_url_string(parsed)
    query_params: list[tuple[str, str]] = parse_query_parameters(parsed)

    return UrlInspectionModel(
        raw=raw_url,
        parsed=parsed,
        normalized=normalized,
        query_params=query_params,
    )


def print_key_value(
        key: str,
        value: str | None,
        color_scheme: TerminalColorScheme,
        indent: int = 0,
) -> None:
    """Print a colored key and its value.

    Parameters
    ----------
    key : str
        Label to print (for example ``"scheme"``).
    value : str | None
        Value to print. If ``None``, a dash ``"-"`` is rendered.
    color_scheme : TerminalColorScheme
        Active color palette.
    indent : int
        Number of leading spaces to insert before the key.
    """
    prefix: str = " " * indent
    rendered_value: str = value if value is not None else "-"

    print(f"{prefix}{color_scheme.cyan}{key}:{color_scheme.reset} {rendered_value}")


def print_optional_string(
        key: str,
        value: str | None,
        color_scheme: TerminalColorScheme,
        indent: int = 0,
) -> None:
    """Print a string component only if its value is truthy.

    Parameters
    ----------
    key : str
        Label to print.
    value : str | None
        Value to print if non-empty.
    color_scheme : TerminalColorScheme
        Color palette.
    indent : int
        Number of leading spaces to insert before the key.
    """
    if value:
        print_key_value(key, value, color_scheme, indent=indent)


def print_optional_integer(
        key: str,
        value: int | None,
        color_scheme: TerminalColorScheme,
        indent: int = 0,
) -> None:
    """Print an integer component only if its value is not ``None``.

    Parameters
    ----------
    key : str
        Label to print.
    value : int | None
        Integer value to print if present.
    color_scheme : TerminalColorScheme
        Color palette.
    indent : int
        Number of leading spaces to insert before the key.
    """
    if value is not None:
        print_key_value(key, str(value), color_scheme, indent=indent)


def render_url_report(
        model: UrlInspectionModel,
        color_scheme: TerminalColorScheme
) -> None:
    """Pretty-print information about the given URL model.

    Parameters
    ----------
    model : UrlInspectionModel
        URL view model to render.
    color_scheme : TerminalColorScheme
        Color palette used for highlighting keys and sections.
    """
    parsed: SplitResult = model.parsed

    # Single combined normalized + compacted representation
    print_key_value("Normalized", model.normalized, color_scheme)
    print()

    print(f"{color_scheme.bold}Components:{color_scheme.reset}")
    # Scheme is guaranteed non-empty after validation
    print_key_value("scheme", parsed.scheme, color_scheme, indent=2)

    username: str | None = parsed.username
    password: str | None = parsed.password
    hostname: str | None = parsed.hostname
    port: int | None = parsed.port
    path: str = parsed.path
    fragment: str = parsed.fragment
    query: str = parsed.query

    print_optional_string("username", username, color_scheme, indent=2)
    print_optional_string("password", password, color_scheme, indent=2)
    print_optional_string("hostname", hostname, color_scheme, indent=2)
    print_optional_integer("port", port, color_scheme, indent=2)
    print_optional_string("path", path, color_scheme, indent=2)
    print_optional_string("fragment", fragment, color_scheme, indent=2)

    if query:
        print_key_value("query", query, color_scheme, indent=2)
        params: list[tuple[str, str]] = model.query_params
        if params:
            print(f"{' ' * 2}{color_scheme.magenta}parameters:{color_scheme.reset}")
            for key, value in params:
                print(f"    - {color_scheme.cyan}{key}{color_scheme.reset} = {value}")

    print()


class UsageParser(argparse.ArgumentParser):
    """An argument parser that ends a wrong command line with EXIT_USAGE, not with 2."""

    def error(self, message: str) -> NoReturn:
        """Print the usage and what is wrong to stderr, and exit with EXIT_USAGE.

        Parameters
        ----------
        message : str
            What is wrong with the command line.

        Raises
        ------
        SystemExit
            Always.
        """
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def parse_command_line_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """Parse command-line arguments for the URL CLI.

    Parameters
    ----------
    argv : Sequence[str]
        Argument vector, usually ``sys.argv[1:]``.

    Returns
    -------
    argparse.Namespace
        Parsed arguments namespace.

    Raises
    ------
    SystemExit
        If the command line is wrong, or asks for the help.
    """
    parser: argparse.ArgumentParser = UsageParser(
        prog="url",
        description=(
            "Print out the parts of an absolute URL in a structured way. "
            "Set URL to '-' to read it from stdin, which must not be a terminal."
        ),
    )

    parser.add_argument(
        "url",
        nargs="?",
        default=None,
        help="The URL to parse, or '-' to read it from stdin.",
    )
    parser.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default="auto",
        help=(
            "Color the output: auto, the default, colors a terminal "
            "unless NO_COLOR holds a value; always and never win over NO_COLOR."
        ),
    )
    parser.add_argument(
        "--no-color",
        action="store_const",
        const="never",
        dest="color",
        help="The same as --color never.",
    )

    # argparse accepts any sequence of strings; no need to wrap into list()
    return parser.parse_args(argv)


def should_use_color(mode: str, *, is_terminal: bool, is_no_color_set: bool) -> bool:
    """Decide whether the output gets colors.

    ``always`` and ``never`` win over NO_COLOR (https://no-color.org).

    Parameters
    ----------
    mode : str
        The value of ``--color``: ``auto``, ``always`` or ``never``.
    is_terminal : bool
        Whether stdout is a terminal: under ``auto``, a pipe, a file or an agent gets plain text.
    is_no_color_set : bool
        Whether NO_COLOR holds a value.

    Returns
    -------
    bool
        True if the output gets colors.
    """
    if mode == "auto":
        return is_terminal and not is_no_color_set

    return mode == "always"


def read_url_input_from_stdin() -> str:
    """Read a URL string from stdin and strip surrounding whitespace.

    Returns
    -------
    str
        URL read from stdin, with leading and trailing whitespace removed.

    Raises
    ------
    SystemExit
        If stdin is a TTY (no piped data) or the resulting string is empty.
    """
    if sys.stdin.isatty():
        print_stderr("ERROR: stdin is a terminal: pipe the URL into url -.")

        raise SystemExit(EXIT_USAGE)

    data: str = sys.stdin.read()
    url: str = data.strip()

    if not url:
        print_stderr("ERROR: stdin is empty; no URL to parse.")

        raise SystemExit(EXIT_USAGE)

    return url


def determine_input_url(args: argparse.Namespace) -> str:
    """Determine the URL to use, either from arguments or stdin.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed CLI arguments.

    Returns
    -------
    str
        URL string to inspect.

    Raises
    ------
    SystemExit
        If neither a URL argument nor valid stdin data is available.
    """
    arg_url: str | None = args.url

    # stdin holds the URL only when - asks for it: a stdin that is no terminal
    # is no proof of input, since cron, CI and agents may give one that never ends.
    if arg_url is None:
        print_stderr("ERROR: no URL given: pass it as an argument, or pipe it in and pass -.")

        raise SystemExit(EXIT_USAGE)

    if arg_url != "-":
        return arg_url

    return read_url_input_from_stdin()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the URL inspection CLI.

    Parameters
    ----------
    argv : Sequence[str] | None
        Command-line arguments excluding the program name.
        If ``None``, ``sys.argv[1:]`` is used.

    Returns
    -------
    int
        Exit status code. ``0`` on success, non-zero on error.
    """
    if argv is None:
        argv = sys.argv[1:]

    args: argparse.Namespace = parse_command_line_arguments(argv)
    url_text: str = determine_input_url(args)

    try:
        parsed: SplitResult = validate_and_parse_url(url_text)
    except ValueError as exc:
        preview: str = generate_error_preview(url_text)
        print_stderr(
            f"ERROR: input is not recognized as a valid absolute URL: "
            f"{preview!r} ({exc})",
        )

        return EXIT_NOT_URL

    enable_colors: bool = should_use_color(
        args.color,
        is_terminal=sys.stdout.isatty(),
        is_no_color_set=bool(os.environ.get("NO_COLOR")),
    )
    color_scheme: TerminalColorScheme = TerminalColorScheme(enabled=enable_colors)

    model: UrlInspectionModel = create_url_inspection_model(raw_url=url_text, parsed=parsed)
    render_url_report(model, color_scheme)

    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
