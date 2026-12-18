"""Program updates from a shared folder or an https link, for both kinds of install: the Python source files and the
compiled one-file SyncWork.exe (PyInstaller, main.spec).

The update source (Settings → Program Güncelleme, kept in data/preferences.json) is either
- a folder holding a copy of the SyncWork program folder, e.g. on a network share; its version is read from its
  syncwork/__init__.py (never run), or
- an https link: a public GitHub repository (https://github.com/<owner>/<repo>[/tree/<branch>]: the version comes from
  its syncwork/__init__.py, the files from the repository's ZIP), or a latest.json file on a web server
  ({"version", "url" of the ZIP, "sha256" of the ZIP}, written by `python -m syncwork.updater pack <folder>`).
For the exe, the folder holds SyncWork.exe (its version is read from the file's Windows version resource) and a link
gives a latest.json with "exe" and "exe_sha256" (for a GitHub repository, the one attached to its latest Release).
When its version is newer than this one, the sidebar offers "Update to <version>". The exe build first copies or
downloads the new exe next to itself as SyncWork.exe.new (with a progress window), then exits and a small hidden batch
file waits for it, moves the new exe over the old one and starts it. The source install's update runs in a separate
process (`python -m syncwork.updater SOURCE TARGET PID`) once SyncWork has exited: a link's ZIP is downloaded (checked
against its SHA-256) and unpacked first; then the program files are copied into a staging folder (so a copy that fails
half-way, e.g. when the network drops, changes nothing), moved into place, requirements.txt is installed when it changed
and SyncWork starts again. data/, .venv/, logs/ and the other local folders are never copied or touched. Standard
library only: the update process must not load PySide6, whose files it may replace.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from http.client import HTTPException
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from . import __version__
from .i18n import load_language, preference, set_language, set_preference, tr

EXE = 'SyncWork.exe'


def frozen():
    """True in the compiled program (PyInstaller), which updates its exe instead of the source files."""
    return bool(getattr(sys, 'frozen', False))


PROGRAM = Path(sys.executable).resolve().parent if frozen() else Path(__file__).resolve().parent.parent   # what an update replaces
DEFAULT_SOURCE = r'Z:\Mühendislik\Kicad\EngineeringGUI\SyncWork'   # until another folder (or none) is saved
CHECK_MINUTES = 30      # how often a running SyncWork looks for a newer version
WAIT_SECONDS = 120      # how long the update process waits for SyncWork to exit
STAGING = '.update-staging'
BACKUP = '.update-backup'   # the files an update replaces, until all new ones are in place (put back on a failure)
DOWNLOAD = '.update-download'   # a link's ZIP and its unpacked files, inside the program folder while updating
MAX_DOWNLOAD = 500 * 1024 * 1024   # bytes a link's ZIP may have, packed and unpacked
CHECK_TIMEOUT = 20      # seconds a link may take to answer a version check
DOWNLOAD_TIMEOUT = 60   # seconds the download may stall
GITHUB = re.compile(r'^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/tree/([^?#\s]+?))?/?$', re.I)
SKIPPED_FOLDERS = {'data', 'logs', 'test-output', 'venv', 'build', 'dist', 'release', 'graphify-out', 'backups'}   # at the top, as are .* folders
SKIPPED_SUFFIXES = {'.pyc', '.pyo', '.wcal', '.wcalbak', '.lock', '.tmp', '.log', '.exe'}   # .exe: the compiled program next to the source
VERSION_LINE = re.compile(r'''^__version__\s*=\s*['"]([^'"]+)['"]''', re.M)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class UpdateError(Exception):
    """Why an update cannot be checked or done, as shown to the user (already translated)."""


class Cancelled(Exception):
    """The user stopped the download of a new exe."""


def version_key(text):
    """(1, 10, 0, 0) for '1.10.0', so versions compare as numbers; None for anything that is not a version."""
    text = str(text or '').strip()
    if not re.fullmatch(r'\d+(\.\d+){0,3}', text):
        return None
    parts = [int(part) for part in text.split('.')]
    return tuple(parts + [0] * (4 - len(parts)))


def is_newer(version, than=None):
    """True when `version` is a later version than `than` (the running one by default)."""
    new, old = version_key(version), version_key(__version__ if than is None else than)
    return new is not None and old is not None and new > old


def supported(executable=None):
    """The source install and the one-file exe can update themselves; a one-folder build (an _internal folder next to
    the exe) has more files than the exe to replace."""
    return not frozen() or not (Path(executable or sys.executable).resolve().parent / '_internal').is_dir()


def clean_source(text):
    """The folder as typed or pasted: white space and the quotes of Explorer's "Copy as path" removed."""
    return str(text or '').strip().strip('"').strip()


