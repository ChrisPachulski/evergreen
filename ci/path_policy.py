"""Shared repository-path and living-doc policy for CI evidence and result citations."""

from pathlib import PurePosixPath, PureWindowsPath
import re


MAX_PATH = 1024
DOC_SUFFIXES = frozenset({".md", ".markdown", ".mdx", ".rmd", ".qmd", ".rst"})
DOC_SUFFIX_BYTES = tuple(sorted(suffix.encode("ascii") for suffix in DOC_SUFFIXES))
EXEMPT_DOC_PARTS = frozenset({
    "adr", "adrs", "archive", "archives", "audit", "audits",
    "fixtures", "__fixtures__", "golden", "plans", "readiness",
    "rfc", "rfcs", "roadmaps", "specs", "testdata",
})
DATED_DOC_RE = re.compile(r"(?:^|[-_.])\d{4}-\d{2}-\d{2}(?:[-_.]|$)")


def is_protocol_path(path: object) -> bool:
    if not isinstance(path, str) or not path or len(path) > MAX_PATH:
        return False
    pure = PurePosixPath(path)
    return not (
        "\n" in path
        or "\r" in path
        or "\x00" in path
        or any("\ud800" <= char <= "\udfff" for char in path)
        or PureWindowsPath(path).is_absolute()
        or pure.is_absolute()
        or "\\" in path
        or path != pure.as_posix()
        or any(part in {".", ".."} for part in pure.parts)
    )


def is_living_doc(path: str) -> bool:
    pure = PurePosixPath(path)
    lower_parts = {part.casefold() for part in pure.parts}
    lower_name = pure.name.casefold()
    return (
        pure.suffix.casefold() in DOC_SUFFIXES
        and not (lower_parts & EXEMPT_DOC_PARTS)
        and not lower_name.startswith("changelog")
        and not (lower_name == "news" or lower_name.startswith("news."))
        and DATED_DOC_RE.search(pure.name) is None
    )
