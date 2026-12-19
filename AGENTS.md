# Repository Development Context

- Read [CONTEXT.md](CONTEXT.md) before developing in this repository. It contains
  the compact architecture map, commands, invariants, regression lessons, and last
  verified state; confirm relevant facts against current source and tests.
- Keep that file current as work proceeds: record durable discoveries, decisions,
  changed behavior, useful symbol locations, verification results, and remaining
  blockers. Update it before handing off or finishing a development task.
- Keep CONTEXT.md strictly below 20,000 characters, including whitespace. Replace
  stale facts and compact existing notes instead of continually appending history.
  Prefer dense factual notes; do not store transcripts, secrets, or speculation.
- Preserve the user's preference for compact UI spacing. Verify touched behavior 
  with focused tests and do not claim checks that were not run.