def source(folder):
    """The update folder saved in `folder`/preferences.json; DEFAULT_SOURCE until one is saved, '' for none."""
    value = preference(folder, 'update_source')
    return DEFAULT_SOURCE if value is None else clean_source(value)


def set_source(folder, text):
    """Save the update folder ('' turns update checks off)."""
    set_preference(folder, 'update_source', clean_source(text))


def is_link(text):
    """An internet address (anything with a scheme such as https://), not a folder."""
    return bool(re.match(r'^[a-z][a-z0-9+.-]+://', clean_source(text), re.I))


def same_folder(first, second):
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def read_version(source_text):
    """The version the update source offers (a folder or an https link). UpdateError when it cannot be read."""
    source_text = clean_source(source_text)
    if is_link(source_text):
        return release(source_text)['version']
    return exe_folder_version(source_text) if frozen() else folder_version(source_text)


def open_link(url, timeout):
    """urlopen for an https address (also after redirects); problems become UpdateError."""
    if not url.lower().startswith('https://'):
        raise UpdateError(tr('Yalnızca https:// ile başlayan linkler kullanılabilir.'))
    try:
        response = urlopen(Request(url, headers={'User-Agent': f'SyncWork/{__version__}'}), timeout=timeout)
    except HTTPError as exc:
        if exc.code == 404:
            raise UpdateError(tr('Linkte dosya bulunamadı (HTTP 404); adresi kontrol edin. GitHub deposu herkese açık olmalıdır.')) from None
        raise UpdateError(tr('Link açılamadı (HTTP {code}).', code=exc.code)) from None
    except (URLError, HTTPException, OSError, ValueError):
        raise UpdateError(tr('Linke ulaşılamadı; internet bağlantısını kontrol edin.')) from None
    if not str(response.geturl()).lower().startswith('https://'):
        response.close()
        raise UpdateError(tr('Link güvenli olmayan bir adrese yönlendirdi.'))
    return response


def fetch(url, limit=1024 * 1024):
    """The (small) content at `url`: a version file or latest.json."""
    try:
        with open_link(url, CHECK_TIMEOUT) as response:
            data = response.read(limit + 1)
    except (HTTPException, OSError):
        raise UpdateError(tr('Linke ulaşılamadı; internet bağlantısını kontrol edin.')) from None
    if len(data) > limit:
        raise UpdateError(tr('Linkteki sürüm bilgisi okunamadı; bir GitHub deposu veya latest.json dosyası gösterin.'))
    return data


