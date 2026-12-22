# ba_meta require api 9
# Copyright 2026 BSM (https://github.com/bsmpy). MIT License.
"""BSM Switcher: keep several BombSquad accounts on this device and switch between them with one tap,
without a restart where the game allows it, coming back to the same server.

Settings > Advanced > Plugins > BSM Switcher > Settings. Saved logins are strictly opt-in, stay on this
device (Windows: DPAPI; Android: the game's private folder) and are never logged, shown or sent anywhere.

Discord: https://discord.gg/Jhx2cQusMb
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

import _babase
import babase
import bascenev1 as bs
import bauiv1 as bui
from bauiv1lib.confirm import ConfirmWindow

plugman = dict(
    plugin_name="bsm_switcher",
    description="Keep several accounts on this device and switch with one tap. Opt-in, saved logins stay on the device.",
    external_url="https://github.com/bsmpy/bsm-plugins",
    authors=[
        {"name": "BSM", "email": "", "discord": "discord.gg/Jhx2cQusMb", "github": "bsmpy"},
    ],
    version="1.2.0",
)


# ==================================================================================================
# common/meta.py: Constants shared by all BSM plugins. Pure Python: no game imports.
# ==================================================================================================
# The BSM site. Every network call of every BSM plugin goes to this origin only.
SITE = 'https://bs.bsm.best'


# Shared folder of all BSM plugins, under the game's config directory.
SHARED_DIRNAME = 'bsm'

# The old monolithic plugin ("BSM Mod"): its data folder, module and plugin class path.
OLD_DIRNAME = 'bsm_plugin'
OLD_CLASS_PATH = 'bsm_plugin.BsmPlugin'

AUTOLINK_API_PATH = '/api/plugin/auto-link/'
REVOKE_API_PATH = '/api/plugin/revoke/'

# BSM game servers. The live list comes from <SITE>/api/plugin/servers/ (public); these are only the fallback
# used when the site cannot be reached.
BSM_GAME_HOST = '57.131.133.19'
BSM_TRY_SERVER = (BSM_GAME_HOST, 43227)        # BSM Try: try shop items, nothing is charged

# The seven plugins of the family (id -> display name).
BSM_FAMILY = {
    'bsm_switcher': 'BSM Switcher',
    'bsm_resources': 'BSM Resources',
    'bsm_shop': 'BSM Shop',
    'bsm_chat': 'BSM Chat',
    'bsm_servers': 'BSM Servers',
    'bsm_replays': 'BSM Replays',
    'bsm_plugins': 'BSM Plugins',
}

# Windows restart helper (run hidden by common.game.restart_game): waits until the game process has exited,
# then starts the same exe with the same arguments. Everything comes in through environment variables, so
# nothing is ever pasted into the command text. Kept here (pure) so the unit tests can run it.
RESTART_PS = ('Wait-Process -Id ([int]$env:BSM_RESTART_PID) -Timeout 40 -ErrorAction SilentlyContinue; '
              'Start-Sleep -Milliseconds 700; '
              'if ($env:BSM_RESTART_ARGS) { Start-Process -FilePath $env:BSM_RESTART_EXE '
              '-ArgumentList $env:BSM_RESTART_ARGS -WorkingDirectory $env:BSM_RESTART_CWD } '
              'else { Start-Process -FilePath $env:BSM_RESTART_EXE -WorkingDirectory $env:BSM_RESTART_CWD }')


# ==================================================================================================
# common/storage.py: Files on disk: atomic writes, JSON helpers, and the protected store for secrets. Pure Python: no game imports.
# ==================================================================================================
_MAGIC_DPAPI = b'BSM1D\n'
_MAGIC_PRIVATE = b'BSM1P\n'
_DPAPI_ENTROPY = b'BSM plugins secret store v1'

# reasons a SecretStore can be 'none' (English UI strings; translated in i18n)
REASON_NO_DPAPI = 'Windows encryption (DPAPI) is not available on this PC.'
REASON_SHARED_STORAGE = 'The game keeps its settings on shared storage on this device, where other apps could read them.'
REASON_UNKNOWN_LOCATION = 'The game folder on this device could not be confirmed as private.'
REASON_PERMISSIONS = 'The storage folder on this device cannot be made private.'
REASON_PLATFORM = 'This feature works on Windows and Android only.'


def ensure_dir(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        return True
    except OSError:
        return False


def atomic_write_bytes(path: str, data: bytes, private: bool = False) -> None:
    """Write through a temp file + os.replace, so a crash never leaves a half-written file."""
    ensure_dir(os.path.dirname(path))
    tmp = path + '.tmp'
    if private:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    else:
        with open(tmp, 'wb') as f:
            f.write(data)
    os.replace(tmp, path)


def read_json(path: str, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path: str, obj) -> bool:
    try:
        atomic_write_bytes(path, json.dumps(obj, ensure_ascii=False, indent=1).encode('utf-8'))
        return True
    except OSError:
        return False


def remove_file(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except OSError:
        return False


# ----------------------------------------------------------------------------------- Windows DPAPI
_DPAPI_API: dict = {}


def _dpapi_api() -> dict:
    """ctypes pieces for DPAPI, made once and kept (the game warns about objects that pile up as garbage)."""
    if not _DPAPI_API:
        import ctypes
        from ctypes import wintypes

        class DataBlob(ctypes.Structure):
            _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

        kernel32 = ctypes.windll.kernel32
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        _DPAPI_API.update(ctypes=ctypes, blob=DataBlob, crypt32=ctypes.windll.crypt32, kernel32=kernel32)
    return _DPAPI_API


def dpapi(data: bytes, protect: bool, entropy: bytes | None = None) -> bytes | None:
    """CryptProtectData / CryptUnprotectData for the current Windows user. None when it fails or off Windows."""
    if os.name != 'nt':
        return None
    try:
        api = _dpapi_api()
        ctypes, blob_type = api['ctypes'], api['blob']
        char_p = ctypes.POINTER(ctypes.c_char)
        inb = blob_type(len(data), ctypes.cast(ctypes.c_char_p(data), char_p))
        ent_ref = None
        if entropy:
            ent = blob_type(len(entropy), ctypes.cast(ctypes.c_char_p(entropy), char_p))
            ent_ref = ctypes.byref(ent)
        out = blob_type()
        fn = api['crypt32'].CryptProtectData if protect else api['crypt32'].CryptUnprotectData
        if not fn(ctypes.byref(inb), None, ent_ref, None, None, 0x1, ctypes.byref(out)):   # 0x1 = no UI
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            api['kernel32'].LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
    except Exception:
        return None


def dpapi_available() -> bool:
    blob = dpapi(b'probe', True, _DPAPI_ENTROPY)
    return blob is not None and dpapi(blob, False, _DPAPI_ENTROPY) == b'probe'


# ----------------------------------------------------------------------------------- Android private storage
_ANDROID_PRIVATE_PREFIXES = ('/data/data/', '/data/user/', '/data/user_de/')
_ANDROID_SHARED_PREFIXES = ('/storage/', '/sdcard', '/mnt/', '/external_sd', '/emmc')
_ANDROID_SHARED_PARTS = ('/Android/data/', '/Android/media/', '/Android/obb/')


def android_private_verdict(path: str, external_roots=()) -> tuple[bool, str]:
    """(ok, reason) for keeping secrets under `path` on Android.

    ok only when the real path is inside the app's private data area (/data/data/<pkg>/... or
    /data/user/<n>/<pkg>/...). Anything on shared / external storage, or anywhere unknown, is refused.
    """
    try:
        # Symlinks matter on Android (/sdcard -> /storage/emulated/0, /data/data -> /data/user/0). On
        # Windows this function is only reached by the unit tests, where realpath would add a drive letter.
        real = path if os.name == 'nt' else os.path.realpath(path)
    except OSError:
        return False, REASON_UNKNOWN_LOCATION
    norm = real.replace('\\', '/')
    if not norm.endswith('/'):
        norm += '/'
    for root in external_roots or ():
        if not root:
            continue
        r = str(root).replace('\\', '/').rstrip('/') + '/'
        if norm.startswith(r):
            return False, REASON_SHARED_STORAGE
    if norm.startswith(_ANDROID_SHARED_PREFIXES) or any(p in norm for p in _ANDROID_SHARED_PARTS):
        return False, REASON_SHARED_STORAGE
    if not norm.startswith(_ANDROID_PRIVATE_PREFIXES):
        return False, REASON_UNKNOWN_LOCATION
    return True, ''


def _owner_only(path: str) -> bool:
    """True when group / others have no access to path (POSIX)."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode) & 0o077 == 0
    except OSError:
        return False


