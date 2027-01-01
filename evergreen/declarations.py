"""Lightweight declaration grammars shared by impact and till. Input is literal-masked."""

from collections.abc import Iterator
import re

Declaration = tuple[int, int, str, str]

###############
# File types and lexical patterns
###############

C_FAMILY = frozenset((".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".hxx", ".cs"))
FIXED_FORM = frozenset((".f", ".for", ".ftn", ".f77"))
FORTRAN = FIXED_FORM | {".f90", ".f95", ".f03", ".f08", ".f18"}
ELIXIR = frozenset((".ex", ".exs"))
SUFFIXES = C_FAMILY | FORTRAN | ELIXIR | {".rb"}

FORTRAN_LITERAL = re.compile(rb"""'[^'\n]*'|"[^"\n]*"|![^\n]*""")
FIXED_COMMENT = re.compile(rb"(?m)^[cC*][^\n]*")
HASH_LITERAL = re.compile(
    rb'"""(?s:.*?)"""|' + rb"'''(?s:.*?)'''"
    + rb"""|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|#[^\n]*"""
)
RUBY_COMMENT = re.compile(rb"(?ms)^=begin\b.*?^=end\b")
TYPE = re.compile(r"\b(class|struct|enum|interface|record|union)\s+(?:(?:class|struct)\s+)?(\w+)")
CALLABLE = re.compile(r"\b([A-Za-z_]\w*)\s*(?:<[^<>]*>\s*)?\(")
MACRO = re.compile(r"#\s*define\s+([A-Za-z_]\w*)")
ACCESS = re.compile(r"^(public|protected|private)\s*:(?!:)")
MODIFIERS = {"public", "private", "protected", "internal"}


###############
# Public declarations by language
###############


def brace_declarations(text: str, suffix: str) -> Iterator[Declaration]:
    """Track visibility across namespaces, types and opaque function bodies."""
    csharp = suffix == ".cs"
    # Scope, accessible from its parent, public by default, type name.
    stack = [("root", True, True, "")]
    visible = True
    typedefs = set()                             # depths opened by `typedef struct {` and its kind
    naming = False                               # the names after such a body are still to come
    pending = ""
    start = 1
    for line, raw in enumerate(text.splitlines(), 1):
        if raw.lstrip().startswith("#"):
            macro = MACRO.match(raw.lstrip())
            if macro and not csharp:
                yield line, 0, "const", macro[1]
            continue
        for part in re.findall(r"[^{};]+|[{};]", raw):
            if part == "}":
                pending = ""
                naming = len(stack) in typedefs
                typedefs.discard(len(stack))
                if len(stack) > 1:
                    stack.pop()
                visible = stack[-1][2]
                continue
            if part not in (";", "{"):
                if not stack[-1][1] or len(pending) > 4096:
                    continue
                if not pending:
                    start = line
                pending += " " + part.strip()
                pending = pending.strip()
                access = ACCESS.match(pending)
                if access and not csharp:
                    visible = access[1] == "public"
                    stack[-1] = (*stack[-1][:2], visible, stack[-1][3])
                    pending = pending[access.end():].strip()
                continue

            header, pending = pending, ""
            named, naming = naming and part == ";", False
            scope, reachable, _, owner = stack[-1]
            words = set(header.split())
            allowed = reachable and visible
            if csharp:
                allowed = reachable and ("public" in words or
                                         (scope == "interface" and not words & MODIFIERS))
            elif not owner and "static" in words:
                allowed = False
            child = ("body", False, False, "")
            header = re.sub(r"^template\s*<[^>]*>\s*", "", header)
            kind = TYPE.search(header.partition("(")[0])
            method = CALLABLE.search(header)
            if named:
                if allowed:
                    for name in re.findall(r"(?:^|,)[\s*]*([A-Za-z_]\w*)", header):
                        yield start, len(stack) - 1, "type", name
            elif header.startswith("namespace ") or header == "extern":
                child = ("namespace", reachable, True, "")
            elif kind and (part == "{" or not method):
                if allowed:
                    yield start, len(stack) - 1, kind[1], kind[2]
                child = (kind[1], allowed, kind[1] != "class", kind[2])
            elif allowed and method:
                prefix = header[:method.start()].strip()
                if (prefix or owner == method[1]) and "=" not in prefix and not prefix.endswith("::"):
                    yield start, len(stack) - 1, "method" if owner else "function", method[1]
            elif allowed and csharp and owner:
                name = re.search(r"\b(\w+)$", header.partition("=")[0].strip())
                if name:
                    yield start, len(stack) - 1, "const" if "const" in words else "field", name[1]
            elif allowed and header.startswith("typedef ") and part == ";":
                name = re.search(r"\b(\w+)$", header)
                if name:
                    yield start, len(stack) - 1, "type", name[1]
            if part == "{":
                stack.append(child)
                if header.startswith("typedef "):
                    typedefs.add(len(stack))
                visible = child[2]


PROCEDURE = re.compile(r"\b(function|subroutine)\s+([a-z]\w*)")
MODULE = re.compile(r"module\s+([a-z]\w*)$")
VISIBILITY = re.compile(r"(public|private)\b\s*(?:::)?\s*(.*)")


def fortran_declarations(text: str) -> Iterator[Declaration]:
    """Apply module access lists case-insensitively, retaining source spelling."""
    module = False
    default_public = True
    access = {}
    nesting = 0
    for line, raw in enumerate(text.splitlines(), 1):
        source = raw.strip()
        stmt = source.lower()
        if stmt.startswith("end"):
            if re.match(r"end\s*module\b", stmt) or (stmt == "end" and not nesting):
                module = False
                default_public = True
                access.clear()
            elif stmt == "end" or re.match(r"end\s*(function|subroutine|interface|program)\b", stmt):
                nesting = max(0, nesting - 1)
            continue
        if re.match(r"(?:abstract\s+)?(?:interface|program)\b", stmt):
            nesting += 1
            continue
        declaration = MODULE.fullmatch(stmt)
        if declaration and declaration[1] != "procedure":
            module = True
            yield line, 0, "module", source[declaration.start(1):]
            continue
        visibility = VISIBILITY.fullmatch(stmt)
        if module and not nesting and visibility:
            public = visibility[1] == "public"
            if visibility[2]:
                for name in visibility[2].split(","):
                    access[name.strip()] = public
            else:
                default_public = public
        proc = PROCEDURE.search(stmt)
        if proc:
            if not nesting and access.get(proc[2], default_public):
                yield line, int(module), proc[1], source[proc.start(2):proc.end(2)]
            nesting += 1


def script_declarations(text: str, ruby: bool) -> Iterator[Declaration]:
    public = True
    scopes = []
    for line, raw in enumerate(text.splitlines(), 1):
        stmt = raw.strip()
        if ruby:
            if stmt in ("private", "protected", "public"):
                public = stmt == "public"
            if stmt == "end" and scopes:
                public = scopes.pop()
            container = re.match(r"(class|module)\s+([\w:]+)", stmt)
            method = re.match(r"(?:(public|private|protected)\s+)?def\s+(self\.)?(\w+[!?=]?)", stmt)
            if container:
                yield line, len(scopes), container[1], container[2].split("::")[-1]
                scopes.append(public)
                public = True
            elif method:
                if method[1] == "public" or (not method[1] and (public or method[2])):
                    yield line, len(scopes), "method", method[3]
                if not re.search(r";\s*end\b|(?:\)|\w)\s+=\s+", stmt):
                    scopes.append(public)
            elif re.match(r"(if|unless|case|begin|while|until|for)\b", stmt) or re.search(r"\bdo$", stmt):
                scopes.append(public)
        else:
            match = re.match(r"(defmodule|defprotocol|defmacro|defdelegate|def)\s+([\w.]+[!?]?)", stmt)
            if match:
                container = match[1] in ("defmodule", "defprotocol")
                yield line, 0 if container else 1, "module" if container else "function", match[2]


def scan(payload: bytes, suffix: str) -> Iterator[Declaration]:
    text = payload.decode("ascii", "replace")
    if suffix in C_FAMILY:
        yield from brace_declarations(text, suffix)
    elif suffix in FORTRAN:
        yield from fortran_declarations(text)
    else:
        yield from script_declarations(text, suffix == ".rb")