def release(url):
    """What a link offers this install: {'version', 'file' (the ZIP's or the exe's address), 'sha256'}. For the source
    files a GitHub repository's version is read from its syncwork/__init__.py ('sha256' None: the https host is
    trusted); for the exe it is the latest.json attached to the repository's latest Release. Any other link must be a
    latest.json: "url"/"sha256" give the source ZIP, "exe"/"exe_sha256" the exe."""
    url = clean_source(url)
    match = GITHUB.match(url)
    if match and frozen():
        url = f'https://github.com/{match.group(1)}/{match.group(2)}/releases/latest/download/latest.json'
    elif match:
        owner, repo, ref = match.group(1), match.group(2), match.group(3) or 'HEAD'
        text = fetch(f'https://raw.githubusercontent.com/{owner}/{repo}/{ref}/syncwork/__init__.py').decode('utf-8', 'replace')
        found = VERSION_LINE.search(text)
        if not found or version_key(found.group(1)) is None:
            raise UpdateError(tr('Linkte SyncWork bulunamadı.'))
        return {'version': found.group(1).strip(), 'file': f'https://github.com/{owner}/{repo}/archive/{ref}.zip', 'sha256': None}
    if not url.lower().startswith('https://'):
        raise UpdateError(tr('Yalnızca https:// ile başlayan linkler kullanılabilir.'))
    name, hashed = ('exe', 'exe_sha256') if frozen() else ('url', 'sha256')
    try:
        data = json.loads(fetch(url).decode('utf-8-sig'))
        version = str(data['version']).strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        version = ''
    if version_key(version) is None:
        raise UpdateError(tr('Linkteki sürüm bilgisi okunamadı; bir GitHub deposu veya latest.json dosyası gösterin.'))
    address, digest = str(data.get(name) or '').strip(), str(data.get(hashed) or '').strip().lower()
    if not address or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise UpdateError(tr('Linkteki latest.json dosyasında SyncWork.exe yok; exe’yi pack komutuyla ekleyin.') if frozen() else
                          tr('Linkteki sürüm bilgisi okunamadı; bir GitHub deposu veya latest.json dosyası gösterin.'))
    return {'version': version, 'file': urljoin(url, address), 'sha256': digest}


def download(url, path, sha256=None, progress=lambda done, total: None, cancelled=lambda: False):
    """Save the file at `url` to `path` (at most MAX_DOWNLOAD bytes) and check its SHA-256 when one is given.
    `progress(done, total)` follows it (total 0 when the server does not say); Cancelled when `cancelled()`."""
    digest = hashlib.sha256()
    size = 0
    with open(path, 'wb') as out:
        try:
            with open_link(url, DOWNLOAD_TIMEOUT) as response:
                headers = getattr(response, 'headers', None)
                total = int(headers.get('Content-Length') or 0) if headers else 0
                while chunk := response.read(1024 * 1024):
                    if cancelled():
                        raise Cancelled()
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise UpdateError(tr('İndirilen dosya çok büyük.'))
                    digest.update(chunk)
                    out.write(chunk)
                    progress(size, total)
        except (HTTPException, OSError):
            raise UpdateError(tr('Linke ulaşılamadı; internet bağlantısını kontrol edin.')) from None
    if sha256 and digest.hexdigest() != sha256:
        raise UpdateError(tr('İndirilen dosya bozuk veya değiştirilmiş (SHA-256 tutmuyor).'))


def extract(archive, folder):
    """Unpack a downloaded ZIP into `folder` and return the program folder in it (the top or one of its folders, as in
    GitHub's <repo>-<branch>/). Names that would land outside `folder` and more than MAX_DOWNLOAD bytes are refused."""
    folder = Path(folder)
    try:
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if sum(entry.file_size for entry in entries) > MAX_DOWNLOAD:
                raise UpdateError(tr('İndirilen dosya çok büyük.'))
            for entry in entries:
                name = entry.filename.replace('\\', '/')
                parts = PurePosixPath(name).parts
                if name.startswith('/') or '..' in parts or (parts and ':' in parts[0]):
                    raise UpdateError(tr('İndirilen dosya bir ZIP değil veya bozuk.'))
            bundle.extractall(folder)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, ValueError):
        raise UpdateError(tr('İndirilen dosya bir ZIP değil veya bozuk.')) from None
    for root in [folder, *sorted(path for path in folder.iterdir() if path.is_dir())]:
        if (root / 'SyncWork.py').is_file() and (root / 'syncwork' / '__init__.py').is_file():
            return root
    raise UpdateError(tr('İndirilen dosyada SyncWork bulunamadı.'))