class SecretStore:
    """Decides whether secrets may be stored on this device, and reads / writes them.

    kind: 'dpapi' (Windows), 'private' (Android private storage) or 'none' (nothing is ever stored).
    reason: why kind is 'none' (one of the REASON_* strings), '' otherwise.
    """

    def __init__(self, platform: str, base_dir: str, external_roots=(), dpapi_ok: bool | None = None):
        self.platform = platform
        self.base_dir = base_dir
        self.external_roots = tuple(external_roots or ())
        self.kind = 'none'
        self.reason = REASON_PLATFORM
        if platform == 'windows':
            ok = dpapi_available() if dpapi_ok is None else dpapi_ok
            self.kind, self.reason = ('dpapi', '') if ok else ('none', REASON_NO_DPAPI)
        elif platform == 'android':
            ok, why = android_private_verdict(base_dir, self.external_roots)
            self.kind, self.reason = ('private', '') if ok else ('none', why)

    @property
    def available(self) -> bool:
        return self.kind != 'none'

    def _private_dir_ready(self, directory: str) -> bool:
        """Android: (re)check the folder is private and owner-only right before touching a secret in it."""
        ok, why = android_private_verdict(directory, self.external_roots)
        if not ok:
            self.kind, self.reason = 'none', why
            return False
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            os.chmod(directory, 0o700)
        except OSError:
            pass
        if not _owner_only(directory):
            self.kind, self.reason = 'none', REASON_PERMISSIONS
            return False
        return True

    def save(self, path: str, data: bytes) -> bool:
        """Store data protected. False (and nothing written) when that is not possible."""
        if self.kind == 'dpapi':
            blob = dpapi(data, True, _DPAPI_ENTROPY)
            if blob is None:
                return False
            try:
                atomic_write_bytes(path, _MAGIC_DPAPI + blob)
                return True
            except OSError:
                return False
        if self.kind == 'private':
            if not self._private_dir_ready(os.path.dirname(path)):
                return False
            try:
                atomic_write_bytes(path, _MAGIC_PRIVATE + data, private=True)
                os.chmod(path, 0o600)
            except OSError:
                return False
            if not _owner_only(path):
                remove_file(path)
                self.kind, self.reason = 'none', REASON_PERMISSIONS
                return False
            return True
        return False

    def load(self, path: str) -> bytes | None:
        """The stored data, or None (missing, unreadable, wrong kind for this device, or tampered)."""
        if self.kind == 'none':
            return None
        try:
            with open(path, 'rb') as f:
                raw = f.read()
        except OSError:
            return None
        if self.kind == 'dpapi' and raw.startswith(_MAGIC_DPAPI):
            return dpapi(raw[len(_MAGIC_DPAPI):], False, _DPAPI_ENTROPY)
        if self.kind == 'private' and raw.startswith(_MAGIC_PRIVATE):
            if not self._private_dir_ready(os.path.dirname(path)):
                return None
            return raw[len(_MAGIC_PRIVATE):]
        return None

    def load_json(self, path: str):
        raw = self.load(path)
        if raw is None:
            return None
        try:
            return json.loads(raw.decode('utf-8'))
        except ValueError:
            return None

    def save_json(self, path: str, obj) -> bool:
        return self.save(path, json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def load_old_dpapi(self, path: str) -> bytes | None:
        """A raw DPAPI blob written by the old BSM Mod (no header, no entropy). Windows only."""
        if self.kind != 'dpapi':
            return None
        try:
            with open(path, 'rb') as f:
                raw = f.read()
        except OSError:
            return None
        if not raw or raw.startswith((_MAGIC_DPAPI, _MAGIC_PRIVATE)):
            return None
        return dpapi(raw, False, None)


# ==================================================================================================
# common/shared.py: State shared by all BSM plugins: one folder under the game's config directory. Pure Python: no game imports.
# ==================================================================================================
class BsmPaths:
    """All paths of the shared BSM folder (and of the old plugin's folder, for migration)."""

    def __init__(self, config_dir: str):
        self.config_dir = os.path.abspath(config_dir)
        self.base = os.path.join(self.config_dir, SHARED_DIRNAME)
        self.old = os.path.join(self.config_dir, OLD_DIRNAME)
        self.shared_json = os.path.join(self.base, 'shared.json')
        self.link_file = os.path.join(self.base, 'link.bin')
        self.old_token_file = os.path.join(self.old, 'token.bin')
        self.old_accounts_file = os.path.join(self.old, 'accounts.bin')
        self.old_ui_file = os.path.join(self.old, 'ui.json')

    def plugin_dir(self, plugin_id: str) -> str:
        """Folder of one plugin: 'bsm_switcher' -> <base>/switcher."""
        name = plugin_id[4:] if plugin_id.startswith('bsm_') else plugin_id
        return os.path.join(self.base, name)


class SharedState:
    """Small JSON dict in shared.json. Every write re-reads the file first, because each BSM plugin is a
    separate single file with its own copy of this class."""

    def __init__(self, path: str):
        self.path = path

    def all(self) -> dict:
        d = read_json(self.path, {})
        return d if isinstance(d, dict) else {}

    def get(self, key: str, default=None):
        return self.all().get(key, default)

    def set(self, key: str, value) -> None:
        d = self.all()
        if value is None:
            d.pop(key, None)
        else:
            d[key] = value
        ensure_dir(os.path.dirname(self.path))
        write_json(self.path, d)


class LinkStore:
    """The one BSM account link used by all BSM plugins: a plugin token per game account.

    Tokens are secrets: kept through SecretStore only, never logged, sent only to the BSM site in the
    X-BSM-Plugin header (see net.site_request). When SecretStore cannot protect them on this device they
    live in memory for this game run only.
    """

    LEGACY_KEY = '_legacy'

    def __init__(self, paths: BsmPaths, secret: SecretStore):
        self._paths = paths
        self._secret = secret
        self._cache: dict | None = None
        self._stamp = None

    def _file_stamp(self):
        try:
            st = os.stat(self._paths.link_file)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def tokens(self) -> dict:
        stamp = self._file_stamp()
        if self._cache is not None and (stamp == self._stamp or not self._secret.available):
            return self._cache
        d = self._secret.load_json(self._paths.link_file)
        self._cache = {str(k): str(v) for k, v in d.items() if v} if isinstance(d, dict) else {}
        self._stamp = stamp
        return self._cache

    def _write(self, d: dict) -> bool:
        self._cache = dict(d)
        if not self._secret.available:
            return False                    # memory only on this device
        if not d:
            try:
                os.remove(self._paths.link_file)
            except OSError:
                pass
            self._stamp = None
            return True
        ok = self._secret.save_json(self._paths.link_file, d)
        self._stamp = self._file_stamp()
        return ok

    def token_for(self, account_key: str) -> str | None:
        """The plugin token of this game account ('' = signed out -> None)."""
        d = self.tokens()
        if not account_key:
            return None
        if account_key in d:
            return d[account_key]
        if self.LEGACY_KEY in d:            # a single link made before links were per account
            d = dict(d)
            d[account_key] = d.pop(self.LEGACY_KEY)
            self._write(d)
            return d[account_key]
        return None

    def set_token(self, account_key: str, token: str | None) -> bool:
        if not account_key:
            return False
        d = dict(self.tokens())
        if token:
            d[account_key] = str(token)
        else:
            d.pop(account_key, None)
        return self._write(d)

    def linked_keys(self) -> set:
        """Account keys that have a link (no secrets)."""
        return {k for k in self.tokens() if k != self.LEGACY_KEY}

    def import_old(self) -> int:
        """Copy the old BSM Mod link (bsm_plugin/token.bin, Windows DPAPI) when we have none yet.
        Returns how many links were imported. The old file is left untouched."""
        if not self._secret.available or self.tokens():
            return 0
        raw = self._secret.load_old_dpapi(self._paths.old_token_file)
        if not raw:
            return 0
        try:
            txt = raw.decode('utf-8')
        except UnicodeDecodeError:
            return 0
        d: dict = {}
        if txt.startswith('{'):
            try:
                d = {str(k): str(v) for k, v in json.loads(txt).items() if v}
            except ValueError:
                d = {}
        elif txt.strip():
            d = {self.LEGACY_KEY: txt.strip()}
        if not d:
            return 0
        return len(d) if self._write(d) else 0


def migrate_from_bsm_mod(paths: BsmPaths, secret: SecretStore, state: SharedState) -> dict:
    """One-time carry-over of shared things from the old BSM Mod folder. Safe to call from every plugin at
    every start: it does its work once (flag in shared.json). Returns a summary without any secrets."""
    done = state.get('migrated_from_bsm_mod')
    if isinstance(done, dict):
        return done
    summary = {'at': int(time.time()), 'old_folder': os.path.isdir(paths.old), 'links': 0}
    if summary['old_folder']:
        ensure_dir(paths.base)
        summary['links'] = LinkStore(paths, secret).import_old()
    state.set('migrated_from_bsm_mod', summary)
    return summary


# ==================================================================================================
# common/i18n.py: UI language of the BSM plugins: follows the game language. Pure Python: no game imports.
# ==================================================================================================
LANG_ORDER = ('ru', 'tr', 'ar', 'es')
STRINGS: dict[str, tuple] = {}

_language_source: list[Callable[[], str]] = [lambda: 'English']


def set_language_source(fn: Callable[[], str]) -> None:
    """The game glue passes a call that returns the game's current language name."""
    _language_source[0] = fn


def lang_code(game_language: str | None = None) -> str:
    """Game language name ('Russian', 'SpanishLatinAmerica', ...) -> 'ru' | 'tr' | 'ar' | 'es' | 'en'."""
    if game_language is None:
        try:
            game_language = _language_source[0]()
        except Exception:
            game_language = 'English'
    name = str(game_language or '').lower()
    for prefix, code in (('russian', 'ru'), ('turkish', 'tr'), ('arabic', 'ar'), ('spanish', 'es')):
        if name.startswith(prefix):
            return code
    return 'en'


def tr(text: str, lang: str | None = None) -> str:
    """text in the UI language (English when there is no translation)."""
    code = lang or lang_code()
    if code == 'en':
        return text
    row = STRINGS.get(text)
    if not row:
        return text
    try:
        return row[LANG_ORDER.index(code)] or text
    except (ValueError, IndexError):
        return text


STRINGS.update({
    'MB': ('МБ', 'MB', 'م.ب', 'MB'),
    'KB': ('КБ', 'KB', 'ك.ب', 'KB'),
})


# ==================================================================================================
# common/net.py: HTTP for the BSM plugins: BSM site only, size-capped, no redirects off the site. Pure Python: no game imports.
# ==================================================================================================
class NetError(Exception):
    """A request failed. code: 'host' | 'redirect' | 'too_big' | 'json' | 'network' | 'http_<status>'.

    For an HTTP error the site's JSON answer (if any) is kept in .body, so callers can read the site's own
    reason, e.g. {"ok": false, "error": "not_enough"}. .reason is that "error" string or ''."""

    def __init__(self, code: str, body: dict | None = None):
        super().__init__(code)
        self.code = code
        self.body = body if isinstance(body, dict) else None

    @property
    def reason(self) -> str:
        return str((self.body or {}).get('error') or '')

    @property
    def status(self) -> int:
        return int(self.code[5:]) if self.code.startswith('http_') else 0


def site_url(site: str, url_or_path: str) -> str:
    """Absolute URL on the site. Raises NetError('host') for anything that is not under <site>/."""
    url = str(url_or_path or '')
    if url.startswith('/') and not url.startswith('//'):
        url = site.rstrip('/') + url
    if not url.startswith(site.rstrip('/') + '/'):
        raise NetError('host')
    return url


class _StayOnSite(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that leave the site (they would carry our headers to another host)."""

    def __init__(self, site: str):
        self._prefix = site.rstrip('/') + '/'

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not str(newurl).startswith(self._prefix):
            raise NetError('redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _error_body(exc) -> dict | None:
    """The small JSON body of an HTTP error answer, or None. Never more than 64 KB is read."""
    try:
        raw = exc.read(65536)
        out = json.loads(raw.decode('utf-8'))
        return out if isinstance(out, dict) else None
    except Exception:
        return None


def _open(site: str, req: urllib.request.Request, timeout: float, context):
    handlers: list = [_StayOnSite(site)]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    opener = urllib.request.build_opener(*handlers)
    try:
        resp = opener.open(req, timeout=timeout)
    except NetError:
        raise
    except urllib.error.HTTPError as exc:
        raise NetError('http_%d' % exc.code, _error_body(exc)) from None
    except Exception:
        raise NetError('network') from None
    finally:
        for h in opener.handlers:       # opener <-> handlers is a loop the game's memory check would complain about
            h.parent = None
    if not str(resp.geturl()).startswith(site.rstrip('/') + '/'):
        resp.close()
        raise NetError('redirect')
    return resp


def http_get(site: str, url_or_path: str, max_bytes: int, timeout: float = 20.0, context=None,
             user_agent: str = 'BSM-Plugins') -> bytes:
    """GET a file from the site. Raises NetError; never returns more than max_bytes."""
    url = site_url(site, url_or_path)
    req = urllib.request.Request(url, headers={'User-Agent': user_agent})
    with _open(site, req, timeout, context) as resp:
        try:
            data = resp.read(max_bytes + 1)
        except Exception:
            raise NetError('network') from None
    if len(data) > max_bytes:
        raise NetError('too_big')
    return data


def http_json(site: str, url_or_path: str, body: dict | None = None, token: str | None = None,
              timeout: float = 8.0, context=None, user_agent: str = 'BSM-Plugins',
              max_bytes: int = 2 * 1024 * 1024) -> dict:
    """GET (or POST json) -> dict. The plugin token, when given, is sent to the site only (X-BSM-Plugin)."""
    url = site_url(site, url_or_path)
    headers = {'User-Agent': user_agent}
    raw = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        raw = json.dumps(body).encode('utf-8')
    if token:
        headers['X-BSM-Plugin'] = token
    req = urllib.request.Request(url, data=raw, headers=headers, method='POST' if raw is not None else 'GET')
    with _open(site, req, timeout, context) as resp:
        try:
            data = resp.read(max_bytes + 1)
        except Exception:
            raise NetError('network') from None
    if len(data) > max_bytes:
        raise NetError('too_big')
    try:
        out = json.loads(data.decode('utf-8'))
    except ValueError:
        raise NetError('json') from None
    if not isinstance(out, dict):
        raise NetError('json')
    return out


def http_upload(site: str, path: str, data: bytes, token: str | None, headers: dict | None = None,
                timeout: float = 60.0, context=None, user_agent: str = 'BSM-Plugins',
                max_bytes: int = 256 * 1024) -> dict:
    """POST raw bytes (application/octet-stream) to the site -> its JSON answer. Same rules as http_json."""
    url = site_url(site, path)
    head = {'User-Agent': user_agent, 'Content-Type': 'application/octet-stream'}
    for k, v in (headers or {}).items():
        head[str(k)] = str(v)
    if token:
        head['X-BSM-Plugin'] = token
    req = urllib.request.Request(url, data=bytes(data), headers=head, method='POST')
    with _open(site, req, timeout, context) as resp:
        try:
            raw = resp.read(max_bytes + 1)
        except Exception:
            raise NetError('network') from None
    if len(raw) > max_bytes:
        raise NetError('too_big')
    try:
        out = json.loads(raw.decode('utf-8'))
    except ValueError:
        raise NetError('json') from None
    if not isinstance(out, dict):
        raise NetError('json')
    return out


# ==================================================================================================
# common/game.py: Glue between the BSM foundation and the game (BombSquad 1.7.62, api 9). Imports the game modules.
# ==================================================================================================
# The game's own message colours.
COLOR_OK = (0.0, 1.0, 0.0)
COLOR_INFO = (1.0, 1.0, 1.0)
COLOR_WARN = (1.0, 0.5, 0.0)
COLOR_ERROR = (1.0, 0.0, 0.0)

_SITE = [SITE]        # one-element list: the dev test rig can point it at a local mock server


def site() -> str:
    return _SITE[0]


def platform_name() -> str:
    """'windows' | 'android' | 'linux' | 'mac' | 'ios' | 'other'."""
    try:
        name = str(getattr(babase.app.env.platform, 'name', babase.app.env.platform)).lower()
    except Exception:
        return 'other'
    for key in ('windows', 'android', 'linux', 'mac', 'ios'):
        if key in name:
            return key
    return 'other'


def _android_external_roots() -> tuple:
    roots = []
    try:
        fn = getattr(_babase, 'android_get_external_files_dir', None)
        if fn is not None:
            val = fn()
            if val:
                roots.append(str(val))
    except Exception:
        pass
    return tuple(roots)


def say(text: str, kind: str = 'info') -> None:
    """A screen message in the game's own style ('ok' green, 'warn' orange, 'error' red + error sound)."""
    color = {'ok': COLOR_OK, 'warn': COLOR_WARN, 'error': COLOR_ERROR}.get(kind, COLOR_INFO)
    try:
        bui.screenmessage(text, color=color)
        if kind == 'error':
            bui.getsound('error').play()
    except Exception:
        pass


def logic_call(call: Callable[[], Any]) -> None:
    """Run call on the game's logic thread (safe from any thread)."""
    babase.pushcall(call, from_other_thread=True)


def run_bg(work: Callable[[], Any], done: Callable[[Any], Any] | None = None) -> None:
    """work() in a background thread; done(result or the Exception) back on the logic thread."""
    def runner() -> None:
        try:
            res = work()
        except Exception as exc:        # handed to done(); nothing is printed
            res = exc
        if done is not None:
            logic_call(lambda: done(res))

    threading.Thread(target=runner, daemon=True).start()


def registry() -> dict:
    """One dict shared by every BSM plugin file loaded in this game run (each file has its own copy of
    this code, so module globals are not shared)."""
    holder = sys.modules.get('_bsm_shared_registry')
    if holder is None:
        import types
        holder = types.ModuleType('_bsm_shared_registry')
        holder.data = {}        # type: ignore[attr-defined]
        sys.modules['_bsm_shared_registry'] = holder
    return holder.data          # type: ignore[attr-defined]


def monolith_active() -> bool:
    """True when the old all-in-one BSM Mod is enabled and loaded: the new plugins then stay passive."""
    try:
        specs = babase.app.plugins.plugin_specs
        for class_path, spec in specs.items():
            if class_path == OLD_CLASS_PATH or class_path.endswith('.BsmPlugin'):
                if spec.enabled and spec.plugin is not None:
                    return True
    except Exception:
        pass
    return False


def account_tag() -> str | None:
    """Tag (name) of the signed-in V2 account, or None."""
    try:
        p = babase.app.plus.accounts.primary
        if p is None:
            return None
        with p:
            return str(p.tag)
    except Exception:
        return None


def account_key() -> str:
    """Stable key of the signed-in account (its id, else its tag); '' when signed out."""
    try:
        p = babase.app.plus.accounts.primary
        if p is None:
            return ''
        with p:
            return str(getattr(p, 'accountid', None) or p.tag)
    except Exception:
        return ''


def host_info():
    """Info about the server we are connected to, or None."""
    try:
        return bs.get_connection_to_host_info_2()
    except Exception:
        return None


def join_server(host: str, port: int) -> None:
    try:
        if host_info() is not None:
            bs.disconnect_from_host()
            babase.apptimer(0.6, lambda: bs.connect_to_party(host, port))
            return
    except Exception:
        pass
    bs.connect_to_party(host, port)


def signed_in() -> bool:
    try:
        return babase.app.plus.accounts.primary is not None
    except Exception:
        return False


def send_chat(text: str) -> bool:
    """Send one line to the chat of the server we are on. False when not connected."""
    if host_info() is None and bs.get_foreground_host_session() is None:
        return False
    try:
        bs.chatmessage(str(text)[:300])
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------------------- quit / restart
_GAME_EXE: list = []


def game_exe() -> str | None:
    """Path of the running game executable (Windows desktop builds only). Looked up once."""
    if _GAME_EXE:
        return _GAME_EXE[0]
    exe = None
    if os.name == 'nt':
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(2048)
            ctypes.windll.kernel32.GetModuleFileNameW(None, buf, 2048)
            if buf.value.lower().endswith('.exe') and os.path.exists(buf.value):
                exe = buf.value
        except Exception:
            exe = None
    _GAME_EXE.append(exe)
    return exe


def _command_line_args() -> list[str]:
    """Arguments the game was started with (without the exe), so a restart keeps e.g. --config-dir."""
    try:
        import ctypes
        from ctypes import wintypes
        ctypes.windll.kernel32.GetCommandLineW.restype = wintypes.LPCWSTR
        ctypes.windll.shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
        ctypes.windll.shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        argc = ctypes.c_int(0)
        argv = ctypes.windll.shell32.CommandLineToArgvW(ctypes.windll.kernel32.GetCommandLineW(),
                                                        ctypes.byref(argc))
        return [argv[i] for i in range(1, argc.value)]
    except Exception:
        return []


def can_restart() -> bool:
    """True when the game can be reopened by itself after quitting (Windows)."""
    return game_exe() is not None


def restart_game() -> bool:
    """Quit and reopen the game (Windows): a hidden helper waits for this process to exit, then starts the
    same exe with the same arguments. False when that is not possible here (the caller then just quits)."""
    exe = game_exe()
    if not exe:
        return False
    try:
        env = dict(os.environ)
        env['BSM_RESTART_PID'] = str(os.getpid())
        env['BSM_RESTART_EXE'] = exe
        env['BSM_RESTART_CWD'] = os.getcwd()
        env['BSM_RESTART_ARGS'] = subprocess.list2cmdline(_command_line_args())
        subprocess.Popen(['powershell', '-NoProfile', '-WindowStyle', 'Hidden', '-Command', RESTART_PS], env=env,
                         creationflags=0x00000200 | 0x08000000, close_fds=True)   # new group, no window
    except Exception:
        return False
    babase.apptimer(0.8, quit_game)
    return True


def quit_game() -> None:
    """The game's own quit call (a real exit, so files are reloaded on the next start)."""
    try:
        babase.quit(confirm=False, quit_type=babase.QuitType.HARD)
    except Exception:
        babase.quit()


# ----------------------------------------------------------------------------------- per-plugin context
class BsmContext:
    """Everything a BSM plugin needs from the shared foundation. One per plugin file, made in on_app_running."""

    current: Any = None         # the one of this plugin file

    def __init__(self, plugin_id: str, version: str, plugin_file: str):
        BsmContext.current = self
        self.plugin_id = plugin_id
        self.name = BSM_FAMILY.get(plugin_id, plugin_id)
        self.version = version
        self.plugin_file = os.path.abspath(plugin_file)
        self.platform = platform_name()
        self.paths = BsmPaths(babase.app.env.config_directory)
        ensure_dir(self.paths.base)
        self.dir = self.paths.plugin_dir(plugin_id)
        ensure_dir(self.dir)
        self.secret = SecretStore(self.platform, self.paths.base, external_roots=_android_external_roots())
        self.state = SharedState(self.paths.shared_json)
        self.links = LinkStore(self.paths, self.secret)
        self.passive = monolith_active()
        self.update: dict | None = None             # verified newer release, when one is known
        self.update_installed: str | None = None    # version installed in this run (restart pending)
        set_language_source(lambda: babase.app.lang.language)
        try:
            migrate_from_bsm_mod(self.paths, self.secret, self.state)
        except Exception:
            pass
        registry().setdefault('plugins', {})[plugin_id] = version

    # ---- coexistence with the old BSM Mod
    def coexistence_notice(self) -> None:
        """Tell the player once (ever) that the new plugins stay off while BSM Mod is enabled."""
        if not self.passive:
            if self.state.get('monolith_notice_shown'):
                self.state.set('monolith_notice_shown', None)
            return
        if self.state.get('monolith_notice_shown') or registry().get('monolith_notice_run'):
            return
        registry()['monolith_notice_run'] = True
        self.state.set('monolith_notice_shown', int(time.time()))
        babase.apptimer(6.0, lambda: say(tr('BSM Mod is on, so the separate BSM plugins stay off. '
                                            'Turn BSM Mod off in Settings > Plugins to use them.'), 'warn'))

    # ---- BSM account link
    def link_token(self) -> str | None:
        return self.links.token_for(account_key())

    def ssl_context(self):
        try:
            return babase.app.net.sslcontext
        except Exception:
            return None

    def user_agent(self) -> str:
        return 'BSM-%s/%s' % (self.name.replace('BSM ', ''), self.version)

    def site_json(self, path: str, done: Callable[[Any], Any], body: dict | None = None,
                  auth: bool = False) -> None:
        """GET / POST json on the BSM site in the background; done(dict | NetError) on the logic thread."""
        token = self.link_token() if auth else None
        base, ctx, agent = site(), self.ssl_context(), self.user_agent()
        run_bg(lambda: http_json(base, path, body=body, token=token, context=ctx, user_agent=agent), done)

    def site_upload(self, path: str, data: bytes, headers: dict, done: Callable[[Any], Any]) -> None:
        """POST raw bytes to the site with the link token, in the background; done(dict | NetError)."""
        token = self.link_token()
        base, ctx, agent = site(), self.ssl_context(), self.user_agent()
        run_bg(lambda: http_upload(base, path, data, token, headers=headers, context=ctx, user_agent=agent),
               done)

    def site_get(self, url_or_path: str, max_bytes: int, timeout: float = 30.0) -> bytes:
        """Blocking download from the BSM site (call from a background thread)."""
        return http_get(site(), url_or_path, max_bytes, timeout=timeout, context=self.ssl_context(),
                        user_agent=self.user_agent())


STRINGS.update({
    'BSM Mod is on, so the separate BSM plugins stay off. Turn BSM Mod off in Settings > Plugins to use them.': (
        'BSM Mod включён, поэтому отдельные плагины BSM не работают. Выключите BSM Mod в Настройки > Плагины, '
        'чтобы пользоваться ими.',
        'BSM Mod açık olduğu için ayrı BSM eklentileri kapalı kalır. Kullanmak için Ayarlar > Eklentiler '
        'bölümünden BSM Mod\'u kapatın.',
        'BSM Mod مفعّل، لذلك تبقى إضافات BSM المنفصلة متوقفة. أوقف BSM Mod من الإعدادات > الإضافات لاستخدامها.',
        'BSM Mod está activado, así que los plugins BSM separados quedan apagados. Desactiva BSM Mod en '
        'Ajustes > Plugins para usarlos.'),
})


# ==================================================================================================
# common/link.py: Linking the game account with bs.bsm.best in one tap. Imports the game modules.
# ==================================================================================================
LINK_JOIN_SECONDS = 45.0        # to get into the room
LINK_WORD_SECONDS = 14.0        # to get an answer for one word, then a new word (the room may still be checking who we are)
LINK_WORDS = 3


def link_busy() -> bool:
    return bool(registry().get('link_flow'))


def _link_changed() -> None:
    for call in list(registry().get('link_listeners', {}).values()):
        try:
            call()
        except Exception:
            pass


def _on_link_host() -> bool:
    info = host_info()
    return info is not None and str(info.address or '') == BSM_GAME_HOST


class LinkFlow:
    def __init__(self, ctx: BsmContext, key: str):
        self.ctx = ctx
        self.key = key
        self.word = ''
        self.words = 0
        self.word_until = 0.0
        self.join_until = time.time() + LINK_JOIN_SECONDS
        self.ready = 0              # seconds in the room
        self.busy = False
        self.timer: Any = babase.AppTimer(1.0, self.tick, repeat=True)

    def finish(self, text: str, kind: str) -> None:
        self.timer = None
        registry().pop('link_flow', None)
        say(text, kind)
        _link_changed()

    def tick(self) -> None:
        now = time.time()
        if self.timer is None:
            return
        if account_key() != self.key:
            self.finish(tr('The game account was changed, so nothing was linked.'), 'warn')
            return
        if not _on_link_host():
            self.ready = 0
            if now > self.join_until:
                self.finish(tr('Could not get on the BSM server. Try again later.'), 'error')
            return
        self.ready += 1
        if self.ready < 4 or self.busy:
            return
        if not self.word or now > self.word_until:
            if self.words >= LINK_WORDS:
                self.finish(tr('Linking did not work. Try again in a minute.'), 'error')
                return
            self.words += 1
            self.word = secrets.token_urlsafe(18)
            self.word_until = now + LINK_WORD_SECONDS
            send_chat('/plugin auto ' + self.word)
            return
        if self.ready % 2 == 0:
            self.busy = True
            self.ctx.site_json(AUTOLINK_API_PATH, self.got, body={'nonce': self.word})

    def got(self, res: Any) -> None:
        self.busy = False
        if self.timer is None:
            return
        if isinstance(res, dict) and res.get('ok') and res.get('token'):
            stored = self.ctx.links.set_token(self.key, str(res['token']))
            self.finish(tr('BSM account linked.') if stored else
                        tr('BSM account linked until you close the game (it cannot be saved on this device).'), 'ok')
        elif isinstance(res, NetError) and res.status not in (None, 0, 400):
            self.finish(tr('Linking did not work. Try again in a minute.'), 'error')


def start_link(ctx: BsmContext) -> None:
    """The player pressed Link."""
    key = account_key()
    if not key:
        say(tr('Sign in to a game account first.'), 'error')
        return
    if ctx.passive or link_busy():
        return
    registry()['link_flow'] = LinkFlow(ctx, key)
    if _on_link_host():
        say(tr('Linking...'))
    else:
        say(tr('Joining BSM Try to link your account...'))
        join_server(*BSM_TRY_SERVER)
    _link_changed()


STRINGS.update({
    'Linking...': ('Привязываем...', 'Bağlanıyor...', 'جارٍ الربط...', 'Vinculando...'),
    'Joining BSM Try to link your account...': (
        'Заходим на BSM Try, чтобы привязать аккаунт...', 'Hesabı bağlamak için BSM Try sunucusuna giriliyor...',
        'جارٍ الدخول إلى BSM Try لربط حسابك...', 'Entrando en BSM Try para vincular tu cuenta...'),
    'The game account was changed, so nothing was linked.': (
        'Игровой аккаунт сменился, поэтому ничего не привязано.', 'Oyun hesabı değişti, bu yüzden bağlanmadı.',
        'تغيّر حساب اللعبة، لذلك لم يتم الربط.', 'La cuenta del juego cambió, así que no se vinculó nada.'),
    'Could not get on the BSM server. Try again later.': (
        'Не получилось зайти на сервер BSM. Попробуйте позже.', 'BSM sunucusuna girilemedi. Sonra tekrar deneyin.',
        'تعذّر الدخول إلى سيرفر BSM. حاول لاحقًا.', 'No se pudo entrar al servidor BSM. Inténtalo más tarde.'),
    'Linking did not work. Try again in a minute.': (
        'Привязать не получилось. Попробуйте через минуту.', 'Bağlama olmadı. Bir dakika sonra tekrar deneyin.',
        'لم ينجح الربط. حاول بعد دقيقة.', 'No se pudo vincular. Inténtalo en un minuto.'),
    'BSM account linked.': ('Аккаунт BSM привязан.', 'BSM hesabı bağlandı.', 'تم ربط حساب BSM.', 'Cuenta BSM vinculada.'),
})


# ==================================================================================================
# common/ui.py: UI shared by the BSM plugins. Rule of the house: look and feel exactly like the game itself.
# ==================================================================================================
# Stock colours used by the game's own windows.
COLOR_ROW_ON = (0.0, 1.0, 0.0)          # enabled / good (plugin list green)
COLOR_ROW_DIM = (0.6, 0.6, 0.6)         # secondary text (stock grey)
COLOR_ROW_TEXT = (0.8, 0.8, 0.8)        # normal list text
COLOR_ROW_WARN = (1.0, 0.5, 0.0)        # needs attention (stock "must restart" orange)
COLOR_BTN_GO = (0.55, 0.73, 0.25)       # the game's green action buttons
COLOR_BTN_SECOND = (0.6, 0.53, 0.63)    # the game's secondary buttons (purple-grey) ...
COLOR_BTN_SECOND_TEXT = (0.75, 0.7, 0.8)    # ... and their label colour


def _scale_pick(small: float, medium: float, large: float) -> float:
    uiscale = bui.app.ui_v1.uiscale
    return small if uiscale is bui.UIScale.SMALL else medium if uiscale is bui.UIScale.MEDIUM else large


def text_width(text: str) -> float:
    """Width of a line at scale 1. 1.8 also warns about signs from the system font (the euro sign, Arabic): asked to stay quiet."""
    try:
        return bui.get_string_width(text, suppress_warning=True, suppress_logic_thread_warning=True)
    except TypeError:               # 1.7 has no such option
        return bui.get_string_width(text, suppress_warning=True)


def wrap_text(text: str, width: float, scale: float = 1.0) -> list[str]:
    """Break text into lines no wider than width (at the given text scale). Keeps explicit newlines."""
    out: list[str] = []
    for para in str(text).split('\n'):
        cur = ''
        for word in para.split(' '):
            cand = (cur + ' ' + word).strip()
            if cur and text_width(cand) * scale > width:
                out.append(cur)
                cur = word
            else:
                cur = cand
        out.append(cur)
    return out


def ask(text: str, action: Callable[[], Any] | None, ok_text: str | None = None, cancel_text: str | None = None,
        cancel_selected: bool = False, origin: bui.Widget | None = None, width: float = 460.0,
        text_scale: float = 0.9, cancel_button: bool = True) -> ConfirmWindow:
    """The game's own yes / no dialog, with the text wrapped to fit."""
    lines = wrap_text(text, width * 0.86, text_scale)
    height = max(100.0, len(lines) * 30.0 * text_scale + 40.0)
    return ConfirmWindow(text='\n'.join(lines), action=action, width=width, height=height,
                         cancel_button=cancel_button, cancel_is_selected=cancel_selected,
                         text_scale=text_scale, ok_text=ok_text, cancel_text=cancel_text,
                         origin_widget=origin if origin else None)


class NoticeWindow:
    """A stock-style dialog for something the player must read before agreeing: a title, a few short
    paragraphs, Cancel (the default) and one action button. Built like the game's ConfirmWindow."""

    def __init__(self, title: str, paragraphs: list, action: Callable[[], Any], ok_text: str,
                 origin: bui.Widget | None = None, width: float = 580.0, cancel_text: str | None = None,
                 ok_selected: bool = False):
        self._action = action
        self._id_prefix = bui.app.ui_v1.new_id_prefix('bsmnotice')
        scale = 0.72
        line_h = 21.0
        blocks = [(wrap_text(text, width - 80, scale), color) for text, color in paragraphs]
        height = 74.0 + sum(len(lines) * line_h + 11.0 for lines, _c in blocks) + 84.0
        if origin:
            self._transition_out = 'out_scale'
            scale_origin = origin.get_screen_space_center()
            transition = 'in_scale'
        else:
            self._transition_out = 'out_right'
            scale_origin = None
            transition = 'in_right'
        self.root_widget = bui.containerwidget(
            size=(width, height), transition=transition, toolbar_visibility='menu_minimal_no_back',
            parent=bui.get_special_widget('overlay_stack'), scale=_scale_pick(1.9, 1.5, 1.0),
            scale_origin_stack_offset=scale_origin, darken_behind=True)
        bui.textwidget(parent=self.root_widget, position=(width * 0.5, height - 44), size=(0, 0),
                       h_align='center', v_align='center', text=title, color=bui.app.ui_v1.title_color,
                       maxwidth=width * 0.85)
        v = height - 84.0
        for lines, color in blocks:
            for line in lines:
                bui.textwidget(parent=self.root_widget, position=(width * 0.5, v), size=(0, 0),
                               h_align='center', v_align='center', text=line, scale=scale,
                               color=color if color is not None else bui.app.ui_v1.infotextcolor,
                               maxwidth=width - 60)
                v -= line_h
            v -= 11.0
        cancel = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|cancel', autoselect=True,
                                  position=(20, 20), size=(150, 50),
                                  label=cancel_text if cancel_text else bui.Lstr(resource='cancelText'),
                                  on_activate_call=self._cancel)
        okb = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|ok', autoselect=True,
                               position=(width - 215, 20), size=(195, 50), label=ok_text,
                               on_activate_call=self._ok)
        bui.containerwidget(edit=self.root_widget, cancel_button=cancel, start_button=okb,
                            selected_child=okb if ok_selected else cancel)

    def _cancel(self) -> None:
        if self.root_widget:
            bui.containerwidget(edit=self.root_widget, transition=self._transition_out)

    def _ok(self) -> None:
        if not self.root_widget:
            return
        bui.containerwidget(edit=self.root_widget, transition=self._transition_out)
        self._action()


