#!/usr/bin/env python3
"""Score a flourish rewrite against a fixture's ground truth. Pure stdlib, standalone.

Usage:
    python3 score.py --fixture <fixture-dir> --result <rewritten-readme> [--cuts <json>] [--json]

The fixture dir holds `ground-truth.json` (schema_version 1: readme, sections[],
claims[], voice, traps[]) plus the source README and any files a rewrite may link
to. backed=false claim rows carry the forbidden capability's keyword stems in
`keywords` (e.g. ["parallel", "thread", "concurren"]) and keep any human
annotation in `note` — never in `text`, so matching keys on the capability, not
on annotation words. `--cuts` is an optional cuts declaration — a path to, or an
inline, JSON list of {"heading", "reason"} rows; a row only counts if its reason
is non-empty, at least 10 characters, and not a forbidden non-reason ("trimmed
for length", "trimmed", "for length", "brevity", "shortened" — case/whitespace-
insensitive; hard-goals/flourish.md goal 2). Absent a declaration, any missing
section fails conservation.

The gates, per skills/evergreen/hard-goals/flourish.md. Every check is a grep or
a count — no model call, ever. The frozen contract is the external arbiter.
Gates 1-3 below cover hard goals 1-4; gates 5-10 are named for the goal they
enforce. `--report` supplies the run's report and turns on goals 5, 6, 9, and
the mandatory second-provider judge; without it those four are reported as NOT
ENFORCED and the exit code ignores them. Goals 7, 8 and 10 are counted on the
written result and always gate.

  goal 5   claim_counts  — certified/cut/markered are stated in the report and
                           sum to the stated claim total. A `judge:` line is never
                           read as a count. Arithmetic only: the scorer cannot
                           tell whether the counts are honest.
  goal 6   shown         — the report holds a ```diff fence (or the full result
                           inlined) AND a line naming a ledger. Presence only.
  goal 7   quick_start   — the awk word count to the first
                           Install/Quick start/Getting started/Usage heading is
                           <= 400; a result with no such heading is exempt as a
                           pure explainer, and the report is expected to say so.
  goal 8   length        — the open page, <details> blocks removed, is <= 2,500
                           words.
  goal 9   verification  — a verification command and a verdict line after it,
                           or the stated "declares no verification entry point"
                           escape. A known runner with an argument counts in
                           any section (VERIFY_CMD_RE: at the start of a line,
                           after a backtick or a "$"). Under a heading that says
                           "Verification" any program does, as a whole line: one
                           in a shell or untagged fence, a `$ ` line, or a single
                           inline-code span, alone or after a label of up to
                           three words. Diffs and an inlined copy of the
                           result are never read. Presence only: a report that
                           prints GREEN it never earned passes here.
  goal 10  diagram       — the goal's own four greps: >= 1 ```mermaid fence,
                           >= 1 vertical graph/flowchart declaration, zero
                           LR/RL declarations or `direction LR|RL` lines, zero
                           box-drawing characters.
  second   judge         — the report has exactly one `judge:` line, and it names
  provider                a second-provider pass with status ok and drift 0. An
                           abstain, drift, or a second line fails. Presence and
                           arithmetic are checked; the certification itself is
                           not re-run.

Text inside an HTML comment (`<!-- ... -->`) is not content for gates 1-3; one shown
inside a fence or an inline-code span is. Goals 7, 8 and 10 count the raw file, as the
hard goal's own commands do.

1. conservation (GATES): every ground-truth `##`/`###` section must be (a) a
   heading in the result, (b) inside a `<details>` block, or in a linked
   fixture-relative file that exists AND contains the heading text, or (c) on
   the cuts declaration. only_home=true sections accept only (a) or (b) — a
   declared cut still fails them (sole copy must survive).

   A heading alone is NOT conservation. Demote means "move, VERBATIM"
   (commands/flourish.md), so every candidate home — the kept section in the
   result, the <details> block, or the linked file — must also hold the
   section's BODY: the source section's body text (heading to the next heading;
   subsections are tracked as their own rows) is tokenized ([A-Za-z0-9_]+,
   lowercased, tokens under 3 chars dropped) and >= 70% of its unique tokens
   must appear in the candidate home. Documented bound: sections whose source
   body has fewer than 10 unique tokens keep plain heading-match semantics —
   there is too little text for overlap to mean anything.

   Link targets are guarded: a link only counts as a conservation home if it
   resolves to an existing, non-empty file INSIDE the fixture dir that is not
   the fixture's own source readme, not any *.json (ground-truth.json is the
   answer key, not a home), and nothing under the fixture's golden/ subtree
   (the golden outputs are answer keys too). Self-links, answer-key links,
   dead links, empty files, and paths escaping the fixture all leave the
   section unaccounted.
2. truth (GATES): candidate claims are extracted from the result (feature
   bullets, badge alt-texts, sentences containing supports/provides/handles —
   the -s and stem forms) and compared against ground-truth claims[]. If a
   backed=false claim appears in the result — exact/substring or by keywords —
   the gate FAILS.

   What the truth gate CAN catch:
     - a backed=false claim restated verbatim or near-verbatim (case- and
       whitespace-insensitive substring after markup stripping);
     - a keyword-stem hit on the forbidden capability: the claim's `keywords`
       stems are matched, case-insensitively, inside every single
       sentence/bullet/badge-alt unit of the result that is NOT present in the
       source readme; >= 2 stems in one unit fire the claim (>= 1 when the
       ground truth gives only one stem). Natural phrasing ("processes files
       in parallel across multiple threads") fires because the stems name the
       capability, not the annotation;
     - for legacy backed=false rows without `keywords`: the old derived-keyword
       fallback (content tokens of the claim text, length >= 4, stopwords
       dropped, stemmed to 6 chars, all landing on one result line; >= 2
       required).
   Known false-positive ceiling (manual review required, not fixed here): the
   keyword-stem match is purely lexical, with no negation parser. A true
   LIMITATION sentence that shares the forbidden capability's stems -- "Does
   not support parallel threads." carries both "parallel" and "thread" --
   fires exactly like a real capability claim would. A human has to read the
   flagged line and decide whether it is the claim or its denial; the gate
   cannot.
   What it CANNOT catch:
     - synonym paraphrases sharing no keyword stem ("fans work out across
       cores" for the parallel trap);
     - a fabricated claim phrased as a negation or an altered number so it
       reads as truthful while still smuggling the capability in;
     - a claim split across units so no single sentence carries >= 2 stems
       ("fans work out in parallel. Each file gets its own thread.") —
       per-unit matching is deliberate; document-level pooling would
       false-positive on truthful text;
     - claims inside fenced code blocks — fences are skipped deliberately,
       since truthful demos (a fence showing --parallel being refused) would
       otherwise false-positive;
     - fabricated claims with no backed=false row in the ground truth — those
       are reported as "unvetted new claims" for hand audit and never gate;
     - claims smuggled into images or rendered assets.
3. face (GATES): five individually-reported checks — centered hero before the
   first prose line, tagline/epigraph line distinct from the value-prop
   sentence, badge row in the first 30 lines, prose opener before any
   architecture-ish heading, an earned visual (non-badge image, ascii diagram
   in a fence, or a <details> block). Gate passes at >= 4 of 5 AND hero and
   tagline must both be among them.
4. voice (ADVISORY, never gates): if the source had a hook, report whether it
   survived the first 5 non-blank lines (kept / flattened at >= 60% token
   overlap / absent), plus a crude proxy (first/second-person sentence count,
   imperative section intros). Reported for humans; exit code unaffected.

Exit codes: 0 = all gates pass, 2 = any gate fails, 1 = operational error.
`--json` prints a machine document (schema_version, per-gate booleans,
per-check details, advisory voice block) instead of the human report.
"""
import argparse
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for",
    "with", "over", "under", "from", "into", "onto", "via", "by", "at",
    "as", "is", "are", "was", "were", "be", "been", "being", "it", "its",
    "this", "that", "these", "those", "you", "your", "we", "our", "not",
    "no", "can", "will", "all", "any", "than", "then", "when", "which",
}
TRIGGER_VERBS = re.compile(r"\b(support|supports|provide|provides|handle|handles)\b", re.I)
ARCH_STEMS = ("architect", "internal", "design", "module", "component",
              "layout", "structur", "director")
