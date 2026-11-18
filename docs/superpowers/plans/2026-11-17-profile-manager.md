# Chrome Profile Manager Implementation Plan

**Goal:** Manage email addresses and independent Chrome profiles for manual registration.

**Architecture:** A Python standard-library desktop app. A separate core module validates email-only input, atomically persists metadata, and constructs Chrome launch arguments. Tkinter provides import, clipboard, status editing and explicit profile launch.

**Tech Stack:** Python 3.12, tkinter, json, subprocess, unittest; Windows Chrome.

**Spec:** User-approved scope in conversation: import emails, create/reopen separate profiles, open TikTok, copy email, track manual progress. No password ingestion, signup automation or interactions.

## Global Constraints

- No third-party dependencies.
- Store email and status only; reject lines containing credentials.
- Never launch Chrome during automated tests.
- Keep profiles under the application directory and use UUID directory names.
- Preserve existing data on invalid input or save failure.

## Tasks

- [x] Create `profile_manager.py`: strict email-only import with deduplication; validated JSON persistence via atomic replace; Chrome discovery and argument construction.
- [x] Create `app.py`: Vietnamese tkinter UI, file/text import, email selection, copy, profile launch, explicit status controls and persistence errors.
- [x] Create `start.bat`, `.gitignore`, and `README.md` with launch instructions and email-only input examples.
- [x] Create `tests/test_profile_manager.py`: verify credential rejection, normalization, duplicates, data round trip, corrupt data handling and Chrome isolation flags.
- [x] Run `python -m unittest discover -s tests -v`, compile modules, and exercise the GUI with a temporary data directory without opening Chrome.

Verification output: six unit tests OK; GUI smoke test PASS with Chrome launch mocked. Module compilation produced no errors. Shell integration reported an unreliable completion status despite capturing the successful test output; no live TikTok flow was exercised.

Implementation proceeds inline under the user's instruction to build the agreed tool. No git repository exists, so no commits are planned.