def exe_version(path):
    """The file version in an exe's Windows version resource ('1.2.0'; a fourth part only when it is not 0), or None."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes
    library = ctypes.WinDLL('version')
    library.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    library.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    library.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
    size = library.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    value, length = ctypes.c_void_p(), wintypes.UINT()
    if not library.GetFileVersionInfoW(str(path), 0, size, data) or \
       not library.VerQueryValueW(data, '\\', ctypes.byref(value), ctypes.byref(length)) or length.value < 52:
        return None
    info = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32 * 13)).contents   # VS_FIXEDFILEINFO
    if info[0] != 0xFEEF04BD:
        return None
    parts = [info[2] >> 16, info[2] & 0xFFFF, info[3] >> 16, info[3] & 0xFFFF]
    return '.'.join(map(str, parts if parts[3] else parts[:3]))


def exe_folder_version(folder):
    """The exe install's view of an update folder: the version of the SyncWork.exe in it."""
    folder = Path(clean_source(folder))
    try:
        if not folder.is_dir():
            raise UpdateError(tr('Güncelleme klasörü bulunamadı veya ağ sürücüsü bağlı değil.'))
        found = (folder / EXE).is_file()
    except OSError:
        raise UpdateError(tr('Güncelleme klasörü okunamadı.')) from None
    version = exe_version(folder / EXE) if found else None
    if version_key(version) is None:
        raise UpdateError(tr('Güncelleme klasöründe sürüm bilgisi olan bir SyncWork.exe bulunamadı.'))
    return version


def folder_version(folder):
    """The version of the SyncWork program in `folder`, read from its syncwork/__init__.py without running it.
    UpdateError when the folder cannot be reached or holds no SyncWork."""
    folder = Path(clean_source(folder))
    try:
        if not folder.is_dir():
            raise UpdateError(tr('Güncelleme klasörü bulunamadı veya ağ sürücüsü bağlı değil.'))
        found = (folder / 'SyncWork.py').is_file() and (folder / 'syncwork' / '__init__.py').is_file()
        match = found and VERSION_LINE.search((folder / 'syncwork' / '__init__.py').read_text(encoding='utf-8', errors='replace'))
    except OSError:
        raise UpdateError(tr('Güncelleme klasörü okunamadı.')) from None
    if not match or version_key(match.group(1)) is None:
        raise UpdateError(tr('Güncelleme klasöründe SyncWork bulunamadı.'))
    return match.group(1).strip()


def program_files(root):
    """Paths (relative to `root`) of the program files an update copies: everything except local folders (data, logs,
    test-output, .venv and other .* folders at the top), __pycache__, the vault's own files and links."""
    root = Path(root)
    found = []
    def fail(error):
        raise error
    for path, folders, files in os.walk(root, onerror=fail):
        here = Path(path)
        top = here == root
        folders[:] = sorted(name for name in folders if name != '__pycache__' and not (here / name).is_symlink()
                            and not (top and (name in SKIPPED_FOLDERS or name.startswith('.'))))
        for name in sorted(files):
            if Path(name).suffix.lower() not in SKIPPED_SUFFIXES and not (here / name).is_symlink():
                found.append((here / name).relative_to(root))
    return found


def replace(source_path, target):
    """os.replace, retried briefly: antivirus and indexers hold new files for a moment; read-only files are made writable."""
    for attempt in range(20):
        try:
            os.replace(source_path, target)
            return
        except PermissionError:
            if attempt == 19:
                raise
            try:
                os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            time.sleep(0.25)


def install(source_text, target, log=lambda text: None):
    """Update the program in `target` from the update source (a folder or an https link). Returns True when
    requirements.txt changed (the packages must be installed)."""
    if is_link(source_text):
        return install_link(clean_source(source_text), target, log)
    return install_folder(source_text, target, log)