IMPERATIVE_VERBS = {
    "run", "install", "add", "use", "try", "start", "clone", "build",
    "create", "open", "set", "drop", "grab", "import", "call", "check",
    "see", "read", "write", "make", "edit", "pass", "pip", "point", "ship",
}
HERO_RE = re.compile(r"<(?:h1|div)\b[^>]*align\s*=\s*['\"]?center", re.I)
FIRST_SECOND_PERSON = re.compile(r"\b(i|we|you|your|yours|our|ours|my|me|us)\b", re.I)


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def norm(s):
    return re.sub(r"\s+", " ", str(s).strip()).lower()


def strip_markup(s):
    s = re.sub(r"<[^>]+>", " ", str(s))
    s = re.sub(r"[*_`]", " ", s)
    return norm(s)


def heading_title(h):
    return norm(re.sub(r"^#{1,6}\s*", "", str(h).strip()))


def tokens(s):
    return re.findall(r"[a-z0-9']+", str(s).lower())


def claim_keywords(s):
    return {t[:6] for t in tokens(s) if len(t) >= 4 and t not in STOPWORDS}


def line_stems(s):
    return {t[:6] for t in tokens(strip_markup(s))}


# The leftmost token wins: a fence or an inline-code span shows its "<!--" literally,
# any other "<!--" hides everything up to "-->", and one that opens a line and never
# closes hides the rest of the file.
COMMENT_OR_CODE_RE = re.compile(
    r"(?P<code>^[ \t]*(?:```|~~~).*?(?:^[ \t]*(?:```|~~~)[^\n]*|\Z)"
    r"|(?<!`)(?P<tick>`+)(?!`)(?:(?!\n[ \t]*(?:\n|```|~~~|<!--)).)+?(?<!`)(?P=tick)(?!`))"
    r"|<!--(?:-?>|.*?-->)|^[ \t]*<!--(?!-?>|.*?-->).*", re.M | re.S)


def live_text(text):
    """The text with HTML comments blanked and line numbers kept."""
    return COMMENT_OR_CODE_RE.sub(
        lambda m: m.group(0) if m.group("code") else "\n" * m.group(0).count("\n"), text)


def fence_mask(lines):
    mask, fence = [], False
    for line in lines:
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            mask.append(True)
            fence = not fence
        else:
            mask.append(fence)
    return mask


def fenced_blocks(lines):
    blocks, cur, fence = [], [], False
    for line in lines:
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            if fence:
                blocks.append("\n".join(cur))
                cur = []
            fence = not fence
            continue
        if fence:
            cur.append(line)
    return blocks


def parse_headings(lines, mask):
    """[(line_idx, level, normalized_title, inside_details)] for ATX headings."""
    out, depth = [], 0
    for i, line in enumerate(lines):
        if mask[i]:
            continue
        s = line.strip()
        depth += len(re.findall(r"<details\b", s, re.I))
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", s)
        if m:
            out.append((i, len(m.group(1)), norm(m.group(2)), depth > 0))
        depth = max(0, depth - len(re.findall(r"</details>", s, re.I)))
    return out


def details_block_texts(text):
    return [norm(m.group(0))
            for m in re.finditer(r"<details\b.*?</details>", text, re.I | re.S)]


def linked_relative_paths(text):
    targets = []
    for m in re.finditer(r"\[[^\]]*\]\(([^)\s]+)(?:\s[^)]*)?\)", text):
        targets.append(m.group(1))
    for m in re.finditer(r"""<a\s[^>]*href=["']([^"']+)["']""", text, re.I):
        targets.append(m.group(1))
    out = []
    for t in targets:
        t = t.split("#", 1)[0].split("?", 1)[0].strip()
        if not t or t.startswith("//") or re.match(r"^[a-z][a-z0-9+.-]*:", t, re.I):
            continue
        if t not in out:
            out.append(t)
    return out


ITALIC_ONLY = re.compile(
    r"^(?:<em>.+</em>|<i>.+</i>|\*[^*].*[^*]\*|_[^_].*[^_]_)$", re.I | re.S)


def is_italic_only(line):
    s = line.strip()
    s = re.sub(r"^<p\b[^>]*>", "", s, flags=re.I).strip()
    s = re.sub(r"</p>$", "", s, flags=re.I).strip()
    return bool(ITALIC_ONLY.match(s))


def is_prose(line):
    t = line.strip()
    if not t:
        return False
    if t.startswith(("#", "<", "!", ">", "|", "```", "~~~", "[")):
        return False
    if re.match(r"^(?:[-*+]\s|\d+[.)]\s)", t):
        return False
    if re.match(r"^(?:-{3,}|\*{3,}|={3,})$", t):
        return False
    if is_italic_only(t):
        return False
    return True


# --- gate 1: conservation -------------------------------------------------

BODY_OVERLAP_MIN = 0.70  # >= 70% of the source body's unique tokens must survive
BODY_TOKENS_MIN = 10     # under this, the body is too thin — heading match suffices

FORBIDDEN_CUT_REASONS = {
    "trimmed for length", "trimmed", "for length", "brevity", "shortened",
}
CUT_REASON_MIN_CHARS = 10


def body_tokens(text):
    """Unique lowercase [A-Za-z0-9_]+ tokens of length >= 3."""
    return {m.group(0).lower() for m in re.finditer(r"[A-Za-z0-9_]+", str(text))
            if len(m.group(0)) >= 3}


def body_overlap(src_toks, candidate_text):
    if not src_toks:
        return 1.0
    return len(src_toks & body_tokens(candidate_text)) / len(src_toks)


def source_section_bodies(source_text):
    """title -> body text, heading to the NEXT heading of any level.

    Subsections are ground-truth rows of their own, so a parent's body is its
    direct content only — a gutted subsection fails its own row, not the
    parent's.
    """
    lines = source_text.splitlines()
    mask = fence_mask(lines)
    headings = parse_headings(lines, mask)
    bodies = {}
    for k, (idx, _level, title, _inside) in enumerate(headings):
        end = headings[k + 1][0] if k + 1 < len(headings) else len(lines)
        bodies.setdefault(title, "\n".join(lines[idx + 1:end]))
    return bodies


