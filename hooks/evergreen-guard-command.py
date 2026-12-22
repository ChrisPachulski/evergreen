#!/usr/bin/env python3
"""Classify decoded Bash tool input for the evergreen commit guard.

The threat boundary is recognizable Git intent in shlex-tokenized subcommand position — the
first non-option token after a `git` word — not arbitrary commands computed through variables,
the output of substitutions, aliases, or shell evaluation. A command written literally inside a
`$(...)` or backtick substitution runs, so its body is scanned like any other command. Words
inside quoted arguments (commit messages, pathspecs) are single tokens and never create intent.
Unparseable input (unbalanced quotes) degrades to coarse quote-stripped splitting, which may fail
closed. Beyond add/commit, a `git tag` creation whose refname begins `evergreen--v` is
classified for the release certification gate, and refused beside any other git invocation; tag
deletion, listing, and verification stay unclassified. A literal `cd` or `git -C` names further
directories the staged-index inspection must cover; a location the guard cannot follow (computed
paths, GIT_DIR or GIT_INDEX_FILE, `--git-dir`) is reported as unresolved, as is nesting too deep or
too wide to read, a substitution whose end a `case` pattern or comment obscures, or a heredoc
delimiter this file does not read. Such a command is refused only when it names git as a word.

shlex knows nothing of shell grammar beyond quoting, so four constructs must be separated from
the argument list before a command's options are read, or their words are misread as positional
pathspecs or committishes: newlines (which end a command), redirection operators with their
targets, heredoc bodies, and comments. It also drops the quotes, so an operator character inside
them is marked first and never ends a command. A comment is taken out of the argument list but
still scanned as a body of its own, so a `#` wrongly read as one cannot hide a command.

A heredoc body is always lifted out of the introducing command's argument list, because a body is
never an argument. Whether it is also SCANNED for intent is a separate question, and the default is
yes: an unrecognized command may hand its body to anything, and an allowlist of shells could never
be trusted to be complete. Scanning is skipped only where the body is provably not shell code — a
`git commit` reading its own message, a script for a language that is not the shell, a payload
copied into a file — and never on a line that also reaches a shell, `eval`, or `source`. Ambiguity
resolves toward scanning more text: recursion can only add detected intent, never hide it.
"""

import functools
import itertools
import json
import os
import re
import shlex
import sys


def normalize_shell_word_joins(command: str) -> str:
    command = command.replace("\\\n", "")
    command = re.sub(r"\\(.)", r"\1", command, flags=re.DOTALL)
    return command.replace("'", "").replace('"', "")