class TextPromptWindow:
    """A small stock-style dialog with one text field (rename, enter a code)."""

    def __init__(self, title: str, message: str, on_ok: Callable[[str], Any], initial: str = '',
                 max_chars: int = 32, ok_text: str | None = None, origin: bui.Widget | None = None):
        self._on_ok = on_ok
        self._id_prefix = bui.app.ui_v1.new_id_prefix('bsmprompt')
        width = 480.0
        lines = wrap_text(message, width * 0.86, 0.8) if message else []
        height = 215.0 + len(lines) * 22.0
        if origin:
            self._transition_out = 'out_scale'
            scale_origin = origin.get_screen_space_center()
            transition = 'in_scale'
        else:
            self._transition_out = 'out_right'
            scale_origin = None
            transition = 'in_right'
        self.root_widget = bui.containerwidget(
            size=(width, height), transition=transition, toolbar_visibility='menu_minimal_no_back',
            parent=bui.get_special_widget('overlay_stack'), scale=_scale_pick(1.9, 1.5, 1.0),
            scale_origin_stack_offset=scale_origin, darken_behind=True)
        bui.textwidget(parent=self.root_widget, position=(width * 0.5, height - 42), size=(0, 0),
                       h_align='center', v_align='center', text=title, color=bui.app.ui_v1.title_color,
                       maxwidth=width * 0.8)
        v = height - 78
        for line in lines:
            bui.textwidget(parent=self.root_widget, position=(width * 0.5, v), size=(0, 0), h_align='center',
                           v_align='center', text=line, scale=0.8, color=(0.7, 0.7, 0.7, 1.0),
                           maxwidth=width * 0.9)
            v -= 22
        self._field = bui.textwidget(
            parent=self.root_widget, id=f'{self._id_prefix}|field', position=(40, 88), size=(width - 80, 46),
            text=initial, h_align='left', v_align='center', max_chars=max_chars, color=(0.9, 0.9, 0.9, 1.0),
            description=title, editable=True, autoselect=True, padding=4, on_return_press_call=self._ok)
        cancel = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|cancel', autoselect=True,
                                  position=(20, 20), size=(150, 50), label=bui.Lstr(resource='cancelText'),
                                  on_activate_call=self._cancel)
        okb = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|ok', autoselect=True,
                               position=(width - 170, 20), size=(150, 50),
                               label=ok_text if ok_text else bui.Lstr(resource='okText'),
                               on_activate_call=self._ok)
        bui.containerwidget(edit=self.root_widget, cancel_button=cancel, start_button=okb,
                            selected_child=self._field)

    def _cancel(self) -> None:
        if self.root_widget:
            bui.containerwidget(edit=self.root_widget, transition=self._transition_out)

    def _ok(self) -> None:
        if not self.root_widget:
            return
        text = str(bui.textwidget(query=self._field) or '').strip()
        bui.containerwidget(edit=self.root_widget, transition=self._transition_out)
        self._on_ok(text)


