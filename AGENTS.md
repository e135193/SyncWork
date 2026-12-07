# Repository Guidelines

## Project Structure & Module Organization
SyncWork is an offline Windows desktop tracker using Python 3.13 and PySide6. `SyncWork.py` handles startup and sign-in. In `syncwork/`, `storage.py` manages the encrypted vault, `attachments.py` manages encrypted files, `service.py` implements business rules, and `ui.py` contains Qt screens. CAD viewers live in `cad_views.py` and `kicad_view.py`.

Tests and generated fixtures live in `tests/`. Icons are in `syncwork/assets/`, with their generator in `logo/make_logo.py`. Bilingual manuals and screenshots live in `syncwork/manual/`; `preview.py` generates sample screenshots. Consult `CLAUDE.md` for detailed architecture notes.

Optional Google meeting sync uses `google_calendar.py` (OAuth/HTTP/reconciliation), `calendar_store.py` (vault state), and `calendar_ui.py` (settings and scheduling). Network workers must never access the live SQLite connection; test them with fake clients, never real accounts.

## Build, Test, and Development Commands
Run commands from the repository root using the project interpreter:

- `.\Kurulum.bat` — creates `.venv` and installs `requirements.txt` dependencies.
- `.\.venv\Scripts\python.exe SyncWork.py` — runs the application; `Baslat.bat` is the desktop launcher.
- `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` — runs all tests; `Test.bat` wraps this command.
- `.\.venv\Scripts\python.exe -m unittest tests.test_application.AttachmentTests -v` — runs focused attachment tests.
- `.\.venv\Scripts\python.exe preview.py test-output --lang en --width 1000` — renders sample screenshots.

No standard build pipeline is configured. `main.spec` is an incomplete PyInstaller configuration that does not bundle assets or manuals.

## Coding Style & Naming Conventions
Use four-space indentation, `snake_case` functions and variables, `PascalCase` classes, and uppercase constants. Match surrounding compact formatting; no formatter or linter is configured.

Write user-visible strings in Turkish using `tr()` and add English entries to `syncwork/lang_en.py`. Use translation placeholders, not interpolated f-strings. Keep stored enum values Turkish. Update both manuals and regenerate both languages’ screenshots for relevant UI changes.

## Testing Guidelines
Use `unittest`, `test_*.py` files, and `test_*` methods. Add regression coverage for changed behavior; no numerical coverage threshold is configured. Qt tests run offscreen with temporary vaults. Mock external program launches and isolate temporary-file cleanup. Run the full suite before submitting code changes.

## Commit & Pull Request Guidelines
This checkout has no Git metadata, so historical conventions cannot be verified. Use concise imperative commit subjects, such as `Fix attachment restore validation`. PRs should describe behavior changes, link relevant issues, report test results, and include screenshots for UI changes.

## Data Safety
Never open, modify, or delete real files in `data/`. Preserve legacy `work_calendar.*` filenames and `.wcal` compatibility. Keep SQLite in memory and route database writes through `vault.transaction()`.