CONTROL_TOKENS = {";", "&&", "||", "&", "|", "(", ")", "{", "}"}
# Git global options that consume the FOLLOWING token as their value when not written in
# `--option=value` form; the value must be skipped so it is never read as the subcommand.
GIT_VALUE_GLOBALS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace",
    "--config-env", "--attr-source", "--super-prefix", "--list-cmds",
}
# `git tag` forms that never certify anything: deletion, listing, and verification pass
# through. For `git tag`, `-v` means verify, not verbose.
TAG_NONCREATION = {"-d", "--delete", "-l", "--list", "-v", "--verify"}
# Options that make `git tag` list even without `-l`. Each takes its commit as `--option=value` or
# as the next token.
TAG_LISTING = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
# `-n` takes its count attached or not at all. A negative count does not list: `-n-1 NAME` creates.
TAG_LISTING_LINES_RE = re.compile(r"-n[0-9]*")
# The only other options a listing may carry. Any option outside these sets may cancel the listing
# (`--points-at=HEAD --no-points-at NAME` creates), so beside one the command is read as a creation.
TAG_LISTING_COMPANIONS = {
    "-i", "--ignore-case", "--sort", "--format", "--column", "--no-column", "--color",
}
# `git tag` options that consume the following token as their value when not written
# `--option=value`, so the value is never read as the refname or committish. Git accepts
# `--sort` and `--format` on a creation too.
TAG_VALUE_OPTIONS = {
    "-m", "--message", "-F", "--file", "-u", "--local-user", "--cleanup", "--trailer",
    "--sort", "--format",
}
# Every long option `git tag -h` prints, in the forms it prints. Git also accepts any unique prefix
# of one (`--mess`), so a name outside this set leaves unknown whether the next token is its value.
TAG_LONG_OPTIONS = {
    "--list", "--delete", "--verify", "--message", "--contains", "--no-contains", "--merged",
    "--no-merged",
} | {
    prefix + name for prefix in ("--", "--no-") for name in (
        "annotate", "file", "trailer", "edit", "sign", "cleanup", "local-user", "force",
        "create-reflog", "column", "omit-empty", "sort", "points-at", "format", "color",
        "ignore-case",
    )
}
RELEASE_TAG_PREFIX = "evergreen--v"
# Subcommands that can WRITE THE INDEX, and therefore decide what a commit in the same call
# finalizes. `add` is only the most common of them: `git mv secrets.txt .env && git commit`,
# `git apply --cached p.patch && git commit`, and `git stash pop && git commit` each stage
# content the PreToolUse hook never gets to inspect, because the index it reads is the one
# from before the call. Any of these paired with a commit is compound for the same reason
# `add` is. Only `add` and `commit` classify on their own — see main().
STAGING_SUBCOMMANDS = {
    "add", "mv", "rm", "apply", "stash", "restore", "checkout", "reset",
    "update-index", "read-tree", "cherry-pick", "revert", "merge", "rebase", "am",
}
UNSAFE_LONG = {
    "--all", "--include", "--only", "--interactive", "--patch",
    "--pathspec-from-file", "--pathspec-file-nul",
}
VALUE_OPTIONS = {
    "-m", "--message", "-F", "--file", "--author", "--date",
    "-C", "--reuse-message", "-c", "--reedit-message", "--fixup",
    "--squash", "--cleanup", "--trailer", "--gpg-sign",
}
SAFE_LONG = {
    "--quiet", "--verbose", "--no-verify", "--allow-empty",
    "--allow-empty-message", "--amend", "--no-post-rewrite", "--signoff",
    "--no-gpg-sign", "--dry-run", "--status", "--no-status", "--short",
    "--branch", "--porcelain", "--long", "--null", "--no-ahead-behind",
    "--ahead-behind", "--edit", "--no-edit", "--reset-author",
    # Its mode is optional and only ever attached (`--untracked-files=no`, `-uno`), so the next
    # token is never its value: reading it as one swallowed a following `-a`.
    "--untracked-files",
}
SAFE_SHORT = set("qvnsSezu")
UNSAFE_SHORT = set("aiop")
# Basenames that execute a quoted command-string body via -c (or a short cluster containing c,
# e.g. -lc/-xc/-ec). Matching the basename catches path-qualified forms like /bin/bash.
SHELL_INTERPRETERS = {"sh", "bash", "zsh", "dash", "ksh"}
# A redirection operator and its target are shell plumbing, not arguments to the command. Both
# glued (`>out`, `2>&1`, `<<EOF`) and separated (`> out`) forms occur; `<<<` is a here-string.
REDIRECTION_RE = re.compile(r"^(?:\d+|&)?(?:<<-|<<<|<<|>>|>\||&>>|&>|<>|<|>)(.*)$", re.DOTALL)
# The characters that end an unquoted word, and so the only ones a comment's `#` can follow.
WORD_ENDS = " \t\n;&|()<>"
DOUBLE_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL)
# A heredoc delimiter is taken literally, but one holding any of these is not read at all.
UNREAD_DELIMITER = ("$(", "${", "$'", '$"', "`")
# The longest heredoc delimiter looked up in an index of the text's lines before they are walked.
MAX_DELIMITER = 200
# Inside `((...))`, `$[...]`, and an assignment's `name[...]` a `<<` is a shift and a `#` opens no
# comment.
SUBSCRIPT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\[")
REGION_COMMENT_RE = re.compile(r"[\s;&|()<>\[]#")
REGION_HAZARD_RE = re.compile("<<|" + REGION_COMMENT_RE.pattern)
REGION_OPENER_RE = re.compile(r"(?<![$\\])\((?=\()|(?<!\\)\$(?=\[)|(?<=[A-Za-z0-9_])(?=\[)")
# An opener bash can only read as arithmetic: `((`, `$[`, or a `name[` that begins a command, never
# one that is an argument (`cat a[ <<EOF ]`).
ARITHMETIC_OPENER_RE = re.compile(
    r"(?<![$\\])\((?=\()|(?<!\\)\$(?=\[)"
    r"|(?:\A|(?<![\\<>])[;&|\n])[ \t]*(?P<subscript>[A-Za-z_][A-Za-z0-9_]*\[)"
)
SHIFT_RE = re.compile(r"<<<|<<-?(?:[ \t]|\\\n)*")
# Characters one walk may look ahead for the ends of such regions, about a second's work. Past it the
# command is ambiguous, or many unclosed openers would outrun the hook's timeout, which allows.
MAX_LOOKAHEAD = 1_500_000
# A comment naming none of these can add no intent, so it costs none of the MAX_SCANS bodies.
COMMENT_INTENT_RE = re.compile(r"git|GIT_|cd|pushd|popd|\$'")
# `git` as a word, or as the last component of a path, that bash could run; `.github`, `digit`, and
# `git-lfs` are other words. `$x` is empty when unset, so it may be glued to the word (`$x"git"`).
GIT_WORD_RE = re.compile(r"(?<![\w.@-])git(?![\w./:@-])")
PARAMETER_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-])")
# Redirection operators that carry a shlex punctuation character inside them. shlex would split
# the command at that character, stranding every later argument in a segment with no `commit` in
# it, so `git commit 2>&1 -a` read as safe. Each is rewritten to an equivalent plain redirection
# before tokenizing; none of them can name a pathspec, so nothing is lost by flattening them. A
# duplication keeps its target word, whatever it is (`>&1`, `>&-`, `>&"$fd"`), as the target of the
# plain redirection it becomes.
AMPERSAND_REDIRECT_RE = re.compile(r"(?<![&|])&(>>?)")
FD_DUPLICATION_RE = re.compile(r"(\d*[<>])&")
FORCED_WRITE_RE = re.compile(r">\|")
# Process substitution puts a command inside an argument list. Its parentheses split the token
# stream, so the arguments after it cannot be scanned; a commit carrying one is refused instead.
PROCESS_SUBSTITUTION = ("<(", ">(")
# Commands whose stdin is a script in a language that is not the shell. Words in a body they read
# are never shell words, so they create no Git intent — the reasoning that makes a quoted `-m`
# message inert. Anything NOT listed here is scanned, so an unknown interpreter fails closed.
STDIN_INTERPRETERS = {
    "python", "python2", "python3", "node", "nodejs", "deno", "ruby", "perl", "php", "lua",
    "awk", "gawk", "mawk", "sed", "jq", "ed", "bc", "dc", "psql", "mysql", "sqlite3",
    "R", "Rscript", "osascript",
}
# Commands that copy stdin onward unchanged. Their body is a payload only when the line also names
# a destination file; a bare `cat <<EOF` writes to stdout, which anything may be reading, so it is
# left to the default and scanned.
STDIN_WRITERS = {"cat", "tee", "dd", "base64"}
# Words that run their argument or their stdin as shell code, whatever else the line looks like.
SOURCE_WORDS = {".", "source", "eval"}
# Words that run the command after them, so the word that decides the line is further right.
COMMAND_WRAPPERS = {"env", "command", "exec", "nohup", "nice", "stdbuf", "builtin", "time", "eval"}
# Each wrapper's options that take an operand: (short letters, long names). The operand is skipped
# with its option, or `env -u NAME` read NAME as the command and hid every assignment after it.
WRAPPER_VALUE_OPTIONS = {
    "env": ("uCSPLU", ("--unset", "--chdir", "--split-string")),
    "nice": ("n", ("--adjustment",)),
    "stdbuf": ("ioe", ("--input", "--output", "--error")),
    "exec": ("a", ()),
}
# Reserved words that may open a command position: the command they introduce is further right,
# so `if GIT_DIR=x git commit` and `do cd x` are read past them.
CONTROL_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!"}
ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Every scan of a nested body (eval/-c string, heredoc, substitution) is one level deeper. Past this
# many levels, or this many bodies in all, the command is refused outright: an uncapped walk let
# 1050 nested `$(` exhaust the Python stack, and the crash fell through to a fallback that allowed
# the commit. The total keeps a wide command from outrunning the hook's timeout, which also allows.
MAX_NESTING = 10
MAX_SCANS = 200
# The staged-index inspection reads the repository the command will commit in. A literal `cd` or
# `git -C` is followed; these redirect the repository or index in ways the hook does not follow, so
# a commit carrying one is refused rather than checked against the wrong index.
GIT_LOCATION_ENV = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}
GIT_LOCATION_OPTIONS = {"--git-dir", "--work-tree"}
DIRECTORY_CHANGERS = {"cd", "pushd", "popd"}
DECLARATION_WORDS = {"export", "declare", "typeset", "local", "readonly"}
# The builtins a followed `cd` relies on. A function or an alias with one of these names, or an entry
# the shells keep for one (`BASH_ALIASES[cd]=`, zsh's `functions[cd]=`), may leave the shell where it was.
MOVING_BUILTINS = DIRECTORY_CHANGERS | {"command", "builtin"}
MOVER_NAMES = "|".join(sorted(MOVING_BUILTINS))
MOVER_ALIAS_RE = re.compile(rf"(?:{MOVER_NAMES})=")
MOVER_ENTRY_RE = re.compile(rf"(?:BASH_ALIASES|aliases|galiases|functions)\[(?:{MOVER_NAMES})\]\+?=")
MOVER_GLUED_RE = re.compile(rf"(?:{MOVER_NAMES})\(\)")
# A substitution leaves this mark where it stood. Every keyword comparison strips it, so a word
# glued to a substitution still reads as itself, but a `cd` or `-C` operand that carries it was
# computed, and the literal prefix around it names a directory the command may never run in.
COMPUTED = "\x1f"
# The `)` closing a substitution is found by counting parentheses, which knows no shell grammar.
# A `case` pattern's `)` and a `)` inside a comment are indistinguishable from it to the count, so
# a body carrying either word is refused instead of being delimited by a guess.
AMBIGUOUS_WORD_RE = re.compile(r"#|case(?=[\s;&|()]|$)")
# Each directory change is its own fact, however often the same operand repeats: `cd child && cd
# child` lands in child/child, and folding the two into one set member hid the second change. Each
# git invocation is its own fact too, because a release tag must be the only one in its call.
FACT_SERIAL = itertools.count()
# Directories one command may run git in, past which it is refused rather than inspected: each costs
# the hook an index read inside its timeout, and resolving every `-C` against every `cd` once let 1600
# of each print 2.5 million lines.
MAX_TARGETS = 32
# Shell operators, and the characters that make them up. shlex glues adjacent operator characters
# into one token (`);`, `()`), which is split back into its operators before any is read.
OPERATOR_CHARACTERS = ";&|(){}"
OPERATOR_RE = re.compile(r";;&|;;|;&|\|&|&&|\|\||[;&|(){}]")
# shlex drops the quotes, after which a quoted `;` or `>` reads exactly like the operator. Each one
# is swapped for a private-use character before tokenizing and swapped back once operators are read.
MARK_QUOTED = {ord(sign): 0xE000 + place for place, sign in enumerate(OPERATOR_CHARACTERS + "<>")}
UNMARK_QUOTED = {mark: sign for sign, mark in MARK_QUOTED.items()}
# `$'...'` is a quoted word whose backslash escapes the shell decodes; shlex knows neither the `$`
# nor the escapes, so `$'evergreen--v9'` read as `$evergreen--v9` and created no intent.
ANSI_C_RE = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
ANSI_C_ESCAPE_RE = re.compile(
    r"\\(?:([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|c(.)|(.))",
    re.DOTALL,
)
ANSI_C_LETTERS = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
    "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}


class AmbiguousSubstitution(Exception):
    """Text whose end this file cannot place: a substitution body, a heredoc, or an arithmetic."""