def install_link(url, target, log=lambda text: None):
    """Download the link's ZIP into target/DOWNLOAD, unpack it there and install from it; the download goes either way."""
    offer = release(url)
    log(f'{url}: {offer["version"]} from {offer["file"]}')
    work = Path(target) / DOWNLOAD
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        download(offer['file'], work / 'SyncWork.zip', offer['sha256'])
        root = extract(work / 'SyncWork.zip', work / 'files')
        found = folder_version(root)
        if offer['sha256'] and version_key(found) != version_key(offer['version']):
            raise UpdateError(tr('İndirilen dosyadaki sürüm ({found}) linkteki sürüm bilgisiyle ({version}) aynı değil.', found=found, version=offer['version']))
        return install_folder(root, target, log)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install_folder(source_folder, target, log=lambda text: None):
    """Copy the program files from `source_folder` into `target`. They are copied into target/STAGING first, so a copy
    that fails half-way changes nothing; then they are moved into place. Files the new version no longer has are
    left alone. Returns True when requirements.txt changed (the packages must be installed)."""
    source_folder, target = Path(clean_source(source_folder)), Path(target)
    if same_folder(source_folder, target):
        raise UpdateError(tr('Güncelleme klasörü programın kendi klasörü olamaz.'))
    version = folder_version(source_folder)
    files = program_files(source_folder)
    log(f'{source_folder} -> {target}: {version}, {len(files)} files')
    staging = target / STAGING
    shutil.rmtree(staging, ignore_errors=True)
    try:
        for name in files:
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_folder / name, staging / name)
        if folder_version(staging) != version:
            raise UpdateError(tr('Güncelleme klasörü kopyalanırken değişti; daha sonra yeniden deneyin.'))
        requirements = target / 'requirements.txt'
        before = requirements.read_bytes() if requirements.exists() else b''
        move_into_place(files, staging, target, log)
        return (requirements.read_bytes() if requirements.exists() else b'') != before
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def move_into_place(files, staging, target, log=lambda text: None):
    """Move the staged files over the program's. Each file they replace waits in target/BACKUP until all are in place;
    if one cannot be moved (an antivirus holding it, say), the files already moved are put back and new ones removed,
    so the program is never left half old, half new."""
    backup = target / BACKUP
    shutil.rmtree(backup, ignore_errors=True)
    moved = []   # (name, whether an old file was kept in backup)
    try:
        for name in files:
            old = target / name
            old.parent.mkdir(parents=True, exist_ok=True)
            kept = old.exists()
            if kept:
                (backup / name).parent.mkdir(parents=True, exist_ok=True)
                replace(old, backup / name)
            moved.append((name, kept))
            replace(staging / name, old)
    except BaseException:
        lost = []
        for name, kept in reversed(moved):
            try:
                if kept:
                    replace(backup / name, target / name)
                else:
                    (target / name).unlink(missing_ok=True)
            except OSError:
                lost.append(name)
        if lost:   # keep what could not be put back where it can still be found
            log(f'could not restore {len(lost)} files; the old ones are in {backup}: {", ".join(lost)}')
        else:
            shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def interpreter(windowless=False):
    """(program, extra environment) to run Python as this venv without a console window: the base interpreter with
    __PYVENV_LAUNCHER__ (see cad_views.interpreter, and Baslat.bat for the windowless pythonw.exe)."""
    executable = Path(sys.executable)
    base = Path(getattr(sys, '_base_executable', '') or sys.executable)
    name = 'pythonw.exe' if windowless else 'python.exe'
    pick = lambda path: path.with_name(name) if os.name == 'nt' and path.with_name(name).exists() else path
    if os.name != 'nt' or os.path.normcase(os.path.abspath(base)) == os.path.normcase(os.path.abspath(executable)):
        return str(pick(executable)), {}
    return str(pick(base)), {'__PYVENV_LAUNCHER__': str(pick(executable))}


