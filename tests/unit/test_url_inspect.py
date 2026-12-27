"""Test url-inspect.py through main(), which takes a command line and prints a report."""

# The tests run on unittest, of the standard library alone, and their names state their rules.
# ruff: file-ignore[pytest-unittest-assertion, undocumented-public-method]

from __future__ import annotations

import contextlib
import io
import runpy
import unittest
from pathlib import Path

# The name of the script holds a hyphen, so no import statement can load it.
URL_INSPECT = runpy.run_path(str(Path(__file__).resolve().parents[2] / "url-inspect.py"))


def run_main(*arguments: str) -> tuple[int | str | None, str, str]:
    """Run main() on a command line, and take its status and output.

    Parameters
    ----------
    *arguments : str
        The command line without the program name.

    Returns
    -------
    tuple[int | str | None, str, str]
        The exit status, which SystemExit may give too, then stdout and stderr.
    """
    out = io.StringIO()
    err = io.StringIO()

    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status: int | str | None = URL_INSPECT["main"](list(arguments))
        except SystemExit as stopped:
            status = stopped.code

    return status, out.getvalue(), err.getvalue()


class UrlInspectTest(unittest.TestCase):
    """What url-inspect prints and returns for a command line."""

    def test_main_should_print_the_normalized_url_when_it_is_valid(self) -> None:
        # Arrange: capitals in the scheme and the host, a default port and a slash at the end
        url = "HTTPS://Example.COM:443/a/b/"

        # Act
        status, out, err = run_main(url)

        # Assert
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(out.splitlines()[0], "Normalized: https://example.com/a/b")

    # Regression: a port above 65535, or one that is no number, ended the program with a traceback.
    def test_main_should_reject_a_url_whose_port_is_no_port(self) -> None:
        # Arrange: the largest port, the number after it, and a word
        samples = [
            ("http://host:65535/", 0),
            ("http://host:65536/", 2),
            ("http://host:abc/", 2),
        ]

        for url, expected in samples:
            with self.subTest(url=url):
                # Act
                status, _, _ = run_main(url)

                # Assert
                self.assertEqual(status, expected)

    # Regression: the normalized URL lost the brackets of an IPv6 address.
    def test_main_should_keep_the_brackets_of_an_ipv6_address(self) -> None:
        # Arrange: one address has a port of its own, the other a default one, which main() drops
        samples = [
            ("http://[::1]:8080/x", "Normalized: http://[::1]:8080/x"),
            ("http://[2001:DB8::1]:80/", "Normalized: http://[2001:db8::1]"),
        ]

        for url, expected in samples:
            with self.subTest(url=url):
                # Act
                _, out, _ = run_main(url)

                # Assert
                self.assertEqual(out.splitlines()[0], expected)

    # Regression: urlparse split ";b" off the path, and the output dropped it.
    def test_main_should_keep_a_semicolon_part_of_the_path(self) -> None:
        # Arrange: a semicolon in the last segment of the path
        url = "http://example.com/a;b?x=1#f"

        # Act
        _, out, _ = run_main(url)

        # Assert
        self.assertEqual(out.splitlines()[0], "Normalized: http://example.com/a;b?x=1#f")
        self.assertIn("  path: /a;b", out.splitlines())

    # Regression: argparse ended a wrong command line with 2, the code of a rejected URL.
    def test_main_should_exit_with_a_usage_error_when_the_command_line_is_wrong(self) -> None:
        # Arrange: an option that does not exist, and one URL too many
        samples = [["--bogus"], ["http://a", "http://b"]]

        for arguments in samples:
            with self.subTest(arguments=arguments):
                # Act
                status, out, err = run_main(*arguments)

                # Assert
                self.assertEqual((status, out), (URL_INSPECT["EXIT_USAGE"], ""))
                self.assertIn("usage: url", err)
                self.assertIn("unrecognized arguments", err)


if __name__ == "__main__":
    unittest.main()