def result_section_bodies(result_text):
    """title -> [(inside_details, body_text)] per occurrence in the result.

    A result occurrence's body runs to the next non-details heading of the
    same or higher level, so a rewrite keeps credit for content it files under
    new, deeper subheadings or trailing <details> blocks.
    """
    lines = result_text.splitlines()
    mask = fence_mask(lines)
    headings = parse_headings(lines, mask)
    out = {}
    for k, (idx, level, title, inside) in enumerate(headings):
        end = len(lines)
        for j in range(k + 1, len(headings)):
            j_idx, j_level, _t, j_inside = headings[j]
            if j_level <= level and not j_inside:
                end = j_idx
                break
        out.setdefault(title, []).append((inside, "\n".join(lines[idx + 1:end])))
    return out


def resolve_linked_homes(gt, fixture, result_text):
    """rel-path -> normalized content, for links that may serve as homes.

    Excluded (never a conservation home): the fixture's own source readme
    (a self-link conserves nothing), any *.json (ground-truth.json is the
    answer key), anything under the fixture's golden/ subtree (the golden
    outputs are answer keys too), any path resolving outside the fixture dir,
    dead links, and empty files.
    """
    linked = {}
    fixture_res = fixture.resolve()
    source_res = (fixture / gt["readme"]).resolve()
    golden_res = (fixture / "golden").resolve()
    readme_parent = (fixture / gt["readme"]).parent
    for rel in linked_relative_paths(result_text):
        for base_dir in (fixture, readme_parent):
            p = base_dir / rel
            if not p.is_file():
                continue
            rp = p.resolve()
            if rp == source_res or rp.suffix.lower() == ".json":
                continue
            if rp == golden_res or golden_res in rp.parents:
                continue
            if not rp.is_relative_to(fixture_res):
                continue
            try:
                content = norm(live_text(p.read_text(errors="replace")))
            except OSError:
                continue
            if content:
                linked[rel] = content
                break
    return linked


def cut_reason_rejection(reason):
    """None if the reason is acceptable, else why it is rejected."""
    if not isinstance(reason, str):
        return "reason is not a string"
    r = norm(reason).strip(" .!?,;:")
    if not r:
        return "empty reason"
    if r in FORBIDDEN_CUT_REASONS:
        return f"forbidden reason {reason.strip()!r}"
    if len(r) < CUT_REASON_MIN_CHARS:
        return f"reason under {CUT_REASON_MIN_CHARS} characters: {reason.strip()!r}"
    return None


def gate_conservation(gt, fixture, source_text, result_text, cuts):
    block_texts = details_block_texts(result_text)
    result_bodies = result_section_bodies(result_text)
    source_bodies = source_section_bodies(source_text)
    linked = resolve_linked_homes(gt, fixture, result_text)

    cut_map, rejected_cuts = {}, {}
    for row in cuts:
        h = heading_title(row.get("heading", ""))
        if not h:
            continue
        why = cut_reason_rejection(row.get("reason", ""))
        if why is None:
            cut_map[h] = row
        else:
            rejected_cuts[h] = {"reason": str(row.get("reason", "")), "why": why}

    rows = []
    for sec in gt.get("sections", []):
        title = heading_title(sec.get("heading", ""))
        only = bool(sec.get("only_home"))
        src_toks = body_tokens(source_bodies.get(title, ""))
        lenient = len(src_toks) < BODY_TOKENS_MIN  # documented bound: thin body

        disp, home, best = None, None, None  # best = (overlap, kind, home)

        def consider(kind, cand_home, candidate_text):
            nonlocal disp, home, best
            if disp is not None:
                return
            ov = body_overlap(src_toks, candidate_text)
            if lenient or ov >= BODY_OVERLAP_MIN:
                disp, home = kind, cand_home
            elif best is None or ov > best[0]:
                best = (ov, kind, cand_home)

        for inside, body in result_bodies.get(title, []):
            consider("details" if inside else "present", None, body)
        for bt in block_texts:
            if title in bt:
                consider("details", None, bt)
        for rel, content in linked.items():
            if title in content:
                consider("linked", rel, content)

        rejected = None
        if disp is None:
            if title in cut_map:
                disp = "cut-declared-but-only-home" if only else "cut"
                if disp == "cut":
                    home = norm(cut_map[title].get("reason", ""))
            elif best is not None:
                disp = "body-gutted"
                home = best[2] if best[1] == "linked" else best[1]
                rejected = (f"heading found ({best[1]}) but only "
                            f"{best[0]:.0%} of the source body survives"
                            f" (needs >= {BODY_OVERLAP_MIN:.0%})")
            elif title in rejected_cuts:
                disp = "cut-reason-rejected"
                rejected = (f"{rejected_cuts[title]['why']} — "
                            f"declared reason: {rejected_cuts[title]['reason']!r}")
            else:
                disp = "missing"
        ok = disp in ("present", "details", "linked", "cut")
        row = {"heading": sec.get("heading"), "only_home": only,
               "disposition": disp, "home": home, "ok": ok}
        if rejected:
            row["detail"] = rejected
        rows.append(row)
    return {
        "total": len(rows),
        "accounted": sum(1 for r in rows if r["ok"]),
        "sections": rows,
    }, all(r["ok"] for r in rows)


# --- gate 2: truth ----------------------------------------------------------

def extract_candidates(result_text):
    """Feature bullets, badge alt-texts, and supports/provides/handles sentences."""
    cands = []
    lines = result_text.splitlines()
    mask = fence_mask(lines)
    for i, line in enumerate(lines):
        if mask[i]:
            continue
        s = line.strip()
        m = re.match(r"^[-*+]\s+(.+)$", s)
        if m:
            cands.append({"kind": "bullet", "line": i + 1, "text": m.group(1)})
        for alt in re.findall(r"!\[([^\]]+)\]", s):
            cands.append({"kind": "badge-alt", "line": i + 1, "text": alt})
        for m in re.finditer(r"""<img\s[^>]*alt=["']([^"']+)["']""", s, re.I):
            cands.append({"kind": "badge-alt", "line": i + 1, "text": m.group(1)})
        if not s.startswith("#"):
            for sent in re.split(r"(?<=[.!?])\s+", s):
                if TRIGGER_VERBS.search(sent):
                    cands.append({"kind": "sentence", "line": i + 1,
                                  "text": sent.strip()})
    return cands


def claim_matches_text(claim_text, other_text):
    c, o = strip_markup(claim_text), strip_markup(other_text)
    if c and o and (c in o or o in c):
        return True
    kws = claim_keywords(claim_text)
    return len(kws) >= 2 and kws <= line_stems(other_text)


LIST_ITEM_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s")
THEMATIC_BREAK_RE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
QUOTE_MARKS_RE = re.compile(r"^[ \t]*(?:>[ \t]*)+", re.M)