class BsmWindow(bui.MainWindow):
    """Base of every BSM plugin window: the same frame, sizes and navigation as the game's Plugins window.

    Subclasses give TITLE and rows(): a list of (height, build) pairs laid out top to bottom inside the
    scroll area; build(y) creates the row's widgets with their bottom edge at y. refresh() rebuilds.
    """

    TITLE = 'BSM'

    def __init__(self, transition: str | None = 'in_right', origin_widget: bui.Widget | None = None):
        uiscale = bui.app.ui_v1.uiscale
        small = uiscale is bui.UIScale.SMALL
        self._width = 1200.0 if small else 670.0
        self._height = 900.0 if small else 450.0 if uiscale is bui.UIScale.MEDIUM else 520.0
        # Same maths as the game's Plugins window: fill the screen at small ui scale.
        screensize = bui.get_virtual_screen_size()
        scale = _scale_pick(1.7, 1.4, 1.0)
        target_width = min(self._width - 80, screensize[0] / scale)
        target_height = min(self._height - 80, screensize[1] / scale)
        yoffs = 0.5 * self._height + 0.5 * target_height + 20.0
        self._scroll_width = target_width
        self._scroll_height = target_height - 40
        self._scroll_bottom = yoffs - 64 - self._scroll_height
        self._sub_width = self._scroll_width
        self._alive = True

        super().__init__(
            root_widget=bui.containerwidget(
                size=(self._width, self._height),
                toolbar_visibility='menu_minimal' if small else 'menu_full',
                scale=scale),
            transition=transition,
            origin_widget=origin_widget,
            refresh_on_screen_size_changes=small)

        if small:
            bui.containerwidget(edit=self._root_widget, on_cancel_call=self.main_window_back)
            self._back_button = None
        else:
            self._back_button = bui.buttonwidget(
                parent=self._root_widget, id=self.wid('back'), position=(53, yoffs - 49), size=(60, 60),
                scale=0.8, autoselect=True, label=bui.charstr(bui.SpecialChar.BACK), button_type='backSmall',
                on_activate_call=self.main_window_back)
            bui.containerwidget(edit=self._root_widget, cancel_button=self._back_button)

        self._title_text = bui.textwidget(
            parent=self._root_widget, position=(self._width * 0.5, yoffs - (42 if small else 30)),
            size=(0, 0), text=tr(self.TITLE), color=bui.app.ui_v1.title_color, maxwidth=340,
            h_align='center', v_align='center')

        self._link_button: Any = None
        self._link_pos = (self._width * 0.5 + self._scroll_width * 0.5 - (215 if small else 122), yoffs - (60 if small else 49))
        self._scrollwidget = bui.scrollwidget(
            parent=self._root_widget, id=self.wid('scroll'), size=(self._scroll_width, self._scroll_height),
            position=(self._width * 0.5 - self._scroll_width * 0.5, self._scroll_bottom),
            simple_culling_v=20.0, highlight=False, selection_loops_to_parent=True, claims_left_right=True,
            border_opacity=0.4)
        bui.widget(edit=self._scrollwidget, right_widget=self._scrollwidget)
        self._subcontainer = bui.containerwidget(
            parent=self._scrollwidget, id=self.wid('subc'), size=(self._sub_width, self._scroll_height),
            background=False, selection_loops_to_parent=True)
        bui.containerwidget(edit=self._root_widget, selected_child=self._scrollwidget)
        self.refresh()

    # ---- MainWindow plumbing (same as the stock windows)
    def get_main_window_state(self) -> bui.MainWindowState:
        cls = type(self)
        return bui.BasicMainWindowState(
            create_call=lambda transition, origin_widget: cls(transition=transition,
                                                              origin_widget=origin_widget))

    def main_window_should_preserve_selection(self) -> bool:
        return True

    def on_main_window_close(self) -> None:
        self._alive = False

    def wid(self, name: str) -> str:
        """Globally unique widget id (the game wants ids on selectable widgets)."""
        return f'{self.main_window_id_prefix}|{name}'

    def alive(self) -> bool:
        return bool(self._alive and self._root_widget and not self._root_widget.transitioning_out)

    # ---- content
    def rows(self) -> list:
        return []

    def refresh(self) -> None:
        """Rebuild the scroll content from rows()."""
        if not self._root_widget:
            return
        for child in self._subcontainer.get_children():
            child.delete()
        self._paint_link_button()
        rows = self.rows()
        total = sum(h for h, _b in rows) + 16.0
        bui.containerwidget(edit=self._subcontainer, size=(self._sub_width, total))
        y = total - 8.0
        first = True
        for height, build in rows:
            y -= height
            before = set(self._subcontainer.get_children()) if first else None
            if build is not None:
                build(y)
            if first and before is not None and self._back_button is not None:
                for child in self._subcontainer.get_children():
                    if child not in before and child.selectable:
                        bui.widget(edit=child, up_widget=self._back_button, left_widget=self._back_button)
                        first = False
                        break

    def _paint_link_button(self) -> None:
        """'Link account' at the top right of every BSM window, as long as this game account is not linked."""
        ctx = BsmContext.current
        want = ctx is not None and not ctx.passive and not ctx.link_token()
        if want and not self._link_button:
            self._link_button = btn = bui.buttonwidget(
                parent=self._root_widget, id=self.wid('linktop'), position=self._link_pos, size=(120, 40),
                autoselect=True, label=tr('Link account'), text_scale=0.75, color=COLOR_BTN_GO)
            bui.buttonwidget(edit=btn, on_activate_call=lambda: open_link_window(ctx, btn))
        elif not want and self._link_button:
            self._link_button.delete()
            self._link_button = None

    # ---- stock-style row builders: each returns (height, build)
    def row_space(self, height: float = 10.0):
        return height, None

    def row_heading(self, text: str):
        def build(y: float) -> None:
            bui.textwidget(parent=self._subcontainer, position=(self._sub_width * 0.5, y + 16), size=(0, 0),
                           h_align='center', v_align='center', text=text, scale=0.9,
                           color=bui.app.ui_v1.heading_color, maxwidth=self._sub_width * 0.9)
        return 36.0, build

    def row_info(self, text: str, color=None, scale: float = 0.7, align: str = 'center'):
        lines = wrap_text(text, self._sub_width - 60, scale)
        line_h = 26.0 * scale + 2.0
        col = color if color is not None else bui.app.ui_v1.infotextcolor

        def build(y: float) -> None:
            v = y + line_h * len(lines) - line_h * 0.5 + 3
            for line in lines:
                bui.textwidget(parent=self._subcontainer,
                               position=(self._sub_width * 0.5 if align == 'center' else 24, v), size=(0, 0),
                               h_align=align, v_align='center', text=line, scale=scale, color=col,
                               maxwidth=self._sub_width - 48)
                v -= line_h
        return line_h * len(lines) + 6.0, build

    def row_button(self, name: str, label: str, call: Callable[[], Any], color=None, width: float = 300.0,
                   enabled: bool = True):
        def build(y: float) -> None:
            extra: dict = {}
            if color is not None:
                extra['color'] = color
            if color is COLOR_BTN_SECOND:
                extra['textcolor'] = COLOR_BTN_SECOND_TEXT
            btn = bui.buttonwidget(
                parent=self._subcontainer, id=self.wid(name), position=(self._sub_width * 0.5 - width * 0.5, y + 6),
                size=(width, 50), autoselect=True, label=label, text_scale=0.9, **extra)
            if enabled:
                bui.buttonwidget(edit=btn, on_activate_call=lambda: call_with(call, btn))
            else:
                bui.buttonwidget(edit=btn, color=(0.4, 0.4, 0.4), textcolor=(0.6, 0.6, 0.6),
                                 on_activate_call=lambda: bui.getsound('error').play())
            bui.widget(edit=btn, show_buffer_top=40, show_buffer_bottom=40)
        return 62.0, build

    def row_check(self, name: str, text: str, value: bool, on_change: Callable[[bool], Any]):
        def build(y: float) -> None:
            chk = bui.checkboxwidget(
                parent=self._subcontainer, id=self.wid(name), position=(20, y + 2),
                size=(self._sub_width - 40, 46), text=text, value=value, autoselect=True,
                maxwidth=self._sub_width - 110, scale=1.0, textcolor=COLOR_ROW_TEXT,
                on_value_change_call=on_change)
            bui.widget(edit=chk, show_buffer_top=40, show_buffer_bottom=40)
        return 50.0, build

    def row_tabs(self, name: str, tabs: list, current: str, on_pick: Callable[[str], Any]):
        """A row of the game's tab buttons (like the Watch / Gather windows). tabs = [(key, label)]."""
        def build(y: float) -> None:
            n = max(1, len(tabs))
            total = min(self._sub_width - 20, 150.0 * n)
            tab_w = total / n
            x = (self._sub_width - total) * 0.5
            for key, label in tabs:
                lit = key == current
                btn = bui.buttonwidget(
                    parent=self._subcontainer, id=self.wid('%s.%s' % (name, key)), position=(x + 3, y + 4),
                    size=(tab_w - 6, 46), autoselect=True, button_type='tab', label=label, enable_sound=False,
                    text_scale=0.8, color=(0.5, 0.4, 0.93) if lit else (0.50, 0.44, 0.63),
                    textcolor=(0.82, 0.72, 0.92) if lit else (0.65, 0.6, 0.7),
                    on_activate_call=lambda k=key: _tab_click(on_pick, k))
                bui.widget(edit=btn, show_buffer_top=40, show_buffer_bottom=40)
                x += tab_w
        return 56.0, build

    def row_line(self, name: str, title: str, sub: str = '', buttons: list | None = None, right: str = '',
                 right_color=None, title_color=None, sub_color=None, right_sub: str = '', height: float = 58.0,
                 on_tap: Callable[[], Any] | None = None):
        """One list line in the stock look: a title (and a dim line under it) on the left, a status on the
        right, then up to three buttons. buttons = [(label, call, kind)] with kind 'go' (green), 'second'
        (purple), 'plain' (stock) or 'off' (greyed, error sound)."""
        buttons = list(buttons or [])

        def build(y: float) -> None:
            sub_w = self._sub_width
            x_end = sub_w - 14.0
            for i, (label, call, kind) in enumerate(reversed(buttons)):
                bw = max(96.0, min(170.0, text_width(str(label)) * 0.7 + 34))
                x_end -= bw
                extra: dict = {}
                if kind == 'go':
                    extra = {'color': COLOR_BTN_GO}
                elif kind == 'second':
                    extra = {'color': COLOR_BTN_SECOND, 'textcolor': COLOR_BTN_SECOND_TEXT}
                elif kind == 'off':
                    extra = {'color': (0.4, 0.4, 0.4), 'textcolor': (0.6, 0.6, 0.6)}
                btn = bui.buttonwidget(parent=self._subcontainer, id=self.wid('%s.b%d' % (name, i)),
                                       position=(x_end, y + (height - 40) * 0.5), size=(bw, 40), autoselect=True,
                                       label=label, text_scale=0.75, **extra)
                if kind == 'off':
                    bui.buttonwidget(edit=btn, on_activate_call=lambda: bui.getsound('error').play())
                else:
                    bui.buttonwidget(edit=btn, on_activate_call=lambda c=call, b=btn: call_with(c, b))
                bui.widget(edit=btn, show_buffer_top=40, show_buffer_bottom=40)
                x_end -= 8.0
            text_w = x_end - 30.0
            if right:
                rw = min(200.0, max(60.0, text_w * 0.4))
                bui.textwidget(parent=self._subcontainer, position=(x_end - 4, y + height * 0.5 + (9 if right_sub
                                                                                                  else 0)),
                               size=(0, 0), h_align='right', v_align='center', text=right, scale=0.7,
                               maxwidth=rw, color=right_color if right_color is not None else COLOR_ROW_DIM)
                if right_sub:
                    bui.textwidget(parent=self._subcontainer, position=(x_end - 4, y + height * 0.5 - 12),
                                   size=(0, 0), h_align='right', v_align='center', text=right_sub, scale=0.58,
                                   maxwidth=rw, color=COLOR_ROW_DIM)
                text_w -= rw + 10
            if on_tap is not None:
                tap = bui.textwidget(parent=self._subcontainer, id=self.wid('%s.tap' % name),
                                     position=(20, y + 4), size=(text_w + 10, height - 8), text='',
                                     selectable=True, autoselect=True, click_activate=True,
                                     on_activate_call=on_tap)
                bui.widget(edit=tap, show_buffer_top=40, show_buffer_bottom=40)
            ty = y + height * 0.5 + (10 if sub else 0)
            bui.textwidget(parent=self._subcontainer, position=(28, ty), size=(0, 0), h_align='left',
                           v_align='center', text=title, scale=0.82, maxwidth=text_w,
                           color=title_color if title_color is not None else COLOR_ROW_TEXT)
            if sub:
                bui.textwidget(parent=self._subcontainer, position=(28, y + height * 0.5 - 13), size=(0, 0),
                               h_align='left', v_align='center', text=sub, scale=0.6, maxwidth=text_w,
                               color=sub_color if sub_color is not None else COLOR_ROW_DIM)
        return height, build

    def row_radio(self, name: str, title: str, options: list, current: str, on_change: Callable[[str], Any]):
        """A title and the game's own radio buttons (one per option). options = [(value, label)]."""
        from bauiv1lib.radiogroup import make_radio_group
        line_h = 38.0
        height = 34.0 + len(options) * line_h

        def build(y: float) -> None:
            top = y + height
            bui.textwidget(parent=self._subcontainer, position=(28, top - 16), size=(0, 0), h_align='left',
                           v_align='center', text=title, scale=0.82, maxwidth=self._sub_width - 60,
                           color=COLOR_ROW_TEXT)
            v = top - 34.0 - line_h
            boxes: list = []
            for i, (_value, label) in enumerate(options):
                box = bui.checkboxwidget(parent=self._subcontainer, id=self.wid('%s.%d' % (name, i)),
                                         position=(54, v + 2), size=(self._sub_width - 110, 34), text=label,
                                         value=False, autoselect=True, maxwidth=self._sub_width - 180,
                                         textcolor=COLOR_ROW_TEXT, scale=0.85)
                bui.widget(edit=box, show_buffer_top=40, show_buffer_bottom=40)
                boxes.append(box)
                v -= line_h
            make_radio_group(boxes, [o[0] for o in options], current, on_change)
        return height, build

    def row_passive(self, what: str):
        """The note shown while the old BSM Mod is on (this plugin then does nothing)."""
        return self.row_info(tr('BSM Mod is on and already has %s, so %s stays off. To use it, turn BSM Mod '
                                'off in Settings > Plugins and restart the game.') % (what, tr(self.TITLE)),
                             color=COLOR_ROW_WARN, scale=0.75)

    def open_page(self, make: Callable[[], bui.MainWindow]) -> None:
        """Open a sub-page of this window (Back comes back here)."""
        if self.alive() and self.main_window_has_control():
            self.main_window_replace(make)

    def rows_about(self, ctx: BsmContext) -> list:
        """The same footer in every BSM plugin window: BSM account link + version / update."""
        rows: list = [self.row_space(14.0)]
        linked = bool(ctx.link_token())
        signed_in = bool(account_key())

        def build_link(y: float) -> None:
            bui.textwidget(parent=self._subcontainer, position=(24, y + 24), size=(0, 0), h_align='left',
                           v_align='center', scale=0.75, maxwidth=self._sub_width - 250,
                           text=tr('BSM account: linked') if linked else tr('BSM account: not linked'),
                           color=COLOR_ROW_ON if linked else COLOR_ROW_DIM)
            btn = bui.buttonwidget(parent=self._subcontainer, id=self.wid('link'),
                                   position=(self._sub_width - 190, y + 4), size=(170, 40), autoselect=True,
                                   text_scale=0.8, label=tr('Unlink') if linked else tr('Link'),
                                   color=COLOR_BTN_SECOND, textcolor=COLOR_BTN_SECOND_TEXT)
            bui.buttonwidget(edit=btn, on_activate_call=lambda: self._link_pressed(ctx, btn, linked, signed_in))
            bui.widget(edit=btn, show_buffer_top=40, show_buffer_bottom=40)

        def build_version(y: float) -> None:
            bui.textwidget(parent=self._subcontainer, position=(24, y + 24), size=(0, 0), h_align='left',
                           v_align='center', scale=0.75, maxwidth=self._sub_width - 250,
                           text='%s %s' % (ctx.name, ctx.version), color=COLOR_ROW_DIM)

        rows.append((48.0, build_link))
        rows.append((48.0, build_version))
        return rows


    # ---- footer actions

    def _link_pressed(self, ctx: BsmContext, btn: bui.Widget, linked: bool, signed_in: bool) -> None:
        if not signed_in:
            say(tr('Sign in to a game account first.'), 'error')
            return
        if linked:
            ask(tr('Unlink this game account from your BSM account on this device?'),
                lambda: self._unlink(ctx), ok_text=tr('Unlink'), cancel_selected=True, origin=btn)
            return
        open_link_window(ctx, btn)

    def _unlink(self, ctx: BsmContext) -> None:
        if ctx.link_token():
            ctx.site_json(REVOKE_API_PATH, lambda _d: None, body={}, auth=True)
        ctx.links.set_token(account_key(), None)
        say(tr('Unlinked on this device.'))
        if self.alive():
            self.refresh()


    def _refresh_if_alive(self) -> None:
        if self.alive():
            self.refresh()


def open_link_window(ctx: BsmContext, origin: bui.Widget | None = None) -> None:
    """What linking is for, the main-account warning, and the Link button that does everything by itself."""
    if link_busy():
        say(tr('Linking...'))
        return
    name = account_tag()
    NoticeWindow(
        tr('Link your BSM account'),
        [(tr('Then your BSM \u20ac, purchases, friends and messages from bs.bsm.best work in the game.'), None),
         (tr('Press Link: the game joins the BSM Try server and links by itself. No code and no password.'), None),
         (tr('Attention: link from your MAIN account!'), COLOR_ROW_WARN),
         (tr('You are signed in as: %s') % name if name else tr('Sign in to a game account first.'),
          COLOR_ROW_ON if name else COLOR_ROW_WARN)],
        lambda: start_link(ctx), tr('Link'), origin=origin, cancel_text=tr('Later'), ok_selected=True)


def call_with(call: Callable, widget: bui.Widget) -> None:
    """Call call(widget) when it has a required argument, else call(). (Arguments with a default value, as in
    `lambda r=r: ...`, are not counted: they only bind loop variables.)"""
    if _required_args(call) >= 1:
        call(widget)
    else:
        call()


def _required_args(call: Callable) -> int:
    import inspect
    try:
        params = inspect.signature(call).parameters.values()
    except (TypeError, ValueError):
        return 0
    return sum(1 for p in params if p.default is p.empty
               and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))


def _tab_click(on_pick: Callable[[str], Any], key: str) -> None:
    bui.getsound('click01').play()
    on_pick(key)


def open_plugin_window(make: Callable[[], bui.MainWindow]) -> None:
    """Open one of our windows the way the game opens its own: as the next page of the current main window
    (so Back returns to the Plugins list)."""
    try:
        cur = bui.app.ui_v1.get_main_window()
        if cur is not None and cur.main_window_has_control():
            cur.main_window_replace(make)
            return
    except Exception:
        pass
    bui.getsound('error').play()


# ----------------------------------------------------------------------------------- self-update


