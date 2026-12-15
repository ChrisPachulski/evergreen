# Output

Open with the intensity you ran under: `evergreen [light]:`, `[strict]`, `[off]`. It makes the
run falsifiable, and
**light must never emit a `prose` finding**. Declaring nothing is itself a violation.

Point at the line; don't scold, pad, or rewrite. One-line read of what changed, one line per
finding, one-line verdict. Exempt docs go on a trailing `left alone:` line, never as a finding or a suggested edit, not even an added note.

Per finding: severity (high, med or low), category, rung, file and line, what is wrong with the code cited, then fix or flag.

Example, after the workers flag was renamed to concurrency:

- evergreen [light]: you renamed the workers flag to concurrency.
- high, in-docs-not-code, contract: README line 42 documents the workers flag, now gone from the CLI source (line 30). Fix.
- med, in-docs-not-code, contract: CLI guide line 8, the same dead flag. Fix.
- left alone: ADR 3 names the workers flag; an ADR is frozen in time.
- docs otherwise match the code.

Surface still matches → one line: `evergreen [light]: docs still match`.