def launch(source_folder, target=None, pid=None):
    """The source install: start the update process; SyncWork must exit right afterwards. The update folder is read
    again first (a network share may have gone): UpdateError when it cannot be used. (The exe: fetch_exe, swap_exe.)"""
    target = Path(target or PROGRAM)
    if frozen():
        raise UpdateError(tr('Bu kurulum kendini güncelleyemez; yeni sürümü elle kurun.'))
    source_folder = clean_source(source_folder)
    version = read_version(source_folder)
    if not is_newer(version):
        raise UpdateError(tr('Güncelleme kaynağındaki sürüm ({version}) yüklü olandan yeni değil.', version=version))
    if not is_link(source_folder) and same_folder(source_folder, target):
        raise UpdateError(tr('Güncelleme klasörü programın kendi klasörü olamaz.'))
    program, extra = interpreter()
    env = dict(os.environ, PYTHONPATH=str(target) + os.pathsep + os.environ.get('PYTHONPATH', ''), **extra)
    command = [program, '-m', 'syncwork.updater', source_folder, str(target), str(os.getpid() if pid is None else pid)]
    flags = NO_WINDOW | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    try:   # out of a job that would end it together with SyncWork, where the job allows that
        return subprocess.Popen(command, cwd=str(target), env=env, close_fds=True,
                                creationflags=flags | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0))
    except OSError:
        return subprocess.Popen(command, cwd=str(target), env=env, close_fds=True, creationflags=flags)


def wait_for(pid, seconds=WAIT_SECONDS):
    """True once process `pid` has ended, False when it still runs after `seconds`."""
    if os.name != 'nt':
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
            time.sleep(0.2)
        return False
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
    if not handle:
        return True   # already gone
    try:
        return kernel.WaitForSingleObject(handle, int(seconds * 1000)) == 0
    finally:
        kernel.CloseHandle(handle)


def install_packages(target, log=lambda text: None):
    """Install the new requirements.txt into this venv (uv when it is on PATH, else pip). Returns '' or the error."""
    requirements = str(Path(target) / 'requirements.txt')
    program, extra = interpreter()
    env = dict(os.environ, **extra)
    uv = shutil.which('uv')
    if uv:
        env['VIRTUAL_ENV'] = sys.prefix
        command = [uv, 'pip', 'install', '-r', requirements]
    else:
        command = [program, '-m', 'pip', 'install', '-r', requirements]
    log(' '.join(command))
    try:
        result = subprocess.run(command, cwd=str(target), env=env, capture_output=True, text=True, errors='replace',
                                timeout=1800, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    log(result.stdout + result.stderr)
    return '' if result.returncode == 0 else (result.stderr or result.stdout).strip()[-1500:]


def restart(target):
    """Start SyncWork again, without a console window (as Baslat.bat does)."""
    program, extra = interpreter(windowless=True)
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return subprocess.Popen([program, str(Path(target) / 'SyncWork.py')], cwd=str(target), env=dict(os.environ, **extra),
                            close_fds=True, creationflags=flags)


def message(text):
    """Show a problem of the update process (which has no Qt window) in a Windows message box."""
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, 'SyncWork', 0x10 | 0x40000)   # MB_ICONERROR | MB_TOPMOST
    else:
        print(text, file=sys.stderr)


def copy_file(source_path, target, progress=lambda done, total: None, cancelled=lambda: False):
    """Copy a (large) file in pieces, so the copy can show progress and be cancelled."""
    total = os.path.getsize(source_path)
    done = 0
    with open(source_path, 'rb') as source_file, open(target, 'wb') as out:
        while chunk := source_file.read(4 * 1024 * 1024):
            if cancelled():
                raise Cancelled()
            out.write(chunk)
            done += len(chunk)
            progress(done, total)


def fetch_exe(source_text, target=None, progress=lambda done, total: None, cancelled=lambda: False):
    """The exe install: put the new SyncWork.exe next to the running one as SyncWork.exe.new, copied from the update
    folder or downloaded from the link (and checked against its SHA-256), then checked by its version resource.
    Returns its version. A failed or cancelled copy leaves nothing behind."""
    source_text, target = clean_source(source_text), Path(target or PROGRAM)
    part, new = target / (EXE + '.part'), target / (EXE + '.new')
    try:
        if is_link(source_text):
            offer = release(source_text)
            expected = offer['version']
            download(offer['file'], part, offer['sha256'], progress, cancelled)
        else:
            if same_folder(source_text, target):
                raise UpdateError(tr('Güncelleme klasörü programın kendi klasörü olamaz.'))
            expected = exe_folder_version(source_text)
            copy_file(Path(source_text) / EXE, part, progress, cancelled)
        found = exe_version(part)
        if version_key(found) != version_key(expected):
            raise UpdateError(tr('Gelen SyncWork.exe dosyasının sürümü ({found}) beklenenle ({version}) aynı değil.', found=found or '?', version=expected))
        if not is_newer(found):
            raise UpdateError(tr('Güncelleme kaynağındaki sürüm ({version}) yüklü olandan yeni değil.', version=found))
        replace(part, new)
        return found
    except OSError as exc:
        raise UpdateError(tr('Yeni sürüm alınamadı: {error}', error=exc)) from None
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