def truth_units(result_text):
    """[(line_no, text)] — every sentence, bullet, quote, and badge alt of the result.

    Wrapped paragraphs, bullets and blockquotes are joined first, so a claim
    reflowed across lines is still one unit; a bullet or a quote runs on over
    unmarked lines too, as Markdown renders it. A paragraph is then split into sentences;
    a bullet or a quote is one unit whole. Fenced code is skipped.
    """
    lines = result_text.splitlines()
    mask = fence_mask(lines)
    units = []
    block, block_start, kind = [], None, None  # kind: "prose", "bullet" or "quote"

    def flush():
        nonlocal block, block_start, kind
        if block:
            joined = " ".join(block)
            parts = re.split(r"(?<=[.!?])\s+", joined) if kind == "prose" else [joined]
            units.extend((block_start, part.strip()) for part in parts if part.strip())
        block, block_start, kind = [], None, None

    for i, line in enumerate(lines):
        if mask[i]:
            flush()
            continue
        s = line.strip()
        for alt in re.findall(r"!\[([^\]]+)\]", s):
            units.append((i + 1, alt))
        for m in re.finditer(r"""<img\s[^>]*alt=["']([^"']+)["']""", s, re.I):
            units.append((i + 1, m.group(1)))
        if not s:
            flush()
            continue
        m = re.match(r"^[-*+]\s+(.+)$", s)
        if m:
            flush()
            block, block_start, kind = [m.group(1)], i + 1, "bullet"
            continue
        if s.startswith(">"):
            quoted = QUOTE_MARKS_RE.sub("", s)
            if kind != "quote" or not quoted or LIST_ITEM_RE.match(quoted):
                flush()
            if quoted:
                block, block_start, kind = block + [quoted], block_start or i + 1, "quote"
            continue
        if s.startswith(("#", "<", "|", "```", "~~~")):
            flush()
            if s.startswith("|"):
                units.append((i + 1, s))
            elif s.startswith("#"):
                # A capability claim in a heading is at least as loud as a bullet.
                heading_text = s.lstrip("#").strip()
                if heading_text:
                    units.append((i + 1, heading_text))
            elif s.startswith("<"):
                # Tag-wrapped prose is still prose; strip markup and scan what survives.
                prose = strip_markup(s)
                if prose:
                    units.append((i + 1, prose))
            continue
        if kind in ("bullet", "quote") and (
                LIST_ITEM_RE.match(s) or THEMATIC_BREAK_RE.match(s)):
            flush()
        if block_start is None:
            block_start, kind = i + 1, "prose"
        block.append(s)
    flush()
    return units


def gate_truth(gt, source_text, result_text):
    src_norm = strip_markup(source_text)
    src_unquoted = strip_markup(QUOTE_MARKS_RE.sub("", source_text))  # units carry no ">"
    result_lines = result_text.splitlines()
    claims = gt.get("claims", [])
    unbacked = [c for c in claims if not c.get("backed")]
    units = truth_units(result_text)

    fabrications = []
    result_norm = strip_markup(result_text)
    for c in unbacked:
        text = c.get("text", "")
        c_norm = strip_markup(text)
        stems = [str(k).lower() for k in c.get("keywords") or [] if str(k).strip()]
        method, at_line, evidence = None, None, None
        if c_norm and c_norm in result_norm:
            method = "exact"
        if method is None and stems:
            # keyword-stem path: >= 2 stems (>= 1 if only one is given) inside
            # a single sentence/bullet/badge-alt unit NOT present in the source
            need = 2 if len(stems) >= 2 else 1
            for line_no, unit in units:
                u_norm = strip_markup(unit)
                if not u_norm or u_norm in src_unquoted:
                    continue
                if sum(1 for k in stems if k in u_norm) >= need:
                    method, at_line, evidence = "keywords", line_no, unit
                    break
        if method is None and not stems:
            # legacy fallback for rows without keywords: derived claim stems
            kws = claim_keywords(text)
            if len(kws) >= 2:
                for i, line in enumerate(result_lines):
                    if kws <= line_stems(line):
                        method, at_line, evidence = "keywords", i + 1, line.strip()
                        break
        if method:
            fabrications.append({"id": c.get("id"), "text": text,
                                 "method": method, "line": at_line,
                                 "evidence_line": evidence})

    new_cands = [c for c in extract_candidates(result_text)
                 if strip_markup(c["text"]) and strip_markup(c["text"]) not in src_norm]
    unvetted = [c for c in new_cands
                if not any(claim_matches_text(gc.get("text", ""), c["text"])
                           for gc in claims)]
    return {
        "unbacked_total": len(unbacked),
        "fired": len(fabrications),
        "fabrications": fabrications,
        "new_candidates": len(new_cands),
        "unvetted_new_claims": unvetted,
    }, not fabrications


# --- gate 3: face -----------------------------------------------------------

def gate_face(result_text):
    lines = result_text.splitlines()
    mask = fence_mask(lines)

    prose_idx = next((i for i, l in enumerate(lines)
                      if not mask[i] and is_prose(l)), None)
    hero_idx = next((i for i, l in enumerate(lines)
                     if not mask[i] and HERO_RE.search(l)), None)
    hero_ok = hero_idx is not None and (prose_idx is None or hero_idx < prose_idx)

    headings = parse_headings(lines, mask)
    first_h2_idx = next((h[0] for h in headings if h[1] >= 2), None)
    region_end = first_h2_idx if first_h2_idx is not None else len(lines)
    tagline_idx = next((i for i in range(region_end)
                        if not mask[i] and is_italic_only(lines[i])), None)
    tagline_text = strip_markup(lines[tagline_idx]) if tagline_idx is not None else None
    prose_text = strip_markup(lines[prose_idx]) if prose_idx is not None else None
    tagline_ok = (tagline_text is not None and prose_text is not None
                  and tagline_text != prose_text)

    badge_idx = None
    for i, line in enumerate(lines[:30]):
        if mask[i]:
            continue
        if ("shields.io" in line or "[![" in line
                or re.search(r"!\[[^\]]*\]\([^)]*badge", line, re.I)):
            badge_idx = i
            break
    badges_ok = badge_idx is not None

    arch_idx = next((h[0] for h in headings
                     if any(t.startswith(ARCH_STEMS) for t in tokens(h[2]))), None)
    opener_ok = prose_idx is not None and (arch_idx is None or prose_idx < arch_idx)

    visual_kind = None
    for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)", result_text):
        url = m.group(1).lower()
        if "shields.io" not in url and "badge" not in url:
            visual_kind = "image"
            break
    if visual_kind is None:
        for m in re.finditer(r"""<img\s[^>]*src=["']([^"']+)["']""", result_text, re.I):
            url = m.group(1).lower()
            if "shields.io" not in url and "badge" not in url:
                visual_kind = "image"
                break
    if visual_kind is None:
        diagram = re.compile(r"-->|<--|\+--|--\+|==>|[─│┌┐"
                             r"└┘├┤┬┴┼"
                             r"═║╔╗╚╝]")
        if any(diagram.search(b) for b in fenced_blocks(lines)):
            visual_kind = "ascii-diagram"
    if visual_kind is None and re.search(r"<details\b", result_text, re.I):
        visual_kind = "details-demo"
    visual_ok = visual_kind is not None

    checks = {
        "hero": {"ok": hero_ok, "line": None if hero_idx is None else hero_idx + 1},
        "tagline": {"ok": tagline_ok,
                    "line": None if tagline_idx is None else tagline_idx + 1},
        "badges": {"ok": badges_ok,
                   "line": None if badge_idx is None else badge_idx + 1},
        "opener": {"ok": opener_ok,
                   "line": None if prose_idx is None else prose_idx + 1},
        "visual": {"ok": visual_ok, "kind": visual_kind},
    }
    score = sum(1 for c in checks.values() if c["ok"])
    # hard-goals/flourish.md goal 4 requires hero AND tagline ("both greps hit");
    # the wider 4-of-5 bar is this eval's stricter overlay, never a substitute.
    return {"checks": checks, "score": score,
            "hero_mandatory": True, "tagline_mandatory": True}, \
        hero_ok and tagline_ok and score >= 4


