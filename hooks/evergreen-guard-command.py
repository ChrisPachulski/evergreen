#!/usr/bin/env python3
"""Classify decoded Bash tool input for the evergreen commit guard.

The threat boundary is recognizable Git intent in shlex-tokenized subcommand position — the
first non-option token after a `git` word — not arbitrary commands computed through the environment,
the output of programs, or aliases. A command written literally inside a
`$(...)` or backtick substitution runs, so its body is scanned like any other command, and so is
the text a shell, `eval`, or `source` is handed when it is written in the call and only printed on
the way (`bash -c "$(cat <<'EOF' ... EOF)"`, `eval "$(printf ...)"`, `bash <<< '...'`,
`echo '...' | bash`), or kept in a variable the call sets (`s='...'; eval "$s"`, `c='...'; $c`). The
words a brace expansion builds are read when they may be git or its subcommand (`git {commit,-a}`).
Words inside quoted arguments (commit messages, pathspecs) are single tokens and never create intent.
Unparseable input (unbalanced quotes) degrades to coarse quote-stripped splitting, which may fail
closed. Beyond add/commit, a `git tag` creation whose refname begins `evergreen--v` is
classified for the release certification gate, and refused beside any other git invocation; tag
deletion, listing, and verification stay unclassified. A literal `cd` or `git -C` names further
directories the staged-index inspection must cover, each resolved as the command will resolve it, or
both ways where links make a difference this file cannot decide; a location the guard cannot follow (computed
paths, GIT_DIR or GIT_INDEX_FILE, `--git-dir`) is reported as unresolved, as is nesting too deep or
too wide to read, a substitution whose end a `case` pattern or comment obscures, or a heredoc
delimiter this file does not read. Such a command, like one that takes more than MAX_STEPS to read,
is refused only when it names git as a word.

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

import bisect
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
# Steps one call may spend reading a command, 1 to 2.5 s of CPU by the Python in use. A walk spends one at each
# character it stops at, a loop over words one for each, and long plain runs one for every 64 characters, so
# a long message costs next to nothing and text read over and over runs out. Past it a command that
# names git is refused as too large: a hook that outruns its timeout does not block.
MAX_STEPS = 1_500_000
STEPS = [0]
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
FD_DUPLICATION_RE = re.compile(r"([<>])&")
FORCED_WRITE_RE = re.compile(r">\|")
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
# `x=1`, `x+=1`, and an array element's `x[0]=1`. A subscript holding spaces reaches `_command_word` as
# several words, the last of which closes it.
ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\[.*?\])?\+?=", re.DOTALL)
SUBSCRIPT_END_RE = re.compile(r"\]\+?=")
# Commands, besides COMMAND_WRAPPERS, that run the words after their own options and operands.
RUNNERS = {"sudo", "doas", "timeout", "gtimeout", "xargs", "setsid", "caffeinate", "watch"}
# Commands that read a pipe as data, so a shell's name among their arguments is only a word.
PIPE_READERS = STDIN_INTERPRETERS | STDIN_WRITERS | {
    "grep", "egrep", "fgrep", "rg", "sort", "uniq", "head", "tail", "wc", "cut", "tr", "less", "more",
    "echo", "printf", "read", "diff", "git",
}
# Each word that opens a compound command, with the word that closes it.
BLOCKS = {"if": "fi", "while": "done", "until": "done", "for": "done", "select": "done", "case": "esac"}
# Words that hand variables a value without an assignment.
ASSIGNING_WORDS = {"for", "select", "read", "printf"}
CDPATH_NAMES = {"CDPATH", "cdpath"}
CDPATH_DEFAULT_RE = re.compile(r"\$\{CDPATH:?=")
# Words that may stand before the one that opens or closes a compound command.
OPENING_WORDS = CONTROL_KEYWORDS - BLOCKS.keys() | {"time"}
# Words the shell keeps for itself where a command may start, bash's and zsh's.
RESERVED_WORDS = CONTROL_KEYWORDS | BLOCKS.keys() | set(BLOCKS.values()) | {
    "time", "function", "coproc", "in", "always", "repeat", "foreach", "end",
}
# An operand `cd` never looks up in CDPATH.
DIRECT_PATH_RE = re.compile(r"/|\.\.?(?:/|\Z)")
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
# The longest directory operand followed, and the longest chain of them. PATH_MAX is 4096 on Linux and 1024
# on macOS, so no system call takes a longer one, and normalizing 700 KB of it took 8 s of CPU.
MAX_PATH = 4096
# Words one brace expansion may build, past which it is not read: `{1..9}{1..9}...` grows without end.
MAX_BRACE_WORDS = 1000
# Values kept for one variable, and combinations of them read for one command.
MAX_VALUES = 16
MAX_READINGS = 64
# Stands in a variable's value for output this file cannot tell that may be a git command.
UNREAD = "\x1e"
# Shell operators, and the characters that make them up. shlex glues adjacent operator characters
# into one token (`);`, `()`), which is split back into its operators before any is read.
OPERATOR_CHARACTERS = ";&|(){}"
OPERATOR_RE = re.compile(r";;&|;;|;&|\|&|&&|\|\||[;&|(){}]")
# shlex drops the quotes, after which a quoted `;` or `>` reads exactly like the operator. Each one
# is swapped for a private-use character before tokenizing and swapped back once operators are read.
MARK_QUOTED = {ord(sign): 0xE000 + place for place, sign in enumerate(OPERATOR_CHARACTERS + "<>")}
# A `$` in double quotes expands to one word and one in single quotes not at all, so each has its own mark.
DOUBLE_QUOTED_DOLLAR = chr(0xE010)
LITERAL_DOLLAR = chr(0xE011)
MARK_DOUBLE_QUOTED = {**MARK_QUOTED, ord("$"): DOUBLE_QUOTED_DOLLAR}
MARK_LITERAL = {**MARK_QUOTED, ord("$"): LITERAL_DOLLAR}
UNMARK_QUOTED = {
    **{mark: sign for sign, mark in MARK_QUOTED.items()}, ord(DOUBLE_QUOTED_DOLLAR): "$", ord(LITERAL_DOLLAR): "$",
}
OPEN_BRACE, CLOSE_BRACE, OPEN_PAREN, CLOSE_PAREN = (f"{sign}{chr(MARK_QUOTED[ord(sign)])}" for sign in "{}()")
# A variable's expansion in a marked word, zsh's `$=x` and `${(z)x}` included: (name, name, name, operator).
VARIABLE_RE = re.compile(
    rf"[${DOUBLE_QUOTED_DOLLAR}](?:([A-Za-z_][A-Za-z0-9_]*)|=([A-Za-z_][A-Za-z0-9_]*)"
    rf"|[{OPEN_BRACE}](?:[{OPEN_PAREN}][^{CLOSE_PAREN}]{{0,9}}[{CLOSE_PAREN}])?[=~^!#]{{0,3}}"
    rf"([A-Za-z_][A-Za-z0-9_]*)([^{CLOSE_BRACE}]{{0,200}})[{CLOSE_BRACE}])"
)
VARIABLE_NAME_RE = re.compile(r"\$(?:=|\{(?:\([^)]{0,9}\))?[=~^!#]{0,3})?([A-Za-z_][A-Za-z0-9_]*)")
# The words of marked text, runs of operators, and redirections, for `_braces_expanded`.
MARKED_WORD_RE = re.compile(
    r"""((?:[^\s;&|()<>'"\\]+|'[^']*'|"[^"\\]*(?:\\.[^"\\]*)*"|\\.)+)|([;&|()]+)|([<>]+)""", re.DOTALL
)
BRACE_PIECE_RE = re.compile(r"""([{},])|[^{},'"\\]+|'[^']*'|"[^"\\]*(?:\\.[^"\\]*)*"|\\.""", re.DOTALL)
BRACE_SEQUENCE_RE = re.compile(
    r"(?:(-?\d{1,18})\.\.(-?\d{1,18})|([A-Za-z])\.\.([A-Za-z]))(?:\.\.(-?\d{1,18}))?"
)
NUMBERED_MARK_RE = re.compile(f"{COMPUTED}(\\d+){COMPUTED}")
# A command that prints its words and runs none of them.
ONLY_PRINTS_RE = re.compile(r"\s*(?:echo|printf)(?:\s[^;&|<>()`$\n]*)?")
# An argument `eval` reads as the word it is.
PLAIN_ARGUMENT_RE = re.compile(r"[A-Za-z0-9_./:=@%+,-]+")
# A command that a newline surely ends, whatever text follows it.
SELF_CONTAINED_RE = re.compile(r"""(?:[^'"\\({`<#]|'[^']*')*""")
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
# The runs each walk takes in one step, and the characters that end them.
SPACES_AND_SIGNS = r"\s\\$`}\"';|&<>()"
PLAIN_WORD_RE = re.compile(rf"[^{SPACES_AND_SIGNS}]+")
UNMARKED_WORD_RE = re.compile(rf"[^{SPACES_AND_SIGNS}{{0-9]+")
DOUBLE_QUOTED_RUN_RE = re.compile(r'[^"\\$`}]+')
SINGLE_QUOTE_RE = re.compile("'")
DOUBLE_QUOTE_SIGN_RE = re.compile(r'[\\"]')
BACKTICK_SIGN_RE = re.compile(r"[\\`]")
SUBSTITUTION_SIGN_RE = re.compile(r"[\\$}`'\"\n]")
QUOTE_OR_REDIRECT_RE = re.compile("['\">]")
# Process substitution puts a command inside an argument list. Its parentheses split the token
# stream, so the arguments after it cannot be scanned; a commit carrying one is refused instead.
QUOTE_OR_PROCESS_RE = re.compile(r"['\"]|[<>]\(")
PAIR_SIGNS = {opener: re.compile(rf"[\\$`\"'\{opener}\{closer}]") for opener, closer in ("()", "[]", "{}")}
# One piece of a word as shlex reads it in posix mode, a run of spaces, or a run of operators.
WORD_PIECE_RE = re.compile(
    r"""([ \t\r\n]+)|([;&|(){}]+)|([^ \t\r\n;&|(){}'"\\]+)|'([^']*)'|"([^"\\]*(?:\\.[^"\\]*)*)"|\\(.)""",
    re.DOTALL,
)
# A lone surrogate cannot be written out; the host sends the shell U+FFFD in its place.
LONE_SURROGATE_RE = re.compile(f"[{chr(0xD800)}-{chr(0xDFFF)}]")
# What may make a plain `cd` follow links: `set -P` or `-o physical`, and zsh's CHASE_LINKS (-w) and
# CHASE_DOTS. A shell started with one counts too.
PHYSICAL_FLAG_RE = re.compile(r"[-+][A-Za-z]*[Pw][A-Za-z]*|-?\$.*", re.DOTALL)
PHYSICAL_NAMES = {"physical", "chaselinks", "chasedots", "nochaselinks", "nochasedots"}
# The `<` of `<(...)`, or the `=` of zsh's `=(...)`, which stands before the parenthesis as a word.
PROCESS_OPENER_RE = re.compile(r"\d*<|=")
# A printf conversion this file can carry out. One with a precision or a `*` is not read.
PRINTF_RE = re.compile(r"%(?:%|([-+ #0]*)(\d{0,3})([A-Za-z]))")
GUARDED_WORD_RE = re.compile(rf"(?<![\w-])(?:commit|tag)(?![\w-])|{RELEASE_TAG_PREFIX}")


class AmbiguousSubstitution(Exception):
    """Text whose end this file cannot place: a substitution body, a heredoc, or an arithmetic."""


class TooLarge(Exception):
    """A command that takes more than MAX_STEPS to read."""


def _spend(steps: int) -> None:
    """Count steps against MAX_STEPS."""
    STEPS[0] += steps
    if STEPS[0] > MAX_STEPS:
        raise TooLarge


def _next(signs: "re.Pattern[str]", text: str, index: int) -> int:
    """Where the first of signs stands in text from index on, or len(text) when none does."""
    found = signs.search(text, index)
    stop = found.start() if found else len(text)
    _spend(1 + (stop - index) // 64)
    return stop


def _run_end(plain: "re.Pattern[str]", text: str, index: int) -> int:
    """Where the plain run at index ends, or index itself when none begins there."""
    run = plain.match(text, index)
    stop = run.end() if run else index
    _spend(1 + (stop - index) // 64)
    return stop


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
    _spend(len(pieces))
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
        _spend(1)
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
    closing = -1
    for index, token in enumerate(segment):
        if skip or index <= closing:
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
        if SUBSCRIPT_RE.match(token):
            closing = next((at for at in range(index + 1, len(segment)) if SUBSCRIPT_END_RE.search(segment[at])), -1)
            if closing > index:
                continue
        if _basename(token) in COMMAND_WRAPPERS:
            wrapper = _basename(token)
            continue
        return index, token
    return None


def _redirects_to_file(line: str) -> bool:
    """True when an unquoted `>` sends this line's output somewhere other than the terminal."""
    index = _next(QUOTE_OR_REDIRECT_RE, line, 0)
    while index < len(line):
        if line[index] == ">":
            return True
        end = line.find(line[index], index + 1)
        index = _next(QUOTE_OR_REDIRECT_RE, line, end + 1 or len(line))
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
    while (index := _next(PAIR_SIGNS[opener], text, index)) < len(text):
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


@functools.lru_cache(maxsize=16)
def _may_doubt(text: str) -> bool:
    """True when text holds a `#` or `<<`, which arithmetic and the shell around it read differently."""
    return "#" in text or "<<" in text


def _backtick_end(text: str, start: int) -> int:
    """Index of the backtick closing the one at start, or len(text) if none does."""
    end = start + 1
    while (end := _next(BACKTICK_SIGN_RE, text, end)) < len(text) and text[end] != "`":
        end += 2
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
    depth = 1
    quote = None
    pending: "list[tuple[str, bool, bool]]" = []
    may_doubt = _may_doubt(text)
    index = start
    while index < len(text):
        opens_word = index == start or text[index - 1] in WORD_ENDS
        if quote:
            index = _next(SINGLE_QUOTE_RE if quote == "'" else DOUBLE_QUOTE_SIGN_RE, text, index)
        elif not opens_word:
            index = _run_end(PLAIN_WORD_RE, text, index)
        else:
            _spend(1)
        if index == len(text):
            break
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


def _substitutions(
    text: str, honor_quotes: bool = True,
) -> "tuple[list[tuple[str, bool]], str, dict[int, tuple[str, bool]]]":
    """(bodies, rest, marks): the `$(...)` and backtick substitutions in text, which the shell runs, and
    the text with each replaced by a quoted COMPUTED mark, as if its output were empty, and with
    the rest of its unquoted syntax put in terms shlex reads (see `_unquoted_syntax`). Each body is
    paired with whether it is quoted, so that its output stays one word and is never a command line.
    `marks` gives the body that each mark in rest stands for, by its number among all the marks there.

    Single quotes make both literal; double quotes do not, which is how `git commit -m "$(git add
    x)"` ran an add the guard never saw. A heredoc body with an unquoted delimiter expands both
    kinds whatever quotes it holds, so it is read with `honor_quotes=False`. An unclosed substitution
    runs to end of input, scanning more text, never less. Only the body is scanned: the command a
    substitution's OUTPUT might form is computed, and stays outside the threat boundary. Keyword
    checks strip the mark, so `` `git add x`git commit `` still reads as a commit, while a path
    operand carrying it is known to be computed.
    """
    bodies = []
    marks: "dict[int, tuple[str, bool]]" = {}
    seen = 0
    rest = []
    last = 0
    quote = None
    braces = 0
    index = 0
    while (index := _next(SINGLE_QUOTE_RE if quote == "'" else SUBSTITUTION_SIGN_RE, text, index)) < len(text):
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
            seen += text.count(COMPUTED, last, index)
            marks[seen] = bodies[-1]
            seen += 1
            rest.append(text[last:index] + '"' + COMPUTED + '"')
            index = last = end + 1
            continue
        elif text.startswith("$(", index):
            end = _substitution_end(text, index + 2)
            body = text[index + 2:end]
            if _arithmetic_end(text, index + 1) == end:
                body = _without_unread_shifts(body)
            bodies.append((body, quote is not None or not honor_quotes))
            seen += text.count(COMPUTED, last, index)
            marks[seen] = bodies[-1]
            seen += 1
            rest.append(text[last:index] + '"' + COMPUTED + '"')
            index = last = end + 1
            continue
        elif honor_quotes and quote is None and character in "\n$" and (
            syntax := _unquoted_syntax(text, index)
        ):
            rest.append(text[last:index] + syntax[0])
            seen += rest[-1].count(COMPUTED)
            index = last = syntax[1]
            continue
        elif honor_quotes and character in "'\"" and quote in (None, character):
            quote = None if quote else character
        index += 1
    rest.append(text[last:])
    return bodies, "".join(rest), marks


def _apart(opener: "re.Match[str]") -> str:
    """A region's opener spelled so that it opens a subshell or nothing, never a region."""
    return "( " if opener.group() == "(" else opener.group() + "\\"


def _plain_reading(command: str, index: int, start: int) -> str:
    """command from start, inside the region opening at index, spelled so that nothing in it is read
    as arithmetic. A `<<` that only arithmetic can hold is no heredoc even so."""
    pieces = []
    last = start
    # The separator before a `name[` decides whether it begins a command.
    begins = max(command.rfind(separator, 0, index) for separator in ";&|\n")
    opener = ARITHMETIC_OPENER_RE.search(command, max(begins, 0))
    while opener:
        _spend(1)
        subscript = opener.group("subscript")
        region = _region(command, opener.start("subscript") if subscript else opener.start(), True)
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
    may_doubt = _may_doubt(command)
    doubted = False
    unclosed = False
    inert_until = 0
    quote = None
    braces = 0
    opens_word = True
    index = 0
    while index < len(command):
        if quote or not opens_word or not may_doubt:
            end = _run_end(DOUBLE_QUOTED_RUN_RE if quote else PLAIN_WORD_RE, command, index)
            if end > index:
                kept.append(command[index:end])
                opens_word = False
                index = end
                continue
        else:
            _spend(1)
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
            data: "dict[int, bool]" = {}
            for delimiter, strip_tabs, expands, owner in pending:
                found = _heredoc_body(command, end, delimiter, strip_tabs, expands)
                if found is None:
                    continue
                body, end = found
                if expands:
                    expanded += _substitutions(body, honor_quotes=False)[0]
                if owner not in data:
                    after = cuts[owner + 1] if owner + 1 < len(cuts) else len(kept) + 1
                    data[owner] = _body_is_data("".join(kept[cuts[owner]:after - 1]), captured)
                if line_reaches_a_shell or not data[owner]:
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
) -> "tuple[str, list[str], list[tuple[str, bool]], dict[int, tuple[str, bool]]]":
    """Normalize joined lines, lift heredoc, comment, and substitution bodies out, and make unquoted
    newlines separate commands. Returns (command text, bodies to scan, substitution bodies, each
    with whether its output is captured as a word, and the body each mark in the text stands for)."""
    stripped, scannable, substitutions = read_script(command, captured)
    bodies, stripped, marks = _substitutions(stripped)
    substitutions += bodies
    stripped = AMPERSAND_REDIRECT_RE.sub(r" \1", stripped)
    stripped = FD_DUPLICATION_RE.sub(r"\1", stripped)
    stripped = FORCED_WRITE_RE.sub(">", stripped)
    return stripped, scannable, substitutions, marks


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
    """The words and operator runs of command; ValueError when its quoting is unbalanced.

    These are the tokens of a posix shlex whose punctuation is OPERATOR_CHARACTERS, but for the `\\$`
    and `\\`` that a double-quoted script keeps for the shell that runs it. shlex itself builds a word
    one character at a time and copies it at each, so a 1 MB message took it 30 s."""
    words = []
    pieces: "list[str] | None" = None
    index = 0
    while index < len(command):
        _spend(1)
        piece = WORD_PIECE_RE.match(command, index)
        if piece is None:
            raise ValueError
        index = piece.end()
        kind = piece.lastindex
        text = piece.group(kind)
        if kind > 2:
            if kind == 5 and "\\" in text:
                text = re.sub(rf'\\(["\\$`{LITERAL_DOLLAR}])', r"\1", text)
            pieces = [] if pieces is None else pieces
            pieces.append(text)
            continue
        if pieces is not None:
            words.append("".join(pieces))
            pieces = None
        if kind == 2:
            words.append(text)
    return words if pieces is None else words + ["".join(pieces)]


def shell_tokens(command: str) -> list[str]:
    try:
        return _lexed(command)
    except ValueError:
        return normalize_shell_word_joins(command.replace("\n", " ; ")).split()


def _marked_quotes(text: str) -> str:
    """text with every operator character that is quoted, escaped, or inside `${...}` swapped for its
    private-use mark, each `$` that is quoted or escaped for its own, and each redirection glued to the
    word before it (`HEAD>log`) set apart."""
    pieces = []
    quote = None
    braces = 0
    # True while the current word is empty or all digits, which glued to a redirection name its
    # file descriptor rather than an argument.
    descriptor = True
    index = 0
    while index < len(text):
        if quote or not braces:
            plain = UNMARKED_WORD_RE if quote is None else DOUBLE_QUOTED_RUN_RE
            end = _next(SINGLE_QUOTE_RE, text, index) if quote == "'" else _run_end(plain, text, index)
            if end > index:
                piece = text[index:end]
                descriptor = descriptor and not piece.strip("0123456789")
                pieces.append(piece.translate(MARK_LITERAL if quote == "'" else MARK_QUOTED) if quote else piece)
                index = end
                continue
        else:
            _spend(1)
        character = text[index]
        end = index + 1
        literal = quote is not None or braces > 0
        marking = MARK_DOUBLE_QUOTED if quote == '"' else MARK_QUOTED
        if quote != "'" and character == "\\":
            end += 1
            literal = True
            marking = MARK_LITERAL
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
            piece = piece.translate(marking)
        elif character in "<>" and not descriptor and text[index - 1] not in "<>":
            piece = " " + piece
        ends_word = not literal and (character.isspace() or character in OPERATOR_CHARACTERS)
        descriptor = ends_word or (descriptor and piece in "0123456789")
        pieces.append(piece)
        index = end
    return "".join(pieces)


def _brace_sequence(items: list) -> "list[str] | None":
    """The words of a `{a..c}` or `{1..9..2}` whose inside is items, one more than are read when there are
    too many, or None when it is no sequence and its braces are literal."""
    text = "".join(items) if all(isinstance(item, str) for item in items) else ""
    found = BRACE_SEQUENCE_RE.fullmatch(text)
    if found is None:
        return None
    low, high, first, last, step = found.groups()
    begin, stop = (int(low), int(high)) if low else (ord(first), ord(last))
    stride = max(1, abs(int(step or 1)))
    count = min(abs(stop - begin) // stride + 1, MAX_BRACE_WORDS + 1)
    _spend(count)
    values = [begin + (stride if stop >= begin else -stride) * place for place in range(count)]
    width = max(len(low), len(high)) if low and re.search(r"(?:^|\.\.)-?0\d", text) else 0
    return [str(value).zfill(width) if low else chr(value) for value in values]


def _brace_parts(word: str) -> "list | None":
    """word as the pieces it is built from, each a text or a tuple of alternatives made of such pieces, or
    None when no brace expansion is in it. A brace nothing matches, or one around a single word, is text."""
    found = False
    frames: "list[list[list]]" = [[[]]]
    for piece in BRACE_PIECE_RE.finditer(word):
        _spend(1)
        sign = piece.group(1)
        if sign == "{":
            frames.append([[]])
        elif sign == "," and len(frames) > 1:
            frames[-1].append([])
        elif sign == "}" and len(frames) > 1:
            branches = frames.pop()
            sequence = _brace_sequence(branches[0]) if len(branches) == 1 else None
            if sequence is not None:
                branches = [[value] for value in sequence]
            elif len(branches) == 1:
                frames[-1][-1] += ["{", (branches[0],), "}"]
                continue
            found = True
            frames[-1][-1].append(tuple(branches))
        else:
            frames[-1][-1].append(piece.group())
    while len(frames) > 1:
        branches = frames.pop()
        for number, branch in enumerate(branches):
            frames[-1][-1] += ["," if number else "{", (branch,)]
    return frames[0][0] if found else None


def _brace_words(parts: list) -> "list[str]":
    """The words a brace expansion builds, in order. Past MAX_BRACE_WORDS it raises AmbiguousSubstitution."""
    words = [""]
    for literal, run in itertools.groupby(parts, key=lambda part: isinstance(part, str)):
        for part in ["".join(run)] if literal else run:
            options = [part] if literal else []
            for branch in () if literal else part:
                options += _brace_words(branch)
                if len(options) > MAX_BRACE_WORDS:
                    raise AmbiguousSubstitution
            if len(words) * len(options) > MAX_BRACE_WORDS:
                raise AmbiguousSubstitution
            _spend(1 + (len(words) * sum(map(len, options)) + len(options) * sum(map(len, words))) // 16)
            words = [word + option for word in words for option in options]
    return words


def _git_braces(text: str, start: int, braced: "list[tuple[int, int, list]]") -> "list[tuple[int, int, str]]":
    """(begin, end, words) for each brace expansion of the command starting at start in marked text, when one
    may build git or its subcommand; those that only build arguments are left for `_brace_expands` to judge.

    One too long to read raises AmbiguousSubstitution where the command may be git."""
    def read_words(text: str) -> "list[str]":
        return [
            NUMBERED_MARK_RE.sub("", word).translate(UNMARK_QUOTED)
            for word in _without_redirections(_lexed(text)) if word.strip("{}")
        ]

    for number, (begin, end, _parts) in enumerate(braced):
        words = read_words(text[start:begin])
        head = _command_word(words)
        wrapped = any(_basename(word) in COMMAND_WRAPPERS for word in words)
        if head is None and not wrapped and ASSIGNMENT_RE.match(text[begin:begin + MAX_DELIMITER]):
            continue  # no brace expands in an assignment
        name = _basename(head[1]) if head else ""
        computed = head is not None and ("$" in head[1] or not head[1])
        calls = [place for place, word in enumerate(words) if _basename(word) == "git"]
        if any(_subcommand_index(words, call) is not None for call in calls) or name in ("echo", "printf") or (
            head and not calls and not computed and name not in RUNNERS
        ):
            return []
        built: "list[tuple[int, int, str]]" = []
        read = begin
        try:
            for opens, stop, parts in braced[number:]:
                words += read_words(text[read:opens])
                _spend(len(words) // 4)
                if any(_basename(word) == "git" and _subcommand_index(words, at) for at, word in enumerate(words)):
                    break  # what follows the subcommand is an argument
                built.append((opens, stop, " ".join(_brace_words(parts))))
                words += read_words(built[-1][2])
                read = stop
        except AmbiguousSubstitution:
            # An array's elements (`a=({1..5000})`) are no command.
            word = text[begin:end]
            commands = head is None and text[max(start - 2, 0):start] != "=(" and re.search("[A-Za-z]", word)
            if commands or name == "git" or (name in RUNNERS and (calls or _names_git(word))):
                raise
            return []
        return built if name not in RUNNERS or any(_basename(word) == "git" for word in words) else []
    return []


def _braces_expanded(
    text: str, marks: "dict[int, tuple[str, bool]]",
) -> "tuple[str, dict[int, tuple[str, bool]]]":
    """Marked text with each brace expansion that may build git or its subcommand (`git {commit,-a}`) replaced
    by the words it builds, as bash and zsh do before anything else, and marks renumbered to match."""
    if "{" not in text or not ("," in text or ".." in text):
        return text, marks
    _spend(len(text) // 16)
    numbers = itertools.count()
    numbered = re.sub(COMPUTED, lambda _mark: f"{COMPUTED}{next(numbers)}{COMPUTED}", text)
    built: "list[tuple[int, int, str]]" = []
    braced: "list[tuple[int, int, list]]" = []
    target = False
    start = 0
    for piece in itertools.chain(MARKED_WORD_RE.finditer(numbered), [None]):
        _spend(1)
        word = piece.group(1) if piece else None
        if word and word not in ("{", "}"):
            parts = _brace_parts(word) if "{" in word and not target else None
            if parts is not None:
                braced.append((piece.start(), piece.end(), parts))
            target = False
        elif piece and piece.group(3):
            target = True
        else:
            built += _git_braces(numbered, start, braced) if braced else []
            braced = []
            target = False
            start = piece.end() if piece else 0
    if not built:
        return text, marks
    pieces = []
    last = 0
    for begin, end, words in built:
        pieces += [numbered[last:begin], words]
        last = end
    old: "list[int]" = []
    joined = NUMBERED_MARK_RE.sub(
        lambda mark: old.append(int(mark.group(1))) or COMPUTED, "".join(pieces) + numbered[last:]
    )
    return joined, {new: marks[number] for new, number in enumerate(old) if number in marks}


def _command_tokens(
    text: str, marks: "dict[int, tuple[str, bool]]",
) -> "tuple[list[str], bool, dict[int, tuple[str, bool]]]":
    """(tokens, coarse, marks) for prepared command text, with quoted operator characters still marked.

    Coarse means the quoting is unbalanced: the words come from a plain split, quoted text included,
    and which operators end a command is a guess."""
    try:
        marked = _marked_quotes(text)
        words = _lexed(marked)
        joined, renumbered = _braces_expanded(marked, marks)
        return _split_operators(words if joined is marked else _lexed(joined)), False, renumbered
    except ValueError:
        words = shell_tokens(text)
    try:
        joined, marks = _braces_expanded(" ".join(words), marks)
        words = joined.split()
    except ValueError:
        pass
    return _split_operators(words), True, marks


@functools.lru_cache(maxsize=512)
def _parsed(
    command: str, captured: bool,
) -> "tuple[str, list[str], bool, list[str], list[tuple[str, bool]], dict[int, tuple[str, bool]], list[int]]":
    """(prepared text, its tokens as `_command_tokens` gives them, coarse, bodies to scan, substitution
    bodies, the body each mark stands for, the number of the first mark in each token)."""
    _spend(len(command) // 16)
    normalized, bodies, substitutions, marks = prepare(command, captured)
    tokens, coarse, marks = _command_tokens(normalized, marks)
    _spend(2 * len(tokens))
    firsts = list(itertools.accumulate((token.count(COMPUTED) for token in tokens), initial=0))
    return normalized, tokens, coarse, bodies, substitutions, marks, firsts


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
    is `release-tag-inexact`, which the guard always refuses; the caller can spell the option
    exactly. With only exact options after it, what follows decides HEAD or elsewhere as usual.
    """
    for index in range(tag_index + 1, len(segment)):
        if segment[index].startswith(RELEASE_TAG_PREFIX):
            if any(_unknown_long_tag_option(token) for token in segment[index + 1:]):
                return "release-tag-inexact"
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

    The words it becomes are not computed: one may be a release tag's name, whole or in part, or a
    `-a`. A coarse split leaves the braces inside its words."""
    if coarse and any("{" in token and ("," in token or ".." in token) for token in tokens[start:end]):
        return True
    if tokens[end:end + 1] != ["{"]:
        return False
    stop = next(
        (place for place in range(end, len(tokens))
         if _is_operator(tokens[place]) and tokens[place] not in ("{", "}")),
        len(tokens),
    )
    _spend((stop - end) // 4)
    words = tokens[end:stop]
    return "}" in words and any("," in word or ".." in word for word in words)


def _literal_path(word: str) -> bool:
    """True when a shell word names one directory without expansion the hook would have to guess."""
    expanding = "$`*?[\n" + COMPUTED
    return 0 < len(word) <= MAX_PATH and word != "-" and not any(character in word for character in expanding)


def _directory_change(arguments: "list[str]", word: str) -> "str | tuple[str, str, int, str]":
    """("cd", path, serial, reading) for a `cd`/`pushd` to one literal directory, else "unresolved-target".

    A bare `cd` goes home; a bare `pushd` goes wherever the directory stack says, as zsh's `cd -1` does.
    The reading is how the path's `..` resolves (see `_entered`): `-P` follows links first, a plain cd
    does not, and an option this does not know leaves both open."""
    words = [argument for argument in arguments if not REDIRECTION_RE.match(argument)]
    split = words.index("--") if "--" in words else len(words)
    options = [argument for argument in words[:split] if argument.startswith("-") and argument != "-"]
    operands = [argument for argument in words[:split] if argument[:1] != "-" or argument == "-"] + words[split + 1:]
    flags = set("".join(options)) - {"-"}
    if word == "popd" or len(operands) > 1 or (operands and not _literal_path(operands[0])) or (
        not operands and (word == "pushd" or flags.intersection("0123456789"))
    ):
        return "unresolved-target"
    unsure = not flags <= set("LPeqsn") or {"L", "P"} <= flags
    reading = "either" if unsure else "physical" if "P" in flags else "logical"
    return "cd", os.path.expanduser(operands[0] if operands else "~"), next(FACT_SERIAL), reading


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
    if any(MOVER_ENTRY_RE.match(entry) for entry in segment[:command_word[0] if command_word else None]):
        return True
    names = [name for name in segment if name not in CONTROL_KEYWORDS]
    if tokens[end:end + 2] != ["(", ")"] or not MOVING_BUILTINS.intersection(names):
        return False
    after = range(end + 2, len(tokens))
    body = next((tokens[place] for place in after if tokens[place] != ";"), "")
    return bool(body) and len(names) == 1 or (body in ("{", "(") and not names[0].startswith("#"))


def _follows_links(segment: "list[str]") -> bool:
    """True when segment may make a later plain `cd` resolve `..` after following links (PHYSICAL_NAMES),
    in this shell or in one it starts."""
    for index, word in enumerate(segment):
        if word in ("set", "setopt", "unsetopt", "shopt") or _basename(word) in SHELL_INTERPRETERS:
            return any(
                PHYSICAL_FLAG_RE.fullmatch(argument)
                or argument.lower().replace("_", "") in PHYSICAL_NAMES
                for argument in segment[index + 1:]
            )
    return False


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
            if len(chain) > MAX_PATH:
                return {"unresolved-target"}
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
        (assigned := ASSIGNMENT_RE.match(token)) and assigned.group(1) in GIT_LOCATION_ENV
        for token in assigning
    )
    return unresolvable, found


def _sets_cdpath(segment: "list[str]", command_word: "tuple[int, str] | None") -> bool:
    """True when segment may give CDPATH a value that sends a relative `cd` anywhere but where it says.

    Bash tries CDPATH before the current directory and zsh usually after, so which directory a `cd` found
    is not decided here. An empty entry and `.` are the current directory."""
    word = command_word[1] if command_word else ""
    if word in ASSIGNING_WORDS and CDPATH_NAMES.intersection(segment):
        return True
    for token in segment if not word or word in DECLARATION_WORDS else segment[:command_word[0]]:
        assigned = ASSIGNMENT_RE.match(token)
        if assigned and assigned.group(1) in CDPATH_NAMES and (
            assigned.group(1) == "cdpath" or set(token[assigned.end():].split(":")) - {"", "."}
        ):
            return True
    return any("CDPATH" in token and CDPATH_DEFAULT_RE.search(token) for token in segment)


def _split_operators(tokens: "list[str]") -> "list[str]":
    """The tokens with each glued run of operator characters (`);`, `()`) split into its operators."""
    split: "list[str]" = []
    for token in tokens:
        bare = token.replace(COMPUTED, "")
        operator = bool(bare) and not bare.strip(OPERATOR_CHARACTERS) and token == bare
        split.extend(OPERATOR_RE.findall(token) if operator else [token])
    return split


def _join(base: "tuple[tuple[str, str], ...]", path: "tuple[tuple[str, str], ...]") -> "tuple[tuple[str, str], ...]":
    """The directory changes of path made from base, which an absolute path leaves behind. Each change
    is (path, reading), and no change at all is the directory the command starts in."""
    return path if path and os.path.isabs(path[0][0]) else base + path


def _entered(path: str, reading: str) -> "set[str]":
    """The directories a change to path may lead to. git and `cd -P` follow each link before the `..`
    after it ("physical"); a plain cd drops the name before a `..` unread, and takes the path as git
    would only when what is left does not exist ("logical"). "either" is both, where they exist."""
    physical = os.path.realpath(path)
    logical = os.path.normpath(path)
    if reading == "physical":
        return {physical}
    if reading == "logical":
        return {logical if os.path.isdir(logical) else physical}
    return {place for place in (logical, physical) if os.path.isdir(place)} or {physical}


def _reached(
    start: str, changes: "tuple[tuple[str, str], ...]", follows_links: bool,
) -> "set[str]":
    """The directories a shell in start may be in after changes. Only a `..` can lead to two places, and
    whether the shell knows start by a path through a link is not known."""
    path = os.path.join(start, *(change for change, _reading in changes))
    if ".." not in path.split("/"):
        return {path}
    places = {start, os.path.realpath(start)}
    for change, reading in changes:
        reading = "either" if follows_links and reading == "logical" else reading
        places = {
            place for base in places for place in _entered(os.path.join(base, change), reading)
        }
    return {os.path.realpath(place) for place in places}


def _is_operator(token: str) -> bool:
    return bool(token) and not token.strip(OPERATOR_CHARACTERS)


def _arguments(tokens: "list[str]", start: int, end: int) -> "tuple[list[int], list[tuple[int, int]]]":
    """(places of the words that are no redirection, (place, offset) of each here-string's text) in the
    command at tokens[start:end]."""
    _spend(end - start)
    words = []
    strings = []
    operator = ""
    for place in range(start, end):
        redirection = None if operator else REDIRECTION_RE.match(tokens[place])
        if redirection:
            operator = tokens[place][:redirection.start(1)]
        if not operator:
            words.append(place)
        elif not redirection or redirection.group(1):
            if operator.endswith("<<<"):
                strings.append((place, redirection.start(1) if redirection else 0))
            operator = ""
    return words, strings


def _valued(text: str, chosen: "dict[str, str]", blank: bool, defaults: bool) -> str:
    """Marked text with each variable of chosen replaced by its value. An operator that would change the
    value gives UNREAD when the value may be a git command. A variable that is not in chosen stays as
    written, or is COMPUTED with `blank`; with `defaults` it is the text its `${x:-...}` falls back on."""
    def value(variable: "re.Match[str]") -> str:
        plain, split, braced, operator = variable.groups()
        known = chosen.get(plain or split or braced)
        fallback = re.match(r":?[-=]", operator or "")
        if fallback and (known if operator[0] != ":" else known or None) is None:
            if defaults and not set(operator).intersection(OPEN_BRACE + "$`"):
                return operator[fallback.end():]
            known = None
        elif known is not None and operator and not fallback and operator not in ("[@]", "[*]"):
            known = UNREAD if UNREAD in known or _mentions_git(known) else COMPUTED
        return known if known is not None else COMPUTED if blank else variable.group()

    if "$" not in text and DOUBLE_QUOTED_DOLLAR not in text:
        return text
    _spend(4 * (text.count("$") + text.count(DOUBLE_QUOTED_DOLLAR)))
    return VARIABLE_RE.sub(value, text)


def _spelled(
    parsed: tuple, place: int, offset: int, decode: bool, chosen: "tuple[tuple[str, str], ...]" = (),
    blank: bool = False, defaults: bool = False,
) -> "tuple[str, list[str]]":
    """(the word at place in parsed's tokens, from offset on, with the mark of each substitution replaced
    by what that prints, and each variable by its value in chosen (see `_valued`); the bodies whose output
    is not known, which keep their mark)."""
    values = dict(chosen)

    def read(piece: str) -> str:
        valued = _valued(piece, values, blank, defaults) if chosen or blank or defaults else piece
        _spend(len(valued) // 16)
        return valued.translate(UNMARK_QUOTED)

    head, *rest = map(read, parsed[1][place][offset:].split(COMPUTED))
    pieces = [head]
    unknown = []
    for number, piece in enumerate(rest, start=parsed[6][place]):
        # A mark that stands for no body belongs to a `$'...'`, which is already decoded.
        body = parsed[5].get(number, ("", True))[0]
        printed = _printed(body, decode, chosen) if number in parsed[5] else None
        if printed is None and number in parsed[5]:
            unknown.append(body)
        pieces += [COMPUTED if printed is None else printed.rstrip("\n"), piece]
    return "".join(pieces), unknown


def _formatted(arguments: "list[str]") -> "str | None":
    """What `printf` prints for arguments, or None when that depends on more than their text."""
    arguments = arguments[2:] if arguments[:1] == ["-v"] else arguments
    arguments = arguments[1:] if arguments[:1] == ["--"] else arguments
    template = _ansi_c_text(arguments[0]) if arguments else "$"
    if "$" in template or "%" in PRINTF_RE.sub("", template):
        return None
    values = iter(arguments[1:])
    left = len(arguments) - 1

    def filled(conversion: "re.Match[str]") -> str:
        flags, width, kind = conversion.groups()
        if not kind:
            return "%"
        value = next(values, "")
        value = shlex.quote(value) if kind == "q" else _ansi_c_text(value) if kind == "b" else value
        return value.ljust(int(width or 0)) if "-" in flags else value.rjust(int(width or 0))

    # printf repeats its format until every argument is used.
    widths = [int(conversion.group(2) or 0) for conversion in PRINTF_RE.finditer(template) if conversion.group(3)]
    rounds = max(1, -(-left // len(widths))) if widths else 1
    _spend(rounds * (1 + len(widths) + (len(template) + sum(widths)) // 16))
    return "".join(PRINTF_RE.sub(filled, template) for _round in range(rounds))


def _expanded(body: str, decode: bool, chosen: "tuple[tuple[str, str], ...]") -> "str | None":
    """A heredoc body, and after it, when it holds substitutions, the body with each replaced by what it
    prints: which of the two the heredoc gives depends on its delimiter's quotes. None when that is not
    known and may be a git command."""
    _bodies, rest, marks = _substitutions(body, honor_quotes=False)
    if not marks:
        return body + "\n"
    pieces = re.split(f'"{COMPUTED}"', rest)
    printed = [_printed(marks[number][0], decode, chosen) for number in sorted(marks)]
    if len(pieces) != len(printed) + 1 or any(
        text is None and _body_may_print_git(marks[number][0]) for number, text in zip(sorted(marks), printed)
    ):
        return None
    outputs = [COMPUTED if text is None else text.rstrip("\n") for text in printed] + [""]
    return body + "\n" + "".join(piece + output for piece, output in zip(pieces, outputs)) + "\n"


def _written(
    parsed: tuple, bodies: "list[str]", start: int, end: int, decode: bool,
    chosen: "tuple[tuple[str, str], ...]" = (),
) -> "str | None":
    """What the commands at tokens[start:end] of parsed print when all they do is print text written in
    the call: `cat` of a heredoc (one of bodies) or a here-string, `printf`, or `echo`, with each
    variable's value taken from chosen. None when anything else has a part in it. Shells differ on whether
    echo decodes a backslash; `decode` does."""
    tokens = parsed[1]
    unread = bodies
    written = []
    if parsed[2]:
        return None
    for stop in range(start, end + 1):
        if stop < end and not _is_operator(tokens[stop]):
            continue
        if stop < end and tokens[stop] not in (";", "&&"):
            return None
        words, strings = _arguments(tokens, start, stop)
        empty, start = start == stop, stop + 1
        if empty:
            continue
        spelled = [_spelled(parsed, place, 0, decode, chosen) for place in words]
        given = [_spelled(parsed, place, offset, decode, chosen) for place, offset in strings]
        found = _command_word([text for text, _unknown in spelled])
        if found is None or any(unknown for _text, unknown in spelled + given):
            return None
        name = _basename(found[1])
        arguments = [text for text, _unknown in spelled[found[0] + 1:]]
        if name == "printf":
            printed = _formatted(arguments)
            if printed is None:
                return None
            written.append(printed)
        elif name == "echo":
            text = " ".join(itertools.dropwhile(re.compile(r"-[neE]+").fullmatch, arguments))
            written.append((_ansi_c_text(text) if decode else text) + "\n")
        elif name == "cat" and (given or unread) and all(word.startswith("-") for word in arguments):
            expanded = [_expanded(body, decode, chosen) for body in unread]
            if None in expanded:
                return None
            written += expanded + [text + "\n" for text, _unknown in given]
            unread = []
        else:
            return None
    return "".join(written) if written else None


@functools.lru_cache(maxsize=512)
def _printed(body: str, decode: bool, chosen: "tuple[tuple[str, str], ...]" = ()) -> "str | None":
    """What a substitution's body prints, or None when `_written` cannot tell."""
    parsed = _parsed(body, False)
    return _written(parsed, parsed[3], 0, len(parsed[1]), decode, chosen)


def _mentions_git(text: str) -> bool:
    """True when text names git together with a commit, a tag, or a release tag's name."""
    return bool(GUARDED_WORD_RE.search(normalize_shell_word_joins(text))) and _names_git(text)


def _may_print_git(parsed: tuple, bodies: "list[str]", start: int, end: int) -> bool:
    """True when text in the commands at tokens[start:end] of parsed, or in bodies, names a git commit or
    tag. What those commands print is not known, so it may be that text. The words of a git command are
    no such text: it runs where it stands."""
    texts = list(bodies)
    begin = start
    expanding = False
    for stop in range(start, end + 1):
        if stop < end and not _is_operator(parsed[1][stop]):
            continue
        # A brace after a command's words opens an expansion (`echo git {commit,-a}`), not a group.
        if stop < end and parsed[1][stop] == ("}" if expanding else "{") and stop > begin:
            expanding = not expanding
            continue
        expanding = False
        words = [word.replace(COMPUTED, "").translate(UNMARK_QUOTED) for word in parsed[1][begin:stop]]
        found = _command_word(words)
        if found is None or _basename(found[1]) != "git":
            texts.append(" ".join(words))
        begin = stop + 1
    if any(map(_mentions_git, texts)):
        return True
    numbers = range(parsed[6][start], parsed[6][end])
    return any(_body_may_print_git(parsed[5][number][0]) for number in numbers if number in parsed[5])


def _body_may_print_git(body: str) -> bool:
    """`_may_print_git` for a substitution's whole body."""
    parsed = _parsed(body, False)
    return _may_print_git(parsed, parsed[3], 0, len(parsed[1]))


def _reaches_a_shell(tokens: "list[str]", start: int) -> bool:
    """True when the command at start, or one its output is piped to, is a shell, eval, or source."""
    for place in range(start, len(tokens) + 1):
        _spend(1)
        if place < len(tokens) and not _is_operator(tokens[place]):
            if tokens[place] == "eval" or _basename(tokens[place]) in SHELL_INTERPRETERS:
                return True
            continue
        found = _command_word(tokens[start:place])
        if found and found[1] in SOURCE_WORDS:
            return True
        if place == len(tokens) or tokens[place] not in ("|", "|&"):
            return False
        start = place + 1
    return False


def _may_matter(text: str) -> bool:
    """False when text can add no intent: it names nothing the guard looks for and expands nothing."""
    _spend(1 + len(text) // 16)
    return "$" in text or "`" in text or bool(
        COMMENT_INTENT_RE.search(text) or COMMENT_INTENT_RE.search(normalize_shell_word_joins(text))
    )


def _kept_values(values: "list[str]") -> "tuple[str, ...]":
    """values without repeats, and past MAX_VALUES only those that could run git; still too many are UNREAD
    when one may be a git command, or else COMPUTED."""
    distinct = tuple(dict.fromkeys(values))
    if len(distinct) > MAX_VALUES:
        distinct = tuple(value for value in distinct if value in (UNREAD, COMPUTED) or _may_matter(value))
    if len(distinct) > MAX_VALUES:
        return (UNREAD if any(value == UNREAD or _mentions_git(value) for value in distinct) else COMPUTED,)
    return distinct


def _values_at(known: tuple, name: str, place: int) -> "tuple[str, ...]":
    """The values the variable name may have at place, none when the call does not say."""
    history, loose, every = known
    if name not in history:
        return ()
    places, series = history[name]
    at = bisect.bisect_right(places, place)
    return every[name] if loose[place] else series[at - 1] if at else ()


def _readings(
    parsed: tuple, places: "list[int]", known: tuple, at: int,
) -> "list[tuple[tuple[str, str], ...]]":
    """Each combination of the values that the variables named in the words at places may have at the place
    at. Past MAX_READINGS the words are not read: they raise AmbiguousSubstitution when a value may be a git
    command, and otherwise keep their variables."""
    if not known[2]:
        return [()]
    names: "dict[str, None]" = {}
    for place in places:
        word = parsed[1][place]
        texts = [word.translate(UNMARK_QUOTED)] if "$" in word or DOUBLE_QUOTED_DOLLAR in word else []
        numbers = range(parsed[6][place], parsed[6][place + 1])
        for text in texts + [parsed[5][number][0] for number in numbers if number in parsed[5]]:
            _spend(1 + len(text) // 16)
            names.update(dict.fromkeys(VARIABLE_NAME_RE.findall(text)))
    options = {name: values for name in names if (values := _values_at(known, name, at))}
    count = 1
    for values in options.values():
        count *= len(values)
        if count > MAX_READINGS:
            if any(UNREAD in value or _mentions_git(value) for values in options.values() for value in values):
                raise AmbiguousSubstitution
            return [()]
    return [tuple(zip(options, values)) for values in itertools.product(*options.values())]


def _given_values(
    parsed: tuple, start: int, end: int, known: tuple,
) -> "tuple[list[tuple[str, str, bool]], bool]":
    """([(name, value, whether it adds to the value before)], lasting) for the variables the command at
    tokens[start:end] of parsed sets to text written in the call. They are lasting when they outlive it."""
    places, strings = _arguments(parsed[1], start, end)
    words = [parsed[1][place].replace(COMPUTED, "").translate(UNMARK_QUOTED) for place in places]
    found = _command_word(words)
    word = found[1] if found else ""
    given: "list[tuple[str, str, bool]]" = []
    sources = []
    if word in ("for", "select") and len(words) > found[0] + 3:
        sources = [(words[found[0] + 1], place, 0, False) for place in places[found[0] + 3:]]
    elif word == "read" and strings:
        sources = [(name, *strings[-1], False) for name in words[found[0] + 1:] if name[:1] != "-"]
    elif word == "printf" and words[found[0] + 1:found[0] + 2] == ["-v"] and len(words) > found[0] + 3:
        for chosen in _readings(parsed, places, known, start):
            spelled = [_spelled(parsed, place, 0, False, chosen, True)[0] for place in places[found[0] + 3:]]
            given.append((words[found[0] + 2], _formatted(spelled) or COMPUTED, False))
    last = len(places) if found is None or word in DECLARATION_WORDS else found[0]
    for place in places[:last]:
        assigned = ASSIGNMENT_RE.match(parsed[1][place])
        if assigned:
            adds = assigned.group().endswith("+=") or bool(assigned.group(2))
            sources.append((assigned.group(1), place, assigned.end(), adds))
    if parsed[1][end:end + 1] == ["("] and words and (assigned := ASSIGNMENT_RE.fullmatch(words[-1])):
        # Each element of an array, any of which its name alone may stand for.
        stop = next((at for at in range(end + 1, len(parsed[1])) if _is_operator(parsed[1][at])), len(parsed[1]))
        sources += [(assigned.group(1), place, 0, False) for place in range(end + 1, stop)]
    for name, place, offset, adds in sources:
        for chosen in _readings(parsed, [place], known, start):
            for decode in (False, True):
                value, unknown = _spelled(parsed, place, offset, decode, chosen, True)
                given.append((name, UNREAD if any(map(_body_may_print_git, unknown)) else value, adds))
    return given, word not in ASSIGNING_WORDS and (found is None or word in DECLARATION_WORDS)


@functools.lru_cache(maxsize=512)
def _variables(
    command: str, captured: bool, inherited: "tuple[tuple[str, tuple[str, ...]], ...]",
) -> "tuple[dict[str, tuple[list[int], list[tuple[str, ...]]]], bytearray, dict[str, tuple[str, ...]]]":
    """(history, loose, every): the values command gives its variables. history holds, for each name, the
    places in its tokens where its value may change and the values it may have from each on. loose marks the
    places inside a function, a loop, or a branch, which may run at any time and so see every value.

    A value replaces the one before only when nothing decides whether its assignment runs; otherwise both
    count, as does COMPUTED for a variable that may have kept a value from outside the call."""
    parsed = _parsed(command, captured)
    tokens = parsed[1]
    _spend(4 * len(inherited))
    history = {name: ([-1], [values]) for name, values in inherited}
    every = dict(inherited)
    loose = bytearray(len(tokens) + 1)
    lasting: "dict[str, tuple[str, ...]]" = {}
    depth = 0
    tangled = False
    before = ";"
    start = 0
    if "$" not in command:
        return history, loose, every
    for end, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        _spend(1 + (end - start) // 4)
        head = next((word for word in tokens[start:end] if word not in OPENING_WORDS), "")
        depth += (head in BLOCKS) - (head in BLOCKS.values())
        tangled = tangled or depth < 0 or head == "case"
        if depth or tangled:
            loose[start:end] = b"\1" * (end - start)
        if any("=" in word or word in ASSIGNING_WORDS for word in tokens[start:end]):
            known = (history, loose, every)
            given, outlives = _given_values(parsed, start, end, known)
            straight = outlives and not depth and not tangled and before == ";" and token in (";", "&&", "||")
            _spend(16 * len(given))
            for name in dict.fromkeys(name for name, _value, _adds in given):
                previous = _values_at(known, name, start) or (COMPUTED,)
                values: "list[str]" = []
                for given_name, value, adds in given:
                    if given_name == name:
                        values += [kept + value for kept in previous] if adds else [value]
                        _spend(sum(map(len, values[-len(previous):])) // 16)
                if not straight:
                    lasting[name] = _kept_values([*lasting.get(name, ()), *values])
                now = _kept_values([*(lasting.get(name, ()) if straight else previous), *values])
                places, series = history.setdefault(name, ([], []))
                places.append(start)
                series.append(now)
                every[name] = _kept_values([*every.get(name, ()), *now])
        depth += (token in ("(", "{")) - (token in (")", "}"))
        # A newline after `&&` or a pipe ends nothing.
        before = token if start < end or before == ";" else before
        start = end + 1
    return history, loose, every


def _still_read(text: str, chosen: tuple, readings: list) -> bool:
    """True when a script is read with this choice of values too. With none it matters only when no value is
    known, or when what stands around the variables does: a value the call did not give may be used."""
    return bool(chosen) or readings == [()] or bool(COMMENT_INTENT_RE.search(VARIABLE_NAME_RE.sub("", text)))


def _follows_expansion(tokens: "list[str]", begin: int) -> bool:
    """True when the words at begin stand straight after a brace expansion among a command's words
    (`gh pr create --label {a,b} --body "$(...)"`), whose arguments they then are. After a group's `}` only
    a reserved word may stand, and after an assignment's (`x={a,b} $cmd`) the command itself."""
    if not begin or tokens[begin - 1] != "}" or tokens[begin] in RESERVED_WORDS:
        return False
    opens = next((at for at in range(begin - 2, -1, -1) if tokens[at] == "{"), None)
    if opens is None:
        return False
    first = next((at + 1 for at in range(opens - 1, -1, -1) if _is_operator(tokens[at])), 0)
    _spend(begin - first)
    words = [word.replace(COMPUTED, "").translate(UNMARK_QUOTED) for word in tokens[first:opens]]
    return _command_word(words) is not None


def _executed_words(parsed: tuple, known: tuple) -> "list[str]":
    """The commands of parsed whose command word is computed (`$cmd`, `$(printf 'git commit')`), each with
    what it stands for written out. One whose text is not known is left out, unless the text may be a git
    command: then AmbiguousSubstitution is raised."""
    tokens = parsed[1]
    commands: "dict[str, None]" = {}
    start = 0
    for end, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        begin, start = start, end + 1
        if not any("$" in word or DOUBLE_QUOTED_DOLLAR in word or COMPUTED in word for word in tokens[begin:end]):
            continue
        if _follows_expansion(tokens, begin):
            continue
        places = _arguments(tokens, begin, end)[0]
        _spend(16 + 2 * len(places))
        words = [tokens[place].replace(COMPUTED, "").translate(UNMARK_QUOTED) for place in places]
        found = _command_word(words)
        if found is None or "eval" in words[:found[0]]:
            continue
        computed = [bool(VARIABLE_RE.search(tokens[place])) or any(
            number in parsed[5] for number in range(parsed[6][place], parsed[6][place + 1])
        ) for place in places]
        first = found[0] if _basename(found[1]) not in RUNNERS else next(
            (at for at in range(found[0] + 1, len(places)) if computed[at]), found[0]
        )
        if not computed[first]:
            continue
        calls_git = any(_basename(word) == "git" for word in words[first + 1:])
        for chosen in _readings(parsed, places[first:], known, begin):
            for decode in (False, True):
                head, unknown = _spelled(parsed, places[first], 0, decode, chosen, defaults=True)
                if UNREAD in head or any(map(_body_may_print_git, unknown)):
                    raise AmbiguousSubstitution
                last = _basename((head.split() or [""])[-1])
                # A git command among the words is read where it stands.
                if head == words[first] or unknown or (
                    calls_git and last not in SHELL_INTERPRETERS and last != "eval" and not _names_git(head)
                ):
                    continue
                rest: "list[str]" = []
                for at in range(first + 1, len(places)):
                    word = _spelled(parsed, places[at], 0, decode, chosen)[0].replace(UNREAD, COMPUTED)
                    splits = "$" in tokens[places[at]] or any(
                        not parsed[5].get(number, ("", True))[1]
                        for number in range(parsed[6][places[at]], parsed[6][places[at] + 1])
                    )
                    rest += map(shlex.quote, word.split() if splits else [word])
                # The shell splits a variable's value at its spaces and leaves the quotes in it alone.
                apart = " ".join(map(shlex.quote, head.split()))
                for spelling in (head, apart) if re.search(r"[\\'\"]", head) else (head,):
                    text = " ".join([spelling, *rest])
                    if _may_matter(text) and not ONLY_PRINTS_RE.fullmatch(text):
                        commands[text] = None
    # One scan reads them all, but for a text that could swallow the one after it.
    alone = [text for text in commands if not SELF_CONTAINED_RE.fullmatch(text)]
    together = [text for text in commands if SELF_CONTAINED_RE.fullmatch(text)]
    return alone + (["\n".join(together)] if together else [])


def _pipelines(tokens: "list[str]") -> "list[list[tuple[int, int]]]":
    """The stages, as (start, end) places, of each pipeline in tokens. A group or a compound command is one
    stage, and the pipelines inside it are listed too."""
    pipelines = []
    # [what closes it, where its current stage starts, the stages already ended] for each open command
    frames: "list[list]" = [["", 0, []]]
    start = 0

    def ended(place: int) -> None:
        _closer, begin, stages = frames[-1]
        if stages:
            pipelines.append([*stages, (begin, place)])

    for place, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        if token == ";" and place and tokens[place - 1] in ("|", "|&"):
            start = place + 1  # a newline after a pipe ends nothing
            continue
        head = next((word for word in tokens[start:place] if word not in OPENING_WORDS), "")
        if head in BLOCKS:
            frames.append([BLOCKS[head], start, []])
        elif head in BLOCKS.values() and any(frame[0] == head for frame in frames):
            _spend(len(frames))
            while frames[-1][0] != head:
                ended(start)
                frames.pop()
            ended(start)
            frames.pop()
        if token in ("(", "{"):
            frames.append([")" if token == "(" else "}", place + 1, []])
        elif frames[-1][0] == token:
            ended(place)
            frames.pop()
        elif token in ("|", "|&"):
            frames[-1][2].append((frames[-1][1], place))
            frames[-1][1] = place + 1
        else:
            ended(place)
            frames[-1][1:] = [place + 1, []]
        start = place + 1
    while frames:
        ended(len(tokens))
        frames.pop()
    return pipelines


def _takes_script(words: "list[str]") -> bool:
    """True unless a shell given words after its name runs a script file, and not its standard input."""
    skip = 0
    for word in words:
        if skip:
            skip -= 1
        elif word.startswith("--"):
            skip = int(word in ("--rcfile", "--init-file"))
        elif word[:1] in ("-", "+") and word[1:]:
            if set("cs").intersection(word):
                return True
            skip = word.lower().count("o")
        else:
            return word in ("", "-") or word.startswith(("/dev/", "/proc/")) or bool(
                set("$`" + COMPUTED).intersection(word)
            )
    return True


def _runs_its_input(parsed: tuple, start: int, end: int, known: tuple) -> bool:
    """True when a command at tokens[start:end] of parsed, a stage of a pipeline, may run what it reads."""
    tokens = parsed[1]
    reads = False
    _spend(end - start)
    for stop in range(start, end + 1):
        if stop < end and not _is_operator(tokens[stop]):
            continue
        places = _arguments(tokens, start, stop)[0]
        begin, start = start, stop + 1
        words = [tokens[place].translate(UNMARK_QUOTED) for place in places]
        found = _command_word([word.replace(COMPUTED, "") for word in words])
        if "eval" in words[:found[0] + 1 if found else None]:
            return True
        if found is None:
            continue
        name = _basename(found[1])
        values = [name]
        variable = VARIABLE_RE.search(tokens[places[found[0]]])
        if variable:
            named = next(filter(None, variable.groups()))
            values = [_basename((value.split() or [""])[0]) for value in _values_at(known, named, begin)]
            if reads and not values:
                return True
        reads = reads or name == "read"
        rest = words[found[0] + 1:]
        if SHELL_INTERPRETERS.intersection(values) and _takes_script(rest):
            return True
        if found[1] in SOURCE_WORDS and _takes_script(rest[:1]):
            return True
        if name not in PIPE_READERS and name not in SHELL_INTERPRETERS and (
            any(_basename(word) in SHELL_INTERPRETERS for word in rest)
        ):
            return True
    return False


def _passes_on(parsed: tuple, start: int, end: int) -> bool:
    """True when the command at tokens[start:end] of parsed is a `cat` or `tee` that prints what it reads."""
    if any(map(_is_operator, parsed[1][start:end])):
        return False
    words = [parsed[1][place].translate(UNMARK_QUOTED) for place in _arguments(parsed[1], start, end)[0]]
    found = _command_word(words)
    name = _basename(found[1]) if found else ""
    return name == "tee" or (name == "cat" and all(word.startswith("-") for word in words[found[0] + 1:]))


def _piped_scripts(parsed: tuple, known: tuple) -> "list[str]":
    """The text written in the call that a pipe hands to a shell there, as `_written` reads it. Text that a
    command on the way may change is not known, so when it names a git commit or tag
    AmbiguousSubstitution is raised."""
    tokens = parsed[1]
    scripts: "dict[str, None]" = {}
    for stages in _pipelines(tokens) if "|" in tokens or "|&" in tokens else ():
        last = next((at for at in range(len(stages) - 1, 0, -1) if _runs_its_input(parsed, *stages[at], known)), 0)
        if not last:
            continue
        sources = stages[:last]
        places = list(range(sources[0][0], sources[-1][1]))
        _spend(len(places))
        readings = _readings(parsed, places, known, stages[last][0])
        for chosen, decode in itertools.product(dict.fromkeys([(), *readings]), (False, True)):
            text = None
            for start, end in sources:
                if tokens[start:end][:1] + tokens[start:end][-1:] in (["(", ")"], ["{", "}"]):
                    start, end = start + 1, end - 1
                printed = _written(parsed, [], start, end, decode, chosen)
                text = printed if printed is not None or not _passes_on(parsed, start, end) else text
            if text is None or UNREAD in text:
                changed = not all(_passes_on(parsed, *source) for source in sources)
                heredoc = changed and any(
                    REDIRECTION_RE.match(tokens[place]) and "<<" in tokens[place] for place in places
                )
                if any(UNREAD in value or _mentions_git(value) for _name, value in chosen) or _may_print_git(
                    parsed, parsed[3] if heredoc else [], sources[0][0], sources[-1][1]
                ):
                    raise AmbiguousSubstitution
            elif _still_read(text, chosen, readings) and not ONLY_PRINTS_RE.fullmatch(text.rstrip("\n")):
                scripts[text.rstrip("\n")] = None
    return list(scripts)


@functools.lru_cache(maxsize=512)
def _shell_scripts(
    command: str, captured: bool, inherited: "tuple[tuple[str, tuple[str, ...]], ...]" = (),
) -> "list[str]":
    """The text written in command that a shell, eval, or source there runs: a `-c` body, eval's
    arguments joined by spaces, a here-string, what a process substitution or a pipe prints, and a command
    whose first word is computed, each substitution in them replaced by what it prints (see `_written`) and
    each variable by the text the call gave it (see `_variables`), those in `inherited` included. A script
    may come in more than one spelling, where shells differ or an unquoted substitution loses its line ends.

    A script whose text depends on output this file cannot tell keeps the mark, as any computed word
    does, unless that output may be a git command written here: then AmbiguousSubstitution is raised."""
    parsed = _parsed(command, captured)
    tokens = [token.replace(COMPUTED, "") for token in parsed[1]]
    marks, firsts = parsed[5], parsed[6]
    known = _variables(command, captured, inherited)
    handed: "list[list[tuple[int, int]]]" = []
    for index in sorted(_shell_body_indices(tokens)):
        if tokens[index - 1] != "eval" or _is_operator(tokens[index]):
            handed.append([(index, 0)])
            continue
        end = next((at for at in range(index, len(tokens)) if _is_operator(tokens[at])), len(tokens))
        _spend(end - index)
        # eval joins its arguments and reads the result again, so quotes round one of them do not count.
        places = _arguments(parsed[1], index, end)[0]
        places = places[1:] if tokens[index] == "--" else places
        words = [parsed[1][place].translate(UNMARK_QUOTED) for place in places]
        if all(map(PLAIN_ARGUMENT_RE.fullmatch, words)) or (
            len(words) > 1 and ONLY_PRINTS_RE.fullmatch(" ".join(words))
        ):
            places = places[:1]  # already read where they stand, or only printed
        handed.append([(place, 0) for place in places or [index]])
    processes = []
    start = 0
    for end, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        strings = _arguments(parsed[1], start, end)[1]
        opens = token == "(" and end > start and PROCESS_OPENER_RE.fullmatch(tokens[end - 1])
        if (strings or opens) and _reaches_a_shell(tokens, start):
            handed += [[string] for string in strings]
            if opens:
                _spend((len(tokens) - end) // 16)
                depths = itertools.accumulate((word == "(") - (word == ")") for word in tokens[end:])
                processes.append((end + 1, next((end + at for at, depth in enumerate(depths) if not depth), len(tokens))))
        start = end + 1
    scripts: "list[str]" = []
    for places in handed:
        spellings: "dict[str, None]" = {}
        readings = _readings(parsed, [place for place, _offset in places], known, places[0][0])
        for chosen, decode in itertools.product(dict.fromkeys([(), *readings]), (False, True)):
            pieces = [_spelled(parsed, place, offset, decode, chosen) for place, offset in places]
            text = " ".join(text for text, _unknown in pieces)
            if UNREAD in text or any(_body_may_print_git(body) for _text, unknown in pieces for body in unknown):
                raise AmbiguousSubstitution
            if not _still_read(text, chosen, readings):
                continue
            spellings[text] = None
            numbers = (number for place, _offset in places for number in range(firsts[place], firsts[place + 1]))
            if any(not marks.get(number, ("", True))[1] for number in numbers):
                spellings[" ".join(text.split())] = None
        scripts += spellings
    for start, end in processes:
        _spend(end - start)
        readings = _readings(parsed, list(range(start, end)), known, start)
        for chosen in dict.fromkeys([(), *readings]):
            printed = [_written(parsed, [], start, end, decode, chosen) for decode in (False, True)]
            if any(text and UNREAD in text for text in printed) or (
                None in printed and _may_print_git(parsed, [], start, end)
            ):
                raise AmbiguousSubstitution
            scripts += dict.fromkeys(
                text for text in printed if text is not None and _still_read(text, chosen, readings)
            )
    found = dict.fromkeys(_piped_scripts(parsed, known) + _executed_words(parsed, known))
    return scripts + [script for script in found if script not in scripts]


def _handed_down(
    command: str, captured: bool, inherited: "tuple[tuple[str, tuple[str, ...]], ...]", text: str,
) -> "tuple[tuple[str, tuple[str, ...]], ...]":
    """The variables that text, a script or a body in command, may read, with every value each may have."""
    every = _variables(command, captured, inherited)[2] if "$" in text else {}
    _spend(4 * len(every))
    return tuple(every.items())


def collect_intents(
    command: str, depth: int = 0, captured: bool = False, scans: "list[int] | None" = None,
    redefined: bool = False, variables: "tuple[tuple[str, tuple[str, ...]], ...]" = (),
) -> set:
    """add/commit intents found in git-subcommand position, recursing into eval, sh -c, heredoc,
    and substitution bodies, and text those print for a shell to run (see `_shell_scripts`). Location
    facts ride along: ("cd", path, serial, reading) per directory change, ("at", changes) per
    directory an add, a commit, or a release tag may run in, as the changes that lead there from where
    this text starts (see `_join`), ("git", serial) per git invocation, and "unresolved-target" for a
    directory the hook cannot follow. "redefines-mover" reports a function or alias named like a builtin
    a `cd` needs, and "follows-links" a setting that may make a plain `cd` physical.
    "sets-cdpath" and "searched-cd" are a CDPATH that may lead elsewhere and a `cd` that would search it.
    `variables` are those the text around this one gave a value (see `_variables`).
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
    _normalized, marked, coarse, heredoc_bodies, substitutions, _marks, _firsts = _parsed(command, captured)
    _spend(2 * len(marked))
    tokens = [token.replace(COMPUTED, "") for token in marked]
    names_release = any(RELEASE_TAG_PREFIX in token for token in tokens)
    nested = set()
    for script in _shell_scripts(command, captured, variables):
        given = _handed_down(command, captured, variables, script)
        nested |= collect_intents(script, depth + 1, False, scans, redefined, given)
    for body, quoted in [(body, False) for body in heredoc_bodies] + substitutions:
        given = _handed_down(command, captured, variables, body)
        nested |= collect_intents(body, depth + 1, quoted, scans, redefined, given)
    places = {()} | {fact[1] for fact in nested if isinstance(fact, tuple) and fact[0] == "moved"}
    settled: "set[tuple[tuple[str, str], ...]]" = set()
    # Directories still relative to whichever place the text is in when they are used.
    floating = {fact[1] for fact in nested if isinstance(fact, tuple) and fact[0] == "at"}
    chained: "set[tuple[tuple[str, str], ...]] | None" = None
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
        if _follows_links(segment):
            intents.add("follows-links")
        if _sets_cdpath(marked_segment, command_word):
            intents.add("sets-cdpath")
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
                _spend(((len(segment) if found is None else found) - index) // 4)
                if found is None:
                    continue
                intents.add(("git", next(FACT_SERIAL)))
                subcommand = segment[found]
                tag_intent = None
                locate = subcommand in ("commit", "add")
                if subcommand == "commit" or subcommand in STAGING_SUBCOMMANDS:
                    intents.add(subcommand)
                elif subcommand == "tag":
                    _spend(len(segment) // 3)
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
                    chain = tuple((fact[1], "physical") for fact in location)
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
            if change != "unresolved-target" and not DIRECT_PATH_RE.match(change[1]):
                intents.add("searched-cd")
            if change == "unresolved-target":
                intents.add(change)
            elif not overflow:
                intents.add(change)
                landed = {_join(base, ((change[1], change[3]),)) for base in bases}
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
    index = _next(QUOTE_OR_PROCESS_RE, text, 0)
    while index < len(text):
        if text[index] not in "'\"":
            return True
        end = text.find(text[index], index + 1)
        index = _next(QUOTE_OR_PROCESS_RE, text, end + 1 or len(text))
    return False


def has_unsafe_commit_mode(
    command: str, depth: int = 0, captured: bool = False, scans: "list[int] | None" = None,
    variables: "tuple[tuple[str, tuple[str, ...]], ...]" = (),
) -> bool:
    scans = [MAX_SCANS] if scans is None else scans
    scans[0] -= 1
    if depth > MAX_NESTING or scans[0] < 0:
        return True
    normalized, marked, coarse, heredoc_bodies, substitutions, _marks, _firsts = _parsed(command, captured)
    if _has_process_substitution(normalized):
        return True
    _spend(2 * len(marked))
    tokens = [token.replace(COMPUTED, "") for token in marked]
    for script in _shell_scripts(command, captured, variables):
        given = _handed_down(command, captured, variables, script)
        if has_unsafe_commit_mode(script.replace(COMPUTED, ""), depth + 1, False, scans, given):
            return True
    for body, quoted in [(body, False) for body in heredoc_bodies] + substitutions:
        given = _handed_down(command, captured, variables, body)
        if has_unsafe_commit_mode(body, depth + 1, quoted, scans, given):
            return True
    start = 0
    for end, token in enumerate(tokens + [";"]):
        if not _is_operator(token):
            continue
        names_git = False
        for index in range(start, end):
            if names_git and tokens[index] == "commit":
                _spend((end - index) // 4)
                # A brace expansion ends the segment here, and one of its words may be `-a`.
                if _brace_expands(tokens, index, end, coarse) or unsafe_commit_args(tokens[index + 1:end]):
                    return True
            names_git = names_git or _basename(tokens[index]) == "git"
        start = end + 1
    return False


def _names_git(command: str) -> bool:
    """True when command holds the word `git` where bash could run it, however it is quoted.

    A quote or backslash may join the word or stand beside it, so the text is read both ways."""
    decoded = ANSI_C_RE.sub(lambda word: _ansi_c_text(word.group(1)), command)
    spellings = (
        spelling
        for text in dict.fromkeys((command, decoded, PARAMETER_RE.sub(" ", decoded)))
        for spelling in (
            normalize_shell_word_joins(text),
            re.sub(r"[\\'\"]", "", text),
            re.sub(r"\\.|['\"]", " ", text, flags=re.DOTALL),
        )
    )
    return any("git" in spelling and GIT_WORD_RE.search(spelling) for spelling in spellings)


def _run_directories(
    payload: dict, targets: "set[tuple[tuple[str, str], ...]]", follows_links: bool,
) -> "list[str] | None":
    """Every directory the command may run git in, or None when where the shell runs is unknown.

    `targets` are the changes made from where the shell starts: the payload's `cwd`, which an earlier call may
    have left outside the project root. Without one the hook's own directory stands in for it, but
    only when that is the root. An empty list is git run in the root itself.
    """
    if any(sum(len(change) + 1 for change, _reading in target) > MAX_PATH for target in targets):
        return None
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
        if targets == {()}:
            return []
    directories = {place for target in targets for place in _reached(start, target, follows_links)}
    if len(directories) > MAX_TARGETS or any("\n" in place for place in directories):
        return None
    return sorted(directories)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        command = payload["tool_input"]["command"]
        if not isinstance(command, str):
            raise TypeError
    except (KeyError, TypeError, ValueError):
        print("none")
        return 0

    STEPS[0] = 0
    # Python 3.11 and older spend a frame on each comprehension, so the default limit would end a nested
    # command there that newer versions read to MAX_STEPS.
    sys.setrecursionlimit(3000)
    holds_nul = "\0" in command
    command = LONE_SURROGATE_RE.sub(chr(0xFFFD), command.replace("\0", ""))
    try:
        # Shells drop a NUL, stop at it, or keep it, so text holding one is not read.
        if holds_nul:
            raise AmbiguousSubstitution
        intents = collect_intents(command)
        if "redefines-mover" in intents:
            intents = collect_intents(command, redefined=True)
        unsafe = "commit" in intents and has_unsafe_commit_mode(command)
    except (RecursionError, AmbiguousSubstitution):
        intents, unsafe = {"too-deep"}, True
    except TooLarge:
        print("too-large" if _names_git(command) else "none")
        return 0
    has_add = "add" in intents
    has_staging = bool(intents & STAGING_SUBCOMMANDS)
    has_commit = "commit" in intents
    release = intents & {"release-tag", "release-tag-elsewhere", "release-tag-inexact"}
    git_calls = sum(1 for fact in intents if isinstance(fact, tuple) and fact[0] == "git")
    changes = [fact[1] for fact in intents if isinstance(fact, tuple) and fact[0] == "cd"]
    targets = {fact[1] for fact in intents if isinstance(fact, tuple) and fact[0] == "at"}
    # Several directory changes resolve only when each is absolute: a skipped or failed relative cd
    # moves every later one, so `cd a || cd b` could run in a, b, or a/b, and is refused.
    unresolved = "unresolved-target" in intents or {"sets-cdpath", "searched-cd"} <= intents or (
        len(changes) > 1 and not all(os.path.isabs(path) for path in changes)
    )
    # A `cd` that is not the builtin may resolve its path either way.
    follows_links = bool(intents & {"follows-links", "redefines-mover"})
    directories = _run_directories(payload, targets, follows_links)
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
    elif "release-tag-inexact" in intents:
        print("release-inexact")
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
            directories = sorted(
                os.path.join("", *(change for change, _reading in target)) or "." for target in targets
            )
        print("\n".join(["release-tag" if release else "git" if has_commit else "add", *directories]))
    return 0


if __name__ == "__main__":
    # The host writes UTF-8 whatever the locale says, and a directory's name may hold any byte.
    sys.stdin.reconfigure(encoding="utf-8", errors="surrogateescape")
    sys.stdout.reconfigure(encoding="utf-8", errors="surrogateescape")
    raise SystemExit(main())
