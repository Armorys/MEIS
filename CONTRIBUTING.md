# Contributing

## Principles
1. **Rules need code behind them.** If a rule can be enforced in code, do not
   leave it only in a prompt — and add a test.
2. **Every skill needs a test section** (`## 测试`) and a source section
   (`## 来源`). Lint enforces both.
3. **Curate, don't accumulate.** Before adding a skill, check whether an
   existing one should be patched instead.
4. **Original wording.** Write skill bodies in your own words. Credit ideas
   in `## 来源` and `NOTICE.md`. Never copy CC BY-NC-SA material into this
   MIT project.
5. **Archive, don't delete.** Cleanup features move to trash/archive with a
   retention window and explicit confirmation. Erasure (`purge`) is the
   exception and requires a confirmation token.
6. **Honest claims.** No "perfect", "zero defects", "guaranteed". Every
   security claim must point at a mechanism and a test.

## Local checks
```bash
pip install -e ".[dev]"
python -m pytest
ruff check src tests
python -m meis lint skills
```

## Pull requests
Fork → branch → change + tests → PR. CI must pass. Keep runtime dependencies
at zero (standard library only).