def _basename(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def _heredoc_word(text: str, index: int) -> "tuple[str, bool, int] | None":
    """(delimiter, quoted, end) for the word after a `<<` or `<<-`, or None when no word follows.

    The whole word counts, quoted or not, up to the character that ends it: cutting `EOF.1` at its
    dot let a later `EOF` line end the body, and every command between the two read as message text.
    A delimiter this does not read exactly raises AmbiguousSubstitution.
    """
    while text.startswith((" ", "\t", "\\\n"), index):
        index += 2 if text[index] == "\\" else 1
    if text.startswith("#", index):
        return None
    start = index
    pieces = []
    quoted = False
    while index < len(text) and text[index] not in WORD_ENDS:
        character = text[index]
        if text.startswith(UNREAD_DELIMITER, index):
            raise AmbiguousSubstitution
        if text.startswith("\\\n", index):
            index += 2
            continue
        end = index + 1
        piece = character
        if character == "\\":
            end += 1
            piece = text[index + 1:end]
        elif character == "'":
            end = text.find("'", index + 1) + 1
            piece = text[index + 1:end - 1]
        elif character == '"':
            span = DOUBLE_QUOTED_RE.match(text, index)
            end = span.end() if span else 0
            piece = re.sub(r'\\([$`"\\])', r"\1", span.group(1).replace("\\\n", "")) if span else ""
        if not end or "\n" in piece or (character == '"' and any(x in piece for x in UNREAD_DELIMITER)):
            raise AmbiguousSubstitution
        quoted = quoted or character in "\\'\""
        pieces.append(piece)
        index = end
    return ("".join(pieces), quoted, index) if index > start else None


def _continues(line: str) -> bool:
    """True when line ends in a backslash that is not itself escaped."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


@functools.lru_cache(maxsize=16)
def _last_lines(text: str, expands: bool) -> "dict[str, int]":
    """Where the last copy of each line begins, its leading tabs dropped, joined as `_heredoc_body`
    joins it from there. A line longer than MAX_DELIMITER is left out."""
    last: "dict[str, int]" = {}
    pieces = text.split("\n")
    start = len(text) + 1
    line: "str | None" = None
    for number in range(len(pieces) - 1, -1, -1):
        piece = pieces[number]
        start -= len(piece) + 1
        if not (expands and number + 1 < len(pieces) and _continues(piece)):
            line = piece
        elif line is not None:
            line = piece[:-1] + line
        if line is not None and len(line.lstrip("\t")) > MAX_DELIMITER:
            line = None
        if line is not None:
            last.setdefault(line.lstrip("\t"), start)
    return last


def _heredoc_body(
    text: str, index: int, delimiter: str, strip_tabs: bool, expands: bool,
) -> "tuple[str, int] | None":
    """(body, index past its delimiter line) for the body starting at index, or None if none ends it.

    An unquoted delimiter's body (`expands`) joins backslash-newlines before its lines are compared;
    a quoted one's lines stand as written, so `x \\` above `EOF` does not absorb the delimiter.
    """
    wanted = delimiter.lstrip("\t")
    if len(wanted) <= MAX_DELIMITER and _last_lines(text, expands).get(wanted, -1) < index:
        return None
    body = []
    line = ""
    while index < len(text):
        end = text.find("\n", index)
        end = len(text) if end < 0 else end
        piece = text[index:end]
        index = end + 1
        if expands and end < len(text) and _continues(piece):
            line += piece[:-1]
            continue
        line += piece
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return "\n".join(body), index
        body.append(line)
        line = ""
    return None


def _feeds_a_shell(line: str) -> bool:
    """True when the line introducing a heredoc hands its body to a shell or to eval."""
    for token in shell_tokens(line):
        if token == "eval" or _basename(token) in SHELL_INTERPRETERS:
            return True
    return False


def _command_word(
    segment: "list[str]", options: "list[tuple[str, str]] | None" = None,
) -> "tuple[int, str] | None":
    """(index, token) of the word a segment actually runs, past keywords, assignments, wrappers,
    and wrapper options with their operands. Each wrapper option is appended to `options` as
    (wrapper, letter or long name)."""
    wrapper = ""
    skip = False
    for index, token in enumerate(segment):
        if skip:
            skip = False
            continue
        if token.startswith("-") and (token != "-" or wrapper == "env"):
            letters, names = WRAPPER_VALUE_OPTIONS.get(wrapper, ("", ()))
            if token.startswith("--"):
                name = token.partition("=")[0]
                found = [option for option in names if name != "--" and option.startswith(name)]
                if options is not None:
                    options.append((wrapper, found[0] if len(found) == 1 else name))
                # getopt accepts any unambiguous prefix of a long option, `--uns NAME` included.
                skip = bool(found) and "=" not in token
                continue
            for position, letter in enumerate(token[1:], start=2):
                if options is not None:
                    options.append((wrapper, letter))
                if letter in letters:
                    skip = position == len(token)
                    break
            continue
        if token in CONTROL_KEYWORDS or ASSIGNMENT_RE.match(token):
            continue
        if _basename(token) in COMMAND_WRAPPERS:
            wrapper = _basename(token)
            continue
        return index, token
    return None


def _redirects_to_file(line: str) -> bool:
    """True when an unquoted `>` sends this line's output somewhere other than the terminal."""
    quote = None
    for character in line:
        if quote is not None:
            quote = None if character == quote else quote
        elif character in "'\"":
            quote = character
        elif character == ">":
            return True
    return False


def _body_is_data(segment: str, captured: bool = False) -> bool:
    """True when the heredoc body this command segment introduces cannot become shell commands.

    The default is False, and that direction is the whole point: a body scanned needlessly costs a
    false positive, while a body skipped wrongly is a hole, and an allowlist of shells could not
    know about `fish`, `sh<<EOF`, or `. /dev/stdin`. Only three shapes are provably inert — a
    `git commit` or `git tag` reading its message, a script for a non-shell interpreter, and a
    payload copied into a file or `captured` by a command substitution, whose output becomes words
    rather than commands — and none of them counts on a line that also reaches a shell, `eval`, or
    `source`, which is why those are checked first.
    """
    if _feeds_a_shell(segment):
        return False
    tokens = shell_tokens(segment)
    found = _command_word(tokens)
    if found is None:
        return False
    index, word = found
    if word in SOURCE_WORDS:
        return False
    basename = _basename(word)
    if basename == "git":
        return git_subcommand(tokens, index) in ("commit", "tag")
    if basename in STDIN_INTERPRETERS:
        return True
    return basename in STDIN_WRITERS and (captured or _redirects_to_file(segment))


@functools.lru_cache(maxsize=4096)
def _matched_end(text: str, start: int, opener: str, closer: str) -> "int | None":
    """Index of the closer matching an opener just before start, or None when the text ends first.

    Bash pairs the two through quotes, escapes, and substitutions and knows no comments here.
    """
    depth = 1
    double_quoted = False
    index = start
    while index < len(text):
        character = text[index]
        end = index + 1
        if character == "\\":
            end += 1
        elif text.startswith("$(", index):
            end = _substitution_end(text, index + 2) + 1
        elif character == "`":
            end = _backtick_end(text, index) + 1
        elif character == '"':
            double_quoted = not double_quoted
        elif double_quoted:
            pass
        elif ansi := ANSI_C_RE.match(text, index):
            end = ansi.end()
        elif character == "'":
            end = text.find("'", end) + 1 or len(text)
        elif text.startswith("${", index):
            brace = _matched_end(text, index + 2, "{", "}")
            end = len(text) if brace is None else brace + 1
        elif character in (opener, closer):
            depth += 1 if character == opener else -1
            if depth == 0:
                return index
        index = end
    return None


def _region(text: str, index: int, opens_word: bool) -> "tuple[int, int | None, int] | None":
    """(start, end, reached) for the arithmetic or subscript opening at index, None if none opens.

    `end` is None when the opener is not closed as one: bash reads a `((` whose inner parenthesis is
    not closed by `))` as a subshell, and a `name[` nothing closes as a word. `reached` is how far the
    search looked, the end of the text when nothing closes it. Whether bash reads `((` or `name[`
    this way also depends on the command position, which is not tracked, so a caller treats a region
    holding a `#` or `<<` as readable both ways."""
    if text.startswith("((", index):
        inner = _matched_end(text, index + 2, "(", ")")
        if inner is None:
            return index + 2, None, len(text)
        return index + 2, inner + 1 if text.startswith("))", inner) else None, inner + 1
    subscript = SUBSCRIPT_RE.match(text, index) if opens_word else None
    if subscript or text.startswith("$[", index):
        start = subscript.end() if subscript else index + 2
        end = _matched_end(text, start, "[", "]")
        return start, end, len(text) if end is None else end
    return None


def _looked(before: int, region: "tuple[int, int | None, int]") -> int:
    """The characters one walk has looked ahead, this region's added."""
    total = before + region[2] - region[0]
    if total > MAX_LOOKAHEAD:
        raise AmbiguousSubstitution
    return total


def _arithmetic_end(text: str, index: int) -> "int | None":
    """Index of the last `)` of the `((...))` opening at index, or None when it is not one."""
    region = _region(text, index, False) if text.startswith("((", index) else None
    return region[1] if region else None


def _without_unread_shifts(arithmetic: str) -> str:
    """arithmetic with each `<<` whose operand no heredoc reader could read (`1 << ${x}`) spelled as a
    redirection from a literal `<`, which hides none of the words after it."""
    def spelled(shift: "re.Match[str]") -> str:
        try:
            if shift.group() != "<<<":
                _heredoc_word(arithmetic, shift.end())
        except AmbiguousSubstitution:
            return "<\\<"
        return shift.group()

    return SHIFT_RE.sub(spelled, arithmetic)


def _backtick_end(text: str, start: int) -> int:
    """Index of the backtick closing the one at start, or len(text) if none does."""
    end = start + 1
    while end < len(text) and text[end] != "`":
        end += 2 if text[end] == "\\" else 1
    return min(end, len(text))


def _substitution_end(text: str, start: int) -> int:
    """Index of the `)` closing the `$(` body that begins at start, or len(text) if none does.

    Quotes, nested parentheses, and heredoc bodies inside the substitution are honoured, so a `)`
    in a message read through `"$(cat <<'EOF' ... EOF)"` does not end the body early. An unclosed
    body runs to end of input, which can only scan more text, never less. An unquoted word that
    opens a `case` or a comment raises AmbiguousSubstitution: its `)` may or may not end the body.
    So does a subscript holding a `<<`, or an arithmetic holding a `#`, that may not be one.
    `$((...))` is matched as arithmetic, which holds neither.
    """
    arithmetic = _arithmetic_end(text, start - 1)
    if arithmetic is not None:
        return arithmetic
    looked = 0
    depth = 1
    quote = None
    pending: "list[tuple[str, bool, bool]]" = []
    may_doubt = "#" in text or "<<" in text
    index = start
    while index < len(text):
        character = text[index]
        opens_word = index == start or text[index - 1] in WORD_ENDS
        if quote == "'":
            quote = None if character == "'" else quote
        elif character == "\\":
            index += 1
        elif quote == '"':
            quote = None if character == '"' else quote
        elif ansi := ANSI_C_RE.match(text, index):
            index = ansi.end()
            continue
        elif character in "'\"":
            quote = character
        elif opens_word and AMBIGUOUS_WORD_RE.match(text, index):
            raise AmbiguousSubstitution
        elif character == "\n" and pending:
            index += 1
            for delimiter, strip_tabs, expands in pending:
                found = _heredoc_body(text, index, delimiter, strip_tabs, expands)
                if found is None:
                    return len(text)
                index = found[1]
            pending = []
            continue
        elif text.startswith("<<<", index):
            index += 2
        elif text.startswith("<<", index):
            strip_tabs = text.startswith("<<-", index)
            word = _heredoc_word(text, index + 2 + strip_tabs)
            if word:
                pending.append((word[0], strip_tabs, not word[1]))
                index = word[2]
                continue
            index += 1
        elif text.startswith("$((", index) and (end := _arithmetic_end(text, index + 1)) is not None:
            index = end
        elif may_doubt and (region := _region(text, index, opens_word)):
            looked = _looked(looked, region)
            if region[1] is not None and REGION_HAZARD_RE.search(text, region[0] - 1, region[1]):
                if character not in "($" or REGION_COMMENT_RE.search(text, region[0] - 1, region[1]):
                    raise AmbiguousSubstitution
                index = region[1]
            elif character == "(":
                depth += 1
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return len(text)


def _ansi_c_text(raw: str) -> str:
    """The text a `$'...'` body stands for, with its backslash escapes decoded."""
    def decoded(escape: "re.Match[str]") -> str:
        octal, byte, short, long, control, letter = escape.groups()
        if letter:
            return ANSI_C_LETTERS.get(letter, "\\" + letter)
        if control:
            return chr(ord(control) & 0x1F)
        code = int(octal, 8) & 0xFF if octal else int(byte or short or long, 16)
        return chr(code if code < 0xD800 or 0xE000 <= code < 0x110000 else 0xFFFD)

    return ANSI_C_ESCAPE_RE.sub(decoded, raw)


def _unquoted_syntax(text: str, index: int) -> "tuple[str, int] | None":
    """(replacement, end) for unquoted syntax at index that shlex does not know, else None.

    A newline ends a command. `$'...'` and `$"..."` are quoted words. A decoded one carries the
    COMPUTED mark, so a directory spelled that way is refused rather than followed.
    """
    if text[index] == "\n":
        return " ; ", index + 1
    if text.startswith('$"', index):
        return "", index + 1
    ansi = ANSI_C_RE.match(text, index)
    if ansi:
        return shlex.quote(_ansi_c_text(ansi.group(1))) + '"' + COMPUTED + '"', ansi.end()
    return None


def _substitutions(text: str, honor_quotes: bool = True) -> "tuple[list[tuple[str, bool]], str]":
    """(bodies, rest): the `$(...)` and backtick substitutions in text, which the shell runs, and
    the text with each replaced by a quoted COMPUTED mark, as if its output were empty, and with
    the rest of its unquoted syntax put in terms shlex reads (see `_unquoted_syntax`). Each body is
    paired with whether it is quoted, so that its output stays one word and is never a command line.

    Single quotes make both literal; double quotes do not, which is how `git commit -m "$(git add
    x)"` ran an add the guard never saw. A heredoc body with an unquoted delimiter expands both
    kinds whatever quotes it holds, so it is read with `honor_quotes=False`. An unclosed substitution
    runs to end of input, scanning more text, never less. Only the body is scanned: the command a
    substitution's OUTPUT might form is computed, and stays outside the threat boundary. Keyword
    checks strip the mark, so `` `git add x`git commit `` still reads as a commit, while a path
    operand carrying it is known to be computed.
    """
    bodies = []
    rest = []
    last = 0
    quote = None
    braces = 0
    index = 0
    while index < len(text):
        character = text[index]
        if quote == "'":
            quote = None if character == "'" else quote
        elif character == "\\":
            index += 1
        elif text.startswith("${", index):
            braces += 1
            index += 1
        elif character == "}" and braces:
            braces -= 1
        elif character == "`":
            end = _backtick_end(text, index)
            bodies.append((text[index + 1:end].replace("\\`", "`"), quote is not None or not honor_quotes))
            rest.append(text[last:index] + '"' + COMPUTED + '"')
            index = last = end + 1
            continue
        elif text.startswith("$(", index):
            end = _substitution_end(text, index + 2)
            body = text[index + 2:end]
            if _arithmetic_end(text, index + 1) == end:
                body = _without_unread_shifts(body)
            bodies.append((body, quote is not None or not honor_quotes))
            rest.append(text[last:index] + '"' + COMPUTED + '"')
            index = last = end + 1
            continue
        elif honor_quotes and quote is None and character in "\n$" and (
            syntax := _unquoted_syntax(text, index)
        ):
            rest.append(text[last:index] + syntax[0])
            index = last = syntax[1]
            continue
        elif honor_quotes and character in "'\"" and quote in (None, character):
            quote = None if quote else character
        index += 1
    rest.append(text[last:])
    return bodies, "".join(rest)


def _apart(opener: "re.Match[str]") -> str:
    """A region's opener spelled so that it opens a subshell or nothing, never a region."""
    return "( " if opener.group() == "(" else opener.group() + "\\"


def _plain_reading(command: str, index: int, start: int) -> str:
    """command from start, inside the region opening at index, spelled so that nothing in it is read
    as arithmetic. A `<<` that only arithmetic can hold is no heredoc even so."""
    pieces = []
    looked = 0
    last = start
    # The separator before a `name[` decides whether it begins a command.
    begins = max(command.rfind(separator, 0, index) for separator in ";&|\n")
    opener = ARITHMETIC_OPENER_RE.search(command, max(begins, 0))
    while opener and looked <= MAX_LOOKAHEAD:
        subscript = opener.group("subscript")
        region = _region(command, opener.start("subscript") if subscript else opener.start(), True)
        looked += region[2] - region[0]
        resume = opener.end()
        if region[1] is not None and (
            not subscript or command.startswith(("]=", "]+="), region[1])
        ) and region[0] >= last:
            pieces += [command[last:region[0]], _without_unread_shifts(command[region[0]:region[1]])]
            resume = last = region[1]
        opener = ARITHMETIC_OPENER_RE.search(command, resume)
    return REGION_OPENER_RE.sub(_apart, "".join(pieces) + command[last:])


def _arithmetic_reading(text: str) -> str:
    """text spelled so that every `#` and `<<` in it is read as arithmetic would, as neither a comment
    nor a heredoc."""
    shifted = re.sub(r"<<<?-?[ \t]*", lambda _shift: "<\\<", REGION_OPENER_RE.sub(_apart, text))
    return shifted.replace("#", "\\#")


def _comment_bodies(comment: str) -> "list[str]":
    """The body to scan for a comment, or none when it can add no intent.

    Only a `#` that was no comment after all makes this text run, and then it is an argument of the
    command before it. Each `#` is escaped to read as that argument rather than as a comment again.
    """
    named = COMMENT_INTENT_RE.search(comment) or COMMENT_INTENT_RE.search(normalize_shell_word_joins(comment))
    return [comment.replace("#", "\\#")] if named else []


def read_script(
    command: str, captured: bool = False,
) -> "tuple[str, list[str], list[tuple[str, bool]]]":
    """(command text, bodies to scan, substitutions expanded in heredoc bodies): the command with
    its lines joined, its comments dropped, and its heredoc bodies lifted out.

    One walk does all three, because each decides the others: a comment ends at its newline whatever
    precedes it, so lines cannot be joined first, and a `#` or `<<` counts only where the quoting and
    the text around it let bash read it as one.

    Text is never hidden. A body is lifted out of the argument scan only when its delimiter is
    actually found. An unterminated or mis-detected heredoc leaves every line where it was, so the
    worst a wrong guess can do is scan too much. Consuming to end of input would have done the
    opposite — silently deleting a later `git add` or `git commit` from the text being classified. A
    comment is scanned as a body of its own. Text that holds a `#` or `<<` where bash may be reading
    arithmetic or a subscript is read as one, and from there on is also a body read as if it were not.
    After a `((` that nothing closes it is the other way round.

    Bodies are scanned by default. A body is skipped only when `_body_is_data` can name why the
    command that reads it makes it inert, exactly as words inside `-m '...'` are inert. Anything
    else — a body piped onward, a command this file cannot identify — is still classified, so a
    shell nobody thought to list cannot become a blind spot. A body is judged by the command
    segment that owns the operator, never by the whole line, because a harmless `git commit -m x; `
    prefix must not vouch for a body belonging to something else; and any line reaching a shell has
    every one of its bodies scanned.

    A body is quoted by nothing, but an unquoted delimiter still expands the substitutions inside
    it, even in a commit message, so those are returned as a third list whatever the body is.
    """
    kept: list[str] = []
    scannable: list[str] = []
    expanded: "list[tuple[str, bool]]" = []
    # Heredocs whose bodies start at the next newline, each with the segment that owns it, and where
    # in `kept` each segment of the current line begins.
    pending: "list[tuple[str, bool, bool, int]]" = []
    cuts = [0]
    may_doubt = "#" in command or "<<" in command
    doubted = False
    unclosed = False
    looked = 0
    inert_until = 0
    quote = None
    braces = 0
    opens_word = True
    index = 0
    while index < len(command):
        character = command[index]
        end = index + 1
        if command.startswith("\\\n", index):
            index += 2
            continue
        if character == "\\":
            end += 1
        elif command.startswith("$(", index):
            end = _substitution_end(command, index + 2) + 1
        elif character == "`":
            end = _backtick_end(command, index) + 1
        elif command.startswith("${", index):
            braces += 1
            end += 1
        elif character == "}" and braces:
            braces -= 1
        elif character == '"':
            quote = None if quote else character
        elif quote:
            pass
        elif ansi := ANSI_C_RE.match(command, index):
            end = ansi.end()
        elif character == "'":
            end = command.find("'", end) + 1 or len(command)
        elif braces or index < inert_until:
            pass
        elif character == "#" and opens_word:
            end = command.find("\n", index)
            end = len(command) if end < 0 else end
            scannable += _comment_bodies(command[index:end])
            index = end
            continue
        elif character == "\n":
            line_reaches_a_shell = bool(pending) and _feeds_a_shell("".join(kept[cuts[0]:]))
            for delimiter, strip_tabs, expands, owner in pending:
                found = _heredoc_body(command, end, delimiter, strip_tabs, expands)
                if found is None:
                    continue
                body, end = found
                if expands:
                    expanded += _substitutions(body, honor_quotes=False)[0]
                bounds = cuts + [len(kept) + 1]
                segment = "".join(kept[bounds[owner]:bounds[owner + 1] - 1])
                if line_reaches_a_shell or not _body_is_data(segment, captured):
                    scannable.append(body)
            pending = []
            kept.append(character)
            cuts = [len(kept)]
            opens_word = True
            index = end
            continue
        elif command.startswith("<<<", index):
            end += 2
        elif command.startswith("<<", index):
            strip_tabs = command.startswith("<<-", index)
            end += 1 + strip_tabs
            word = _heredoc_word(command, end)
            if word:
                pending.append((word[0], strip_tabs, not word[1], len(cuts) - 1))
                # An empty delimiter still needs a word, or the operator would own the next argument.
                kept.append("<<" + shlex.quote(word[0] or "EOF"))
                opens_word = False
                index = word[2]
                continue
        elif character in ";|&":
            # Part of a redirection (`&>`, `2>&1`, `>|`), these separate nothing.
            joins = bool(kept) and kept[-1] in ("<", ">")
            if not joins and not command.startswith("&>", index):
                cuts.append(len(kept) + 1)
        elif may_doubt and (region := _region(command, index, opens_word)):
            looked = _looked(looked, region)
            start, stop, reached = region
            if stop is not None:
                inert_until = stop
                if not doubted and REGION_HAZARD_RE.search(command, start - 1, stop):
                    doubted = True
                    scannable.append(_plain_reading(command, index, start))
            elif character == "(" and reached == len(command) and not unclosed and (
                REGION_HAZARD_RE.search(command, start - 1)
            ):
                unclosed = True
                scannable.append(_arithmetic_reading(command[start:]))
        kept.append(command[index:end])
        opens_word = quote is None and character in WORD_ENDS
        index = end
    return "".join(kept), scannable, expanded


def prepare(
    command: str, captured: bool = False,
) -> "tuple[str, list[str], list[tuple[str, bool]]]":
    """Normalize joined lines, lift heredoc, comment, and substitution bodies out, and make unquoted
    newlines separate commands. Returns (command text, bodies to scan, substitution bodies, each
    with whether its output is captured as a word)."""
    stripped, scannable, substitutions = read_script(command, captured)
    bodies, stripped = _substitutions(stripped)
    substitutions += bodies
    stripped = AMPERSAND_REDIRECT_RE.sub(r" \1", stripped)
    stripped = FD_DUPLICATION_RE.sub(r"\1", stripped)
    stripped = FORCED_WRITE_RE.sub(">", stripped)
    return stripped, scannable, substitutions


def _shell_body_indices(tokens: "list[str]") -> "set[int]":
    """Indices of tokens that are command-string bodies of `eval` or an interpreter `-c` call.

    A token qualifies when walking left over option tokens (within the control segment) reaches a
    word whose basename is a shell interpreter, and some short-option cluster in between contains
    `c` — covering `bash -c`, `/bin/sh -c`, `bash -lc`, `sh -e -c`, and `bash --norc -c`.
    Over-matching here is conservative: recursion can only ADD detected intents, never hide them.
    """
    result = set()
    for index, token in enumerate(tokens):
        if index and tokens[index - 1] == "eval":
            result.add(index)
            continue
        if token.startswith("-") or token in CONTROL_TOKENS:
            continue
        back = index - 1
        saw_command_flag = False
        while back >= 0:
            previous = tokens[back]
            if previous in CONTROL_TOKENS:
                break
            if previous.startswith("-") and previous != "-":
                if not previous.startswith("--") and "c" in previous[1:]:
                    saw_command_flag = True
                back -= 1
                continue
            if saw_command_flag and _basename(previous) in SHELL_INTERPRETERS:
                result.add(index)
            break
    return result


def _lexed(command: str) -> list[str]:
    """The words and operator runs of command; ValueError when its quoting is unbalanced."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=OPERATOR_CHARACTERS)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def shell_tokens(command: str) -> list[str]:
    try:
        return _lexed(command)
    except ValueError:
        return normalize_shell_word_joins(command.replace("\n", " ; ")).split()


def _marked_quotes(text: str) -> str:
    """text with every operator character that is quoted, escaped, or inside `${...}` swapped for its
    private-use mark, and each redirection glued to the word before it (`HEAD>log`) set apart."""
    pieces = []
    quote = None
    braces = 0
    # True while the current word is empty or all digits, which glued to a redirection name its
    # file descriptor rather than an argument.
    descriptor = True
    index = 0
    while index < len(text):
        character = text[index]
        end = index + 1
        literal = quote is not None or braces > 0
        if quote != "'" and character == "\\":
            end += 1
            literal = True
        elif quote != "'" and text.startswith("${", index):
            end += 1
            braces += 1
            literal = True
        elif quote != "'" and character == "}" and braces:
            braces -= 1
        elif character in "'\"" and quote in (None, character):
            quote = None if quote else character
        piece = text[index:end]
        if literal:
            piece = piece.translate(MARK_QUOTED)
        elif character in "<>" and not descriptor and text[index - 1] not in "<>":
            piece = " " + piece
        ends_word = not literal and (character.isspace() or character in OPERATOR_CHARACTERS)
        descriptor = ends_word or (descriptor and piece in "0123456789")
        pieces.append(piece)
        index = end
    return "".join(pieces)


def _command_tokens(text: str) -> "tuple[list[str], bool]":
    """(tokens, coarse) for prepared command text, with quoted operator characters still marked.

    Coarse means the quoting is unbalanced: the words come from a plain split, quoted text included,
    and which operators end a command is a guess."""
    try:
        return _split_operators(_lexed(_marked_quotes(text))), False
    except ValueError:
        return _split_operators(shell_tokens(text)), True


def _without_redirections(tokens: "list[str]") -> "list[str]":
    """tokens minus every redirection and its target, which the shell takes before the command runs.

    A separated operator (`> out`) owns the next token. A quoted `>` is still marked here, and a
    computed target (`>"$(x)"`) still carries its mark, so neither is misread."""
    kept = []
    target = False
    for token in tokens:
        redirection = None if target else REDIRECTION_RE.match(token)
        if redirection:
            target = not redirection.group(1)
        elif target:
            target = False
        else:
            kept.append(token)
    return kept


def _subcommand_index(segment: list[str], git_index: int) -> "int | None":
    """Index of the first non-option token after segment[git_index], skipping global options."""
    index = git_index + 1
    while index < len(segment):
        token = segment[index]
        if token == "--":
            return None
        if token.startswith("-") and token != "-":
            option, equals, _value = token.partition("=")
            index += 2 if option in GIT_VALUE_GLOBALS and not equals else 1
            continue
        return index
    return None


def git_subcommand(segment: list[str], git_index: int) -> "str | None":
    """First non-option token after segment[git_index] (a `git` word), skipping global options."""
    index = _subcommand_index(segment, git_index)
    return None if index is None else segment[index]


def _unknown_long_tag_option(token: str) -> bool:
    """True for a `--name` or `--name=value` token whose name is not exactly a `git tag` option."""
    return token.startswith("--") and token != "--" and token.partition("=")[0] not in TAG_LONG_OPTIONS


def _untrusted_tag_intent(segment: list[str], tag_index: int) -> "str | None":
    """Classify a `git tag` whose positionals an unknown long option leaves in doubt.

    The first `evergreen--v*` token counts as the tag being created. An unknown long option after it
    may or may not take the next token, so whether a commit is named is undecidable, and the command
    is `release-tag-elsewhere`, which the gate always refuses; the caller can spell the option
    exactly. With only exact options after it, what follows decides HEAD or elsewhere as usual.
    """
    for index in range(tag_index + 1, len(segment)):
        if segment[index].startswith(RELEASE_TAG_PREFIX):
            if any(_unknown_long_tag_option(token) for token in segment[index + 1:]):
                return "release-tag-elsewhere"
            return _release_tag_intent(segment, index - 1) or "release-tag"
    return None


def _release_tag_intent(segment: list[str], tag_index: int) -> "str | None":
    """Classify one `git tag` argument list; only evergreen--v* creations carry intent.

    A creation whose first positional starts with `evergreen--v` is `release-tag` when it
    tags the checked-out HEAD (no explicit committish, or the literal `HEAD`), and
    `release-tag-elsewhere` when it names any other explicit committish — the certification
    gate verifies records against HEAD only, so tagging elsewhere is refused, not guessed at.
    Deletion, listing, and verification forms return None and pass through; a listing without
    `-l` counts as one only when every option in it is known to belong to a listing. From the
    first long option that is not spelled exactly, nothing later passes the command through:
    `-d` may be that option's value (`--mess -d evergreen--v9` creates).
    """
    positionals: list[str] = []
    consume = False
    options_ended = False
    listing = False
    only_listing_options = True
    for token in segment[tag_index + 1:]:
        if consume:
            consume = False
            continue
        if token in TAG_NONCREATION:
            return None
        if options_ended:
            positionals.append(token)
            continue
        if token == "--":
            options_ended = True
            continue
        if _unknown_long_tag_option(token):
            return _untrusted_tag_intent(segment, tag_index)
        option, equals, _value = token.partition("=")
        if TAG_LISTING_LINES_RE.fullmatch(token):
            listing = True
            continue
        if option in TAG_LISTING:
            listing = True
            consume = not equals
            continue
        if token.startswith("-") and token != "-" and option not in TAG_LISTING_COMPANIONS:
            only_listing_options = False
        if option in TAG_VALUE_OPTIONS:
            consume = not equals
            continue
        if token.startswith("-") and not token.startswith("--") and token != "-":
            # A short cluster (`-am`, `-sm`, `-aF`): a value letter ends it, carrying the rest of
            # the cluster as its value, or taking the next token when it is the last letter.
            for index, flag in enumerate(token[1:], start=2):
                if flag in "mFu":
                    consume = index == len(token)
                    break
            continue
        if token.startswith("-") and token != "-":
            continue
        positionals.append(token)
    if listing and only_listing_options:
        return None
    if not positionals or not positionals[0].startswith(RELEASE_TAG_PREFIX):
        return None
    if positionals[1:] in ([], ["HEAD"]):
        return "release-tag"
    return "release-tag-elsewhere"


def _creates_a_tag(segment: list[str], tag_index: int) -> bool:
    """False when an option of this `git tag` makes it a deletion, a verification, or a listing."""
    named = segment[:tag_index + 1] + [RELEASE_TAG_PREFIX] + segment[tag_index + 1:]
    return _release_tag_intent(named, tag_index) is not None


def _brace_expands(tokens: "list[str]", start: int, end: int, coarse: bool) -> bool:
    """True when the command at tokens[start:end] runs into a `{a,b}` or `{a..b}` brace expansion.

    The words it becomes are not computed, and one may be a release tag's name, whole or in part.
    A coarse split leaves the braces inside its words."""
    if coarse and any("{" in token and ("," in token or ".." in token) for token in tokens[start:end]):
        return True
    if tokens[end:end + 1] != ["{"]:
        return False
    stop = next(
        (place for place in range(end, len(tokens))
         if _is_operator(tokens[place]) and tokens[place] not in ("{", "}")),
        len(tokens),
    )
    words = tokens[end:stop]
    return "}" in words and any("," in word or ".." in word for word in words)


def _literal_path(word: str) -> bool:
    """True when a shell word names one directory without expansion the hook would have to guess."""
    expanding = "$`*?[\n" + COMPUTED
    return bool(word) and word != "-" and not any(character in word for character in expanding)


def _directory_change(arguments: "list[str]", word: str) -> "str | tuple[str, str, int]":
    """("cd", path, serial) for a `cd`/`pushd` to one literal directory, else "unresolved-target".

    A bare `cd` goes home; a bare `pushd` goes wherever the directory stack says."""
    operands = [
        argument for argument in arguments
        if not REDIRECTION_RE.match(argument) and not (argument.startswith("-") and argument != "-")
    ]
    if word == "popd" or len(operands) > 1 or (operands and not _literal_path(operands[0])) or (
        word == "pushd" and not operands
    ):
        return "unresolved-target"
    return "cd", os.path.expanduser(operands[0] if operands else "~"), next(FACT_SERIAL)


def _moves_the_shell(segment: "list[str]", changer: int) -> bool:
    """True when the `cd` or `pushd` at changer runs in the shell itself and changes its directory.

    `env cd x` and `nice cd x` run a child that exits 0 and moves nothing, as `command cd x` does in
    zsh, which finds /usr/bin/cd. `command -v cd x` only prints, and `pushd -n x` only edits the stack.
    `builtin` alone runs the builtin in every shell."""
    wrappers = {word for word in segment[:changer] if _basename(word) in COMMAND_WRAPPERS}
    stack_only = segment[changer] == "pushd" and any(
        argument.startswith("-") and "n" in argument for argument in segment[changer + 1:]
    )
    return wrappers <= {"builtin"} and not stack_only


def _redefines_a_mover(
    segment: "list[str]", command_word: "tuple[int, str] | None", tokens: "list[str]", end: int, coarse: bool,
) -> bool:
    """True when the command ending at tokens[end] gives one of MOVING_BUILTINS another meaning.

    `cd ()` defines wherever a command may begin. After other words (zsh's `f cd () {`) it does only
    when a body follows, or prose naming `cd()` in a scanned comment would count. A coarse split
    leaves `cd()` in one word."""
    if coarse and any(MOVER_GLUED_RE.match(word) for word in segment):
        return True
    word = command_word[1] if command_word else ""
    if word == "function":
        return bool(MOVING_BUILTINS.intersection(segment[command_word[0] + 1:]))
    if word == "alias":
        return any(MOVER_ALIAS_RE.match(argument) for argument in segment[command_word[0] + 1:])
    if MOVER_ENTRY_RE.match(word):
        return True
    names = [name for name in segment if name not in CONTROL_KEYWORDS]
    if tokens[end:end + 2] != ["(", ")"] or not MOVING_BUILTINS.intersection(names):
        return False
    after = range(end + 2, len(tokens))
    body = next((tokens[place] for place in after if tokens[place] != ";"), "")
    return bool(body) and len(names) == 1 or (body in ("{", "(") and not names[0].startswith("#"))


def _git_location(options: "list[str]") -> set:
    """{("C", path)} for the literal `-C` chain in a git invocation's global options.

    `--git-dir`, `--work-tree`, and a `-C` the hook cannot read literally are "unresolved-target".
    """
    chain = ""
    index = 0
    while index < len(options):
        option, equals, _value = options[index].replace(COMPUTED, "").partition("=")
        if option in GIT_LOCATION_OPTIONS:
            return {"unresolved-target"}
        if option == "-C" and not equals:
            path = options[index + 1] if index + 1 < len(options) else ""
            if not _literal_path(path):
                return {"unresolved-target"}
            chain = os.path.join(chain, os.path.expanduser(path))
        index += 2 if option in GIT_VALUE_GLOBALS and not equals else 1
    return {("C", chain)} if chain else set()


def _location_facts(segment: "list[str]") -> "tuple[bool, tuple[int, str] | None]":
    """(unresolvable, the command word as `_command_word` finds it) for one command segment.

    Unresolvable is a git-location environment assignment, or `env -C`, which moves the command
    somewhere the hook does not follow. Only the command word can change directory: a `cd` that is
    an option value (`git commit -m cd`) changes nothing, while `if cd x; then` still counts."""
    options: "list[tuple[str, str]]" = []
    found = _command_word(segment, options)
    assigning = segment if found is None or found[1] in DECLARATION_WORDS else segment[:found[0]]
    unresolvable = ("env", "C") in options or ("env", "--chdir") in options or any(
        ASSIGNMENT_RE.match(token) and token.split("=", 1)[0] in GIT_LOCATION_ENV
        for token in assigning
    )
    return unresolvable, found


def _split_operators(tokens: "list[str]") -> "list[str]":
    """The tokens with each glued run of operator characters (`);`, `()`) split into its operators."""
    split: "list[str]" = []
    for token in tokens:
        bare = token.replace(COMPUTED, "")
        operator = bool(bare) and not bare.strip(OPERATOR_CHARACTERS) and token == bare
        split.extend(OPERATOR_RE.findall(token) if operator else [token])
    return split


def _join(base: str, path: str) -> str:
    """path resolved from base the way `cd` would, with an empty path meaning base itself."""
    return os.path.join(base, path) if path else base


def _is_operator(token: str) -> bool:
    return bool(token) and not token.strip(OPERATOR_CHARACTERS)


def collect_intents(
    command: str, depth: int = 0, captured: bool = False, scans: "list[int] | None" = None,
    redefined: bool = False,
) -> set:
    """add/commit intents found in git-subcommand position, recursing into eval, sh -c, heredoc,
    and substitution bodies. Location facts ride along: ("cd", path, serial) per directory change,
    ("at", directory) per directory an add, a commit, or a release tag may run in, relative to where
    this text starts, ("git", serial) per git invocation, and "unresolved-target" for a directory the
    hook cannot follow. "redefines-mover" reports a function or alias named like a builtin a `cd` needs.
    Past MAX_NESTING levels or MAX_SCANS bodies the answer is "too-deep", which refuses the call.

    Directories are tracked in order. `places` holds every directory the text may be in by now,
    the start included: a cd can be skipped (`false && cd x`), fail, or run in a subshell, so it only
    ever adds to them. The exception is an `&&` chain headed by a cd the shell itself runs (see
    `_moves_the_shell`), whose later commands run only if the cd did: `cd / && git -C srv/repo
    commit` runs in /srv/repo, never in root/srv/repo. Outside such a chain a git command may run in any place the whole text reaches, later ones included,
    because a function body or a loop can run it again after a cd written below it. A body lifted out of the text may run wherever the text does, so its relative directories are resolved against every place, and the places it may move to ("moved", through `eval` or a function it
    defines) are places of this text from the start. A chain lasts only through git commands: any
    other command (`eval "cd b"`, a function) may move it. With `redefined` (a `cd` in this call may
    not be the builtin) no cd heads a chain, so the start always stays among the places."""
    scans = [MAX_SCANS] if scans is None else scans
    scans[0] -= 1
    if depth > MAX_NESTING or scans[0] < 0:
        return {"too-deep"}
    intents = set()
    normalized, heredoc_bodies, substitutions = prepare(command, captured)
    marked, coarse = _command_tokens(normalized)
    tokens = [token.replace(COMPUTED, "") for token in marked]
    names_release = any(RELEASE_TAG_PREFIX in token for token in tokens)
    nested = set()
    for index in _shell_body_indices(tokens):
        nested |= collect_intents(
            marked[index].translate(UNMARK_QUOTED), depth + 1, scans=scans, redefined=redefined,
        )
    for body in heredoc_bodies:
        nested |= collect_intents(body, depth + 1, scans=scans, redefined=redefined)
    for body, quoted in substitutions:
        nested |= collect_intents(body, depth + 1, quoted, scans, redefined)
    places = {""} | {fact[1] for fact in nested if isinstance(fact, tuple) and fact[0] == "moved"}
    settled: "set[str]" = set()
    # Directories still relative to whichever place the text is in when they are used.
    floating = {fact[1] for fact in nested if isinstance(fact, tuple) and fact[0] == "at"}
    chained: "set[str] | None" = None
    overflow = False
    before = ";"
    # True while a `{` or `(` that follows a command's words is read: there it is one more argument,
    # and so is every word after it, a `cd` included.
    in_arguments = False
    start = 0
    for end, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        marked_segment = [
            word.translate(UNMARK_QUOTED) for word in _without_redirections(marked[start:end])
        ]
        segment = [word.replace(COMPUTED, "") for word in marked_segment]
        bases = places if chained is None else chained
        unresolvable, command_word = _location_facts(segment)
        changer = None
        if command_word is not None and command_word[1] in DIRECTORY_CHANGERS:
            changer = command_word[0]
        if unresolvable:
            intents.add("unresolved-target")
        if _redefines_a_mover(segment, command_word, tokens, end, coarse):
            intents.add("redefines-mover")
            changer = None  # `cd ()` names a function and moves nothing
        looping = command_word is not None and bool(
            {"while", "until"}.intersection(segment[:command_word[0]])
        )
        # Every `git` token in the segment is inspected, not only the segment head: wrappers
        # (command, env, function bodies) and even `echo git add` stay conservatively covered.
        # Basename matching keeps path-qualified /usr/bin/git covered as well.
        for index, word in enumerate(segment):
            if _basename(word) == "git":
                found = _subcommand_index(segment, index)
                if found is None:
                    continue
                intents.add(("git", next(FACT_SERIAL)))
                subcommand = segment[found]
                tag_intent = None
                locate = subcommand in ("commit", "add")
                if subcommand == "commit" or subcommand in STAGING_SUBCOMMANDS:
                    intents.add(subcommand)
                elif subcommand == "tag":
                    tag_intent = _release_tag_intent(segment, found)
                    # No `git tag` ends at `(`, `{`, or `}` in valid shell: a process substitution or
                    # a brace expansion cut its arguments short, so what it tags is unknown.
                    cut_short = token in ("(", "{", "}") and not TAG_NONCREATION.intersection(segment)
                    if names_release and (coarse or cut_short) or (
                        _brace_expands(tokens, start, end, coarse) and _creates_a_tag(segment, found)
                    ):
                        tag_intent = "release-tag-elsewhere"
                    if tag_intent:
                        intents.add(tag_intent)
                        locate = True
                location = _git_location(marked_segment[index + 1:found]) if locate else set()
                if "unresolved-target" in location:
                    intents.add("unresolved-target")
                elif locate and not overflow:
                    chain = next((fact[1] for fact in location), "")
                    if chained is None or looping:
                        floating.add(chain)
                    else:
                        settled |= {_join(base, chain) for base in chained}
                if tag_intent:
                    break  # the rest are arguments of the tag, so a message reading `git` runs nothing
        heads_chain = False
        if changer is not None:
            chained = None
            change = _directory_change(marked_segment[changer + 1:], segment[changer])
            if change == "unresolved-target":
                intents.add(change)
            elif not overflow:
                intents.add(change)
                landed = {_join(base, change[1]) for base in bases}
                places |= landed
                # Only a cd that opens an and-or list (or extends a chain) and is followed by `&&`
                # decides where the chain runs: after `||` or in a pipeline it may never take effect.
                heads_chain = not redefined and token == "&&" and not coarse and before not in ("||", "|", "|&") and (
                    "!" not in segment[:changer] and _moves_the_shell(segment, changer)
                    and not in_arguments
                )
                chained = landed if heads_chain else None
        keeps = not segment or (
            command_word is not None and _basename(command_word[1]) == "git" and not looping
        )
        if not heads_chain and not (keeps and token in ("&&", "(", "{")):
            chained = None
        in_arguments = token in ("{", "(", "}") and (
            command_word is not None or (in_arguments and not segment)
        )
        before = token
        start = end + 1
        overflow = overflow or max(len(places), len(settled), len(floating)) > MAX_TARGETS
    for fact in nested:
        if not (isinstance(fact, tuple) and fact[0] in ("at", "moved")):
            intents.add(fact)
    if not overflow:
        settled |= {_join(place, path) for place in places for path in floating}
        overflow = len(settled) > MAX_TARGETS
    if overflow:
        intents.add("unresolved-target")
    else:
        intents |= {("at", target) for target in settled}
        intents |= {("moved", place) for place in places if place}
    return intents


def unsafe_commit_args(arguments: list[str]) -> bool:
    consume_value = False
    consume_target = False
    for argument in arguments:
        if consume_value or consume_target:
            consume_value = consume_target = False
            continue
        if argument == "--":
            return True
        redirection = REDIRECTION_RE.match(argument)
        if redirection:
            # A separated operator (`> out`) owns the next token as its target; a glued one
            # (`>out`) carries it. Skipping the pair keeps scanning, so a pathspec or unsafe flag
            # written after a redirection is still reached. A target is tracked apart from an
            # option value because a dangling `>` at end of input names no pathspec, while a
            # dangling `-m` means the message was never supplied and the scan is incomplete.
            consume_target = not redirection.group(1)
            continue
        option, equals, _value = argument.partition("=")
        if option in UNSAFE_LONG:
            return True
        if option in VALUE_OPTIONS:
            consume_value = not equals
            continue
        if option in SAFE_LONG:
            continue
        if argument.startswith("--"):
            return True
        if argument.startswith("-") and argument != "-":
            flags = argument[1:]
            for index, flag in enumerate(flags):
                if flag in UNSAFE_SHORT:
                    return True
                if flag in "mFCc":
                    consume_value = index == len(flags) - 1
                    break
                if flag in "uS":
                    break
                if flag not in SAFE_SHORT:
                    return True
            continue
        return True
    return consume_value


def _has_process_substitution(text: str) -> bool:
    """True when `<(` or `>(` appears as syntax rather than inside a quoted word.

    The parentheses have to be found before tokenizing, because they are exactly what tokenizing
    trips over. Quoting still has to be honoured while looking, or `-m 'use <(cmd)'` reads as
    syntax and a message about process substitution refuses the commit that describes it.
    """
    quote = None
    for index, character in enumerate(text):
        if quote is not None:
            quote = None if character == quote else quote
            continue
        if character in "'\"":
            quote = character
            continue
        if text.startswith(PROCESS_SUBSTITUTION, index):
            return True
    return False


def has_unsafe_commit_mode(
    command: str, depth: int = 0, captured: bool = False, scans: "list[int] | None" = None,
) -> bool:
    scans = [MAX_SCANS] if scans is None else scans
    scans[0] -= 1
    if depth > MAX_NESTING or scans[0] < 0:
        return True
    normalized, heredoc_bodies, substitutions = prepare(command, captured)
    if _has_process_substitution(normalized):
        return True
    tokens = [token.replace(COMPUTED, "") for token in _command_tokens(normalized)[0]]
    for index in _shell_body_indices(tokens):
        if has_unsafe_commit_mode(tokens[index].translate(UNMARK_QUOTED), depth + 1, scans=scans):
            return True
    for body in heredoc_bodies:
        if has_unsafe_commit_mode(body, depth + 1, scans=scans):
            return True
    for body, quoted in substitutions:
        if has_unsafe_commit_mode(body, depth + 1, quoted, scans):
            return True
    segment: list[str] = []
    for token in tokens + [";"]:
        if not _is_operator(token):
            segment.append(token)
            continue
        for index, word in enumerate(segment):
            if word == "commit" and any(
                _basename(previous) == "git" for previous in segment[:index]
            ):
                if unsafe_commit_args(segment[index + 1:]):
                    return True
        segment = []
    return False


def _names_git(command: str) -> bool:
    """True when command holds the word `git` where bash could run it, however it is quoted.

    A quote or backslash may join the word or stand beside it, so the text is read both ways."""
    decoded = ANSI_C_RE.sub(lambda word: _ansi_c_text(word.group(1)), command)
    spellings = (
        spelling
        for text in (command, decoded, PARAMETER_RE.sub(" ", decoded))
        for spelling in (
            normalize_shell_word_joins(text),
            re.sub(r"[\\'\"]", "", text),
            re.sub(r"\\.|['\"]", " ", text, flags=re.DOTALL),
        )
    )
    return any(GIT_WORD_RE.search(spelling) for spelling in spellings)


def _run_directories(payload: dict, targets: "set[str]") -> "list[str] | None":
    """Every directory the command may run git in, or None when where the shell runs is unknown.

    `targets` is relative to where the shell starts: the payload's `cwd`, which an earlier call may
    have left outside the project root. Without one the hook's own directory stands in for it, but
    only when that is the root. An empty list is git run in the root itself.
    """
    if "cwd" in payload:
        start = payload["cwd"]
        if not isinstance(start, str) or "\n" in start or not (
            os.path.isabs(start) and os.path.isdir(start)
        ):
            return None
    else:
        root = os.environ.get("CLAUDE_PROJECT_DIR")
        try:
            if root and not os.path.samefile(root, os.curdir):
                return None
            start = os.getcwd()
        except OSError:
            return None
        if targets == {""}:
            return []
    return sorted({_join(start, target) for target in targets})


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        command = payload["tool_input"]["command"]
        if not isinstance(command, str):
            raise TypeError
    except (KeyError, TypeError, ValueError):
        print("none")
        return 0

    try:
        intents = collect_intents(command)
        if "redefines-mover" in intents:
            intents = collect_intents(command, redefined=True)
        unsafe = "commit" in intents and has_unsafe_commit_mode(command)
    except (RecursionError, AmbiguousSubstitution):
        intents, unsafe = {"too-deep"}, True
    has_add = "add" in intents
    has_staging = bool(intents & STAGING_SUBCOMMANDS)
    has_commit = "commit" in intents
    release = intents & {"release-tag", "release-tag-elsewhere"}
    git_calls = sum(1 for fact in intents if isinstance(fact, tuple) and fact[0] == "git")
    changes = [fact[1] for fact in intents if isinstance(fact, tuple) and fact[0] == "cd"]
    targets = {fact[1] for fact in intents if isinstance(fact, tuple) and fact[0] == "at"}
    # Several directory changes resolve only when each is absolute: a skipped or failed relative cd
    # moves every later one, so `cd a || cd b` could run in a, b, or a/b, and is refused.
    unresolved = "unresolved-target" in intents or (
        len(changes) > 1 and not all(os.path.isabs(path) for path in changes)
    )
    directories = _run_directories(payload, targets)
    if "too-deep" in intents:
        # What was not read could hide anything, but only a command that names git is refused.
        print("unresolved" if git_calls or _names_git(command) else "none")
    elif release and git_calls > 1:
        # An evergreen--v* tag creation must be the only git operation in its call. The gate reads
        # HEAD before the command runs, so a switch or pull in the same call would move it to a
        # commit nothing certified, and a combined add or commit would ride past the hygiene
        # backstop, because the gate exits before the staged-index inspection.
        print("release-compound")
    elif "release-tag-elsewhere" in intents:
        print("release-elsewhere")
    elif has_staging and has_commit:
        print("compound")
    elif (unresolved or directories is None) and (has_commit or release):
        print("unresolved")
    elif unsafe:
        print("unsafe")
    elif not (has_add or has_commit or release):
        # Only add and commit ask for the staged-index inspection. A lone `git mv` or `git reset`
        # stages nothing this hook can judge yet; the commit that follows it is inspected, which
        # is the whole point of forcing the two into separate calls.
        print("none")
    else:
        # Every directory the command may run git in, one per line: where the shell starts, each
        # literal `cd`, and each `-C` chain resolved from the directories in effect where it runs. A
        # lone `git add` finalizes nothing, so one that cannot be followed is read from the root.
        if directories is None:
            directories = sorted(target or "." for target in targets)
        print("\n".join(["release-tag" if release else "git" if has_commit else "add", *directories]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