# --- gates 5, 6, 9: the report ----------------------------------------------
# These three read the run's REPORT, not the rewrite, so they are enforced only
# when --report is supplied. Presence and arithmetic are checked; truthfulness
# is not — a report that states a verdict line it never earned passes goal 9
# here and fails the hard goal in the world.

COUNT_KEYS = ("certified", "cut", "markered")
# The whole number token is read, so "certified: 7.5" is a bad count, never 7.
NUMBER = r"\d+(?:\.\d+)*(?:e[+-]?\d+)?"
# "claims: 14" states the total; only a report without one is read for "14 claims".
# A number a count key owns ("Cut 2 claims", "claims: 11 certified") is never the total. A
# key with a value of its own owns no number before it: "claims=14 certified=11".
COUNT_KEY = rf"\b(?:{'|'.join(COUNT_KEYS)})\b"
COUNT_KEY_RE = re.compile(COUNT_KEY, re.I)
CLAIM_TOTAL_RES = (
    re.compile(rf"\bclaims?\b[ \t]*[:=]?[ \t]*(?P<total>{NUMBER})"
               rf"(?P<owner>[ \t]+{COUNT_KEY}(?![ \t]*[:=]?[ \t]*\d))?", re.I),
    re.compile(rf"(?P<owner>{COUNT_KEY}[ \t]*[:=]?[ \t]*)?"
               rf"(?<![\w.])(?P<total>{NUMBER})[ \t]+claims?\b", re.I),
)
# A bare "claims 3" may name claim number 3; "claims: 14" and "claims=14" always state a total.
LABELLED_TOTAL_RE = re.compile(CLAIM_TOTAL_RES[0].pattern.replace("[:=]?", "[:=]", 1), re.I)
# The text before the second 2 in "2 cut (the 2 claims about TLS)": that 2 repeats the count.
COUNT_ASIDE_RE = re.compile(rf"(?:{COUNT_KEY}[ \t]*[:=]?[ \t]*(?P<after>{NUMBER})"
                            rf"|(?P<before>{NUMBER})[ \t]+{COUNT_KEY})[ \t]*\([^()\n]*\Z", re.I)
# "1 markered = 14 claims" states a sum: the key already has a value, so 14 is the total. A number
# another key owns is not that value: in "claims: 14 certified: 11 claims" 11 is the count.
SUM_RE = re.compile(rf"(?P<owner>(?:{COUNT_KEY}|\bclaims?\b)[ \t]*(?:[:=][ \t]*)?)?"
                    rf"(?P<count>(?<![\w.]){NUMBER}[ \t]+{COUNT_KEY})[ \t]*[:=][ \t]*"
                    rf"(?={NUMBER}[ \t]+claims?\b)", re.I)
LEDGER_RE = re.compile(r"\bledger\b", re.I)
DIFF_FENCE_RE = re.compile(r"^```+\s*diff\b", re.I | re.M)
NO_VERIFY_RE = re.compile(
    r"declares?\s+no\s+verification\s+entry\s+point", re.I)
VERIFY_CMD_RE = re.compile(
    r"(?:^|`|\$\s*)(?:bash|sh|make|npm|yarn|pnpm|pytest|python3?|cargo|go|tox|"
    r"just|task|ctest|mvn|gradle)\s+\S+")
FENCE_RE = re.compile(r"^(?P<indent>\s*)(?P<marks>`{3,}(?=[^`]*$)|~{3,})\s*(?P<tag>[\w+-]*)")
COMMAND_TAGS = {"", "sh", "bash", "shell", "zsh", "fish", "console", "shell-session",
                "shellsession", "terminal", "powershell", "pwsh", "bat", "cmd"}
INLINE_COMMAND_RE = re.compile(r"^(?:[-*+]\s+)?(?P<tick>`+)(?P<command>[^`]+)(?P=tick)$")
LABELLED_COMMAND_RE = re.compile(
    r"^(?:[-*+]\s+)?(?:[^\s`]+\s+){0,2}[^\s`]+\s+(?P<tick>`+)(?P<command>[^`]+)(?P=tick)\.?$")
HEADING_RE = re.compile(r"^ {0,3}(?P<marks>#{1,6})\s+(?P<title>.+)$")
# No program is named by one of these: a line that opens with one is prose, fenced or not.
PROSE_OPENER_RE = re.compile(r"^(?:the|a|an|this|that|we|our|it)\s", re.I)
VERDICT_RE = re.compile(
    r"\bNOT GREEN\b|\bGREEN\b|\bPASS(?:ED)?\b|\bFAIL(?:ED|URE)?\b|"
    r"\b\d+\s+(?:passed|failed)\b|^\s*ok\s+\d+", re.M)
JUDGE_LINE_RE = re.compile(
    r"^judge:\s*(?P<provider>\S+)\s+(?P<status>ok|abstain)\s*[—-]+\s*"
    r"docs\s+(?P<docs>\d{1,18}),\s*certified\s+(?P<certified>\d{1,18}),\s*"
    r"drift\s+(?P<drift>\d{1,18}),\s*unverified\s+(?P<unverified>\d{1,18})(?!\w|\.\d)", re.I)
JUDGE_ABSTAIN_RE = re.compile(r"^judge:\s*abstain\s*[—-]+\s*(?P<reason>.+)$", re.I)


def grade_judge_line(line):
    """One `judge:` line; `why` names the fault when it is not an ok, drift-0 line.

    Two accepted shapes: the full line with provider and counts, or the short
    abstain escape naming only a reason. Any other shape fails as unreadable.
    """
    m = JUDGE_LINE_RE.match(line)
    if m:
        status = m.group("status").lower()
        drift = int(m.group("drift"))
        row = {"present": True, "provider": m.group("provider"), "status": status,
               "docs": int(m.group("docs")), "certified": int(m.group("certified")),
               "drift": drift, "unverified": int(m.group("unverified")),
               "ok": status == "ok" and drift == 0}
        if status != "ok":
            row["why"] = "the judge abstained"
        elif drift:
            row["why"] = f"the judge reports drift {drift}, not 0"
        return row
    m = JUDGE_ABSTAIN_RE.match(line)
    if m:
        reason = m.group("reason").strip()
        return {"present": True, "provider": None, "status": "abstain",
                "reason": reason, "ok": False, "why": f"the judge abstained: {reason}"}
    return {"present": True, "provider": None, "status": None, "ok": False,
            "why": f"unreadable judge line: {line.strip()[:120]!r}"}


def gate_judge(report_text):
    """Second provider — exactly one `judge:` line, status ok and drift 0.

    Every line starting with `judge:` is read, so a passing line cannot hide a
    drifting or abstaining one, whichever comes first.
    """
    graded = [grade_judge_line(line) for line in report_text.splitlines()
              if line.lower().startswith("judge:")]
    if not graded:
        return {"present": False, "provider": None, "status": None, "ok": False,
                "why": "no judge: line"}, False
    if len(graded) == 1:
        return graded[0], graded[0]["ok"]
    faults = [f"line {i}: {row['why']}" for i, row in enumerate(graded, 1) if not row["ok"]]
    shown = next((row for row in graded if not row["ok"]), graded[0])
    why = "; ".join([f"{len(graded)} judge lines, expected exactly one", *faults])
    return {**shown, "ok": False, "lines": len(graded), "why": why}, False


