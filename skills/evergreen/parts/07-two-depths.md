# Two depths: flag vs winnow

- **flag** (light, every turn) — falsification-biased: report the drift you can cite, move on.
- **winnow** (strict, the winnow command, flourish's verify pass) — affirmative: walk *every*
  documented claim, leave each as **certified** (read doc + current code, they match — cite it),
  **drift** (a finding — cite the code that makes it wrong), or **unverified, with the reason** (a
  behavioral claim the code can't settle — reported, not passed). Post-winnow silence = every claim
  certified, not "no lie found". `unverified` (this code, can't settle) ≠ `UNVERIFIABLE` (another
  system, dropped).