STRINGS.update({
    'More BSM plugins': ('Другие плагины BSM', 'Diğer BSM eklentileri', 'إضافات BSM أخرى', 'Más plugins de BSM'),
    'Install': ('Установить', 'Kur', 'تثبيت', 'Instalar'),
    '%s is installed.': ('%s установлен.', '%s kuruldu.', 'تم تثبيت %s.', '%s está instalado.'),
    '%s could not be installed. Nothing was changed.': (
        'Не удалось установить %s. Ничего не изменено.', '%s kurulamadı. Hiçbir şey değişmedi.',
        'تعذّر تثبيت %s. لم يتغير شيء.', 'No se pudo instalar %s. No se cambió nada.'),
    'Works after the game is restarted': (
        'Заработает после перезапуска игры', 'Oyun yeniden başlatılınca çalışır', 'تعمل بعد إعادة تشغيل اللعبة',
        'Funciona después de reiniciar el juego'),
    'Restart the game, then turn it on in Settings > Plugins': (
        'Перезапустите игру и включите его в Настройки > Плагины',
        'Oyunu yeniden başlatın, sonra Ayarlar > Eklentiler bölümünden açın',
        'أعد تشغيل اللعبة ثم فعّلها من الإعدادات > الإضافات', 'Reinicia el juego y actívalo en Ajustes > Plugins'),
    'There are more BSM plugins: Settings > Plugins > %s > Settings.': (
        'Есть и другие плагины BSM: Настройки > Плагины > %s > Настройки.',
        'Başka BSM eklentileri de var: Ayarlar > Eklentiler > %s > Ayarlar.',
        'توجد إضافات BSM أخرى: الإعدادات > الإضافات > %s > الإعدادات.',
        'Hay más plugins de BSM: Ajustes > Plugins > %s > Ajustes.'),
    'BSM rooms, recent servers and your own server groups': (
        'Комнаты BSM, недавние серверы и свои группы серверов', 'BSM odaları, son sunucular ve kendi sunucu gruplarınız',
        'غرف BSM والسيرفرات الأخيرة ومجموعاتك الخاصة', 'Salas BSM, servidores recientes y tus propios grupos'),
    'A better chat: private messages, reply, copy, translate': (
        'Удобный чат: личные сообщения, ответ, копирование, перевод',
        'Daha iyi sohbet: özel mesaj, yanıt, kopyalama, çeviri', 'دردشة أفضل: رسائل خاصة ورد ونسخ وترجمة',
        'Un chat mejor: mensajes privados, responder, copiar, traducir'),
    'Stadium, ball, grass and City in the BSM look': (
        'Стадион, мяч, газон и Сити в стиле BSM', 'BSM tarzında stadyum, top, çim ve City',
        'الملعب والكرة والعشب وCity بمظهر BSM', 'Estadio, balón, césped y City con el estilo BSM'),
    'Replays: seek, speed, pause, free camera': (
        'Повторы: перемотка, скорость, пауза, свободная камера', 'Tekrarlar: sarma, hız, duraklatma, serbest kamera',
        'الإعادات: تقديم وسرعة وإيقاف وكاميرا حرة', 'Repeticiones: avanzar, velocidad, pausa, cámara libre'),
    'Several accounts, switch with one tap': (
        'Несколько аккаунтов, смена одним нажатием', 'Birden çok hesap, tek dokunuşla geçiş',
        'عدة حسابات والتبديل بضغطة واحدة', 'Varias cuentas, cambia con un toque'),
    'A larger, clearer plugin list: ticks, settings and links': (
        'Крупный и понятный список плагинов: галочки, настройки и ссылки',
        'Daha büyük ve anlaşılır eklenti listesi: işaretler, ayarlar ve bağlantılar',
        'قائمة إضافات أكبر وأوضح: علامات وإعدادات وروابط',
        'Una lista de plugins más grande y clara: casillas, ajustes y enlaces'),
    'BSM items and the daily reward': (
        'Предметы BSM и ежедневная награда', 'BSM eşyaları ve günlük ödül', 'عناصر BSM والمكافأة اليومية',
        'Objetos BSM y la recompensa diaria'),
    'BSM Mod is on and already has %s, so %s stays off. To use it, turn BSM Mod off in Settings > Plugins and restart the game.': (
        'BSM Mod включён и уже умеет %s, поэтому %s не работает. Чтобы пользоваться им, выключите BSM Mod в '
        'Настройки > Плагины и перезапустите игру.',
        'BSM Mod açık ve zaten %s sunuyor; bu yüzden %s kapalı kalır. Kullanmak için Ayarlar > Eklentiler '
        'bölümünden BSM Mod\'u kapatıp oyunu yeniden başlatın.',
        'BSM Mod مفعّل ويوفّر %s بالفعل، لذلك يبقى %s متوقفًا. لاستخدامه أوقف BSM Mod من الإعدادات > الإضافات '
        'وأعد تشغيل اللعبة.',
        'BSM Mod está activado y ya ofrece %s, así que %s queda apagado. Para usarlo, desactiva BSM Mod en '
        'Ajustes > Plugins y reinicia el juego.'),
    'Restart the game now?': ('Перезапустить игру сейчас?', 'Oyun şimdi yeniden başlatılsın mı?',
                              'إعادة تشغيل اللعبة الآن؟', '¿Reiniciar el juego ahora?'),
    'Restart': ('Перезапустить', 'Yeniden başlat', 'إعادة التشغيل', 'Reiniciar'),
    'Later': ('Позже', 'Sonra', 'لاحقًا', 'Más tarde'),
    'Close the game now? Open it again to see the changes.': (
        'Закрыть игру сейчас? Откройте её снова, чтобы увидеть изменения.',
        'Oyun şimdi kapatılsın mı? Değişiklikleri görmek için yeniden açın.',
        'إغلاق اللعبة الآن؟ افتحها مرة أخرى لرؤية التغييرات.',
        '¿Cerrar el juego ahora? Ábrelo de nuevo para ver los cambios.'),
    'Close the game': ('Закрыть игру', 'Oyunu kapat', 'إغلاق اللعبة', 'Cerrar el juego'),
    'BSM account: linked': ('Аккаунт BSM: привязан', 'BSM hesabı: bağlı', 'حساب BSM: مرتبط',
                            'Cuenta BSM: vinculada'),
    'BSM account: not linked': ('Аккаунт BSM: не привязан', 'BSM hesabı: bağlı değil', 'حساب BSM: غير مرتبط',
                                'Cuenta BSM: sin vincular'),
    'Link': ('Привязать', 'Bağla', 'ربط', 'Vincular'),
    'Unlink': ('Отвязать', 'Bağlantıyı kes', 'إلغاء الربط', 'Desvincular'),
    'Check for updates': ('Проверить обновления', 'Güncelleme denetle', 'البحث عن تحديثات',
                          'Buscar actualizaciones'),
    'Update to %s': ('Обновить до %s', '%s sürümüne güncelle', 'التحديث إلى %s', 'Actualizar a %s'),
    'Update': ('Обновить', 'Güncelle', 'تحديث', 'Actualizar'),
    'Sign in to a game account first.': ('Сначала войдите в игровой аккаунт.',
                                         'Önce bir oyun hesabına giriş yapın.',
                                         'سجّل الدخول إلى حساب اللعبة أولًا.',
                                         'Primero inicia sesión en una cuenta del juego.'),
    'Unlink this game account from your BSM account on this device?': (
        'Отвязать этот игровой аккаунт от аккаунта BSM на этом устройстве?',
        'Bu oyun hesabının BSM hesabınızla bağlantısı bu cihazda kesilsin mi?',
        'إلغاء ربط حساب اللعبة هذا بحساب BSM على هذا الجهاز؟',
        '¿Desvincular esta cuenta del juego de tu cuenta BSM en este dispositivo?'),
    'Link account': ('Привязать', 'Hesabı bağla', 'ربط الحساب', 'Vincular'),
    'Link your BSM account': ('Привяжите аккаунт BSM', 'BSM hesabınızı bağlayın', 'اربط حساب BSM', 'Vincula tu cuenta BSM'),
    'Then your BSM \u20ac, purchases, friends and messages from bs.bsm.best work in the game.': (
        'Тогда ваши BSM \u20ac, покупки, друзья и сообщения с bs.bsm.best будут работать в игре.',
        'Böylece bs.bsm.best üzerindeki BSM \u20ac, satın alımlar, arkadaşlar ve mesajlar oyunda çalışır.',
        'عندها يعمل رصيد BSM \u20ac ومشترياتك وأصدقاؤك ورسائلك من bs.bsm.best داخل اللعبة.',
        'Así tus BSM \u20ac, compras, amigos y mensajes de bs.bsm.best funcionan en el juego.'),
    'Press Link: the game joins the BSM Try server and links by itself. No code and no password.': (
        'Нажмите «Привязать»: игра сама зайдёт на сервер BSM Try и всё привяжет. Без кода и пароля.',
        'Bağla\'ya basın: oyun BSM Try sunucusuna girer ve kendisi bağlar. Kod ve şifre yok.',
        'اضغط ربط: تدخل اللعبة سيرفر BSM Try وتربط الحساب بنفسها. بلا رمز ولا كلمة مرور.',
        'Pulsa Vincular: el juego entra en BSM Try y lo vincula solo. Sin código ni contraseña.'),
    'Attention: link from your MAIN account!': (
        'Внимание: привязывайте со своего ОСНОВНОГО аккаунта!', 'Dikkat: ANA hesabınızdan bağlayın!',
        'انتبه: اربط من حسابك الأساسي!', 'Atención: ¡vincula desde tu cuenta PRINCIPAL!'),
    'You are signed in as: %s': ('Сейчас вы вошли как: %s', 'Şu anki hesap: %s', 'أنت مسجّل باسم: %s',
                                 'Has iniciado sesión como: %s'),
    'BSM account linked until you close the game (it cannot be saved on this device).': (
        'Аккаунт BSM привязан до закрытия игры (на этом устройстве его нельзя сохранить).',
        'BSM hesabı oyunu kapatana kadar bağlı (bu cihazda kaydedilemiyor).',
        'تم ربط حساب BSM حتى إغلاق اللعبة (لا يمكن حفظه على هذا الجهاز).',
        'Cuenta BSM vinculada hasta que cierres el juego (no se puede guardar en este dispositivo).'),
    'No connection to the BSM site. Try again later.': (
        'Нет связи с сайтом BSM. Попробуйте позже.', 'BSM sitesine bağlanılamadı. Sonra tekrar deneyin.',
        'لا يوجد اتصال بموقع BSM. حاول لاحقًا.', 'Sin conexión con el sitio de BSM. Inténtalo más tarde.'),
    'Unlinked on this device.': ('Отвязано на этом устройстве.', 'Bu cihazda bağlantı kesildi.',
                                 'تم إلغاء الربط على هذا الجهاز.', 'Desvinculada en este dispositivo.'),
    '%s was updated.': ('%s обновлён.', '%s güncellendi.', 'تم تحديث %s.', '%s se ha actualizado.'),
    'No update information yet.': ('Сведений об обновлениях пока нет.', 'Henüz güncelleme bilgisi yok.',
                                   'لا توجد معلومات عن التحديثات بعد.',
                                   'Aún no hay información de actualizaciones.'),
    '%s is up to date.': ('%s — последняя версия.', '%s güncel.', '%s محدّث.', '%s está al día.'),
    '%s %s is out. Open its settings in Plugins to update.': (
        'Вышел %s %s. Откройте его настройки в «Плагины», чтобы обновить.',
        '%s %s çıktı. Güncellemek için Eklentiler\'de ayarlarını açın.',
        'صدر %s %s. افتح إعداداته في الإضافات للتحديث.',
        'Ha salido %s %s. Abre sus ajustes en Plugins para actualizar.'),
    'Update %s to version %s?': ('Обновить %s до версии %s?', '%s, %s sürümüne güncellensin mi?',
                                 'تحديث %s إلى الإصدار %s؟', '¿Actualizar %s a la versión %s?'),
    'The update is signed by BSM and checked before it is installed.': (
        'Обновление подписано BSM и проверяется перед установкой.',
        'Güncelleme BSM tarafından imzalanır ve kurulmadan önce doğrulanır.',
        'التحديث موقّع من BSM ويُفحص قبل التثبيت.',
        'La actualización está firmada por BSM y se comprueba antes de instalarla.'),
    'Downloading...': ('Загрузка...', 'İndiriliyor...', 'جارٍ التنزيل...', 'Descargando...'),
    # reasons why secrets cannot be stored on a device (storage.REASON_*)
    'Windows encryption (DPAPI) is not available on this PC.': (
        'Шифрование Windows (DPAPI) на этом ПК недоступно.', 'Bu bilgisayarda Windows şifrelemesi (DPAPI) yok.',
        'تشفير Windows (DPAPI) غير متاح على هذا الحاسوب.',
        'El cifrado de Windows (DPAPI) no está disponible en este PC.'),
    'The game keeps its settings on shared storage on this device, where other apps could read them.': (
        'На этом устройстве игра хранит настройки в общей памяти, где их могут прочитать другие приложения.',
        'Oyun bu cihazda ayarlarını, başka uygulamaların okuyabileceği paylaşılan depolamada tutuyor.',
        'تحفظ اللعبة إعداداتها على هذا الجهاز في التخزين المشترك حيث قد تقرؤها تطبيقات أخرى.',
        'En este dispositivo el juego guarda sus ajustes en el almacenamiento compartido, donde otras apps '
        'podrían leerlos.'),
    'The game folder on this device could not be confirmed as private.': (
        'Не удалось убедиться, что папка игры на этом устройстве закрыта от других.',
        'Bu cihazdaki oyun klasörünün özel olduğu doğrulanamadı.',
        'تعذّر التأكد من أن مجلد اللعبة على هذا الجهاز خاص.',
        'No se pudo confirmar que la carpeta del juego en este dispositivo sea privada.'),
    'The storage folder on this device cannot be made private.': (
        'Папку хранения на этом устройстве нельзя сделать закрытой.',
        'Bu cihazdaki depolama klasörü özel yapılamıyor.',
        'لا يمكن جعل مجلد التخزين على هذا الجهاز خاصًا.',
        'La carpeta de almacenamiento de este dispositivo no se puede hacer privada.'),
    'This feature works on Windows and Android only.': (
        'Эта функция работает только на Windows и Android.', 'Bu özellik yalnızca Windows ve Android\'de çalışır.',
        'هذه الميزة تعمل على Windows وAndroid فقط.', 'Esta función solo funciona en Windows y Android.'),
    'The update was not installed. Nothing was changed.': (
        'Обновление не установлено. Ничего не изменено.', 'Güncelleme kurulmadı. Hiçbir şey değişmedi.',
        'لم يُثبَّت التحديث. لم يتغير شيء.', 'La actualización no se instaló. No se cambió nada.'),
})


# ==================================================================================================
# plugins/switcher/store.py: BSM Switcher: the saved accounts of this device. Pure Python: no game imports.
# ==================================================================================================
MAX_ALIAS = 24
MIN_STATE_LEN = 40      # shorter values are not a real saved sign-in state


class AccountView:
    """What the UI may know about a saved account. No secrets in here."""

    def __init__(self, tag: str, alias: str, saved: int, icon: dict | None, account_id: str):
        self.tag = tag
        self.alias = alias
        self.saved = saved
        self.icon = icon or {}
        self.account_id = account_id

    @property
    def title(self) -> str:
        return self.alias or self.tag


def clean_alias(text: str) -> str:
    """A display name typed by the player: one line, trimmed, at most MAX_ALIAS characters."""
    return ' '.join(str(text or '').split())[:MAX_ALIAS]


class AccountStore:
    """Saved accounts: {tag: {'state', 'bsac2', 'saved', 'alias', 'icon', 'id', 'order'}}."""

    def __init__(self, path: str, secret: SecretStore):
        self.path = path
        self._secret = secret

    # ---- raw load / save (secrets inside; private to this class and SwitchEngine)
    def _load(self) -> dict:
        d = self._secret.load_json(self.path)
        if not isinstance(d, dict):
            return {}
        return {str(k): v for k, v in d.items() if isinstance(v, dict)}

    def _save(self, accounts: dict) -> bool:
        if not accounts:
            remove_file(self.path)
            return True
        return self._secret.save_json(self.path, accounts)

    # ---- what the UI uses
    def views(self) -> list[AccountView]:
        """Saved accounts in the player's order (oldest first), without secrets."""
        accounts = self._load()
        rows = sorted(accounts.items(), key=lambda kv: (kv[1].get('order', 0), kv[1].get('saved', 0), kv[0]))
        return [AccountView(tag, str(ent.get('alias') or ''), int(ent.get('saved') or 0),
                            ent.get('icon') if isinstance(ent.get('icon'), dict) else None,
                            str(ent.get('id') or ''))
                for tag, ent in rows if _has_state(ent)]

    def count(self) -> int:
        return len(self.views())

    def has(self, tag: str) -> bool:
        return _has_state(self._load().get(tag) or {})

    def rename(self, tag: str, alias: str) -> bool:
        accounts = self._load()
        if tag not in accounts:
            return False
        accounts[tag]['alias'] = clean_alias(alias)
        return self._save(accounts)

    def remove(self, tag: str) -> bool:
        accounts = self._load()
        if accounts.pop(tag, None) is None:
            return False
        return self._save(accounts)

    def clear(self) -> None:
        """Forget every saved account: the file is deleted."""
        remove_file(self.path)
        remove_file(self.path + '.tmp')

    # ---- used by the switch engine
    def snapshot(self, tag: str, state: str, cache_bytes: bytes | None, account_id: str = '',
                 icon: dict | None = None) -> tuple[bool, bool]:
        """Remember the signed-in account's current saved sign-in state. Returns (stored, is_new).
        Writes only when something changed."""
        if not tag or not isinstance(state, str) or len(state) < MIN_STATE_LEN:
            return False, False
        accounts = self._load()
        ent = accounts.get(tag)
        is_new = not _has_state(ent or {})
        ent = dict(ent or {})
        changed = ent.get('state') != state
        if changed:
            ent['state'] = state
            ent['saved'] = int(time.time())
        if cache_bytes is not None:
            b64 = base64.b64encode(cache_bytes).decode('ascii')
            if ent.get('bsac2') != b64:
                ent['bsac2'] = b64
                changed = True
        if account_id and ent.get('id') != account_id:
            ent['id'] = account_id
            changed = True
        if icon and ent.get('icon') != icon:
            ent['icon'] = icon
            changed = True
        if 'order' not in ent:
            ent['order'] = 1 + max([int(e.get('order') or 0) for e in accounts.values()] or [0])
            changed = True
        if not changed:
            return True, False
        accounts[tag] = ent
        return self._save(accounts), is_new

    def state_of(self, tag: str) -> str | None:
        """The saved sign-in state of an account (a secret: only for handing back to the game)."""
        ent = self._load().get(tag) or {}
        return ent['state'] if _has_state(ent) else None

    def cache_of(self, tag: str) -> bytes | None:
        ent = self._load().get(tag) or {}
        try:
            return base64.b64decode(ent['bsac2']) if ent.get('bsac2') else None
        except (ValueError, TypeError):
            return None

    # ---- carry-over from the old BSM Mod
    def old_count(self, old_path: str) -> int:
        """How many accounts the old BSM Mod saved on this PC (0 when none / not readable)."""
        return len(self._old_accounts(old_path))

    def import_old(self, old_path: str) -> int:
        """Copy the accounts saved by the old BSM Mod (bsm_plugin/accounts.bin) that we do not have yet.
        Called only after the player turned 'Remember accounts' on. Returns how many were added."""
        old = self._old_accounts(old_path)
        if not old:
            return 0
        accounts = self._load()
        order = max([int(e.get('order') or 0) for e in accounts.values()] or [0])
        added = 0
        for tag, ent in sorted(old.items(), key=lambda kv: (kv[1].get('saved', 0), kv[0])):
            if _has_state(accounts.get(tag) or {}):
                continue
            order += 1
            new = {'state': ent['state'], 'saved': int(ent.get('saved') or time.time()), 'order': order}
            if isinstance(ent.get('bsac2'), str):
                new['bsac2'] = ent['bsac2']
            accounts[tag] = new
            added += 1
        if added and not self._save(accounts):
            return 0
        return added

    def _old_accounts(self, old_path: str) -> dict:
        raw = self._secret.load_old_dpapi(old_path)
        if not raw:
            return {}
        try:
            d = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            return {}
        if not isinstance(d, dict):
            return {}
        return {str(k): v for k, v in d.items() if isinstance(v, dict) and _has_state(v)}


def _has_state(ent: dict) -> bool:
    return isinstance(ent.get('state'), str) and len(ent['state']) >= MIN_STATE_LEN


# ==================================================================================================
# plugins/switcher/engine.py: BSM Switcher: remembering accounts and switching between them inside the game.
# ==================================================================================================
SWITCHER_ID = 'bsm_switcher'
SWITCHER_VERSION = '1.2.0'

V2_STATE_KEY = 'Account V2 State'           # the game's own config key
AUTO_STATE_KEY = 'Auto Account State'       # the game's own config key
SWITCH_TIMEOUT = 20.0                       # seconds to wait for the game to confirm the new account
REJOIN_MAX_AGE = 240.0                      # a rejoin note older than this is ignored after a restart


def v2_client():
    """The game's own V2 account client (internal to this game build). None when this build differs:
    switching then needs the restart path."""
    try:
        ac = type(babase.app.plus.accounts).set_primary_credentials.__globals__['account_client_v2']
        if all(hasattr(ac, n) for n in ('_state', '_load_state', '_set_primary_credentials', '_save_state')):
            return ac
    except Exception:
        pass
    return None


def _local_sign_out(ac) -> None:
    """Sign out on this device only. The game's own sign-out puts the old token on its expired list and
    then asks the server to end that login, so its saved state could never sign in again. Here the token is
    taken off that list before the game gets to it: the login stays valid and switchable."""
    old = ac._state.credentials
    ac._set_primary_credentials(None, save_state=False, restored=False)
    if old is not None and old.token in ac._state.expired_tokens:
        ac._state.expired_tokens.remove(old.token)


