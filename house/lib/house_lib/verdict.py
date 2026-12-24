"""The verdict line at the end of an agent's report.

    HOUSE-VERDICT: <pass|blockers|bench> tree=<hash> [scope=full]
"""
import re
from typing import NamedTuple

from . import record as records

_LINE = re.compile(
    rf"HOUSE-VERDICT: (?P<result>{'|'.join(records.VERDICTS)})"
    r" tree=(?P<tree>[0-9a-f]{40}|[0-9a-f]{64})"
    r"(?P<scope> scope=full)?")
# A row that looks meant as a verdict: the marker in any letter case, behind at
# most indentation, list, quote or emphasis characters and a short label.
_MEANT = re.compile(
    r"[\W\d_]*"  # anything but letters
    r"(?:[^\W\d_][^:]{0,30}?(?::|\s[-–—])[\W\d_]*)?"  # "Verdict: "
    r"HOUSE-VERDICT[*_`]*:",
    re.IGNORECASE)
_WRAPPING = "`*"  # models sometimes send the line as code or in bold


class Verdict(NamedTuple):
    result: str
    tree: str
    needs_full: bool


def parse(text: str) -> Verdict | None:
    """The verdict of the last row that looks meant as one.

    None if that row is not exactly a verdict line: an earlier "pass" must not
    stand in for a later verdict that was mistyped or decorated.
    """
    # Only "\n" ends a row; splitlines() would also split inside a sentence.
    meant = [row for row in text.split("\n") if _MEANT.match(row)]
    if not meant:
        return None
    found = _LINE.fullmatch(meant[-1].rstrip().strip(_WRAPPING).rstrip())
    if found is None:
        return None
    return Verdict(found["result"], found["tree"], found["scope"] is not None)
