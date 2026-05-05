# Project conventions

A short, real conventions doc that planners can reference and workers
can re-read before starting. Replace the contents with your project's
actual rules.

## Style
- Python: ruff defaults; no `# type: ignore` without a comment naming
  the underlying issue.
- Go: `gofmt`; never use `_` to discard errors.
- TypeScript: `strict: true`; no `any`.

## Tests
- Every new public function has at least one test.
- Integration tests hit a real datastore, never a mock — historic
  incident: a mock test once masked a broken migration.

## Errors
- Wrap with context at boundaries (`fmt.Errorf("decode user: %w", err)`).
- Don't swallow errors. If you don't act on it, log it and surface it.

## Commits
- Each spec produces one commit. Commit message format:
  `<area>: <imperative summary>`. Body explains *why*, not *what*.

## Out of scope unless the brief asks
- Refactoring adjacent code.
- Adding new dependencies.
- Renaming public APIs.