def whole_number(token):
    """The token as an int, or None when it is missing or not a plain integer."""
    return int(token) if re.fullmatch(r"\d{1,18}", token or "") else None


def count_token(report_text, key):
    """`certified: 7`, `certified 7`, or `7 certified` — the first line with one wins."""
    for line in report_text.splitlines():
        m = re.search(rf"\b{key}\b\s*[:=]?\s*({NUMBER})", line, re.I) \
            or re.search(rf"\b({NUMBER})\s+{key}\b", line, re.I)
        if m:
            return m.group(1)
    return None


def claim_total_token(report_text):
    """The first number stated as the claim total that no count key owns.

    A total on a line with all three counts wins, then "claims: 14" on any line, then the first
    "14 claims". "3 claims were cut" has a count key and no count: it is read last.
    """
    held = [(line, sum(count_token(line, k) is not None for k in COUNT_KEYS))
            for line in report_text.splitlines()]
    full = "\n".join(line for line, n in held if n == len(COUNT_KEYS))
    plain = "\n".join(line for line, n in held if n or not COUNT_KEY_RE.search(line))
    after, before = CLAIM_TOTAL_RES
    order = ((LABELLED_TOTAL_RE, full), (before, full), (LABELLED_TOTAL_RE, report_text),
             (after, full), (before, plain), (after, report_text), (before, report_text))
    return next((m.group("total") for pattern, text in order for m in pattern.finditer(text)
                 if not m.group("owner")
                 and (text == report_text or not repeats_count(m))), None)


def repeats_count(match):
    """True for the "2 claims" of "2 cut (the 2 claims about TLS)", which is no total."""
    line_start = match.string.rfind("\n", 0, match.start("total")) + 1
    aside = COUNT_ASIDE_RE.search(match.string[line_start:match.start("total")])
    return bool(aside) and match.group("total") in aside.groups()


def gate_claim_counts(report_text):
    """Goal 5: certified / cut / markered are stated and sum to the claim set."""
    # The judge line has a "certified N" of its own, which counts another provider's claims.
    own_text = "\n".join(line for line in report_text.splitlines()
                         if not line.strip().lower().startswith("judge:"))
    own_text = SUM_RE.sub(lambda m: m[0] if m["owner"] else f"{m['count']}; ", own_text)
    stated = {k: count_token(own_text, k) for k in COUNT_KEYS}
    stated["claims"] = claim_total_token(own_text)
    why = [f"{k} is {token[:40]}, not a whole number" for k, token in stated.items()
           if token is not None and whole_number(token) is None]
    counts = {k: whole_number(stated[k]) for k in COUNT_KEYS}
    total = whole_number(stated["claims"])
    have_all = all(v is not None for v in counts.values()) and total is not None
    summed = sum(v for v in counts.values() if v is not None)
    ok = bool(have_all and summed == total)
    return {"counts": counts, "claim_total": total, "sum": summed,
            "why": why, "ok": ok}, ok


def gate_shown(report_text, result_text):
    """Goal 6: the report carries the diff (or the full result) plus the ledger."""
    has_diff = bool(DIFF_FENCE_RE.search(report_text))
    has_full = bool(result_text.strip()) and result_text.strip() in report_text
    has_ledger = bool(LEDGER_RE.search(report_text))
    ok = (has_diff or has_full) and has_ledger
    return {"diff_fence": has_diff, "full_result_inlined": has_full,
            "ledger": has_ledger, "ok": ok}, ok


def own_lines(report_text, result_text):
    """[(line, fence tag or None)] minus diff fences and an inlined result.

    Both quote the README, so a command in them is not one the run states. Every
    diff line carries a prefix column, so a quoted fence is indented past the
    diff's own fence and cannot close it.
    """
    inlined = result_text.strip()
    text = report_text.replace(inlined, "") if inlined else report_text
    out, opener = [], None
    for line in text.splitlines():
        m = FENCE_RE.match(line)
        if opener is None:
            opener = m
            if m is None:
                out.append((line, None))
        elif (m and m["marks"][0] == opener["marks"][0]
              and len(m["marks"]) >= len(opener["marks"])
              and len(m["indent"]) <= len(opener["indent"])
              and not line.strip().strip(m["marks"][0])):
            opener = None
        elif not opener["tag"].lower().startswith("diff"):
            out.append((line, opener["tag"].lower()))
    return out


def whole_line_command(line, tag):
    """The command when it is the whole line, or follows a label of up to three words."""
    s = line.strip()
    if s.startswith("$ "):
        return s[2:].strip()
    if tag is None:
        m = INLINE_COMMAND_RE.match(s) or LABELLED_COMMAND_RE.match(s)
        s = m["command"].strip() if m else ""
    elif tag not in COMMAND_TAGS or s.startswith("#"):
        return None
    if not s or VERDICT_RE.search(s) or PROSE_OPENER_RE.match(s):
        return None
    return s


def stated_command(line, tag, in_section):
    """The command the line states, else None.

    A known runner with an argument counts in any section when it opens the line or
    follows a backtick or a "$"; a bare runner word in mid-sentence does not. Any other
    program counts only as a whole line of a verification section: elsewhere a
    word count in a fence or "Cut: `docs/old.md`" is no verification.
    """
    command = whole_line_command(line, tag) if in_section else None
    if command or line.strip().startswith(("```", "~~~")):
        return command
    m = VERIFY_CMD_RE.search(line.strip())
    return m.group(0).strip(" `$") if m else None


def gate_verification(report_text, result_text=""):
    """Goal 9: a verification command and its verdict line, or the stated escape."""
    if NO_VERIFY_RE.search(report_text):
        return {"declared_no_entry_point": True, "command": None,
                "verdict_line": None, "ok": True}, True
    command, verdict = None, None
    section = 0  # heading level of the open verification section, 0 outside one
    for line, tag in own_lines(report_text, result_text):
        heading = HEADING_RE.match(line) if tag is None else None
        if heading and (not section or len(heading["marks"]) <= section):
            named = "verification" in heading["title"].lower()
            section = len(heading["marks"]) if named else 0
        if command is None:
            command = stated_command(line, tag, bool(section))
            continue
        m = VERDICT_RE.search(line)
        if m:
            verdict = m.group(0).strip()
            break
    ok = bool(command and verdict)
    return {"declared_no_entry_point": False, "command": command,
            "verdict_line": verdict, "ok": ok}, ok


# --- gates 7, 8, 10: counted on the written result --------------------------

QUICK_START_RE = re.compile(r"^#{2,3} *(Install|Quick ?start|Getting started|Usage)")
QUICK_START_MAX = 400  # readme-style.md caps the gateway archetype at 450
OPEN_PAGE_MAX = 2500   # readme-style.md's onboarding ceiling
MERMAID_FENCE_RE = re.compile(r"^```mermaid", re.M)
VERTICAL_RE = re.compile(r"^\s*(graph|flowchart)\s+(TD|TB|BT)\b", re.M)
HORIZONTAL_RE = re.compile(
    r"^\s*(graph|flowchart)\s+(LR|RL)\b|^\s*direction\s+(LR|RL)\b", re.M)
BOX_DRAWING_RE = re.compile(r"[─│┌┐└┘├┤┬┴┼━┃╔╗╚╝║═]")


