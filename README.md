<p align="center"><img src="syncwork/assets/syncwork-logo.svg" alt="SyncWork" width="220"></p>

# SyncWork

**English** · [Türkçe](README.tr.md)

A private, offline desktop work tracker for Windows: tasks, calendar, projects, meeting notes, people
and file attachments, all stored **encrypted on your own computer**. Built with Python 3.13 and PySide6 (Qt 6).
The interface is available in English and Turkish and ships with an illustrated in-app user guide (F1).

**Contents:** [Tour](#tour) · [More features](#more-features) · [Security model](#security-model) ·
[Requirements](#requirements) · [Installation](#installation) · [Running](#running) · [Data folder](#data-folder) ·
[Development](#development)

## Tour

The screenshots are generated from sample data by `preview.py`; the same pictures illustrate the in-app user guide.

### Sign-in

Create your own password on first start (at least 6 characters). There is no default password and no password recovery.
After sign-in the menu on the left lists Overview, Tasks, Calendar, Projects, Meeting Notes, People and Settings;
**Ctrl+L** locks the application and returns to this screen.

<p align="center"><img src="syncwork/manual/images/en/08-login.png" alt="Sign-in screen" width="380"></p>

### Overview

Counters for open, due-today and overdue tasks (click one to list those tasks), today's schedule and the rest of this week,
up to five **Focus Today** suggestions, and **Waiting on Others**: the open follow-up tasks per responsible person.

![Overview](syncwork/manual/images/en/01-overview.png)

### Tasks

Status, % progress, priority, projects, discipline (Electronics, Mechanical, Software, Project, Production, Purchasing, Quality), responsible person, due date,
and when each task was opened and closed. Filter by project, person, discipline and status, search, switch between **Show My Tasks** (the default), **All Tasks** and **Follow-up Tasks** at the top right, and
right-click a task to change its status or priority, pin, copy, paste or delete it.

![Tasks](syncwork/manual/images/en/02-tasks.png)

### Task window and attachments

Due date, planned work time and follow-up time are independent of each other. A task can belong to several projects, records its **% progress**
while it is in progress, and gets a **resolution** note while it is in progress or once it is done. Attachments are listed with a small thumbnail, name,
**description** (double-click the cell to write one) and size; add them with the button, by drag and drop, or by pasting a
screenshot with Ctrl+V.

![Task window with attachments](syncwork/manual/images/en/09-task-attachments.png)

### Viewing attachments inside the app

Images, PDFs and text files open in built-in viewers, decrypted in memory only. A **STEP** model is shown from every axis
(isometric plus front, back, top, bottom, left and right) in the model's own colours without a CAD program, with zoom and
panning in the large view, and **KiCad** schematics, boards and
footprints are drawn by the app itself, with zoom, panning and board layers, so KiCad does not need to be installed.
**Open in External Program** still opens them in KiCad or your CAD program; Word, Excel, PowerPoint and archives (ZIP, 7Z, RAR) open in the
installed program from a temporary read-only copy.

Every viewer uses the usual Windows mouse and keyboard controls: the wheel zooms pictures and drawings around the mouse and
scrolls PDFs and text, Ctrl+wheel (or a touchpad pinch) zooms everywhere, Shift+wheel scrolls sideways, dragging with the left
or middle button moves the content, a double click zooms in on a spot or fits it again, and Ctrl++ / Ctrl+- / Ctrl+0 (fit) /
Ctrl+1 (actual size) / Ctrl+2 (PDF: fit width) work as in other Windows viewers.

![PDF viewer](syncwork/manual/images/en/10-pdf-viewer.png)

| STEP model from every axis | KiCad board without KiCad |
|---|---|
| ![STEP views](syncwork/manual/images/en/14-step-views.png) | ![KiCad board viewer](syncwork/manual/images/en/15-kicad-board.png) |

### Calendar

Coloured days have planned work, due dates, follow-ups or meetings; select a day to list them on the right. The neighbouring
months' days at the start and end of the grid are greyed out and cannot be clicked; change the month with the arrows.
**+ New Task** and **+ Meeting** start on the selected day.

![Calendar](syncwork/manual/images/en/03-calendar.png)

### Projects

Each project's tasks, meetings, info notes and attachments in one place. Double-click a project to open its window with a
description, start and end dates and the folder where its files live, chosen with **Browse…**;
right-click a project and choose **Open Project Folder** to open that folder in Explorer. The **Attachments** tab collects the files of the
project itself, its tasks and its meetings, with their descriptions; drag the divider to give the lists more room.
**Show Active Projects** (ticked at sign-in) hides inactive projects from the list; untick it to see them all.
The list next to it narrows the Tasks tab to **Show My Tasks** or **Follow-up Tasks**, and **Show Completed Tasks** at the right
end of the tab row leaves the completed tasks out when unticked.

![Projects](syncwork/manual/images/en/04-projects.png)

### Meeting notes

Meetings with participants, one or more projects, agenda and notes. The meeting window has tabs for the notes, info notes, linked
tasks and attachments (each showing its count) and saves without closing. **Create Task / Use Selected
Text** opens a new task linked to the meeting, with the selected text of the notes as its description.

| Meeting list | Meeting window |
|---|---|
| ![Meeting Notes](syncwork/manual/images/en/05-meetings.png) | ![Meeting window](syncwork/manual/images/en/11-meeting.png) |

### Info notes

Short notes on one or more projects (picked from a dropdown with check boxes), on their own or taken from the selected text of a
meeting, with their own attachments (files and pictures with a description each, as on tasks). Turn a note into your own task or
a follow-up task; the task keeps the note's projects and stays linked to the meeting.

<p align="center"><img src="syncwork/manual/images/en/13-info-note.png" alt="Info note with the project dropdown open" width="560"></p>

### People

Contacts with e-mail, company and role and the number of their open tasks, imported from Excel (matched by e-mail, then by name; empty cells
keep saved values) and made inactive instead of deleted. Right-click a person to see their tasks.

![People](syncwork/manual/images/en/06-people.png)

### Sending by e-mail

Tasks, meetings, projects and info notes can be sent with their attachments from your Microsoft 365 account, straight from
SyncWork (**Send by E-mail** in the windows, **Send by E-mail…** in the lists' right-click menu; **Send E-mail…** on a person
lists their open tasks). The text is made from the record and can be edited; a meeting's participants are filled in as
recipients, and you tick the attachments to send. Attachments go from memory, never through a file; the e-mail appears in
Outlook's Sent Items. It needs a one-time app registration, see [E-mail sending setup](#e-mail-sending-microsoft-365).

<p align="center"><img src="syncwork/manual/images/en/17-email.png" alt="The e-mail window" width="640"></p>

### Global search

The search box next to each screen's buttons (Ctrl+F) looks through tasks, projects, people, meetings, info notes and attachment
names and descriptions, ignoring Turkish character differences. The results show the matching field and a piece of its text.

<p align="center"><img src="syncwork/manual/images/en/12-search.png" alt="Global search" width="700"></p>

### Settings and the user guide

Pick yourself from the People list (your name then appears as the responsible person of your own tasks), switch the language,
change the password, set notifications, verify and compact the attachments, and create or restore encrypted backups. The
**User Guide** tab (also **F1**) holds the illustrated manual in both languages. **LOGs** opens the change history: every
addition, change and deletion with its time and what changed, filtered by date, person, project and record type.
**Program Updates** shows the installed version and the update folder or link; when it offers a newer SyncWork, an
**Update to …** button appears at the bottom of the sidebar, above the calendar sync line (see [Updates](#updates)).

![Settings](syncwork/manual/images/en/07-settings.png)

## More features

- **Several projects per record:** tasks, meetings and info notes can each belong to several projects and appear under every one
  of them.
- **Right-click menus** on every list with the actions that fit the screen (open, status, done, copy, paste,
  rename, write description, delete, make inactive, …).
- **Selecting several rows:** Ctrl+click and Shift+click select several rows in every list; the right-click menu and the Done and
  Pin buttons then act on all of them (status, priority, pin, copy, delete, make inactive, save attachments into a folder…), saved
  together or not at all. Ctrl+C copies the selected rows as tab-separated text for Excel.
- **Deleting:** tasks, meetings and info notes created by mistake can be deleted after a confirmation. A deleted meeting keeps its
  info notes and linked tasks; projects and people are made inactive instead.
- **Sortable lists:** click any column header to sort (ascending, descending, default). Dates, numbers, statuses and priorities
  sort by meaning, not as plain text. Columns fill the full width and can be dragged wider, with horizontal scrolling.
- **Attachment types:** images (including SVG), PDF, Word, Excel, PowerPoint, CSV, TXT, STEP/STP, KiCad (schematic, board, footprint,
  project, symbol library) and archives (ZIP, 7Z, RAR), up to 100 MB each. The extension must match the content. Right-click (or F2) to rename an
  attachment; the extension is kept. All attachments live in one encrypted file, which can be compacted from Settings.
- **Encrypted backups:** one `.wcalbak` file holds the database and all attachments that pass an integrity check. Restores are
  validated before anything changes; if some attachments are missing or damaged, everything else can still be restored.
- **Change history (LOGs):** every change made to tasks, meetings, info notes, projects, people, attachments and settings is
  logged in the encrypted database in the same step as the change itself; **Settings → LOGs** lists and filters it.
- **Languages:** English and Turkish, switchable at runtime in Settings.
- **Edit windows** (task, project, person, meeting, info note) stay open after **Save**; **Close** (Esc) closes them and asks first
  when there are unsaved changes.
- **Keyboard:** F1 guide, Ctrl+F search, Ctrl+N new record, Ctrl+S save, F5 refresh, Ctrl+L lock; in the attachment list
  Ctrl+V paste, Delete remove, Enter open, F2 rename.

## Security model

| What | How |
|---|---|
| Database | SQLite kept **only in memory**; on disk a single AES-256-GCM container (`data/work_calendar.wcal`) |
| Key | scrypt (N=2^15, r=8, p=1) from your password with a random salt; the password is never stored |
| Writes | Every save re-encrypts and atomically replaces the file; a failed write rolls back the in-memory change |
| Attachments | All in one file, `data/work_calendar.attachments.bin`: each attachment is a separate append-only record encrypted with its own random 256-bit key, which is kept inside the encrypted database together with the record's position; tampering is detected, moved records are found again by scanning, and removed records (unreadable once their key is deleted) are reclaimed by compaction |
| Viewing | Images, PDFs and text are decrypted in memory only; Word/Excel use a temporary read-only copy that is deleted on lock or exit |
| E-mail | Optional, through your Microsoft 365 account (OAuth with PKCE in the browser; the password never reaches SyncWork). Only the refresh token is kept, inside the encrypted database; attachments are sent from memory. The e-mail itself is not encrypted |
| Backups | `.wcalbak` bundles the encrypted database and a pack with the attachments it references; old backups keep their original password and older backup formats still restore |

The application cannot protect an unlocked session's memory, the OS page file or hibernation file, or screenshots. Consider
locking your computer and using BitLocker. **There is no password recovery.** "Save As" copies of attachments are unencrypted on
purpose.

## Requirements

- Windows 10 or 11
- Python 3.13 (or [uv](https://docs.astral.sh/uv/)) for the first installation; normal use needs no internet connection
- Dependencies (`requirements.txt`): PySide6 6.12.1, cryptography 51.0.0, openpyxl 3.1.5, and for the STEP views
  cascadio 0.1.1 (OpenCascade), trimesh 5.2.2 and numpy 2.5.5

## Installation

Double-click **`Kurulum.bat`**. It creates a `.venv` with uv (or `py -3.13`) and installs the dependencies. Or do it manually:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Running

Double-click **`Baslat.bat`**, or run:

```powershell
.\.venv\Scripts\python.exe SyncWork.py
```

On first start, create your own password (at least 6 characters). To switch the interface to English, open
**Ayarlar → Dil / Language** and select *English*. The choice is remembered, including on the sign-in screen.

## Updates

SyncWork can update itself, both when it runs from the Python source files and as the compiled one-file `SyncWork.exe`.
Settings shows which kind is installed. The source is set in **Settings → Program Updates → Update folder or link** and kept
in `data/preferences.json`. It can be:

- **A folder:** a network share, or a folder that OneDrive/SharePoint syncs. The source install reads the version from its
  `syncwork/__init__.py`; the exe install reads the version resource of the `SyncWork.exe` in it. One folder can serve both
  (the source copy never copies `.exe` files).
- **A public GitHub repository:** `https://github.com/<owner>/<repo>`, optionally `/tree/<branch>`. The source install reads
  the version from the repository's `syncwork/__init__.py` and takes the files from the repository's ZIP. The exe install
  reads the `latest.json` attached to the repository's latest Release.
- **A `latest.json` on any web server:** `{"version", "url", "sha256", "exe", "exe_sha256"}`. `url`/`sha256` are the source
  ZIP's address (it can be relative) and hash, `exe`/`exe_sha256` the exe's.

Only `https://` links are accepted. Nothing from the source is run to check it. SyncWork checks at sign-in and every 30
minutes. When the version is newer, the sidebar shows **Update to <version>** above the calendar sync line.

**The exe** can't overwrite its own running file. Clicking the button copies or downloads the new exe next to the running
one as `SyncWork.exe.new` (with a progress window and Cancel; a download is checked against `exe_sha256`, and the file's
version must be the one offered). SyncWork then starts a small hidden batch file and exits. The batch file waits for
SyncWork to close, moves `SyncWork.exe.new` over `SyncWork.exe` and starts SyncWork again. If the swap fails, the next start
says so and removes the leftover file. Only the one-file build can update itself: a one-folder build (an `_internal`
folder next to the exe) cannot.

**The source install:** clicking the button closes SyncWork and starts `python -m syncwork.updater`. That process:

1. waits for SyncWork to exit;
2. for a link, downloads the ZIP, checks its SHA-256 and unpacks it, refusing names that would land outside the folder;
3. copies the program files into a staging folder and then into place;
4. runs `uv pip install` / `pip install` when `requirements.txt` changed;
5. starts SyncWork again.

`data/`, `.venv/`, `logs/`, `test-output/`, other `.*` folders and `__pycache__` are never copied, and a failed download or copy
changes nothing. Each run writes `logs/update-<time>.txt`.

To publish a new version, first raise `__version__` in `syncwork/__init__.py`. For the exe, build it again (see below), so
its version resource matches. Then do one of these:

- copy the program folder to the update folder (leave `data/` out: it holds your encrypted vault), and put the new
  `dist\SyncWork.exe` there as `SyncWork.exe`;
- push to the GitHub repository; for the exe, also attach the files `pack` writes to a GitHub Release;
- run `.\.venv\Scripts\python.exe -m syncwork.updater pack` and upload what it writes to `release\` next to each other:
  `SyncWork-<version>.zip`, `SyncWork-<version>.exe` (when `dist\SyncWork.exe` is built) and `latest.json`. It refuses an exe
  whose version differs from the source code.

## Building the exe

PyInstaller is not part of `requirements.txt`. Install it into the environment you build with, then build the one-file exe:

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\pyinstaller.exe --noconfirm main.spec
```

The result is `dist\SyncWork.exe`. `main.spec` bundles the logos and the user guide, sets the icon and writes the version from
`syncwork/__init__.py` into the exe's version resource. The exe keeps its data in the `data` folder next to itself. It draws
STEP views by running a copy of itself with `--cad-views`.

## Data folder

```
data/
├── work_calendar.wcal               encrypted database
├── work_calendar.attachments.bin    all attachments, each encrypted separately
└── preferences.json                 interface language (plaintext, language code only)
```

Created only when needed:

- `work_calendar.lock`: present while the application is open (single-instance lock).
- `backups/`: the safety backup taken automatically before every restore.
- `work_calendar.before-*.wcal` / `.before-pack.wcalbak`: written before a data-format upgrade. You can delete them once you have
  checked your data (for example with **Settings → Verify Attachments**).

`data/` is excluded from version control. To move your data, copy the **whole** folder or use
**Settings → Create Encrypted Backup** and **Restore from Backup**.

Upgrades are automatic: data from older versions (images inside the database, one file per attachment) is converted on the first
sign-in after an update, after the backup described above. Giving info notes their own attachments rebuilds the attachment table
with the same rows, after a `work_calendar.before-note-attachments.wcal` backup (the attachment file itself is not changed).
Upgrades that only add data, such as linking meetings and info notes
to several projects, keep every existing link and take no backup, so the folder stays limited to the current files.

## Development

### E-mail sending (Microsoft 365)

Sending by e-mail is set up under **Settings → E-mail Sending (Microsoft 365)** and uses Microsoft Graph with only the standard
library (`syncwork/mail.py`). No client ID is bundled; register one once in Microsoft Entra:

1. [entra.microsoft.com](https://entra.microsoft.com) → **Applications → App registrations → New registration**, name *SyncWork*,
   *Accounts in this organizational directory only*.
2. **Redirect URI**: platform *Public client/native (mobile & desktop)*, `http://localhost` (Microsoft ignores the port of a
   localhost address, so SyncWork's loopback listener can use any free one).
3. **API permissions → Microsoft Graph → Delegated**: `Mail.ReadWrite` (drafts and attachments over 3 MB), `Mail.Send`,
   `offline_access`, `User.Read`. Grant admin consent if users may not consent themselves.
4. Enter the **Application (client) ID** and **Directory (tenant) ID** in Settings and click **Connect Microsoft Account**.

Each e-mail is a draft: files under 3 MB are added in one request, larger ones (up to 150 MB) through an upload session, then the
draft is sent; a failed or cancelled send deletes it. Exchange Online's default message limit is 35 MB.

### Google Calendar / Outlook synchronization

Optional two-way meeting sync is available under **Settings → Mail / Calendar Synchronization**.
It is **off by default**. For a Google account connected to new Outlook, SyncWork communicates with
Google Calendar; Outlook displays that same calendar. Mail messages are not read.

1. Run `Kurulum.bat` after updating (installs `google-auth-oauthlib`).
2. In [Google Cloud Console](https://console.cloud.google.com/), create/select a project and enable **Google Calendar API**.
3. Configure **Google Auth Platform → Branding, Audience and Data Access**. Use Internal only if your Workspace
   organization supports it; otherwise use External and add your email as a test user while testing.
4. Add these scopes: `https://www.googleapis.com/auth/calendar.events` and
   `https://www.googleapis.com/auth/calendar.calendarlist.readonly`.
5. Under **Clients**, create a **Desktop app** OAuth client and download its JSON file. Do not commit it.
6. In SyncWork, select **Connect Google Account**, choose the JSON file, then sign in and grant access in your browser.
   Select the same Google calendar you use in Outlook. Finally enable the synchronization checkbox.

Google Workspace administrators may need to allow the OAuth application. External apps in Testing can require
reauthorization after seven days; use the appropriate production/internal configuration for ongoing use.
See [Google's desktop OAuth instructions](https://developers.google.com/identity/protocols/oauth2/native-app).

**Behavior:** title, location, start and end are synchronized; notes, agenda, projects, attachments and participants
stay local. Initial discovery covers the past year and next two years; linked events remain tracked outside that
window. Recurring occurrences and invitations are imported, but must be edited in Outlook/Google. Personal,
non-recurring events without attendees support updates in both directions. SyncWork sends no invitations.
Meetings have an end field and an all-day option; the all-day end date is exclusive.

Sync runs every five minutes while unlocked, or through **Sync Now**. Disable the checkbox to stop all automatic
Google access. Sync runs in the background and shows its state under **Calendar Sync** at the bottom of the left menu
(click it to sync now); a meeting edited meanwhile keeps the edit, which the next sync sends. Conflicting edits wait in **Review Conflicts**;
you can keep Google or queue the local version for the next sync where permitted. Google cancellations preserve
local meeting notes and remove the event from the calendar. Local deletion does not delete Google's event and
suppresses re-import. Task due dates/work plans are not included in this meeting-only integration.

Credentials are stored only inside the encrypted vault (and therefore encrypted backups). **Disconnect** removes
local credentials; revoke Google access separately in your Google account if needed. Links are retained to prevent
duplicates, so reconnection requires the same account/calendar. Restoring a backup disables synchronization until
explicitly enabled again. No live Google connection is possible until the OAuth client is configured.

```powershell
# full test suite (Qt widgets run offscreen; tests never touch data/)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# a single test
.\.venv\Scripts\python.exe -m unittest tests.test_application.AttachmentTests.test_tampered_or_swapped_files_are_rejected -v

# regenerate the user guide / README screenshots from sample data
.\.venv\Scripts\python.exe preview.py syncwork\manual\images\en --lang en --width 1000
.\.venv\Scripts\python.exe preview.py syncwork\manual\images\tr --lang tr --width 1000
```

| Path | Purpose |
|---|---|
| `SyncWork.py` | Entry point: single-instance lock, language, sign-in loop |
| `syncwork/storage.py` | Encrypted in-memory vault, atomic writes, schema migrations |
| `syncwork/attachments.py` | Attachment encryption, file type checks, temporary copies |
| `syncwork/service.py` | Business rules, attachments, backup/restore, imports |
| `syncwork/mail.py`, `mail_ui.py` | E-mail through Microsoft 365 (sign-in, Graph sending) and its compose window and Settings section |
| `syncwork/ui.py` | PySide6 interface, attachment list, image/PDF/text/STEP/KiCad viewers |
| `syncwork/cad_views.py` | STEP 3D views, drawn in a separate process (cascadio, trimesh) |
| `syncwork/kicad_view.py` | KiCad schematic, board and footprint drawing without KiCad |
| `syncwork/i18n.py`, `lang_en.py` | Interface language; Turkish source text with an English catalogue |
| `syncwork/manual/` | In-app user guide (HTML) and its screenshots |
| `syncwork/assets/` | Logo and icons (SVG, `syncwork.ico` with the mark, `logo.ico` with the whole logo), made by `logo/make_logo.py`: change the colours at the top of that script and run it |
| `preview.py` | Renders screenshots from throwaway sample data |
| `tests/` | `test_application.py` (storage, attachment pack, migrations, backups, multi-project links, sorting, translations, UI), `test_review_fixes.py` (regression tests), `test_context_menus.py`, `test_cad_views.py`, `test_kicad_view.py`, `test_mail.py` (e-mail against a fake Microsoft server) |
| `main.spec` | PyInstaller spec for the one-file `SyncWork.exe`: bundles the assets and the manual, `logo.ico` as its icon, the version resource from `syncwork/__init__.py` |

**Translations:** user-facing text is written in Turkish and wrapped in `tr('…')`. Add the English text to
`syncwork/lang_en.py`. The tests fail if a `tr()` string has no English entry, and they also render every screen in English to
catch untranslated text.

## License

No license file has been added yet, so all rights are reserved by the author until one is chosen.
