# Wording rulebook for public claims

1. "Dev set" and "test set" are never mixed.
2. Precision is always called a lower bound, because an unlabeled signal may still be real.
3. "One outside reviewer is not clinical validation."
4. "Sealed predictions cannot be evaluated yet."
5. Every number in README.md, JUDGES.md, and docs/devpost.md must carry a reference to a field in results/manifest.json (claims-check in CI).

A CI script fails the build if any number doesn't match a committed manifest field.