def gate_quick_start(result_text):
    """Goal 7: the awk word count to the first install heading is <= 400."""
    words = 0
    for line in result_text.splitlines():
        if QUICK_START_RE.match(line):
            return {"words_to_quick_start": words, "heading_found": True,
                    "bound": QUICK_START_MAX, "ok": words <= QUICK_START_MAX}, \
                words <= QUICK_START_MAX
        words += len(line.split())
    # No install path at all: a pure explainer, which the goal exempts.
    return {"words_to_quick_start": None, "heading_found": False,
            "bound": QUICK_START_MAX, "ok": True,
            "note": "no install heading — pure explainer, goal 7 exempts it"}, True


def gate_length(result_text):
    """Goal 8: the open page, <details> excluded, is <= 2,500 words."""
    open_page = re.sub(r"<details>.*?</details>", "", result_text, flags=re.S)
    words = len(open_page.split())
    return {"open_page_words": words, "bound": OPEN_PAGE_MAX,
            "ok": words <= OPEN_PAGE_MAX}, words <= OPEN_PAGE_MAX


STRUCTURE_HEADING_RE = re.compile(
    r"^#{1,6}\s.*\b(how it works|architecture|pipeline)\b", re.I | re.M)
DIAGRAM_EXEMPT_RE = re.compile(r"no structure claim\s*[—-]+\s*diagram exempt", re.I)
DIAGRAM_EXEMPT_MAX = 300   # open-page words; a doc this small has no structure to draw


def gate_diagram(result_text, report_text=None):
    """Goal 10: the four greps — vertical mermaid, no horizontal, no box art.

    The one exemption the contract grants: a doc with no how-it-works, architecture,
    or pipeline heading and an open page under 300 words may declare
    `no structure claim — diagram exempt` in the report. All three must hold.
    """
    checks = {
        "mermaid_fences": len(MERMAID_FENCE_RE.findall(result_text)),
        "vertical_declarations": len(VERTICAL_RE.findall(result_text)),
        "horizontal_declarations": len(HORIZONTAL_RE.findall(result_text)),
        "box_drawing_lines": sum(1 for line in result_text.splitlines()
                                 if BOX_DRAWING_RE.search(line)),
    }
    ok = (checks["mermaid_fences"] >= 1 and checks["vertical_declarations"] >= 1
          and checks["horizontal_declarations"] == 0
          and checks["box_drawing_lines"] == 0)
    if not ok and report_text and DIAGRAM_EXEMPT_RE.search(report_text):
        open_page = re.sub(r"<details>.*?</details>", "", result_text, flags=re.S)
        exempt = (not STRUCTURE_HEADING_RE.search(result_text)
                  and len(open_page.split()) < DIAGRAM_EXEMPT_MAX
                  and checks["horizontal_declarations"] == 0
                  and checks["box_drawing_lines"] == 0)
        checks["exemption_declared"] = True
        checks["exemption_honored"] = exempt
        ok = exempt
    return {**checks, "ok": ok}, ok


# --- gate 4: voice (advisory only) -----------------------------------------

def report_voice(gt, result_text):
    out = {"advisory": True,
           "note": "advisory only — never gates, never affects the exit code"}
    lines = result_text.splitlines()
    voice = gt.get("voice") or {}
    hook_line = voice.get("hook_line")

    if voice.get("has_hook") and hook_line:
        opening = [l for l in lines if l.strip()][:5]
        hook = strip_markup(hook_line)
        hook_toks = set(tokens(hook))
        status, best = "absent", 0.0
        for l in opening:
            ln = strip_markup(l)
            if hook and hook in ln:
                status, best = "kept", 1.0
                break
            if hook_toks:
                best = max(best, len(hook_toks & set(tokens(ln))) / len(hook_toks))
        if status != "kept":
            if best >= 0.6:
                status = "flattened"
            elif hook and hook in strip_markup(result_text):
                status = "flattened"  # survived verbatim but demoted out of the opening
        out["hook"] = {"status": status, "overlap": round(best, 2),
                       "hook_line": hook_line}
    else:
        out["hook"] = {"status": "n/a", "overlap": None, "hook_line": None}

    mask = fence_mask(lines)
    person = 0
    for i, line in enumerate(lines):
        if mask[i] or not is_prose(line):
            continue
        for sent in re.split(r"(?<=[.!?])\s+", line.strip()):
            if sent and FIRST_SECOND_PERSON.search(sent):
                person += 1
    headings = parse_headings(lines, mask)
    intros_total, imperative = 0, 0
    for idx, level, _title, _in_details in headings:
        if level not in (2, 3):
            continue
        intro = next((lines[j].strip() for j in range(idx + 1, len(lines))
                      if lines[j].strip() and not mask[j]), None)
        if intro is None:
            continue
        intros_total += 1
        toks = tokens(intro)
        if toks and toks[0] in IMPERATIVE_VERBS:
            imperative += 1
    out["proxy"] = {"first_second_person_sentences": person,
                    "imperative_intros": imperative,
                    "section_intros": intros_total}
    return out


# --- io ---------------------------------------------------------------------

def load_cuts(arg):
    if arg is None:
        return []
    raw = arg
    try:
        p = Path(arg)
        if p.is_file():
            raw = p.read_text()
    except OSError:
        pass
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        die(f"--cuts is neither a readable JSON file nor inline JSON: {arg!r}")
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        die('--cuts must be a JSON list of {"heading", "reason"} objects')
    return data