SWAP_SCRIPT = r"""@echo off
rem SyncWork update: wait until SyncWork has exited, put the new exe in place, start SyncWork again.
rem The paths come in SW_* environment variables, so this file stays ASCII whatever the folder names are.
set tries=0
:wait
tasklist /FI "PID eq %SW_PID%" /NH 2>nul | find "%SW_PID%" >nul
if errorlevel 1 goto move
set /a tries+=1
if %tries% geq 120 goto start
ping -n 2 127.0.0.1 >nul
goto wait
:move
set tries=0
:again
move /y "%SW_NEW%" "%SW_EXE%" >nul 2>&1
if not errorlevel 1 goto start
set /a tries+=1
if %tries% geq 60 goto start
ping -n 2 127.0.0.1 >nul
goto again
:start
start "" "%SW_EXE%"
(goto) 2>nul & del "%~f0"
"""


def process_path(pid):
    """The exe a running process was started from, or ''."""
    if os.name != 'nt':
        return ''
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ''
    try:
        size = wintypes.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        return name.value if kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, name, ctypes.byref(size)) else ''
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def exe_process():
    """The process to wait for before the exe can be replaced: a one-file build's bootloader (the parent process, the
    same exe, which ends after this one and holds the file until then), else this process."""
    try:
        parent = os.getppid()
        path = process_path(parent) if parent else ''
        if path and same_folder(path, sys.executable):
            return parent
    except Exception:
        pass
    return os.getpid()


def swap_exe(target=None, pid=None, folder=None):
    """The exe install, once fetch_exe() has put SyncWork.exe.new in place: start the hidden batch file that waits for
    SyncWork to exit, moves the new exe over the old one and starts SyncWork again. SyncWork must exit right after."""
    target = Path(target or PROGRAM)
    new, exe = target / (EXE + '.new'), target / EXE
    if not new.is_file():
        raise UpdateError(tr('Yeni sürüm alınamadı: {error}', error=new.name))
    pid = exe_process() if pid is None else pid
    script = Path(folder or tempfile.gettempdir()) / f'SyncWork-update-{os.getpid()}.bat'
    # The one-file exe's environment names its unpack folder (_PYI_*), which is deleted when it exits: the restarted exe
    # would look for its Python there ("Failed to load Python DLL"). Without them, and with PyInstaller's own switch, it
    # starts as a program of its own.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(('_PYI_', '_MEIPASS'))}
    env.update(PYINSTALLER_RESET_ENVIRONMENT='1', SW_PID=str(pid), SW_NEW=str(new), SW_EXE=str(exe))
    command = [os.environ.get('ComSpec') or 'cmd.exe', '/d', '/c', str(script)]
    flags = NO_WINDOW | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    try:
        script.write_bytes(SWAP_SCRIPT.replace('\n', '\r\n').encode('ascii'))
        try:
            return subprocess.Popen(command, cwd=str(target), env=env, close_fds=True,
                                    creationflags=flags | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0))
        except OSError:
            return subprocess.Popen(command, cwd=str(target), env=env, close_fds=True, creationflags=flags)
    except OSError as exc:   # nothing will swap the files: the new exe goes, so the next start does not report a failed swap
        for path in (new, script):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise UpdateError(tr('Güncelleme tamamlanamadı: {error}', error=exc)) from None