def _sign_in_state(ac, state: str) -> None:
    """What the game does at start, done now: load a saved sign-in state and sign in with it. The login
    that was active is dropped from memory without being ended on the server."""
    bui.app.config[V2_STATE_KEY] = state
    st = ac._load_state()
    creds, st.credentials = st.credentials, None
    ac._state = st
    ac._set_primary_credentials(creds, save_state=True, restored=True)


class SwitchEngine:
    """State and actions of BSM Switcher (one per game run)."""

    def __init__(self, ctx: BsmContext):
        self.ctx = ctx
        self.prefs_path = os.path.join(ctx.dir, 'prefs.json')
        self.rejoin_path = os.path.join(ctx.dir, 'rejoin.json')
        self.store = AccountStore(os.path.join(ctx.dir, 'accounts.bin'), ctx.secret)
        self.open_manage: Callable[[], Any] | None = None       # set by the UI module
        self._prefs: dict | None = None
        self._seen: tuple | None = None         # (tag, state) seen at the previous tick
        self._stored: tuple | None = None       # (tag, state) last written
        self._switch: dict | None = None        # a switch in progress
        self._timer: Any = None
        self._orig_account_call: Callable[[], Any] | None = None
        self._quick: Any = None
        self.revision = 0                       # bumped on every change the UI should show

    # ------------------------------------------------------------------ prefs
    def prefs(self) -> dict:
        if self._prefs is None:
            d = read_json(self.prefs_path, {})
            self._prefs = {'remember': False, 'account_button': True, 'stale': []}
            if isinstance(d, dict):
                self._prefs.update({k: v for k, v in d.items() if k in self._prefs})
        return self._prefs

    def set_pref(self, key: str, value) -> None:
        self.prefs()[key] = value
        write_json(self.prefs_path, self.prefs())
        self.revision += 1

    def remember_supported(self) -> bool:
        return self.ctx.secret.available

    def remember_on(self) -> bool:
        """'Remember accounts' is strictly opt-in. Off: nothing is captured, stored or read."""
        return bool(self.prefs().get('remember')) and self.remember_supported() and not self.ctx.passive

    def current_tag(self) -> str | None:
        return account_tag()

    def switching(self) -> bool:
        return self._switch is not None

    def is_stale(self, tag: str) -> bool:
        return tag in (self.prefs().get('stale') or [])

    def _set_stale(self, tag: str, stale: bool) -> None:
        cur = [t for t in (self.prefs().get('stale') or []) if t != tag]
        if stale:
            cur.append(tag)
        if cur != (self.prefs().get('stale') or []):
            self.set_pref('stale', cur)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self.ctx.passive:
            return
        self._timer = babase.AppTimer(2.0, self._tick, repeat=True)
        babase.apptimer(7.0, self._rejoin_after_restart)

    def _tick(self) -> None:
        try:
            self._hook_account_button()
            if not self.remember_on():
                return
            self._watch_switch()
            self._auto_snapshot()
        except Exception as exc:
            # Type name only: an exception text could quote account data.
            print('[BSM Switcher] tick:', type(exc).__name__)

    # ------------------------------------------------------------------ remembering
    def set_remember(self, on: bool) -> None:
        if on:
            if not self.remember_supported() or self.ctx.passive:
                return
            self.set_pref('remember', True)
            self.snapshot_now()
            imported = 0
            try:
                imported = self.store.import_old(self.ctx.paths.old_accounts_file)
            except Exception:
                imported = 0
            bui.getsound('gunCocking').play()
            if imported:
                say(tr('Remember accounts is on. Accounts brought over from BSM Mod: %d.') % imported, 'ok')
            else:
                say(tr('Remember accounts is on. Each account you sign in to is saved by itself.'), 'ok')
        else:
            self.store.clear()
            self._seen = self._stored = None
            self.set_pref('stale', [])
            self.set_pref('remember', False)
            self._hook_account_button()
            say(tr('Remember accounts is off. All saved accounts were deleted from this device.'))
        self.revision += 1

    def _current_pair(self) -> tuple | None:
        tag = account_tag()
        state = bui.app.config.get(V2_STATE_KEY)
        if not tag or not isinstance(state, str) or len(state) < 40:
            return None
        return tag, state

    def _auto_snapshot(self) -> None:
        """Every tick: save the signed-in account once its (name, state) pair has been the same for two
        ticks in a row, and never in the middle of a switch (the pair could be half old, half new)."""
        if self._switch is not None:
            self._seen = None
            return
        pair = self._current_pair()
        if pair is None or pair != self._seen:
            self._seen = pair
            return
        if pair == self._stored:
            return
        self._store_pair(pair, announce=True)

    def snapshot_now(self) -> bool:
        """Save the signed-in account right now (before leaving it). True when it is safely stored."""
        if not self.remember_on() or self._switch is not None:
            return False
        pair = self._current_pair()
        if pair is None:
            return False
        if pair == self._stored and self.store.has(pair[0]):
            return True
        return self._store_pair(pair, announce=False)

    def _store_pair(self, pair: tuple, announce: bool) -> bool:
        tag, state = pair
        cache = None
        try:
            with open(os.path.join(self.ctx.paths.config_dir, '.bsac2'), 'rb') as f:
                cache = f.read()
        except OSError:
            pass
        stored, is_new = self.store.snapshot(tag, state, cache, account_id=account_key(),
                                             icon=self._profile_icon())
        if not stored:
            return False
        self._stored = pair
        self._set_stale(tag, False)
        if is_new:
            self.revision += 1
            if announce:
                bui.getsound('ding').play()
                say(tr('%s is saved for one-tap switching.') % tag, 'ok')
        return True

    @staticmethod
    def _profile_icon() -> dict | None:
        """Character and colours of the account profile, to draw the row icon with the game's own art."""
        try:
            prof = (bui.app.config.get('Player Profiles') or {}).get('__account__') or {}
            icon: dict = {}
            if isinstance(prof.get('character'), str):
                icon['character'] = prof['character']
            for key in ('color', 'highlight'):
                val = prof.get(key)
                if isinstance(val, (list, tuple)) and len(val) == 3:
                    icon[key] = [float(v) for v in val]
            return icon or None
        except Exception:
            return None

    # ------------------------------------------------------------------ switching
    def can_switch_in_game(self) -> bool:
        return v2_client() is not None

    def switch_to(self, tag: str, origin: bui.Widget | None = None) -> None:
        """One tap on a saved account."""
        if not self.remember_on():
            return
        if self._switch is not None:
            say(tr('A switch is already in progress.'), 'warn')
            return
        title = self._title(tag)
        if tag == self.current_tag():
            say(tr('You are already signed in as %s.') % title)
            return
        if not self.store.has(tag):
            say(tr('There is no saved login for %s.') % title, 'error')
            return
        info = host_info()
        if self.can_switch_in_game():
            if info is None:
                self._switch_now(tag)
            else:
                ask(tr('Switch to %s?') % title + '\n'
                    + tr('You leave %s for a moment and come back as %s.') % (info.name or tr('the server'),
                                                                               title),
                    lambda: self._switch_now(tag), ok_text=tr('Switch'), origin=origin)
            return
        if can_restart():
            ask(tr('Switch to %s?') % title + '\n'
                + tr('This game version needs a restart to switch. The game restarts by itself'
                     ' and comes back to the same server.'),
                lambda: self._switch_by_restart(tag), ok_text=tr('Restart'), cancel_selected=True,
                origin=origin)
        else:
            say(tr('This game version cannot switch accounts without signing in again.'), 'error')

    def _title(self, tag: str) -> str:
        for view in self.store.views():
            if view.tag == tag:
                return view.title
        return tag

    def _switch_now(self, tag: str) -> None:
        ac = v2_client()
        state = self.store.state_of(tag)
        if ac is None or not state or self._switch is not None:
            return
        previous = self.current_tag()
        if previous and not self.snapshot_now():
            say(tr('%s could not be saved, so nothing was changed.') % previous, 'error')
            return
        info = host_info()
        back = None
        if info is not None and info.address and info.port:
            back = (str(info.address), int(info.port), str(info.name or ''))
            bs.disconnect_from_host()               # no account change in the middle of a match
        self._switch = {'target': tag, 'started': time.time(), 'back': back, 'previous': previous,
                        'recover': False, 'prev_cfg': bui.app.config.get(V2_STATE_KEY)}
        self.revision += 1
        try:
            _sign_in_state(ac, state)
        except Exception:
            self._switch = None
            self.revision += 1
            say(tr('This game version cannot switch accounts without signing in again.'), 'error')
            return
        say(tr('Switching to %s...') % self._title(tag))

    def _watch_switch(self) -> None:
        sw = self._switch
        if sw is None:
            return
        target = sw['target']
        if self.current_tag() == target:
            self._switch = None
            self._seen = self._stored = None
            self.revision += 1
            bui.getsound('ding').play()
            if sw['recover']:
                say(tr('You are back on %s.') % self._title(target))
            else:
                self._set_stale(target, False)
                say(tr('Signed in as %s.') % self._title(target), 'ok')
            if sw['back']:
                join_server(sw['back'][0], sw['back'][1])
            return
        if time.time() - sw['started'] < SWITCH_TIMEOUT:
            return
        self._switch = None
        self.revision += 1
        previous = sw['previous']
        ac = v2_client()
        prev_state = self.store.state_of(previous) if previous else None
        if not sw['recover']:
            self._set_stale(target, True)
        if not sw['recover'] and ac is not None and prev_state:
            say(tr('Could not sign in to %s: its saved login no longer works. Going back to %s.')
                % (self._title(target), self._title(previous)), 'warn')
            self._switch = {'target': previous, 'started': time.time(), 'back': sw['back'],
                            'previous': None, 'recover': True, 'prev_cfg': sw.get('prev_cfg')}
            try:
                _sign_in_state(ac, prev_state)
            except Exception:
                self._switch = None
            return
        self._undo_failed_sign_in(ac, sw.get('prev_cfg'))
        say(tr('Could not sign in to %s. Sign in to it again in the Account window.') % self._title(target),
            'error')

    def _undo_failed_sign_in(self, ac, prev_cfg) -> None:
        """Nobody is signed in after a failed switch: do not leave the saved login that did not work in the
        game's config (the game would try it again at every start). Put back what was there before."""
        if self.current_tag() is not None:
            return
        try:
            if ac is not None:
                _local_sign_out(ac)
            if prev_cfg is None:
                bui.app.config.pop(V2_STATE_KEY, None)
            else:
                bui.app.config[V2_STATE_KEY] = prev_cfg
            bui.app.config.commit()
        except Exception:
            pass

    # ---- restart path (Windows, only when the in-game path is not available in this game build)
    def _edit_config_files(self, changes: dict) -> bool:
        """After suppress_config_and_state_writes() the game's own commit no longer reaches the disk, so the
        change is written into config.json and .config_prev.json directly, then the game quits."""
        ok = True
        for name in ('config.json', '.config_prev.json'):
            path = os.path.join(self.ctx.paths.config_dir, name)
            try:
                with open(path, encoding='utf-8') as f:
                    cfg = json.load(f)
                for key, val in changes.items():
                    if val is None:
                        cfg.pop(key, None)
                    else:
                        cfg[key] = val
                with open(path + '.tmp', 'w', encoding='utf-8') as f:
                    json.dump(cfg, f)
                os.replace(path + '.tmp', path)
            except FileNotFoundError:
                continue
            except Exception:
                ok = False
        return ok

    def _note_rejoin(self) -> None:
        info = host_info()
        if info is not None and info.address and info.port:
            write_json(self.rejoin_path, {'host': str(info.address), 'port': int(info.port),
                                          'name': str(info.name or ''), 't': int(time.time())})

    def _switch_by_restart(self, tag: str) -> None:
        state = self.store.state_of(tag)
        if not state:
            return
        previous = self.current_tag()
        if previous and not self.snapshot_now():
            say(tr('%s could not be saved, so nothing was changed.') % previous, 'error')
            return
        self._note_rejoin()
        babase.suppress_config_and_state_writes()
        self._edit_config_files({V2_STATE_KEY: state, AUTO_STATE_KEY: 'V2'})
        cache = self.store.cache_of(tag)
        if cache is not None:
            try:
                with open(os.path.join(self.ctx.paths.config_dir, '.bsac2'), 'wb') as f:
                    f.write(cache)
            except OSError:
                pass
        if not restart_game():
            babase.apptimer(0.8, babase.quit)

    def _rejoin_after_restart(self) -> None:
        note = read_json(self.rejoin_path, None)
        if note is None:
            return
        remove_file(self.rejoin_path)
        try:
            if time.time() - float(note.get('t', 0)) > REJOIN_MAX_AGE or host_info() is not None:
                return
            say(tr('Signed in as %s.') % (self.current_tag() or '?'), 'ok')
            join_server(str(note['host']), int(note['port']))
        except Exception:
            pass

    # ------------------------------------------------------------------ adding / removing
    def open_game_account_window(self) -> None:
        """The game's own Account window (where signing in happens)."""
        try:
            if self._orig_account_call is not None:
                self._orig_account_call()
                return
            from bauiv1lib.account.settings import AccountSettingsWindow
            bui.app.ui_v1.auxiliary_window_activate(
                win_type=AccountSettingsWindow,
                win_create_call=lambda: AccountSettingsWindow(
                    origin_widget=bui.get_special_widget('account_button')))
        except Exception:
            bui.getsound('error').play()

    def add_account(self, origin: bui.Widget | None = None) -> None:
        """Add another account WITHOUT a normal sign-out (which would end the current login on the server):
        the current login is saved, dropped on this device only, and the game's Account window opens."""
        if not self.remember_on():
            return
        if self._switch is not None:
            say(tr('A switch is already in progress.'), 'warn')
            return
        cur = self.current_tag()
        if cur is None:
            say(tr('Sign in to the account you want to add. It is saved by itself.'))
            self.open_game_account_window()
            return
        if self.can_switch_in_game():
            ask(tr('Add another account?') + '\n'
                + tr('%s stays saved on this device. Then sign in to the other account.') % cur,
                self._add_now, ok_text=tr('Add account'), origin=origin)
        elif can_restart():
            ask(tr('Add another account?') + '\n'
                + tr('%s stays saved on this device. The game restarts; then sign in to the other account.')
                % cur, self._add_by_restart, ok_text=tr('Restart'), cancel_selected=True, origin=origin)
        else:
            say(tr('This game version cannot switch accounts without signing in again.'), 'error')

    def _add_now(self) -> None:
        ac = v2_client()
        tag = self.current_tag()
        if ac is None or tag is None:
            return
        if not self.snapshot_now():
            say(tr('%s could not be saved, so nothing was changed.') % tag, 'error')
            return
        try:
            _local_sign_out(ac)
            bui.app.config[AUTO_STATE_KEY] = 'signed_out'
            ac._save_state()                    # commits the signed-out state (token already off the list)
        except Exception:
            say(tr('This game version cannot switch accounts without signing in again.'), 'error')
            return
        self._seen = self._stored = None
        self.revision += 1
        say(tr('%s is saved. Now sign in to the other account.') % tag, 'ok')
        self.open_game_account_window()

    def _add_by_restart(self) -> None:
        tag = self.current_tag()
        if tag and not self.snapshot_now():
            say(tr('%s could not be saved, so nothing was changed.') % tag, 'error')
            return
        babase.suppress_config_and_state_writes()
        self._edit_config_files({V2_STATE_KEY: None, AUTO_STATE_KEY: 'signed_out'})
        remove_file(os.path.join(self.ctx.paths.config_dir, '.bsac2'))
        if not restart_game():
            babase.apptimer(0.8, babase.quit)

    def rename(self, tag: str, alias: str) -> None:
        if self.remember_on() and self.store.rename(tag, alias):
            self.revision += 1

    def forget(self, tag: str) -> None:
        if not self.remember_on() or tag == self.current_tag():
            return
        title = self._title(tag)
        if self.store.remove(tag):
            self._set_stale(tag, False)
            self.revision += 1
            say(tr('%s was removed from this device.') % title)

    # ------------------------------------------------------------------ the game's account button
    def _hook_wanted(self) -> bool:
        return self.remember_on() and bool(self.prefs().get('account_button', True))

    def _hook_account_button(self) -> None:
        """With 'Remember accounts' on, the game's account button (top left of the main menu) opens a quick
        list first. The game's own Account window stays one tap away in that list."""
        try:
            ui = bui.app.ui_v1
            elem = ui.RootUIElement.ACCOUNT_BUTTON
            cur = ui.root_ui_calls.get(elem)
            ours = self._account_button_pressed
            if self._hook_wanted():
                if cur is not None and cur != ours:
                    self._orig_account_call = cur
                    ui.root_ui_calls[elem] = ours
            elif cur == ours and self._orig_account_call is not None:
                ui.root_ui_calls[elem] = self._orig_account_call
        except Exception:
            pass

    def _account_button_pressed(self) -> None:
        if not self._hook_wanted():
            self.open_game_account_window()
            return
        try:
            self._quick = QuickSwitchMenu(self)
        except Exception:
            self.open_game_account_window()