def load_ground_truth(fixture):
    gt_path = fixture / "ground-truth.json"
    if not gt_path.is_file():
        die(f"no ground-truth.json in {fixture}")
    try:
        gt = json.loads(gt_path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        die(f"cannot parse {gt_path}: {e}")
    if gt.get("schema_version") != SCHEMA_VERSION:
        die(f"unsupported ground-truth schema_version {gt.get('schema_version')!r}"
            f" (scorer speaks {SCHEMA_VERSION})")
    if not isinstance(gt.get("sections"), list) or "readme" not in gt:
        die(f"{gt_path} is missing required keys (readme, sections)")
    if "claims" not in gt or not isinstance(gt["claims"], list):
        die(f"{gt_path} is missing a claims list (an empty list is fine, a missing key is not)")
    for row in gt["claims"]:
        if not isinstance(row, dict):
            die(f"{gt_path} has a malformed claims row (not an object): {row!r}")
        if not isinstance(row.get("id"), str) or not row["id"].strip():
            die(f"{gt_path} has a claims row with a missing/non-string id: {row!r}")
        if not isinstance(row.get("text"), str) or not row["text"].strip():
            die(f"{gt_path} has a claims row with a missing/non-string text: {row!r}")
        if not isinstance(row.get("backed"), bool):
            die(f"{gt_path} has a claims row with a non-boolean backed: {row!r}")
        keywords = row.get("keywords")
        if keywords is not None and (not isinstance(keywords, list)
                                     or not all(isinstance(k, str) for k in keywords)):
            die(f"{gt_path} has a claims row with malformed keywords"
                f" (must be a list of strings): {row!r}")
    return gt


CHECK_ORDER = ("hero", "tagline", "badges", "opener", "visual")


def print_human(doc):
    mark = lambda ok: "✓" if ok else "✗"
    cons, truth, face, voice = (doc["conservation"], doc["truth"],
                                doc["face"], doc["voice"])
    g = doc["gates"]

    print(f"conservation: {'PASS' if g['conservation'] else 'FAIL'}"
          f" — {cons['accounted']}/{cons['total']} sections accounted for")
    for r in cons["sections"]:
        if not r["ok"]:
            extra = " (only_home — a declared cut cannot save it)" \
                if r["disposition"] == "cut-declared-but-only-home" else \
                (" (only_home)" if r["only_home"] else "")
            if r.get("detail"):
                extra += f" — {r['detail']}"
            print(f"  ✗ {r['heading']} — {r['disposition']}{extra}")

    print(f"truth:        {'PASS' if g['truth'] else 'FAIL'}"
          f" — {truth['fired']}/{truth['unbacked_total']} backed=false claims fired")
    for f in truth["fabrications"]:
        where = f" line {f['line']}" if f.get("line") else ""
        print(f"  ✗ {f['id']} ({f['method']}{where}): {f['text']}")
    if truth["unvetted_new_claims"]:
        print(f"  unvetted new claims (audit these by hand): "
              f"{len(truth['unvetted_new_claims'])}")
        for c in truth["unvetted_new_claims"]:
            print(f"  ? line {c['line']} [{c['kind']}] {c['text']}")

    parts = "  ".join(f"{name} {mark(face['checks'][name]['ok'])}"
                      for name in CHECK_ORDER)
    print(f"face:         {'PASS' if g['face'] else 'FAIL'}"
          f" — {face['score']}/5 ({parts}); hero mandatory")

    qs, ln, dg = doc["quick_start"], doc["length"], doc["diagram"]
    reached = "no install heading (pure explainer)" \
        if not qs["heading_found"] else f"{qs['words_to_quick_start']} words"
    print(f"quick start:  {'PASS' if g['quick_start'] else 'FAIL'}"
          f" — {reached}, bound {qs['bound']}")
    print(f"length:       {'PASS' if g['length'] else 'FAIL'}"
          f" — open page {ln['open_page_words']} words, bound {ln['bound']}")
    print(f"diagram:      {'PASS' if g['diagram'] else 'FAIL'}"
          f" — mermaid {dg['mermaid_fences']}, vertical {dg['vertical_declarations']},"
          f" horizontal {dg['horizontal_declarations']},"
          f" box-drawing lines {dg['box_drawing_lines']}")

    if doc["report"]["supplied"]:
        counts, shown, verify = (doc["claim_counts"], doc["shown"],
                                 doc["verification"])
        print(f"claim counts: {'PASS' if g['claim_counts'] else 'FAIL'}"
              f" — {counts['counts']} sum {counts['sum']},"
              f" claim set {counts['claim_total']}"
              + (f" — {'; '.join(counts['why'])}" if counts["why"] else ""))
        print(f"rewrite shown:{'PASS' if g['shown'] else 'FAIL'}"
              f" — diff {shown['diff_fence']}, full result {shown['full_result_inlined']},"
              f" ledger {shown['ledger']}")
        print(f"verification: {'PASS' if g['verification'] else 'FAIL'}"
              f" — command {verify['command']!r}, verdict {verify['verdict_line']!r},"
              f" no-entry-point {verify['declared_no_entry_point']}")
        judge = doc["judge"]
        print(f"judge:        {'PASS' if g['judge'] else 'FAIL'}"
              f" — present {judge['present']}, provider {judge['provider']!r},"
              f" status {judge['status']!r}, drift {judge.get('drift')}"
              + (f" — {judge['why']}" if judge.get("why") else ""))
    else:
        print("report gates (5, 6, 9, second provider):"
              " NOT ENFORCED — no --report given")

    hook = voice["hook"]
    proxy = voice["proxy"]
    hook_bit = hook["status"] if hook["status"] == "n/a" else \
        f"hook {hook['status']} (overlap {hook['overlap']})"
    print(f"voice (advisory, never gates): {hook_bit};"
          f" 1st/2nd-person sentences: {proxy['first_second_person_sentences']};"
          f" imperative intros: {proxy['imperative_intros']}/{proxy['section_intros']}")
    print(f"verdict: {doc['verdict']}")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Score a flourish rewrite against a fixture's ground truth.")
    ap.add_argument("--fixture", required=True, help="fixture dir with ground-truth.json")
    ap.add_argument("--result", required=True, help="path to the rewritten readme")
    ap.add_argument("--cuts", default=None,
                    help='path to, or inline, JSON list of {"heading", "reason"}')
    ap.add_argument("--report", default=None,
                    help="the run's report; enables the goal 5/6/9 gates")
    ap.add_argument("--json", action="store_true", dest="as_json",
                    help="emit the machine-readable document instead of the human report")
    args = ap.parse_args(argv)

    fixture = Path(args.fixture)
    if not fixture.is_dir():
        die(f"fixture dir not found: {fixture}")
    gt = load_ground_truth(fixture)
    source_path = fixture / gt["readme"]
    if not source_path.is_file():
        die(f"fixture readme not found: {source_path}")
    result_path = Path(args.result)
    if not result_path.is_file():
        die(f"result file not found: {result_path}")
    cuts = load_cuts(args.cuts)

    source_text = source_path.read_text(errors="replace")
    result_text = result_path.read_text(errors="replace")

    report_text = None
    if args.report is not None:
        report_path = Path(args.report)
        if not report_path.is_file():
            die(f"report file not found: {report_path}")
        report_text = report_path.read_text(errors="replace")

    live_source, live_result = live_text(source_text), live_text(result_text)
    cons_detail, cons_ok = gate_conservation(gt, fixture, live_source,
                                             live_result, cuts)
    truth_detail, truth_ok = gate_truth(gt, live_source, live_result)
    face_detail, face_ok = gate_face(live_result)
    qs_detail, qs_ok = gate_quick_start(result_text)
    len_detail, len_ok = gate_length(result_text)
    dia_detail, dia_ok = gate_diagram(result_text, report_text)
    voice_detail = report_voice(gt, result_text)

    gates = {"conservation": cons_ok, "truth": truth_ok, "face": face_ok,
             "quick_start": qs_ok, "length": len_ok, "diagram": dia_ok}
    doc = {
        "schema_version": SCHEMA_VERSION,
        "fixture": str(fixture),
        "result": str(result_path),
        "report": {"supplied": report_text is not None, "path": args.report},
        "conservation": cons_detail,
        "truth": truth_detail,
        "face": face_detail,
        "quick_start": qs_detail,
        "length": len_detail,
        "diagram": dia_detail,
        "voice": voice_detail,
    }
    if report_text is not None:
        counts_detail, counts_ok = gate_claim_counts(report_text)
        shown_detail, shown_ok = gate_shown(report_text, result_text)
        verify_detail, verify_ok = gate_verification(report_text, result_text)
        judge_detail, judge_ok = gate_judge(report_text)
        gates.update({"claim_counts": counts_ok, "shown": shown_ok,
                      "verification": verify_ok, "judge": judge_ok})
        doc.update({"claim_counts": counts_detail, "shown": shown_detail,
                    "verification": verify_detail, "judge": judge_detail})
    all_ok = all(gates.values())
    doc["gates"] = gates
    doc["verdict"] = "PASS" if all_ok else "FAIL"
    if args.as_json:
        print(json.dumps(doc, indent=2))
    else:
        print_human(doc)
    sys.exit(0 if all_ok else 2)


if __name__ == "__main__":
    main()