def clean_exe_update(target=None):
    """At the exe's start: remove what an update left. A SyncWork.exe.new still there means the last update could not
    replace the exe; its message is returned ('' otherwise)."""
    if not frozen():
        return ''
    target = Path(target or PROGRAM)
    failed = (target / (EXE + '.new')).exists()
    for name in (EXE + '.new', EXE + '.part'):
        try:
            (target / name).unlink(missing_ok=True)
        except OSError:
            pass
    return tr('Önceki güncelleme tamamlanamadı: SyncWork.exe değiştirilemedi. Güncellemeyi yeniden deneyin.') if failed else ''


def file_hash(path):
    """The SHA-256 of a file, read in pieces (an exe is about 90 MB)."""
    digest = hashlib.sha256()
    with open(path, 'rb') as source_file:
        while chunk := source_file.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def pack(output, program=None, exe=None):
    """For a web server or a GitHub Release: write SyncWork-<version>.zip (the program files an update copies, under
    SyncWork/), with `exe` also SyncWork-<version>.exe, and latest.json (version, file names, SHA-256s) into `output`.
    Upload them together; the update link is latest.json's address (or the GitHub repository)."""
    program, output = Path(program or PROGRAM).resolve(), Path(output).resolve()
    version = folder_version(program)
    if exe:
        found = exe_version(exe)
        if version_key(found) != version_key(version):
            raise UpdateError(tr('SyncWork.exe sürümü ({found}) kaynak kodla ({version}) aynı değil; exe’yi yeniden derleyin.', found=found or '?', version=version))
    output.mkdir(parents=True, exist_ok=True)
    archive = output / f'SyncWork-{version}.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
        for name in program_files(program):
            if not (program / name).resolve().is_relative_to(output):
                bundle.write(program / name, 'SyncWork/' + name.as_posix())
    info = {'version': version, 'url': archive.name, 'sha256': file_hash(archive)}
    files = [archive]
    if exe:
        copy = output / f'SyncWork-{version}.exe'
        shutil.copyfile(exe, copy)
        info.update(exe=copy.name, exe_sha256=file_hash(copy))
        files.append(copy)
    manifest = output / 'latest.json'
    manifest.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    return files + [manifest]


def main(argv=None):
    """python -m syncwork.updater SOURCE TARGET PID: wait for SyncWork (PID) to exit, update TARGET from SOURCE (a folder
    or an https link), install changed requirements and start SyncWork again. A failed update leaves the old version,
    which starts again. `python -m syncwork.updater pack [FOLDER]` writes the ZIP, the exe (dist/SyncWork.exe, when
    built) and latest.json for a web server or a GitHub Release into FOLDER (release/ by default)."""
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ['pack']:
        built = PROGRAM / 'dist' / EXE
        for path in pack(args[1] if len(args) > 1 else PROGRAM / 'release', exe=built if built.is_file() else None):
            print(path)
        return 0
    source_folder, target, pid = args[:3]
    target = Path(target)
    set_language(load_language(target / 'data'))
    lines = []
    log = lambda text: lines.append(f'{time.strftime("%H:%M:%S")} {text}')
    problem = ''
    if not wait_for(int(pid)):
        message(tr('SyncWork kapanmadı; güncelleme yapılmadı.'))
        return 1
    try:
        if install(source_folder, target, log):
            error = install_packages(target, log)
            if error:
                problem = tr('Program dosyaları güncellendi, ancak gerekli paketler kurulamadı. Uygulama açılmazsa Kurulum.bat dosyasını çalıştırın.') + '\n\n' + error
    except UpdateError as exc:
        problem = str(exc)
    except Exception as exc:
        log(traceback.format_exc())
        problem = tr('Güncelleme tamamlanamadı: {error}', error=exc)
    log(problem or 'done')
    try:
        (target / 'logs').mkdir(exist_ok=True)
        (target / 'logs' / f'update-{time.strftime("%Y%m%d-%H%M%S")}.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    except OSError:
        pass
    if problem:
        message(problem)
    restart(target)
    return 1 if problem else 0


if __name__ == '__main__':
    raise SystemExit(main())