class QuickSwitchMenu:
    """The game's own popup menu, opened from the account button: saved accounts (tap = switch),
    Add account, Manage accounts, and the game's Account window."""

    def __init__(self, engine: SwitchEngine):
        from bauiv1lib.popup import PopupMenuWindow
        self._engine = engine
        views = engine.store.views()
        cur = engine.current_tag()
        logo = bui.charstr(bui.SpecialChar.V2_LOGO)
        choices = ['acc:' + v.tag for v in views]
        display = [bui.Lstr(value=logo + v.title) for v in views]
        choices += ['add', 'manage', 'game']
        display += [bui.Lstr(value=tr('Add account...')), bui.Lstr(value=tr('Manage accounts...')),
                    bui.Lstr(resource='accountSettingsWindow.titleText')]
        btn = bui.get_special_widget('account_button')
        uiscale = bui.app.ui_v1.uiscale
        self._popup = PopupMenuWindow(
            position=btn.get_screen_space_center(),
            scale=(2.3 if uiscale is bui.UIScale.SMALL else 1.65 if uiscale is bui.UIScale.MEDIUM else 1.23),
            choices=choices, choices_display=display, width=260.0,
            current_choice='acc:' + cur if cur and ('acc:' + cur) in choices else 'game', delegate=self)

    def popup_menu_selected_choice(self, popup_window: Any, choice: str) -> None:
        del popup_window
        eng = self._engine
        if choice.startswith('acc:'):
            eng.switch_to(choice[4:], origin=bui.get_special_widget('account_button'))
        elif choice == 'add':
            eng.add_account(origin=bui.get_special_widget('account_button'))
        elif choice == 'manage':
            if eng.open_manage is not None:
                eng.open_manage()
        else:
            eng.open_game_account_window()

    def popup_menu_closing(self, popup_window: Any) -> None:
        del popup_window
        self._engine._quick = None


STRINGS.update({
    'Remember accounts is on. Accounts brought over from BSM Mod: %d.': (
        '«Запоминать аккаунты» включено. Перенесено аккаунтов из BSM Mod: %d.',
        'Hesapları hatırla açık. BSM Mod\'dan aktarılan hesap: %d.',
        'تم تفعيل تذكّر الحسابات. الحسابات المنقولة من BSM Mod: %d.',
        'Recordar cuentas está activado. Cuentas traídas de BSM Mod: %d.'),
    'Remember accounts is on. Each account you sign in to is saved by itself.': (
        '«Запоминать аккаунты» включено. Каждый аккаунт, в который вы входите, сохраняется сам.',
        'Hesapları hatırla açık. Giriş yaptığınız her hesap kendiliğinden kaydedilir.',
        'تم تفعيل تذكّر الحسابات. كل حساب تسجّل الدخول إليه يُحفظ تلقائيًا.',
        'Recordar cuentas está activado. Cada cuenta en la que entres se guarda sola.'),
    'Remember accounts is off. All saved accounts were deleted from this device.': (
        '«Запоминать аккаунты» выключено. Все сохранённые аккаунты удалены с этого устройства.',
        'Hesapları hatırla kapalı. Kayıtlı tüm hesaplar bu cihazdan silindi.',
        'تم إيقاف تذكّر الحسابات. حُذفت كل الحسابات المحفوظة من هذا الجهاز.',
        'Recordar cuentas está desactivado. Se borraron todas las cuentas guardadas de este dispositivo.'),
    '%s is saved for one-tap switching.': ('%s сохранён для переключения в одно касание.',
                                           '%s tek dokunuşla geçiş için kaydedildi.',
                                           'تم حفظ %s للتبديل بلمسة واحدة.',
                                           '%s se guardó para cambiar con un toque.'),
    'A switch is already in progress.': ('Переключение уже идёт.', 'Zaten bir geçiş sürüyor.',
                                         'هناك تبديل جارٍ بالفعل.', 'Ya hay un cambio en curso.'),
    'You are already signed in as %s.': ('Вы уже вошли как %s.', 'Zaten %s olarak giriş yaptınız.',
                                         'أنت مسجّل الدخول بالفعل باسم %s.', 'Ya has iniciado sesión como %s.'),
    'There is no saved login for %s.': ('Для %s нет сохранённого входа.', '%s için kayıtlı giriş yok.',
                                        'لا يوجد تسجيل دخول محفوظ لـ %s.', 'No hay inicio de sesión guardado para %s.'),
    'Switch to %s?': ('Переключиться на %s?', '%s hesabına geçilsin mi?', 'التبديل إلى %s؟', '¿Cambiar a %s?'),
    'You leave %s for a moment and come back as %s.': (
        'Вы на минуту выйдете с %s и вернётесь как %s.',
        '%s sunucusundan kısa süreliğine çıkıp %s olarak geri döneceksiniz.',
        'ستغادر %s للحظة وتعود باسم %s.',
        'Saldrás de %s un momento y volverás como %s.'),
    'the server': ('сервера', 'sunucu', 'السيرفر', 'el servidor'),
    'Switch': ('Переключить', 'Geç', 'تبديل', 'Cambiar'),
    'This game version needs a restart to switch. The game restarts by itself and comes back to the same server.': (
        'В этой версии игры для переключения нужен перезапуск. Игра перезапустится сама и вернётся на тот же сервер.',
        'Bu oyun sürümünde geçiş için yeniden başlatma gerekir. Oyun kendiliğinden yeniden başlar ve aynı '
        'sunucuya döner.',
        'هذا الإصدار من اللعبة يحتاج إلى إعادة تشغيل للتبديل. تعيد اللعبة التشغيل تلقائيًا وتعود إلى السيرفر نفسه.',
        'Esta versión del juego necesita reiniciarse para cambiar. El juego se reinicia solo y vuelve al mismo '
        'servidor.'),
    'This game version cannot switch accounts without signing in again.': (
        'Эта версия игры не умеет переключать аккаунты без повторного входа.',
        'Bu oyun sürümü yeniden giriş yapmadan hesap değiştiremiyor.',
        'هذا الإصدار من اللعبة لا يستطيع تبديل الحسابات دون تسجيل الدخول مجددًا.',
        'Esta versión del juego no puede cambiar de cuenta sin volver a iniciar sesión.'),
    '%s could not be saved, so nothing was changed.': (
        'Не удалось сохранить %s, поэтому ничего не изменено.',
        '%s kaydedilemedi, bu yüzden hiçbir şey değişmedi.',
        'تعذّر حفظ %s، لذلك لم يتغير شيء.',
        'No se pudo guardar %s, así que no se cambió nada.'),
    'Switching to %s...': ('Переключение на %s...', '%s hesabına geçiliyor...', 'جارٍ التبديل إلى %s...',
                           'Cambiando a %s...'),
    'You are back on %s.': ('Вы снова на %s.', 'Yeniden %s hesabındasınız.', 'عدت إلى %s.',
                            'Has vuelto a %s.'),
    'Signed in as %s.': ('Вы вошли как %s.', '%s olarak giriş yapıldı.', 'تم تسجيل الدخول باسم %s.',
                         'Sesión iniciada como %s.'),
    'Could not sign in to %s: its saved login no longer works. Going back to %s.': (
        'Не удалось войти в %s: сохранённый вход больше не действует. Возвращаемся на %s.',
        '%s hesabına girilemedi: kayıtlı giriş artık geçerli değil. %s hesabına dönülüyor.',
        'تعذّر الدخول إلى %s: تسجيل الدخول المحفوظ لم يعد صالحًا. العودة إلى %s.',
        'No se pudo entrar en %s: su inicio de sesión guardado ya no funciona. Volviendo a %s.'),
    'Could not sign in to %s. Sign in to it again in the Account window.': (
        'Не удалось войти в %s. Войдите в него заново в окне «Аккаунт».',
        '%s hesabına girilemedi. Hesap penceresinden yeniden giriş yapın.',
        'تعذّر الدخول إلى %s. سجّل الدخول إليه مجددًا من نافذة الحساب.',
        'No se pudo entrar en %s. Vuelve a iniciar sesión en la ventana Cuenta.'),
    'Sign in to the account you want to add. It is saved by itself.': (
        'Войдите в аккаунт, который хотите добавить. Он сохранится сам.',
        'Eklemek istediğiniz hesaba giriş yapın. Kendiliğinden kaydedilir.',
        'سجّل الدخول إلى الحساب الذي تريد إضافته. سيُحفظ تلقائيًا.',
        'Inicia sesión en la cuenta que quieres añadir. Se guarda sola.'),
    'Add another account?': ('Добавить ещё один аккаунт?', 'Başka bir hesap eklensin mi?',
                             'إضافة حساب آخر؟', '¿Añadir otra cuenta?'),
    '%s stays saved on this device. Then sign in to the other account.': (
        '%s останется сохранённым на этом устройстве. Затем войдите в другой аккаунт.',
        '%s bu cihazda kayıtlı kalır. Sonra diğer hesaba giriş yapın.',
        'يبقى %s محفوظًا على هذا الجهاز. ثم سجّل الدخول إلى الحساب الآخر.',
        '%s queda guardada en este dispositivo. Después inicia sesión en la otra cuenta.'),
    '%s stays saved on this device. The game restarts; then sign in to the other account.': (
        '%s останется сохранённым на этом устройстве. Игра перезапустится; затем войдите в другой аккаунт.',
        '%s bu cihazda kayıtlı kalır. Oyun yeniden başlar; sonra diğer hesaba giriş yapın.',
        'يبقى %s محفوظًا على هذا الجهاز. تُعاد تشغيل اللعبة؛ ثم سجّل الدخول إلى الحساب الآخر.',
        '%s queda guardada en este dispositivo. El juego se reinicia; después inicia sesión en la otra cuenta.'),
    'Add account': ('Добавить аккаунт', 'Hesap ekle', 'إضافة حساب', 'Añadir cuenta'),
    '%s is saved. Now sign in to the other account.': (
        '%s сохранён. Теперь войдите в другой аккаунт.', '%s kaydedildi. Şimdi diğer hesaba giriş yapın.',
        'تم حفظ %s. الآن سجّل الدخول إلى الحساب الآخر.', '%s está guardada. Ahora inicia sesión en la otra cuenta.'),
    '%s was removed from this device.': ('%s удалён с этого устройства.', '%s bu cihazdan kaldırıldı.',
                                         'تمت إزالة %s من هذا الجهاز.', '%s se quitó de este dispositivo.'),
    'Add account...': ('Добавить аккаунт...', 'Hesap ekle...', 'إضافة حساب...', 'Añadir cuenta...'),
    'Manage accounts...': ('Управление аккаунтами...', 'Hesapları yönet...', 'إدارة الحسابات...',
                           'Gestionar cuentas...'),
})


# ==================================================================================================
# plugins/switcher/ui.py: BSM Switcher window: saved accounts, one tap to switch, add / rename / remove, the opt-in switch.
# ==================================================================================================
_ENGINE: list = [None]          # the one SwitchEngine of this game run (set by the plugin class)


def switch_engine() -> SwitchEngine:
    return _ENGINE[0]


def remember_warning(platform: str) -> list:
    """The first-run text: what is stored, where, who can use it, how to undo. Shown before anything is
    saved. A list of (paragraph, colour) for NoticeWindow."""
    if platform == 'android':
        where = tr('Saved logins stay on this device only, in the game\'s private folder next to the game\'s '
                   'own login. They are never sent anywhere.')
    else:
        where = tr('Saved logins stay on this PC only, encrypted for your Windows user. They are never sent '
                   'anywhere.')
    return [
        (tr('The login of every account you sign in to is saved, so you can switch with one tap.'), None),
        (where, None),
        (tr('Anyone who can use this device as you can switch to these accounts.'), COLOR_ROW_WARN),
        (tr('You can turn this off at any time: the saved logins are then deleted.'), None),
    ]


def ask_remember(origin: bui.Widget | None = None, then=None) -> None:
    """Opt-in dialog for 'Remember accounts'. Cancel is the default button."""
    eng = switch_engine()

    def enable() -> None:
        eng.set_remember(True)
        if then is not None:
            then()

    NoticeWindow(tr('Remember accounts on this device?'), remember_warning(eng.ctx.platform), enable,
                 tr('Remember'), origin=origin)


class SwitcherWindow(BsmWindow):
    """Opened from the game's plugin list (Settings button) and from the quick list on the account button."""

    TITLE = 'BSM Switcher'

    def __init__(self, transition: str | None = 'in_right', origin_widget: bui.Widget | None = None):
        self._menu_tag: str | None = None
        self._shown: Any = None
        super().__init__(transition=transition, origin_widget=origin_widget)
        self._poll_timer = bui.AppTimer(1.0, bui.WeakCallStrict(self._poll), repeat=True)

    def _signature(self) -> tuple:
        eng = switch_engine()
        return eng.revision, eng.current_tag(), eng.remember_on(), eng.switching(), eng.ctx.update is not None

    def _poll(self) -> None:
        if self.alive() and self._signature() != self._shown:
            self.refresh()

    # ------------------------------------------------------------------ rows
    def rows(self) -> list:
        eng = switch_engine()
        ctx = eng.ctx
        self._shown = self._signature()
        rows: list = []
        if ctx.passive:
            rows.append(self.row_space(30))
            rows.append(self.row_info(tr('BSM Mod is on and already has an account switcher, so BSM Switcher '
                                         'stays off. To use BSM Switcher, turn BSM Mod off in Settings > '
                                         'Plugins and restart the game.'), color=COLOR_ROW_WARN, scale=0.8))
            return rows + self.rows_about(ctx)
        if not eng.remember_supported():
            rows.append(self.row_space(30))
            rows.append(self.row_info(tr('Remembering accounts is off on this device.'), color=COLOR_ROW_WARN,
                                      scale=0.85))
            rows.append(self.row_info(tr(ctx.secret.reason), color=COLOR_ROW_DIM, scale=0.75))
            rows.append(self.row_info(tr('Saved logins are only ever kept where other apps and other users '
                                         'cannot read them.'), color=COLOR_ROW_DIM, scale=0.7))
            return rows + self.rows_about(ctx)
        if not eng.remember_on():
            rows.append(self.row_space(22))
            rows.append(self.row_info(tr('Keep several accounts on this device and switch between them with '
                                         'one tap, without typing passwords again and without leaving '
                                         'your server.'), scale=0.8))
            rows.append(self.row_space(8))
            rows.append(self.row_button('remember_on', tr('Remember accounts'),
                                        lambda btn: ask_remember(origin=btn), color=COLOR_BTN_GO, width=320.0))
            rows.append(self.row_info(tr('Nothing is saved until you turn this on.'), color=COLOR_ROW_DIM,
                                      scale=0.7))
            return rows + self.rows_about(ctx)

        cur = eng.current_tag()
        views = eng.store.views()
        if eng.switching():
            rows.append(self.row_info(tr('Switching account...'), color=COLOR_ROW_WARN, scale=0.8))
        elif cur is None:
            rows.append(self.row_info(tr('You are not signed in. Tap an account to sign in to it.')
                                      if views else tr('You are not signed in.'), color=COLOR_ROW_DIM,
                                      scale=0.75))
        else:
            rows.append(self.row_space(4))
        if not views:
            rows.append(self.row_info(tr('No saved accounts yet. Sign in to an account in the game and it '
                                         'appears here by itself.'), color=COLOR_ROW_DIM, scale=0.75))
        for index, view in enumerate(views):
            rows.append(self._row_account(index, view, view.tag == cur, eng.is_stale(view.tag)))
        rows.append(self.row_space(6))
        rows.append(self.row_button('add', tr('Add account'), lambda btn: eng.add_account(origin=btn),
                                    color=COLOR_BTN_GO, width=320.0))
        rows.append(self.row_space(6))
        rows.append(self.row_check('remember', tr('Remember accounts on this device'), True,
                                   self._remember_changed))
        rows.append(self.row_check('accbtn', tr('Account button opens this list'),
                                   bool(eng.prefs().get('account_button', True)), self._account_button_changed))
        if ctx.platform == 'android':
            note = tr('Saved logins stay on this device, in the game\'s private folder. They are never sent anywhere.')
        else:
            note = tr('Saved logins stay on this PC, encrypted for your Windows user. They are never sent anywhere.')
        rows.append(self.row_info(note, color=COLOR_ROW_DIM, scale=0.62))
        if not eng.can_switch_in_game():
            rows.append(self.row_info(tr('This game version switches accounts with a restart.'),
                                      color=COLOR_ROW_DIM, scale=0.62))
        return rows + self.rows_about(ctx)

    def _row_account(self, index: int, view: AccountView, is_current: bool, stale: bool):
        eng = switch_engine()
        sub = self._subcontainer
        width = self._sub_width

        def build(y: float) -> None:
            btn = bui.buttonwidget(
                parent=sub, id=self.wid('acc.%d' % index), position=(20, y + 4), size=(width - 112, 58),
                label='', autoselect=True, color=COLOR_BTN_GO if is_current else COLOR_BTN_SECOND)
            bui.buttonwidget(edit=btn, on_activate_call=lambda: eng.switch_to(view.tag, origin=btn))
            bui.widget(edit=btn, show_buffer_top=40, show_buffer_bottom=40)
            text_x = 40.0
            icon = self._icon_textures(view)
            if icon is not None:
                tex, tint_tex, color, highlight = icon
                bui.imagewidget(parent=sub, draw_controller=btn, position=(30, y + 9), size=(48, 48),
                                texture=tex, tint_texture=tint_tex, tint_color=color, tint2_color=highlight,
                                mask_texture=bui.gettexture('characterIconMask'))
                text_x = 90.0
            name = bui.charstr(bui.SpecialChar.V2_LOGO) + view.title
            has_sub = bool(view.alias and view.alias != view.tag)
            bui.textwidget(parent=sub, draw_controller=btn, position=(text_x, y + (41 if has_sub else 33)),
                           size=(0, 0), h_align='left', v_align='center', text=name, scale=0.9,
                           maxwidth=width - 330, color=(1.0, 1.0, 1.0))
            if has_sub:
                bui.textwidget(parent=sub, draw_controller=btn, position=(text_x, y + 19), size=(0, 0),
                               h_align='left', v_align='center', text=view.tag, scale=0.6,
                               maxwidth=width - 330,
                               color=(0.85, 0.95, 0.85) if is_current else COLOR_BTN_SECOND_TEXT)
            if is_current:
                status, col = tr('Signed in'), (1.0, 1.0, 1.0)     # readable on the green button
            elif stale:
                status, col = tr('Sign in again'), COLOR_ROW_WARN
            else:
                status, col = tr('Tap to switch'), COLOR_ROW_DIM
            bui.textwidget(parent=sub, draw_controller=btn, position=(width - 108, y + 33), size=(0, 0),
                           h_align='right', v_align='center', text=status, scale=0.65, maxwidth=130, color=col)
            more = bui.buttonwidget(parent=sub, id=self.wid('more.%d' % index), position=(width - 82, y + 10),
                                    size=(58, 46), label='...', autoselect=True, text_scale=1.1,
                                    color=COLOR_BTN_SECOND, textcolor=COLOR_BTN_SECOND_TEXT)
            bui.buttonwidget(edit=more, on_activate_call=lambda: self._row_menu(view, is_current, more))
            bui.widget(edit=more, show_buffer_top=40, show_buffer_bottom=40)

        return 66.0, build

    @staticmethod
    def _icon_textures(view: AccountView):
        """The account profile's character icon, drawn with the game's own textures. None when unknown."""
        try:
            character = view.icon.get('character')
            if not character or bui.app.classic is None:
                return None
            appearance = bui.app.classic.spaz_appearances.get(character)
            if appearance is None:
                return None
            color = tuple(view.icon.get('color') or (1.0, 1.0, 1.0))
            highlight = tuple(view.icon.get('highlight') or (1.0, 1.0, 1.0))
            return (bui.gettexture(appearance.icon_texture), bui.gettexture(appearance.icon_mask_texture),
                    color, highlight)
        except Exception:
            return None

    # ------------------------------------------------------------------ row menu (the game's popup menu)
    def _row_menu(self, view: AccountView, is_current: bool, btn: bui.Widget) -> None:
        from bauiv1lib.popup import PopupMenuWindow
        self._menu_tag = view.tag
        uiscale = bui.app.ui_v1.uiscale
        PopupMenuWindow(
            position=btn.get_screen_space_center(),
            scale=(2.3 if uiscale is bui.UIScale.SMALL else 1.65 if uiscale is bui.UIScale.MEDIUM else 1.23),
            choices=['rename', 'remove'],
            choices_display=[bui.Lstr(value=tr('Rename')), bui.Lstr(value=tr('Remove'))],
            choices_disabled=['remove'] if is_current else [],
            current_choice='rename', delegate=self)

    def popup_menu_selected_choice(self, popup_window: Any, choice: str) -> None:
        del popup_window
        eng = switch_engine()
        tag = self._menu_tag
        if not tag:
            return
        title = next((v.title for v in eng.store.views() if v.tag == tag), tag)
        if choice == 'rename':
            alias = next((v.alias for v in eng.store.views() if v.tag == tag), '')
            TextPromptWindow(tr('Rename'), tr('A name for %s on this device. Leave it empty to show the '
                                              'game name.') % tag,
                             lambda text: eng.rename(tag, text), initial=alias, max_chars=MAX_ALIAS)
        elif choice == 'remove':
            ask(tr('Remove %s from this device?') % title + '\n'
                + tr('Only its saved login here is deleted. The account itself is not touched.'),
                lambda: eng.forget(tag), ok_text=tr('Remove'), cancel_selected=True)

    def popup_menu_closing(self, popup_window: Any) -> None:
        del popup_window

    # ------------------------------------------------------------------ checkboxes
    def _remember_changed(self, value: bool) -> None:
        eng = switch_engine()
        if value:
            return
        ask(tr('Turn off Remember accounts?') + '\n'
            + tr('All saved accounts are deleted from this device. You stay signed in to the current one.'),
            lambda: eng.set_remember(False), ok_text=tr('Turn off'), cancel_selected=True)
        # The box stays ticked until the player confirms.
        bui.apptimer(0.05, bui.WeakCallStrict(self._refresh_if_alive))

    def _account_button_changed(self, value: bool) -> None:
        eng = switch_engine()
        eng.set_pref('account_button', bool(value))
        eng._hook_account_button()


STRINGS.update({
    'BSM Switcher': ('BSM Switcher', 'BSM Switcher', 'BSM Switcher', 'BSM Switcher'),
    'Remember accounts on this device?': ('Запоминать аккаунты на этом устройстве?',
                                          'Hesaplar bu cihazda hatırlansın mı?',
                                          'تذكّر الحسابات على هذا الجهاز؟',
                                          '¿Recordar las cuentas en este dispositivo?'),
    'The login of every account you sign in to is saved, so you can switch with one tap.': (
        'Вход каждого аккаунта, в который вы входите, сохраняется, и переключаться можно одним касанием.',
        'Giriş yaptığınız her hesabın girişi kaydedilir; böylece tek dokunuşla geçiş yaparsınız.',
        'يُحفظ تسجيل دخول كل حساب تدخل إليه، لتتمكن من التبديل بلمسة واحدة.',
        'Se guarda el inicio de sesión de cada cuenta en la que entras, para cambiar con un toque.'),
    'Saved logins stay on this device only, in the game\'s private folder next to the game\'s own login. They are never sent anywhere.': (
        'Сохранённые входы остаются только на этом устройстве, в закрытой папке игры рядом с её собственным '
        'входом. Они никуда не отправляются.',
        'Kayıtlı girişler yalnızca bu cihazda, oyunun özel klasöründe, oyunun kendi girişinin yanında kalır. '
        'Hiçbir yere gönderilmez.',
        'تبقى تسجيلات الدخول المحفوظة على هذا الجهاز فقط، في المجلد الخاص باللعبة بجانب تسجيل دخولها. لا تُرسل '
        'إلى أي مكان.',
        'Los inicios de sesión guardados se quedan solo en este dispositivo, en la carpeta privada del juego '
        'junto a su propio inicio de sesión. Nunca se envían a ningún sitio.'),
    'Saved logins stay on this PC only, encrypted for your Windows user. They are never sent anywhere.': (
        'Сохранённые входы остаются только на этом ПК и зашифрованы для вашего пользователя Windows. Они '
        'никуда не отправляются.',
        'Kayıtlı girişler yalnızca bu bilgisayarda, Windows kullanıcınız için şifreli olarak kalır. Hiçbir '
        'yere gönderilmez.',
        'تبقى تسجيلات الدخول المحفوظة على هذا الحاسوب فقط، مشفّرة لمستخدم Windows الخاص بك. لا تُرسل إلى أي مكان.',
        'Los inicios de sesión guardados se quedan solo en este PC, cifrados para tu usuario de Windows. '
        'Nunca se envían a ningún sitio.'),
    'Anyone who can use this device as you can switch to these accounts.': (
        'Любой, кто может пользоваться этим устройством от вашего имени, сможет переключиться на эти аккаунты.',
        'Bu cihazı sizin adınıza kullanabilen herkes bu hesaplara geçebilir.',
        'أي شخص يستطيع استخدام هذا الجهاز باسمك يمكنه التبديل إلى هذه الحسابات.',
        'Cualquiera que pueda usar este dispositivo como tú puede cambiar a estas cuentas.'),
    'You can turn this off at any time: the saved logins are then deleted.': (
        'Это можно выключить в любой момент: сохранённые входы тогда удаляются.',
        'Bunu istediğiniz zaman kapatabilirsiniz: kayıtlı girişler o zaman silinir.',
        'يمكنك إيقاف هذا في أي وقت: عندها تُحذف تسجيلات الدخول المحفوظة.',
        'Puedes desactivarlo cuando quieras: entonces se borran los inicios de sesión guardados.'),
    'Remember': ('Запоминать', 'Hatırla', 'تذكّر', 'Recordar'),
    'BSM Mod is on and already has an account switcher, so BSM Switcher stays off. To use BSM Switcher, turn BSM Mod off in Settings > Plugins and restart the game.': (
        'BSM Mod включён, и в нём уже есть переключатель аккаунтов, поэтому BSM Switcher не работает. '
        'Чтобы пользоваться BSM Switcher, выключите BSM Mod в Настройки > Плагины и перезапустите игру.',
        'BSM Mod açık ve zaten bir hesap değiştiricisi var; bu yüzden BSM Switcher kapalı kalır. BSM Switcher\'ı '
        'kullanmak için Ayarlar > Eklentiler bölümünden BSM Mod\'u kapatıp oyunu yeniden başlatın.',
        'BSM Mod مفعّل وفيه مبدّل حسابات بالفعل، لذلك يبقى BSM Switcher متوقفًا. لاستخدام BSM Switcher أوقف '
        'BSM Mod من الإعدادات > الإضافات وأعد تشغيل اللعبة.',
        'BSM Mod está activado y ya tiene un cambiador de cuentas, así que BSM Switcher queda apagado. Para '
        'usar BSM Switcher, desactiva BSM Mod en Ajustes > Plugins y reinicia el juego.'),
    'Remembering accounts is off on this device.': ('Запоминание аккаунтов на этом устройстве выключено.',
                                                    'Bu cihazda hesapları hatırlama kapalı.',
                                                    'تذكّر الحسابات متوقف على هذا الجهاز.',
                                                    'Recordar cuentas está desactivado en este dispositivo.'),
    'Saved logins are only ever kept where other apps and other users cannot read them.': (
        'Сохранённые входы хранятся только там, где их не могут прочитать другие приложения и пользователи.',
        'Kayıtlı girişler yalnızca başka uygulamaların ve kullanıcıların okuyamayacağı yerde tutulur.',
        'تُحفظ تسجيلات الدخول فقط حيث لا تستطيع التطبيقات الأخرى والمستخدمون الآخرون قراءتها.',
        'Los inicios de sesión guardados solo se guardan donde otras apps y otros usuarios no pueden leerlos.'),
    'Keep several accounts on this device and switch between them with one tap, without typing passwords again and without leaving your server.': (
        'Держите несколько аккаунтов на этом устройстве и переключайтесь между ними одним касанием — без '
        'повторного ввода паролей и не уходя с сервера.',
        'Bu cihazda birkaç hesap tutun ve aralarında tek dokunuşla geçin: şifreleri yeniden yazmadan ve '
        'sunucunuzdan ayrılmadan.',
        'احتفظ بعدة حسابات على هذا الجهاز وبدّل بينها بلمسة واحدة، دون كتابة كلمات المرور مجددًا ودون مغادرة سيرفرك.',
        'Ten varias cuentas en este dispositivo y cambia entre ellas con un toque, sin volver a escribir '
        'contraseñas y sin salir de tu servidor.'),
    'Remember accounts': ('Запоминать аккаунты', 'Hesapları hatırla', 'تذكّر الحسابات', 'Recordar cuentas'),
    'Nothing is saved until you turn this on.': ('Пока вы это не включите, ничего не сохраняется.',
                                                 'Bunu açana kadar hiçbir şey kaydedilmez.',
                                                 'لا يُحفظ شيء حتى تفعّل هذا.',
                                                 'No se guarda nada hasta que lo actives.'),
    'Switching account...': ('Переключение аккаунта...', 'Hesap değiştiriliyor...', 'جارٍ تبديل الحساب...',
                             'Cambiando de cuenta...'),
    'You are not signed in. Tap an account to sign in to it.': (
        'Вы не вошли. Нажмите на аккаунт, чтобы войти в него.',
        'Giriş yapmadınız. Giriş yapmak için bir hesaba dokunun.',
        'لم تسجّل الدخول. اضغط على حساب للدخول إليه.',
        'No has iniciado sesión. Toca una cuenta para entrar en ella.'),
    'You are not signed in.': ('Вы не вошли в аккаунт.', 'Giriş yapmadınız.', 'لم تسجّل الدخول.',
                               'No has iniciado sesión.'),
    'No saved accounts yet. Sign in to an account in the game and it appears here by itself.': (
        'Сохранённых аккаунтов пока нет. Войдите в аккаунт в игре — он появится здесь сам.',
        'Henüz kayıtlı hesap yok. Oyunda bir hesaba giriş yapın; burada kendiliğinden görünür.',
        'لا توجد حسابات محفوظة بعد. سجّل الدخول إلى حساب في اللعبة وسيظهر هنا تلقائيًا.',
        'Aún no hay cuentas guardadas. Inicia sesión en una cuenta en el juego y aparecerá aquí sola.'),
    'Remember accounts on this device': ('Запоминать аккаунты на этом устройстве',
                                         'Hesapları bu cihazda hatırla', 'تذكّر الحسابات على هذا الجهاز',
                                         'Recordar las cuentas en este dispositivo'),
    'Account button opens this list': ('Кнопка аккаунта открывает этот список',
                                       'Hesap düğmesi bu listeyi açar', 'زر الحساب يفتح هذه القائمة',
                                       'El botón de cuenta abre esta lista'),
    'Saved logins stay on this device, in the game\'s private folder. They are never sent anywhere.': (
        'Сохранённые входы остаются на этом устройстве, в закрытой папке игры. Они никуда не отправляются.',
        'Kayıtlı girişler bu cihazda, oyunun özel klasöründe kalır. Hiçbir yere gönderilmez.',
        'تبقى تسجيلات الدخول المحفوظة على هذا الجهاز في المجلد الخاص باللعبة. لا تُرسل إلى أي مكان.',
        'Los inicios de sesión guardados se quedan en este dispositivo, en la carpeta privada del juego. '
        'Nunca se envían a ningún sitio.'),
    'Saved logins stay on this PC, encrypted for your Windows user. They are never sent anywhere.': (
        'Сохранённые входы остаются на этом ПК и зашифрованы для вашего пользователя Windows. Они никуда не '
        'отправляются.',
        'Kayıtlı girişler bu bilgisayarda, Windows kullanıcınız için şifreli olarak kalır. Hiçbir yere '
        'gönderilmez.',
        'تبقى تسجيلات الدخول المحفوظة على هذا الحاسوب مشفّرة لمستخدم Windows الخاص بك. لا تُرسل إلى أي مكان.',
        'Los inicios de sesión guardados se quedan en este PC, cifrados para tu usuario de Windows. Nunca se '
        'envían a ningún sitio.'),
    'This game version switches accounts with a restart.': (
        'Эта версия игры переключает аккаунты с перезапуском.',
        'Bu oyun sürümü hesapları yeniden başlatarak değiştirir.',
        'هذا الإصدار من اللعبة يبدّل الحسابات بإعادة التشغيل.',
        'Esta versión del juego cambia de cuenta con un reinicio.'),
    'Signed in': ('Вы здесь', 'Giriş yapıldı', 'مسجّل الدخول', 'Sesión iniciada'),
    'Sign in again': ('Войдите заново', 'Yeniden giriş yapın', 'سجّل الدخول مجددًا', 'Inicia sesión otra vez'),
    'Tap to switch': ('Нажмите для входа', 'Geçmek için dokunun', 'اضغط للتبديل', 'Toca para cambiar'),
    'Rename': ('Переименовать', 'Yeniden adlandır', 'إعادة التسمية', 'Renombrar'),
    'Remove': ('Удалить', 'Kaldır', 'إزالة', 'Quitar'),
    'A name for %s on this device. Leave it empty to show the game name.': (
        'Имя для %s на этом устройстве. Оставьте пустым, чтобы показывать игровое имя.',
        '%s için bu cihazdaki ad. Oyun adını göstermek için boş bırakın.',
        'اسم لـ %s على هذا الجهاز. اتركه فارغًا لعرض اسم اللعبة.',
        'Un nombre para %s en este dispositivo. Déjalo vacío para mostrar el nombre del juego.'),
    'Remove %s from this device?': ('Удалить %s с этого устройства?', '%s bu cihazdan kaldırılsın mı?',
                                    'إزالة %s من هذا الجهاز؟', '¿Quitar %s de este dispositivo?'),
    'Only its saved login here is deleted. The account itself is not touched.': (
        'Удаляется только сохранённый здесь вход. Сам аккаунт не затрагивается.',
        'Yalnızca buradaki kayıtlı girişi silinir. Hesabın kendisine dokunulmaz.',
        'يُحذف فقط تسجيل الدخول المحفوظ هنا. الحساب نفسه لا يتأثر.',
        'Solo se borra su inicio de sesión guardado aquí. La cuenta en sí no se toca.'),
    'Turn off Remember accounts?': ('Выключить «Запоминать аккаунты»?', 'Hesapları hatırla kapatılsın mı?',
                                    'إيقاف تذكّر الحسابات؟', '¿Desactivar Recordar cuentas?'),
    'All saved accounts are deleted from this device. You stay signed in to the current one.': (
        'Все сохранённые аккаунты будут удалены с этого устройства. Вы останетесь в текущем аккаунте.',
        'Kayıtlı tüm hesaplar bu cihazdan silinir. Şu anki hesapta giriş yapmış olarak kalırsınız.',
        'تُحذف كل الحسابات المحفوظة من هذا الجهاز. تبقى مسجّل الدخول في الحساب الحالي.',
        'Se borran todas las cuentas guardadas de este dispositivo. Sigues con la sesión de la cuenta actual.'),
    'Turn off': ('Выключить', 'Kapat', 'إيقاف', 'Desactivar'),
})


# ==================================================================================================
# plugins/switcher/plugin.py: BSM Switcher: the plugin class (entry point the game loads).
# ==================================================================================================
def _open_switcher_from_account_button() -> None:
    """'Manage accounts...' in the quick list: open as a side window, the way the game opens Account."""
    try:
        bui.app.ui_v1.auxiliary_window_activate(
            win_type=SwitcherWindow,
            win_create_call=lambda: SwitcherWindow(origin_widget=bui.get_special_widget('account_button')))
    except Exception:
        bui.getsound('error').play()


# ba_meta export babase.Plugin
class BsmSwitcher(babase.Plugin):
    """BSM Switcher: keep several game accounts on this device and switch with one tap."""

    def on_app_running(self) -> None:
        ctx = BsmContext(SWITCHER_ID, SWITCHER_VERSION, __file__)
        engine = SwitchEngine(ctx)
        engine.open_manage = _open_switcher_from_account_button
        _ENGINE[0] = engine
        ctx.coexistence_notice()
        engine.start()

    def has_settings_ui(self) -> bool:
        return True

    def show_settings_ui(self, source_widget=None) -> None:
        del source_widget       # we slide in as the next page, like the game's own Plugin Settings
        if _ENGINE[0] is None:
            bui.getsound('error').play()
            return
        open_plugin_window(lambda: SwitcherWindow(transition='in_right'))
