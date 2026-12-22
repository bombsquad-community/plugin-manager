# ba_meta require api 9
# Copyright 2026 BSM (https://github.com/bsmpy). MIT License.
"""BSM Replays: a toolbar while watching a replay (seek, speed, pause), a free camera (replays only), a small
movie maker, Save moment in the pause menu, and share / import replays.

Settings > Advanced > Plugins > BSM Replays > Settings, or Watch > My Replays > BSM.

Discord: https://discord.gg/Jhx2cQusMb
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import stat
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
    plugin_name="bsm_replays",
    description="Replay toolbar: seek, speed, pause, free camera, camera movie maker and Save moment in the pause menu.",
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


def size_text(num_bytes: int, lang: str | None = None) -> str:
    """'54 KB' / '3.4 MB' (units translated)."""
    n = max(0, int(num_bytes or 0))
    if n >= 1024 * 1024:
        return '%.1f %s' % (n / 1048576.0, tr('MB', lang))
    return '%d %s' % (max(1, round(n / 1024.0)) if n else 0, tr('KB', lang))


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


def popup_scale() -> float:
    """Scale the game uses for its small popup menus at the current UI size."""
    uiscale = bui.app.ui_v1.uiscale
    return 2.3 if uiscale is bui.UIScale.SMALL else 1.65 if uiscale is bui.UIScale.MEDIUM else 1.23


# ----------------------------------------------------------------------------------- quit / restart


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


class _PopupDelegate:
    """Delegate object for the game's PopupMenuWindow (it calls these two methods)."""

    def __init__(self, on_pick: Callable[[str], Any]):
        self._on_pick = on_pick
        self.popup: Any = None
        self.watch: Any = None

    def popup_menu_selected_choice(self, popup_window: Any, choice: str) -> None:
        del popup_window
        self._on_pick(choice)

    def popup_menu_closing(self, popup_window: Any) -> None:
        del popup_window
        self.watch = None
        _OPEN_POPUPS[:] = [d for d in _OPEN_POPUPS if d is not self]


_OPEN_POPUPS: list = []      # keeps the delegates alive while their popup is up


def popup_menu(origin: Any, items: list, on_pick: Callable[[str], Any], current: str | None = None,
               width: float = 260.0, disabled: list | None = None, owner: Any = None) -> None:
    """The game's own small popup menu. items = [(key, label)]; on_pick(key). origin: a widget or a screen
    position (x, y). owner: the window's root widget; the menu closes together with it."""
    from bauiv1lib.popup import PopupMenuWindow
    if not items:
        return
    if isinstance(origin, tuple):
        pos = origin
    else:
        try:
            pos = origin.get_screen_space_center()
        except Exception:
            pos = (0.0, 0.0)
    delegate = _PopupDelegate(on_pick)
    _OPEN_POPUPS.append(delegate)
    keys = [k for k, _l in items]
    delegate.popup = PopupMenuWindow(
        position=pos, choices=keys, choices_display=[bui.Lstr(value=str(lab)) for _k, lab in items],
        current_choice=current if current in keys else keys[0], delegate=delegate, width=width,
        scale=popup_scale() * (0.8 if owner is not None and bui.app.ui_v1.uiscale is not bui.UIScale.SMALL else 1.0),
        choices_disabled=list(disabled or []))
    if owner is not None:
        def check() -> None:
            if not owner or owner.transitioning_out:
                delegate.watch = None
                delegate.popup.on_popup_cancel()
        delegate.watch = bui.AppTimer(0.05, check, repeat=True)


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
# common/pausemenu.py: A row of small BSM buttons in the game's pause menu, shared by the BSM plugins that put something there
# ==================================================================================================
PAUSE_ROW_H = 38.0          # height the row adds to the menu


def register_pause_section(plugin_id: str, order: int, rows_fn: Callable[[Any], list]) -> None:
    """rows_fn(menu window) -> buttons, each a dict: {'text': str, 'call': callable(button widget),
    'color': optional}."""
    sections = registry().setdefault('pause_sections', {})
    sections[plugin_id] = (int(order), rows_fn)
    _install_patch()


def unregister_pause_section(plugin_id: str) -> None:
    registry().setdefault('pause_sections', {}).pop(plugin_id, None)


def _collect_buttons(win: Any) -> list:
    out: list = []
    sections = sorted(registry().get('pause_sections', {}).items(), key=lambda kv: kv[1][0])
    for _pid, (_order, fn) in sections:
        try:
            got = fn(win) or []
        except Exception:
            got = []
        out += [r for r in got if isinstance(r, dict) and callable(r.get('call'))]
    return out[:3]


def _install_patch() -> None:
    reg = registry()
    if reg.get('pause_patch_installed'):
        return
    try:
        from bauiv1lib.ingamemenu import InGameMenuWindow
    except Exception:
        return
    orig = InGameMenuWindow._refresh
    if getattr(orig, '_bsm_pause', False):
        reg['pause_patch_installed'] = True
        return

    def _refresh(self: Any) -> None:
        buttons = _collect_buttons(self)
        if not buttons:
            orig(self)
            return
        root = self._root_widget
        # In a replay the game draws its playback buttons under the menu, so there the row goes to the top.
        at_top = bool(bs.is_in_replay())
        size = {'w': 250.0, 'h': 130.0}
        saved = {n: getattr(bui, n) for n in ('buttonwidget', 'textwidget', 'imagewidget', 'containerwidget')}

        def wrap(name: str) -> Callable:
            fn = saved[name]

            def shifted(*args: Any, **kwargs: Any) -> Any:
                if name == 'containerwidget' and kwargs.get('edit') is root and 'size' in kwargs:
                    size['w'], size['h'] = kwargs['size']
                    kwargs['size'] = (size['w'], size['h'] + PAUSE_ROW_H)
                elif not at_top and kwargs.get('parent') is root and 'position' in kwargs:
                    x, y = kwargs['position']
                    kwargs['position'] = (x, y + PAUSE_ROW_H)
                return fn(*args, **kwargs)
            return shifted
        try:
            for n in saved:
                setattr(bui, n, wrap(n))
            orig(self)
        finally:
            for n, fn in saved.items():
                setattr(bui, n, fn)
        try:
            _draw_row(root, buttons, size['w'], size['h'] - 6.0 if at_top else 18.0)
        except Exception:
            pass

    _refresh._bsm_pause = True          # type: ignore[attr-defined]
    InGameMenuWindow._refresh = _refresh
    reg['pause_patch_installed'] = True


def _draw_row(root: Any, buttons: list, width: float, y: float) -> None:
    total, gap = 200.0, 6.0
    bw = (total - gap * (len(buttons) - 1)) / len(buttons)
    x = (width - total) * 0.5
    for b in buttons:
        btn = bui.buttonwidget(parent=root, position=(x, y), size=(bw, 28), label=str(b.get('text') or ''),
                               autoselect=True, text_scale=0.5, color=b.get('color') or (0.6, 0.53, 0.63),
                               textcolor=(1, 1, 1))
        bui.buttonwidget(edit=btn, on_activate_call=lambda c=b['call'], w=btn: c(w))
        x += bw + gap


# ==================================================================================================
# plugins/replays/replaylib.py: BSM Replays data: replay files, share / import links, moments, the camera path of the movie maker.
# ==================================================================================================
REPLAY_UPLOAD_PATH = '/api/plugin/replay-upload/'     # new (SITE_API.md section 8)
REPLAY_LINK_PATH = '/r/'                              # <site>/r/<id>  ->  <site>/r/<id>.brp is the file
MAX_REPLAY_BYTES = 20 * 1024 * 1024
BRP_MAGIC = b'%G'                  # every replay file the game writes starts with these two bytes
LAST_REPLAY = '__lastReplay'


def brp_ok(data: bytes) -> bool:
    return len(data) > 16 and data[:2] == BRP_MAGIC


def safe_name(name: str, fallback: str = 'BSM replay') -> str:
    """A file name that is valid on every platform (no path parts)."""
    out = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(name or '')).strip(' .')[:60]
    if re.match(r'^(con|prn|aux|nul|com\d|lpt\d)(\.|$)', out, re.I):      # device names: Windows refuses such files
        out = '_' + out
    return out or fallback


def unique_path(folder: str, base: str, ext: str = '.brp') -> str:
    base = safe_name(base)
    path = os.path.join(folder, base + ext)
    k = 2
    while os.path.exists(path):
        path = os.path.join(folder, '%s (%d)%s' % (base, k, ext))
        k += 1
    return path


def list_replays(folder: str, with_last: bool = False) -> list:
    """[(name without .brp, size, mtime)] newest first."""
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith('.brp')]
    except OSError:
        return []
    out = []
    for n in names:
        if n[:-4] == LAST_REPLAY and not with_last:
            continue
        try:
            st = os.stat(os.path.join(folder, n))
        except OSError:
            continue
        out.append((n[:-4], st.st_size, st.st_mtime))
    out.sort(key=lambda r: -r[2])
    return out


def parse_replay_link(text: str, site: str) -> str | None:
    """'https://bs.bsm.best/r/AbC123' (also without https://, with .brp or a trailing /) -> 'AbC123'."""
    text = str(text or '').strip()
    host = re.sub(r'^https?://', '', site.rstrip('/'))
    m = re.match(r'^(?:https?://)?' + re.escape(host) + r'/r/([A-Za-z0-9_-]{4,64})(?:\.brp)?/?$', text)
    return m.group(1) if m else None


def share_url_ok(url, site: str) -> bool:
    return isinstance(url, str) and url.startswith(site.rstrip('/') + '/')


# ----------------------------------------------------------------------------------- moments
class Moments:
    """'Save moment' marks: replay name -> where to start watching (seconds from the start)."""

    def __init__(self, path: str):
        self.path = path

    def all(self) -> dict:
        d = read_json(self.path, {})
        return d if isinstance(d, dict) else {}

    def mark(self, name: str, seek: float, now: float | None = None) -> None:
        d = self.all()
        d[name] = {'seek': round(max(0.0, float(seek)), 1), 'saved': int(time.time() if now is None else now)}
        write_json(self.path, dict(list(d.items())[-200:]))

    def seek_of(self, name: str) -> float:
        try:
            return float((self.all().get(name) or {}).get('seek') or 0.0)
        except (TypeError, ValueError):
            return 0.0


def moment_seek(recording_started: float | None, now: float, before: float = 120.0) -> float:
    """Where 'the last 2 minutes' start inside the replay being recorded now."""
    if not recording_started:
        return 0.0
    return max(0.0, now - recording_started - before)


def seek_is_broken(version: str) -> bool:
    """BombSquad 1.8 closes any replay on a seek ("Error reading replay file"); 1.7 seeks fine."""
    try:
        return tuple(int(v) for v in str(version).split('.')[:2]) >= (1, 8)
    except ValueError:
        return False


class ReplayClock:
    """Where a replay is, in seconds, counted from the speed and the pauses (the game does not tell it)."""

    def __init__(self) -> None:
        self.pos = 0.0
        self._t: float | None = None
        self._rate = 1.0

    def restart(self, now: float) -> None:
        self.pos, self._t, self._rate = 0.0, now, 1.0

    def step(self, now: float, rate: float) -> float:
        """Count the time since the last step with the rate it had, then remember the new rate."""
        if self._t is not None:
            self.pos += max(0.0, now - self._t) * self._rate
        self._t, self._rate = now, max(0.0, rate)
        return self.pos


def seek_steps(seconds: float, step: float = 600.0) -> list:
    out = []
    left = float(seconds)
    while left > 0.01:
        out.append(min(left, step))
        left -= step
    return out


# ----------------------------------------------------------------------------------- movie maker
MOVIE_DURATIONS = (1.0, 2.0, 3.0, 5.0, 8.0)


def catmull_rom(p0, p1, p2, p3, u: float) -> list:
    """Point between p1 and p2 (u 0..1) on a curve through every key (no stop at the keys)."""
    u2, u3 = u * u, u * u * u
    return [0.5 * (2 * p1[i] + (-p0[i] + p2[i]) * u + (2 * p0[i] - 5 * p1[i] + 4 * p2[i] - p3[i]) * u2 +
                   (-p0[i] + 3 * p1[i] - 3 * p2[i] + p3[i]) * u3) for i in range(3)]


class Movie:
    """Camera keys (position, target, seconds to the next key) and smooth playback between them."""

    def __init__(self):
        self.keys: list = []
        self.duration = 2.0

    def add(self, pos, target) -> int:
        self.keys.append({'p': [float(v) for v in pos], 't': [float(v) for v in target], 'dur': self.duration})
        return len(self.keys)

    def next_duration(self) -> float:
        i = MOVIE_DURATIONS.index(self.duration) if self.duration in MOVIE_DURATIONS else 0
        self.duration = MOVIE_DURATIONS[(i + 1) % len(MOVIE_DURATIONS)]
        if self.keys:
            self.keys[-1]['dur'] = self.duration
        return self.duration

    def clear(self) -> None:
        self.keys = []

    def total(self) -> float:
        return sum(k['dur'] for k in self.keys[:-1])

    def sample(self, t: float) -> tuple | None:
        """(position, target) at time t (eased at the start and the end), or None when there are < 2 keys."""
        keys = self.keys
        if len(keys) < 2:
            return None
        total = self.total()
        if t >= total:
            return list(keys[-1]['p']), list(keys[-1]['t'])
        t = max(0.0, t)
        if total > 0:
            x = t / total
            t = total * (x * x * (3 - 2 * x))
        i = 0
        while i < len(keys) - 2 and t >= keys[i]['dur']:
            t -= keys[i]['dur']
            i += 1
        u = max(0.0, min(1.0, t / max(0.01, keys[i]['dur'])))
        k0, k1, k2, k3 = keys[max(0, i - 1)], keys[i], keys[i + 1], keys[min(len(keys) - 1, i + 2)]
        return (catmull_rom(k0['p'], k1['p'], k2['p'], k3['p'], u),
                catmull_rom(k0['t'], k1['t'], k2['t'], k3['t'], u))


# ----------------------------------------------------------------------------------- free camera
CAM_MIN_DIST, CAM_MAX_DIST = 3.0, 70.0
CAM_CENTER = (0.0, 0.5, 0.0)            # the middle of the pitch
# name -> (direction from the pitch centre to the camera, share of the normal camera distance)
CAM_VIEWS = {'main': ((0.0, 0.93, 1.0), 1.0), 'side': ((0.0, 0.38, 1.0), 0.85), 'left': ((-1.0, 0.55, 0.0), 0.85),
             'right': ((1.0, 0.55, 0.0), 0.85), 'top': ((0.0, 1.0, 0.03), 1.0)}


def _polar(pos, target) -> tuple:
    d = [pos[i] - target[i] for i in range(3)]
    dist = math.sqrt(sum(v * v for v in d)) or 0.001
    return math.atan2(d[0], d[2]), math.asin(max(-1.0, min(1.0, d[1] / dist))), dist


def _from_polar(target, yaw: float, pitch: float, dist: float) -> list:
    c = math.cos(pitch) * dist
    return [target[0] + math.sin(yaw) * c, target[1] + math.sin(pitch) * dist, target[2] + math.cos(yaw) * c]


def cam_orbit(pos, target, yaw_deg: float, pitch_deg: float) -> list:
    """Turn around the point the camera looks at. Never flips over the top, never goes under the floor."""
    yaw, pitch, dist = _polar(pos, target)
    pitch = max(math.radians(4), min(math.radians(88), pitch + math.radians(pitch_deg)))
    return _from_polar(target, yaw + math.radians(yaw_deg), pitch, dist)


def cam_pan(pos, target, right: float, forward: float) -> tuple:
    """Slide camera and target over the floor, relative to where the camera looks."""
    yaw, _pitch, _dist = _polar(pos, target)
    dx = math.cos(yaw) * right - math.sin(yaw) * forward
    dz = -math.sin(yaw) * right - math.cos(yaw) * forward
    return [pos[0] + dx, pos[1], pos[2] + dz], [target[0] + dx, target[1], target[2] + dz]


def cam_dolly(pos, target, k: float) -> list:
    yaw, pitch, dist = _polar(pos, target)
    return _from_polar(target, yaw, pitch, max(CAM_MIN_DIST, min(CAM_MAX_DIST, dist * k)))


def cam_view(name: str, normal_dist: float) -> tuple:
    direction, share = CAM_VIEWS[name]
    n = math.sqrt(sum(v * v for v in direction))
    dist = max(18.0, min(36.0, normal_dist)) * share
    return [CAM_CENTER[i] + direction[i] / n * dist for i in range(3)], list(CAM_CENTER)


def ease(cur: list, goal: list, k: float) -> list:
    return [c + (g - c) * k for c, g in zip(cur, goal)]


def far_apart(a, b, eps: float = 0.01) -> bool:
    return any(abs(x - y) > eps for x, y in zip(a, b))


# ==================================================================================================
# plugins/replays/goals.py: BSM Replays, "Your goals": which of the player's last goals are inside a replay on this device, and where.
# ==================================================================================================
GOALS_PATH = '/api/plugin/my-goals/'
GOAL_BEFORE = 10.0              # start watching this many seconds before the goal
MAX_GOALS = 5
MAX_RECORDING = 6 * 3600.0
MODE_NAMES = {'7v7': '6v6'}


class Recordings:
    """Replay name -> when its recording started (the game does not write that down)."""

    def __init__(self, path: str):
        self.path = path

    def all(self) -> dict:
        d = read_json(self.path, {})
        return {k: float(v) for k, v in d.items() if isinstance(v, (int, float)) and not isinstance(v, bool)} \
            if isinstance(d, dict) else {}

    def started(self, name: str, at: float | None) -> None:
        d = self.all()
        d.pop(name, None)
        if at:
            d[name] = round(at, 1)
        write_json(self.path, dict(list(d.items())[-200:]))

    def copied(self, src: str, dst: str) -> None:
        self.started(dst, self.all().get(src))


def goals_here(answer, started: dict, replays: list) -> list:
    """[{'name', 'seek', 'title', 'at'}], newest first. replays: list_replays()."""
    out: list = []
    matches = answer.get('matches') if isinstance(answer, dict) else None
    for m in (matches if isinstance(matches, list) else [])[:10]:
        if not isinstance(m, dict) or not isinstance(m.get('ended_at'), (int, float)):
            continue
        for g in (m.get('goals') if isinstance(m.get('goals'), list) else [])[:20]:
            left = g.get('before_end') if isinstance(g, dict) else None
            if not isinstance(left, (int, float)) or isinstance(left, bool) or not 0 <= left < MAX_RECORDING:
                continue
            at = m['ended_at'] - left
            for name, _size, end in replays:
                start = started.get(name)
                if start is None or not start < at < end or end - start > MAX_RECORDING:
                    continue
                mode = str(m.get('mode') or '')[:12]
                score = g.get('score')
                if isinstance(score, (list, tuple)) and len(score) == 2:
                    score = '%s:%s' % tuple(score)
                out.append({'name': name, 'seek': max(0.0, at - start - GOAL_BEFORE), 'at': at,
                            'title': '   '.join(x for x in (MODE_NAMES.get(mode, mode), str(score or '')[:9]) if x)})
                break
    out.sort(key=lambda r: -r['at'])
    return out[:MAX_GOALS]


def goal_when(at: float) -> str:
    return time.strftime('%d.%m %H:%M', time.localtime(at))


# ==================================================================================================
# plugins/replays/engine.py: BSM Replays engine: toolbar while a replay plays, free camera (replays only), movie maker, Save moment,
# ==================================================================================================
REPLAYS_ID = 'bsm_replays'
REPLAYS_VERSION = '1.2.0'
PREF_DEFAULTS = {'toolbar': True, 'free_cam': True, 'pause_save': True, 'watch_button': True}


def replays_dir() -> str:
    try:
        return bui.get_replays_dir()
    except Exception:
        return ''


class ReplaysEngine:
    def __init__(self, ctx: BsmContext):
        self.ctx = ctx
        self.moments = Moments(os.path.join(ctx.dir, 'moments.json'))
        self.recordings = Recordings(os.path.join(ctx.dir, 'recordings.json'))
        self.goals: Any = None                   # the site's last answer about the player's goals
        self._goals_asked = -1e9
        self._seek_to: float | None = None       # watch(name, seek): one time
        self.movie = Movie()
        self._prefs_file = os.path.join(ctx.dir, 'prefs.json')
        self.revision = 0
        self.open_window: Callable[[], Any] | None = None       # set by the plugin class
        self._bar: Any = None
        self._bar_key: Any = None
        self._cam = False
        self._cam_p: list = [0.0, 0.0, 0.0]
        self._cam_t: list = [0.0, 0.0, 0.0]
        self._goal_p: list = [0.0, 0.0, 0.0]     # where the camera is gliding to
        self._goal_t: list = [0.0, 0.0, 0.0]
        self._cam_dist = 28.0
        self._cam_timer: Any = None
        self._show_movie = False
        self._hidden = False                     # hidden with the X button until 'Show the toolbar'
        self._rec_hold: Any = None
        self._movie_timer: Any = None
        self._movie_t0 = 0.0
        self._movie_rec = False
        self._timer: Any = None
        self._session_key: Any = None
        self.recording_t0: float | None = None
        self._opened: tuple | None = None        # (replay name, time) the Watch window opened
        self._seeked = False
        # BombSquad 1.8 cannot seek: go() plays fast to the place instead (see there)
        self._slow_seek = seek_is_broken(getattr(getattr(bui.app, 'env', None), 'engine_version', ''))
        self._clock = ReplayClock()
        self._path: str | None = None            # the replay file that plays now
        self._go_target: float | None = None
        self._go_back: tuple = (0, False)        # the speed and the pause to return to
        self._go_timer: Any = None

    # ------------------------------------------------------------------ prefs
    def prefs(self) -> dict:
        d = read_json(self._prefs_file, {})
        out = dict(PREF_DEFAULTS)
        if isinstance(d, dict):
            out.update({k: v for k, v in d.items() if k in PREF_DEFAULTS and isinstance(v, bool)})
        return out

    def set_pref(self, key: str, value: bool) -> None:
        d = self.prefs()
        d[key] = bool(value)
        write_json(self._prefs_file, d)
        if key == 'pause_save':
            self._pause_section()
        if key == 'toolbar':
            self._hidden = False
        if key == 'free_cam' and not value:
            self.camera(False)
        self._bar_key = None
        self.revision += 1

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        if self.ctx.passive:
            return
        self._timer = bui.AppTimer(0.25, self._tick, repeat=True)
        self._pause_section()
        self._patch_replay_session()
        self._patch_watch_window()

    def _tick(self) -> None:
        try:
            in_replay = bool(bs.is_in_replay())
        except Exception:
            in_replay = False
        self._track_recording()
        if in_replay:
            self._count()
            self._moment_seek_once()
        elif self._cam:
            self.camera(False)
        if self._movie_timer is not None and not in_replay:
            self.movie_stop()
        want = in_replay and self.prefs().get('toolbar') and not self._hidden and not self._movie_rec \
            and not self._main_window_up()
        key = (self._cam, self._show_movie, len(self.movie.keys), self.movie.duration, bs.is_replay_paused() if in_replay else False,
               bs.get_replay_speed_exponent() if in_replay else 0, self.prefs().get('free_cam'))
        if want and (self._bar is None or not self._bar or key != self._bar_key):
            self._make_bar()
            self._bar_key = key
        elif not want and self._bar is not None:
            self._kill_bar()

    @staticmethod
    def _main_window_up() -> bool:
        try:
            return bool(bui.app.ui_v1.has_main_window())
        except Exception:
            return False

    def _track_recording(self) -> None:
        """When the replay the game records now started (a new server join or a new local game)."""
        info = host_info()
        if info is not None:
            key = ('net', str(info.address), int(info.port or 0))
        else:
            sess = bs.get_foreground_host_session()
            key = ('local', id(sess)) if sess is not None and 'MainMenu' not in type(sess).__name__ else None
        if key != self._session_key:
            self._session_key = key
            self.recording_t0 = time.time() if key is not None and not bs.is_in_replay() else None
            if self.recording_t0 is not None:
                self.recordings.started(LAST_REPLAY, self.recording_t0)

    # ------------------------------------------------------------------ toolbar
    def _kill_bar(self) -> None:
        if self._bar:
            self._bar.delete()
        self._bar = None
        self._bar_key = None

    def _make_bar(self) -> None:
        self._kill_bar()
        paused = bs.is_replay_paused()
        speed = pow(2.0, bs.get_replay_speed_exponent())
        cam_ok = bool(self.prefs().get('free_cam'))
        chars = bui.SpecialChar
        # a button: (label, call, width, repeats while held)
        row1: list = [('-60', lambda: self.seek(-60), 58, True), ('-10', lambda: self.seek(-10), 58, True),
                      (bui.charstr(chars.PLAY_BUTTON if paused else chars.PAUSE_BUTTON), self.pause_toggle, 66, False),
                      ('+10', lambda: self.seek(10), 58, True), ('+60', lambda: self.seek(60), 58, True),
                      ('-', lambda: self.speed(-1), 42, False),
                      ('x%g' % speed, lambda: self.speed(0, reset=True), 62, False),
                      ('+', lambda: self.speed(1), 42, False)]
        if cam_ok:
            row1.append((tr('Camera') + (' \u2713' if self._cam else ''), lambda: self.camera(not self._cam), 110, False))
        row1 += [(tr('Menu'), self.open_menu, 84, False), ('X', self.hide_bar, 42, False)]
        rows = [row1]
        if cam_ok and self._cam:
            rows.append([(tr(label), lambda n=name: self.cam_goto(n), 104, False) for name, label in
                         (('main', 'Normal'), ('side', 'Side'), ('left', 'Left goal'), ('right', 'Right goal'),
                          ('top', 'From above'))] +
                        [(tr('Movie') + (' \u2713' if self._show_movie else ''), self.movie_toggle, 104, False)])
            rows.append([('\u25c0', lambda: self.cam_slide(-1.2, 0.0), 50, True),
                         ('\u25b6', lambda: self.cam_slide(1.2, 0.0), 50, True),
                         ('\u25b2', lambda: self.cam_slide(0.0, 1.2), 50, True),
                         ('\u25bc', lambda: self.cam_slide(0.0, -1.2), 50, True),
                         (tr('Turn') + ' <', lambda: self.cam_turn(-7.0, 0.0), 88, True),
                         (tr('Turn') + ' >', lambda: self.cam_turn(7.0, 0.0), 88, True),
                         (tr('Up'), lambda: self.cam_turn(0.0, 4.0), 72, True),
                         (tr('Down'), lambda: self.cam_turn(0.0, -4.0), 72, True),
                         (tr('Closer'), lambda: self.cam_zoom(0.93), 80, True),
                         (tr('Farther'), lambda: self.cam_zoom(1.075), 80, True)])
        if cam_ok and self._cam and self._show_movie:
            n = len(self.movie.keys)
            rows.append([(tr('Key') + (' %d' % n if n else ' +'), self.movie_key, 104, False),
                         ('%g s' % self.movie.duration, self.movie_duration, 104, False),
                         (tr('Play'), lambda: self.movie_play(False), 104, False),
                         (tr('REC'), lambda: self.movie_play(True), 104, False),
                         (tr('Stop'), self.movie_stop, 104, False), (tr('Clear'), self.movie_clear, 104, False)])
        gap, bh = 5.0, 38.0
        width = max(sum(b[2] + gap for b in r) for r in rows) + gap + 12
        height = len(rows) * (bh + gap) + gap + 6
        uiscale = bui.app.ui_v1.uiscale
        sc = 1.25 if uiscale is bui.UIScale.SMALL else 0.95 if uiscale is bui.UIScale.MEDIUM else 0.75
        left, right, bottom, _top = bui.uibounds()
        sc = min(sc, (right - left) * 0.96 / width)
        # At the bottom, like a video player: the scoreboard and the pitch stay visible. The game sends Esc / Back /
        # the menu button to the topmost window while any window is up, so the bar must answer it: it opens the menu.
        bar = bui.containerwidget(parent=bui.get_special_widget('overlay_stack'), size=(width, height), scale=sc,
                                  stack_offset=(0, bottom + height * sc * 0.5 + 12), background=True,
                                  on_cancel_call=self.open_menu)
        y = height - gap - 3 - bh
        for ri, row in enumerate(rows):
            x = (width - sum(b[2] + gap for b in row) + gap) * 0.5
            for ci, (label, call, bw, rep) in enumerate(row):
                btn = bui.buttonwidget(parent=bar, position=(x, y), size=(bw, bh), label=label, button_type='square',
                                       text_scale=0.7, autoselect=True, repeat=rep, enable_sound=not rep,
                                       on_activate_call=call)
                if ri == 0 and ci == 2:
                    bui.containerwidget(edit=bar, selected_child=btn)
                x += bw + gap
            y -= bh + gap
        self._bar = bar

    def open_menu(self) -> None:
        """Esc / Back / the menu button / the bar's own Menu button: the game's normal menu (End Replay is there)."""
        self._kill_bar()

        def go() -> None:
            if not self._main_window_up() and bui.app.classic is not None:
                bui.app.classic.request_main_ui()
        bui.pushcall(go)

    def hide_bar(self) -> None:
        self._hidden = True
        self._kill_bar()
        say(tr('Toolbar hidden. To bring it back: Menu > Show the toolbar.'))

    def show_bar(self) -> None:
        self._hidden = False
        try:
            win = bui.app.ui_v1.get_main_window()
            if win is not None and hasattr(win, '_resume'):
                win._resume()                      # back to the replay
        except Exception:
            pass

    def seek(self, seconds: float) -> None:
        if bs.is_in_replay():
            bs.seek_replay(float(seconds))       # 1.8: _patch_replay_session made it go()

    # 1.8 closes the replay on any real seek, so the place is reached by playing at the top speed (x8, the speed a
    # real seek has too): forward from here, back from the beginning of the file.
    GO_EXP = 3

    def _count(self) -> float:
        rate = 0.0 if bs.is_replay_paused() else pow(2.0, bs.get_replay_speed_exponent())
        return self._clock.step(time.time(), rate)

    def go(self, seconds: float) -> None:
        if not bs.is_in_replay() or self._path is None:
            return
        pos = self._count()
        if self._go_target is None:
            self._go_back = (bs.get_replay_speed_exponent(), bool(bs.is_replay_paused()))
        self._go_target = max(0.0, (pos if self._go_target is None else self._go_target) + float(seconds))
        self._go_timer = bui.AppTimer(0.3, self._go_start)     # a held button adds up first

    def _go_start(self) -> None:
        self._go_timer = None
        target = self._go_target
        if target is None or not bs.is_in_replay():
            self._go_target = None
            return
        pos = self._count()
        if target < pos - 0.2:
            path = self._path
            bs.new_replay_session(path)
            self._seeked = True                  # not the saved moment again
            pos = 0.0
        wait = (target - pos) / pow(2.0, self.GO_EXP)
        if wait > 3.0:
            say(tr('Going to %d:%02d, about %d s.') % (int(target) // 60, int(target) % 60, round(wait)))
        self._go_timer = bui.AppTimer(0.05, self._go_step, repeat=True)

    def _go_step(self) -> None:
        if self._go_target is None or not bs.is_in_replay():
            self._go_target = None
            self._go_timer = None
            return
        if bs.is_replay_paused():
            bs.resume_replay()
        if bs.get_replay_speed_exponent() != self.GO_EXP:
            bs.set_replay_speed_exponent(self.GO_EXP)
        if self._count() >= self._go_target - 0.2:
            self._go_stop()

    def _go_stop(self) -> None:
        exp, paused = self._go_back
        self._go_target = None
        self._go_timer = None
        bs.set_replay_speed_exponent(exp)
        if paused:
            bs.pause_replay()
        self._count()

    def speed(self, step: int, reset: bool = False) -> None:
        if not bs.is_in_replay():
            return
        if self._go_target is not None:
            self._go_stop()                      # the player took over: stay here
        self._count()
        exp = 0 if reset else max(-3, min(3, bs.get_replay_speed_exponent() + step))
        bs.set_replay_speed_exponent(exp)
        self._count()

    def pause_toggle(self) -> None:
        if not bs.is_in_replay():
            return
        if self._go_target is not None:
            self._go_stop()
        self._count()
        if bs.is_replay_paused():
            bs.resume_replay()
        else:
            bs.pause_replay()
        self._count()

    # ------------------------------------------------------------------ free camera (replays only)
    def camera(self, on: bool) -> None:
        on = bool(on) and bool(bs.is_in_replay()) and bool(self.prefs().get('free_cam'))
        try:
            _babase.set_camera_manual(on)
            if on:
                self._cam_read()
                self._cam_dist = sum((a - b) ** 2 for a, b in zip(self._cam_p, self._cam_t)) ** 0.5
        except Exception:
            on = False
        if not on:
            self.movie_stop()
            self._show_movie = False
        elif platform_name() == 'windows' and not self._cam:
            say(tr('Mouse: Alt + drag turns, Ctrl + drag moves, the wheel zooms.'))
        self._cam = on
        self._cam_timer = bui.AppTimer(1 / 60.0, self._cam_step, repeat=True) if on else None
        self._bar_key = None

    def _cam_read(self) -> None:
        self._cam_p = list(_babase.get_camera_position())
        self._cam_t = list(_babase.get_camera_target())
        self._goal_p, self._goal_t = list(self._cam_p), list(self._cam_t)

    def _cam_step(self) -> None:
        """Glide to the goal. When the player moved the camera with the mouse, carry on from there."""
        if not self._cam or self._movie_timer is not None or not bs.is_in_replay():
            return
        if far_apart(_babase.get_camera_position(), self._cam_p) or far_apart(_babase.get_camera_target(), self._cam_t):
            self._cam_read()
        elif far_apart(self._cam_p, self._goal_p) or far_apart(self._cam_t, self._goal_t):
            self._cam_p = ease(self._cam_p, self._goal_p, 0.16)
            self._cam_t = ease(self._cam_t, self._goal_t, 0.16)
            self._cam_apply()

    def _cam_apply(self) -> None:
        if self._cam and bs.is_in_replay():
            _babase.set_camera_position(*self._cam_p)
            _babase.set_camera_target(*self._cam_t)

    def cam_slide(self, right: float, forward: float) -> None:
        if self._cam:
            self._goal_p, self._goal_t = cam_pan(self._goal_p, self._goal_t, right, forward)

    def cam_turn(self, yaw: float, pitch: float) -> None:
        if self._cam:
            self._goal_p = cam_orbit(self._goal_p, self._goal_t, yaw, pitch)

    def cam_zoom(self, k: float) -> None:
        if self._cam:
            self._goal_p = cam_dolly(self._goal_p, self._goal_t, k)

    def cam_goto(self, name: str) -> None:
        if self._cam:
            self._goal_p, self._goal_t = cam_view(name, self._cam_dist)

    # ------------------------------------------------------------------ movie maker
    def movie_toggle(self) -> None:
        self._show_movie = not self._show_movie
        self._bar_key = None

    def movie_key(self) -> None:
        if not self._cam:
            self.camera(True)
        if not self._cam:
            return
        n = self.movie.add(self._cam_p, self._cam_t)
        say(tr('Camera key %d saved (%g s to the next key).') % (n, self.movie.duration))
        self._bar_key = None

    def movie_duration(self) -> None:
        self.movie.next_duration()
        self._bar_key = None

    def movie_clear(self) -> None:
        self.movie_stop()
        self.movie.clear()
        self._bar_key = None

    def movie_play(self, rec: bool) -> None:
        if len(self.movie.keys) < 2 or not bs.is_in_replay():
            say(tr('Add at least 2 camera keys first (Key).'), 'warn')
            return
        if not self._cam:
            self.camera(True)
        self._movie_t0 = time.time()
        self._movie_rec = rec
        if rec:
            self._kill_bar()
            self._rec_hold = bui.containerwidget(size=(4, 4), background=False, on_cancel_call=self.movie_stop,
                                                 toolbar_visibility='no_menu_minimal', transition='in_scale')
        self._movie_timer = bui.AppTimer(1 / 60.0, self._movie_step, repeat=True)

    def _movie_step(self) -> None:
        if not self._cam or not bs.is_in_replay():
            self.movie_stop()
            return
        t = time.time() - self._movie_t0
        got = self.movie.sample(t)
        if got is None:
            self.movie_stop()
            return
        self._cam_p, self._cam_t = got
        self._goal_p, self._goal_t = list(self._cam_p), list(self._cam_t)
        self._cam_apply()
        if t >= self.movie.total():
            self.movie_stop()

    def movie_stop(self) -> None:
        self._movie_timer = None
        if self._movie_rec:
            self._movie_rec = False
            if self._rec_hold:
                self._rec_hold.delete()
            self._rec_hold = None
        self._bar_key = None

    # ------------------------------------------------------------------ Save moment
    def _pause_section(self) -> None:
        if self.ctx.passive:
            unregister_pause_section(REPLAYS_ID)
            return
        register_pause_section(REPLAYS_ID, 10, self._pause_rows)

    def _pause_rows(self, win: Any) -> list:
        if bs.is_in_replay():
            if not self._hidden or not self.prefs().get('toolbar'):
                return []
            return [{'text': tr('Show the toolbar'), 'call': lambda _b: self.show_bar(), 'color': (0.55, 0.73, 0.25)}]
        if not self.prefs().get('pause_save'):
            return []
        self._pause_root = win.get_root_widget()
        return [{'text': tr('Save moment'), 'call': self.save_moment_menu, 'color': (0.55, 0.73, 0.25)}]

    def save_moment_menu(self, btn: Any) -> None:
        popup_menu(btn, [('whole', tr('Save the whole replay')), ('last2', tr('Save, open at the last 2 minutes'))],
                   lambda c: self.save_moment(c == 'last2'), width=300, owner=self._pause_root)

    def save_moment(self, last2: bool) -> None:
        src = os.path.join(replays_dir(), LAST_REPLAY + '.brp')
        if not os.path.exists(src):
            say(tr('No replay recorded yet: play a game first.'), 'warn')
            return
        stamp = time.strftime('BSM %d.%m %H-%M')
        info = host_info()
        if info is not None and info.name:
            stamp += ' ' + str(info.name)[:24]
        dst = unique_path(replays_dir(), stamp)
        try:
            import shutil
            shutil.copyfile(src, dst)
        except OSError:
            say(tr('The replay could not be saved.'), 'error')
            return
        name = os.path.basename(dst)[:-4]
        self.recordings.copied(LAST_REPLAY, name)
        if last2:
            self.moments.mark(name, moment_seek(self.recording_t0, time.time()))
        bui.getsound('gunCocking').play()
        say((tr('Saved "%s": opens at the last 2 minutes (Watch > My Replays).') if last2 else
             tr('Saved "%s" (Watch > My Replays).')) % name, 'ok')
        self.revision += 1

    def _patch_replay_session(self) -> None:
        """Remember which replay the game opens (to jump to a saved moment)."""
        if getattr(bs.new_replay_session, '_bsm_replays', False):
            return
        orig = bs.new_replay_session
        engine = self

        def new_replay_session(file_name: str) -> Any:
            name = os.path.basename(str(file_name))
            engine._opened = (name[:-4] if name.endswith('.brp') else name, time.time())
            engine._seeked = False
            engine._path = str(file_name)
            engine._clock.restart(time.time())
            return orig(file_name)
        new_replay_session._bsm_replays = True          # type: ignore[attr-defined]
        bs.new_replay_session = new_replay_session
        if self._slow_seek:
            bs.seek_replay = self.go             # the game's own seek buttons in the menu work then too

    def _moment_seek_once(self) -> None:
        if self._seeked or self._opened is None or time.time() - self._opened[1] > 20:
            return
        self._seeked = True
        seek = self.moments.seek_of(self._opened[0]) if self._seek_to is None else self._seek_to
        self._seek_to = None
        if seek > 1.0:
            for step in seek_steps(seek):
                bs.seek_replay(step)
            if not self._slow_seek:              # there go() tells it
                say(tr('Jumped to the saved moment (%d:%02d).') % (int(seek) // 60, int(seek) % 60))

    # ------------------------------------------------------------------ watch / export / share / import
    def ask_goals(self) -> None:
        """Ask the site for the player's last goals: when the window opens, at most once a minute."""
        if self.ctx.passive or not self.ctx.link_token() or time.monotonic() - self._goals_asked < 60.0:
            return
        self._goals_asked = time.monotonic()

        def got(res: Any) -> None:
            if isinstance(res, dict) and res != self.goals:
                self.goals = res
                self.revision += 1
        self.ctx.site_json(GOALS_PATH, got, auth=True)

    def my_goals(self, replays: list) -> list:
        return goals_here(self.goals, self.recordings.all(), replays)

    def watch(self, name: str, seek: float | None = None) -> None:
        self._seek_to = seek
        path = os.path.join(replays_dir(), name + '.brp')
        if not os.path.exists(path):
            say(tr('That replay is not there any more.'), 'error')
            return

        def go() -> None:
            try:
                bs.set_replay_speed_exponent(0)
                bui.fade_screen(True)
                bs.new_replay_session(path)
            except Exception:
                say(tr('The replay could not be played.'), 'error')
        try:
            if bui.app.classic is not None:
                bui.app.classic.save_ui_state()
            win = bui.app.ui_v1.get_main_window()
            if win is not None and win.main_window_has_control():
                bui.containerwidget(edit=win.get_root_widget(), transition='out_left')
        except Exception:
            pass
        bui.fade_screen(False, endcall=bui.CallStrict(bui.pushcall, go))

    def export_dir(self) -> str:
        if platform_name() == 'windows':
            docs = os.path.join(os.path.expanduser('~'), 'Documents')
            if os.path.isdir(docs):
                return os.path.join(docs, 'BSM replays')
        return os.path.join(self.ctx.dir, 'export')

    def export(self, name: str, open_folder: bool = True) -> str | None:
        src = os.path.join(replays_dir(), name + '.brp')
        folder = self.export_dir()
        if not os.path.exists(src) or not ensure_dir(folder):
            say(tr('The replay could not be saved.'), 'error')
            return None
        base = name if name != LAST_REPLAY else time.strftime('BSM replay %Y-%m-%d %H-%M')
        dst = unique_path(folder, base)
        try:
            import shutil
            shutil.copyfile(src, dst)
        except OSError:
            say(tr('The replay could not be saved.'), 'error')
            return None
        say(tr('Saved to %s') % dst, 'ok')
        if open_folder:
            self.open_export_folder()
        return dst

    def open_export_folder(self) -> None:
        folder = self.export_dir()
        ensure_dir(folder)
        if platform_name() == 'windows':
            try:
                os.startfile(folder)        # the folder only (Explorer), never a file
            except OSError:
                pass

    def share(self, name: str) -> None:
        src = os.path.join(replays_dir(), name + '.brp')
        if not os.path.exists(src):
            say(tr('That replay is not there any more.'), 'error')
            return
        if not self.ctx.link_token():
            say(tr('Link your BSM account first (Plugins > BSM Replays > Settings).'), 'warn')
            return
        size = os.path.getsize(src)
        if size > MAX_REPLAY_BYTES:
            say(tr('The replay is over %s; it was saved to a file instead.') % size_text(MAX_REPLAY_BYTES), 'warn')
            self.export(name)
            return
        with open(src, 'rb') as f:
            data = f.read()
        title = name if name != LAST_REPLAY else time.strftime('BSM replay %Y-%m-%d %H-%M')
        say(tr('Uploading the replay...'))
        import urllib.parse
        headers = {'X-Replay-Name': urllib.parse.quote(title[:60]), 'X-Replay-Size': str(len(data))}

        def done(res: Any) -> None:
            if isinstance(res, dict) and res.get('ok') and share_url_ok(res.get('url'), site()):
                url = str(res['url'])
                if bui.clipboard_is_supported():
                    bui.clipboard_set_text(url)
                bui.getsound('ding').play()
                say(tr('Link copied: %s') % url, 'ok')
                return
            if isinstance(res, NetError) and res.code in ('http_404', 'http_405'):
                say(tr('Share links come with the next bs.bsm.best update. The replay was saved to a file '
                       'instead.'), 'warn')
            elif isinstance(res, NetError) and res.code == 'http_429':
                say(tr('Too many uploads. Try again later. The replay was saved to a file instead.'), 'warn')
            else:
                say(tr('Upload failed. The replay was saved to a file instead.'), 'warn')
            self.export(name)
        self.ctx.site_upload(REPLAY_UPLOAD_PATH, data, headers, done)

    def import_link(self, text: str) -> None:
        rid = parse_replay_link(text, site())
        if rid is None:
            say(tr('Only bs.bsm.best/r/... links can be imported.'), 'error')
            return
        say(tr('Downloading the replay...'))

        def work() -> Any:
            data = self.ctx.site_get(REPLAY_LINK_PATH + rid + '.brp', MAX_REPLAY_BYTES, timeout=40.0)
            if not brp_ok(data):
                return 'not a replay'
            return data

        def done(res: Any) -> None:
            if isinstance(res, bytes):
                self._save_imported('BSM shared ' + rid, res)
            elif isinstance(res, NetError) and res.code in ('http_404', 'http_410'):
                say(tr('This link was not found (or it has expired).'), 'error')
            elif isinstance(res, NetError) and res.code == 'too_big':
                say(tr('That replay is too big.'), 'error')
            elif res == 'not a replay':
                say(tr('That link is not a BombSquad replay.'), 'error')
            else:
                say(tr('No connection to the BSM site. Try again later.'), 'error')
        run_bg(work, done)

    def import_file(self, filename: str) -> None:
        src = os.path.join(self.export_dir(), os.path.basename(filename))
        try:
            if os.path.getsize(src) > MAX_REPLAY_BYTES:
                raise ValueError
            with open(src, 'rb') as f:
                data = f.read()
            if not brp_ok(data):
                raise ValueError
        except (OSError, ValueError):
            say(tr('%s is not a BombSquad replay (or it is too big).') % os.path.basename(filename), 'error')
            return
        self._save_imported(os.path.basename(filename)[:-4], data)

    def _save_imported(self, base: str, data: bytes) -> None:
        dst = unique_path(replays_dir(), safe_name(base))
        try:
            with open(dst, 'wb') as f:
                f.write(data)
        except OSError:
            say(tr('The replay could not be saved.'), 'error')
            return
        name = os.path.basename(dst)[:-4]
        bui.getsound('ding').play()
        self.revision += 1
        ask(tr('Replay "%s" is in Watch > My Replays. Watch it now?') % name, lambda: self.watch(name),
            ok_text=tr('Watch'), cancel_text=tr('Later'))

    def export_files(self) -> list:
        try:
            names = [n for n in os.listdir(self.export_dir()) if n.lower().endswith('.brp')]
        except OSError:
            return []
        names.sort(key=lambda n: -os.path.getmtime(os.path.join(self.export_dir(), n)))
        return names[:30]

    def replay_menu(self, name: str, btn: Any) -> None:
        popup_menu(btn, [('share', tr('Share a link')), ('export', tr('Save to a file'))],
                   lambda c: self._replay_menu_pick(name, c), width=280)

    def _replay_menu_pick(self, name: str, choice: str) -> None:
        if choice == 'share':
            self.share(name)
        elif choice == 'export':
            self.export(name)

    # ------------------------------------------------------------------ Watch > My Replays button
    def _patch_watch_window(self) -> None:
        try:
            from bauiv1lib.watch import WatchWindow
        except Exception:
            return
        if getattr(WatchWindow._set_tab, '_bsm_replays', False):
            return
        orig = WatchWindow._set_tab
        engine = self

        def _set_tab(win: Any, tab_id: Any) -> None:
            orig(win, tab_id)
            try:
                if tab_id is WatchWindow.TabID.MY_REPLAYS and engine.prefs().get('watch_button'):
                    engine._add_watch_button(win)
            except Exception:
                pass
        _set_tab._bsm_replays = True            # type: ignore[attr-defined]
        WatchWindow._set_tab = _set_tab

    def _add_watch_button(self, win: Any) -> None:
        # Beside the game's tab row, on the window's top-right (the list area stays untouched).
        old = getattr(win, '_bsm_replays_btn', None)
        if old:
            old.delete()
        x = win._width * 0.5 + win._scroll_width * 0.5 - 160.0
        y = win._scroll_y + win._scroll_height + 2.0
        btn = bui.buttonwidget(parent=win._root_widget, position=(x, y), size=(150, 40), autoselect=True,
                               label='BSM...', text_scale=0.8, color=(0.6, 0.53, 0.63), textcolor=(0.75, 0.7, 0.8))
        win._bsm_replays_btn = btn
        bui.buttonwidget(edit=btn, on_activate_call=lambda: self._watch_menu(win, btn))

    def _watch_menu(self, win: Any, btn: Any) -> None:
        sel = getattr(win, '_my_replay_selected', None)
        name = sel[:-4] if isinstance(sel, str) and sel.endswith('.brp') else None
        items = []
        if name:
            items += [('share', tr('Share a link')), ('export', tr('Save to a file'))]
        items += [('import', tr('Import a replay...')), ('settings', tr('BSM Replays settings...'))]
        popup_menu(btn, items, lambda c: self._watch_pick(win, name, c), width=280)

    def _watch_pick(self, win: Any, name: str | None, choice: str) -> None:
        if choice == 'share' and name:
            self.share(name)
        elif choice == 'export' and name:
            self.export(name)
        elif choice in ('import', 'settings') and self.open_window is not None:
            self.open_window()


STRINGS.update({
    'Camera': ('Камера', 'Kamera', 'الكاميرا', 'Cámara'),
    'Menu': ('Меню', 'Menü', 'القائمة', 'Menú'),
    'Normal': ('Обычный', 'Normal', 'عادي', 'Normal'),
    'Side': ('Сбоку', 'Yandan', 'من الجانب', 'Lateral'),
    'Left goal': ('Левые ворота', 'Sol kale', 'المرمى الأيسر', 'Portería izq.'),
    'Right goal': ('Правые ворота', 'Sağ kale', 'المرمى الأيمن', 'Portería der.'),
    'From above': ('Сверху', 'Üstten', 'من الأعلى', 'Desde arriba'),
    'Movie': ('Ролик', 'Film', 'فيلم', 'Película'),
    'Turn': ('Поворот', 'Dön', 'تدوير', 'Girar'),
    'Show the toolbar': ('Показать панель', 'Araç çubuğunu göster', 'إظهار الشريط', 'Mostrar la barra'),
    'Toolbar hidden. To bring it back: Menu > Show the toolbar.': (
        'Панель скрыта. Вернуть: Меню > Показать панель.', 'Araç çubuğu gizlendi. Geri getirmek için: Menü > Araç çubuğunu göster.',
        'تم إخفاء الشريط. لإعادته: القائمة > إظهار الشريط.', 'Barra oculta. Para recuperarla: Menú > Mostrar la barra.'),
    'Mouse: Alt + drag turns, Ctrl + drag moves, the wheel zooms.': (
        'Мышь: Alt + перетаскивание вращает, Ctrl + перетаскивание двигает, колесо приближает.',
        'Fare: Alt + sürükle döndürür, Ctrl + sürükle taşır, tekerlek yakınlaştırır.',
        'الفأرة: Alt + سحب للتدوير، Ctrl + سحب للتحريك، والعجلة للتقريب.',
        'Ratón: Alt + arrastrar gira, Ctrl + arrastrar mueve, la rueda acerca.'),
    'Closer': ('Ближе', 'Yakın', 'أقرب', 'Cerca'),
    'Farther': ('Дальше', 'Uzak', 'أبعد', 'Lejos'),
    'Up': ('Выше', 'Yukarı', 'أعلى', 'Arriba'),
    'Down': ('Ниже', 'Aşağı', 'أسفل', 'Abajo'),
    'Key': ('Кадр', 'Anahtar', 'مفتاح', 'Clave'),
    'Play': ('Пуск', 'Oynat', 'تشغيل', 'Play'),
    'REC': ('REC', 'REC', 'REC', 'REC'),
    'Stop': ('Стоп', 'Dur', 'إيقاف', 'Parar'),
    'Clear': ('Сброс', 'Temizle', 'مسح', 'Borrar'),
    'Camera key %d saved (%g s to the next key).': ('Кадр камеры %d сохранён (%g с до следующего).',
                                                    'Kamera anahtarı %d kaydedildi (sonrakine %g sn).',
                                                    'تم حفظ مفتاح الكاميرا %d (%g ث حتى التالي).',
                                                    'Clave de cámara %d guardada (%g s hasta la siguiente).'),
    'Add at least 2 camera keys first (Key).': ('Сначала добавьте хотя бы 2 кадра камеры (Кадр).',
                                                'Önce en az 2 kamera anahtarı ekleyin (Anahtar).',
                                                'أضف مفتاحي كاميرا على الأقل أولًا (مفتاح).',
                                                'Primero añade al menos 2 claves de cámara (Clave).'),
    'Replay': ('Повтор', 'Tekrar', 'الإعادة', 'Repetición'),
    'Save moment': ('Сохранить момент', 'Anı kaydet', 'حفظ اللحظة', 'Guardar momento'),
    'Save the whole replay': ('Сохранить весь повтор', 'Tüm tekrarı kaydet', 'حفظ الإعادة كاملة',
                              'Guardar toda la repetición'),
    'Save, open at the last 2 minutes': ('Сохранить, открывать с последних 2 минут',
                                         'Kaydet, son 2 dakikadan aç', 'حفظ وفتحها عند آخر دقيقتين',
                                         'Guardar, abrir en los últimos 2 minutos'),
    'No replay recorded yet: play a game first.': ('Повтор ещё не записан: сначала сыграйте.',
                                                   'Henüz tekrar kaydedilmedi: önce bir oyun oynayın.',
                                                   'لم تُسجَّل أي إعادة بعد: العب أولًا.',
                                                   'Aún no hay repetición grabada: juega primero.'),
    'The replay could not be saved.': ('Не удалось сохранить повтор.', 'Tekrar kaydedilemedi.',
                                       'تعذّر حفظ الإعادة.', 'No se pudo guardar la repetición.'),
    'Saved "%s": opens at the last 2 minutes (Watch > My Replays).': (
        'Сохранено «%s»: откроется с последних 2 минут (Смотреть > Мои повторы).',
        '"%s" kaydedildi: son 2 dakikadan açılır (İzle > Tekrarlarım).',
        'تم حفظ «%s»: تُفتح عند آخر دقيقتين (مشاهدة > إعاداتي).',
        'Guardado «%s»: se abre en los últimos 2 minutos (Ver > Mis repeticiones).'),
    'Saved "%s" (Watch > My Replays).': ('Сохранено «%s» (Смотреть > Мои повторы).',
                                         '"%s" kaydedildi (İzle > Tekrarlarım).', 'تم حفظ «%s» (مشاهدة > إعاداتي).',
                                         'Guardado «%s» (Ver > Mis repeticiones).'),
    'Going to %d:%02d, about %d s.': ('Перехожу к %d:%02d, примерно %d с.',
                                      '%d:%02d konumuna gidiliyor, yaklaşık %d sn.',
                                      'الانتقال إلى %d:%02d، حوالي %d ث.', 'Yendo a %d:%02d, unos %d s.'),
    'Jumped to the saved moment (%d:%02d).': ('Переход к сохранённому моменту (%d:%02d).',
                                              'Kaydedilen ana gidildi (%d:%02d).',
                                              'تم الانتقال إلى اللحظة المحفوظة (%d:%02d).',
                                              'Saltó al momento guardado (%d:%02d).'),
    'That replay is not there any more.': ('Этого повтора больше нет.', 'Bu tekrar artık yok.',
                                           'هذه الإعادة لم تعد موجودة.', 'Esa repetición ya no está.'),
    'The replay could not be played.': ('Не удалось запустить повтор.', 'Tekrar oynatılamadı.',
                                        'تعذّر تشغيل الإعادة.', 'No se pudo reproducir la repetición.'),
    'Saved to %s': ('Сохранено в %s', '%s konumuna kaydedildi', 'تم الحفظ في %s', 'Guardado en %s'),
    'Link your BSM account first (Plugins > BSM Replays > Settings).': (
        'Сначала привяжите аккаунт BSM (Плагины > BSM Replays > Настройки).',
        'Önce BSM hesabınızı bağlayın (Eklentiler > BSM Replays > Ayarlar).',
        'اربط حساب BSM أولًا (الإضافات > BSM Replays > الإعدادات).',
        'Primero vincula tu cuenta BSM (Plugins > BSM Replays > Ajustes).'),
    'The replay is over %s; it was saved to a file instead.': (
        'Повтор больше %s; вместо этого он сохранён в файл.', 'Tekrar %s üzerinde; bunun yerine dosyaya kaydedildi.',
        'الإعادة أكبر من %s؛ حُفظت في ملف بدلًا من ذلك.', 'La repetición pasa de %s; se guardó en un archivo.'),
    'Uploading the replay...': ('Загрузка повтора...', 'Tekrar yükleniyor...', 'جارٍ رفع الإعادة...',
                                'Subiendo la repetición...'),
    'Link copied: %s': ('Ссылка скопирована: %s', 'Bağlantı kopyalandı: %s', 'تم نسخ الرابط: %s',
                        'Enlace copiado: %s'),
    'Share links come with the next bs.bsm.best update. The replay was saved to a file instead.': (
        'Ссылки на повторы появятся со следующим обновлением bs.bsm.best. Повтор сохранён в файл.',
        'Paylaşım bağlantıları bir sonraki bs.bsm.best güncellemesiyle geliyor. Tekrar dosyaya kaydedildi.',
        'روابط المشاركة تأتي مع تحديث bs.bsm.best القادم. حُفظت الإعادة في ملف بدلًا من ذلك.',
        'Los enlaces para compartir llegan con la próxima actualización de bs.bsm.best. La repetición se guardó '
        'en un archivo.'),
    'Too many uploads. Try again later. The replay was saved to a file instead.': (
        'Слишком много загрузок. Попробуйте позже. Повтор сохранён в файл.',
        'Çok fazla yükleme. Sonra deneyin. Tekrar dosyaya kaydedildi.',
        'عمليات رفع كثيرة. حاول لاحقًا. حُفظت الإعادة في ملف.',
        'Demasiadas subidas. Inténtalo más tarde. La repetición se guardó en un archivo.'),
    'Upload failed. The replay was saved to a file instead.': (
        'Загрузка не удалась. Повтор сохранён в файл.', 'Yükleme başarısız. Tekrar dosyaya kaydedildi.',
        'فشل الرفع. حُفظت الإعادة في ملف.', 'La subida falló. La repetición se guardó en un archivo.'),
    'Only bs.bsm.best/r/... links can be imported.': ('Импортировать можно только ссылки bs.bsm.best/r/...',
                                                     'Yalnızca bs.bsm.best/r/... bağlantıları içe aktarılabilir.',
                                                     'يمكن استيراد روابط bs.bsm.best/r/... فقط.',
                                                     'Solo se pueden importar enlaces bs.bsm.best/r/...'),
    'Downloading the replay...': ('Скачивание повтора...', 'Tekrar indiriliyor...', 'جارٍ تنزيل الإعادة...',
                                  'Descargando la repetición...'),
    'This link was not found (or it has expired).': ('Ссылка не найдена (или устарела).',
                                                     'Bu bağlantı bulunamadı (veya süresi doldu).',
                                                     'لم يُعثر على هذا الرابط (أو انتهت صلاحيته).',
                                                     'No se encontró este enlace (o caducó).'),
    'That replay is too big.': ('Этот повтор слишком большой.', 'Bu tekrar çok büyük.', 'هذه الإعادة كبيرة جدًا.',
                                'Esa repetición es demasiado grande.'),
    'That link is not a BombSquad replay.': ('По ссылке не повтор BombSquad.', 'Bu bağlantı bir BombSquad tekrarı değil.',
                                             'هذا الرابط ليس إعادة BombSquad.',
                                             'Ese enlace no es una repetición de BombSquad.'),
    '%s is not a BombSquad replay (or it is too big).': ('%s — не повтор BombSquad (или слишком большой).',
                                                         '%s bir BombSquad tekrarı değil (veya çok büyük).',
                                                         '%s ليس إعادة BombSquad (أو كبير جدًا).',
                                                         '%s no es una repetición de BombSquad (o es muy grande).'),
    'Replay "%s" is in Watch > My Replays. Watch it now?': (
        'Повтор «%s» в Смотреть > Мои повторы. Посмотреть сейчас?',
        '"%s" tekrarı İzle > Tekrarlarım\'da. Şimdi izlensin mi?',
        'الإعادة «%s» في مشاهدة > إعاداتي. هل تشاهدها الآن؟',
        'La repetición «%s» está en Ver > Mis repeticiones. ¿Verla ahora?'),
    'Watch': ('Смотреть', 'İzle', 'مشاهدة', 'Ver'),
    'Share a link': ('Поделиться ссылкой', 'Bağlantı paylaş', 'مشاركة رابط', 'Compartir un enlace'),
    'Save to a file': ('Сохранить в файл', 'Dosyaya kaydet', 'حفظ في ملف', 'Guardar en un archivo'),
    'Import a replay...': ('Импорт повтора...', 'Tekrar içe aktar...', 'استيراد إعادة...',
                           'Importar una repetición...'),
    'BSM Replays settings...': ('Настройки BSM Replays...', 'BSM Replays ayarları...', 'إعدادات BSM Replays...',
                                'Ajustes de BSM Replays...'),
})


# ==================================================================================================
# plugins/replays/ui.py: BSM Replays window: saved replays (watch, share, save to a file), import, options.
# ==================================================================================================
_REPLAYS_ENGINE: list = [None]


def replays_engine() -> ReplaysEngine:
    return _REPLAYS_ENGINE[0]


def _clipboard_text() -> str:
    try:
        if bui.clipboard_is_supported() and bui.clipboard_has_text():
            return str(bui.clipboard_get_text()).strip()[:200]
    except Exception:
        pass
    return ''


class ReplaysWindow(BsmWindow):
    TITLE = 'BSM Replays'

    def __init__(self, transition: str | None = 'in_right', origin_widget: bui.Widget | None = None):
        self._shown: Any = None
        super().__init__(transition=transition, origin_widget=origin_widget)
        self._poll_timer = bui.AppTimer(0.5, bui.WeakCallStrict(self._poll), repeat=True)
        replays_engine().ask_goals()

    def _signature(self) -> tuple:
        eng = replays_engine()
        return eng.revision, eng.ctx.update is not None, eng.ctx.update_installed, bool(eng.ctx.link_token())

    def _poll(self) -> None:
        if self.alive() and self._signature() != self._shown:
            self.refresh()

    def rows(self) -> list:
        eng = replays_engine()
        ctx = eng.ctx
        self._shown = self._signature()
        rows: list = []
        if ctx.passive:
            rows.append(self.row_passive(tr('its own replay tools')))
            return rows + self.rows_about(ctx)
        rows.append(self.row_info(tr('While a replay plays, a toolbar at the bottom gives seek, speed, pause and a '
                                     'free camera with a small movie maker. Save moment is in the pause menu.'),
                                  scale=0.66))
        reps = list_replays(replays_dir(), with_last=True)[:30]
        goals = eng.my_goals(reps)
        if goals:
            rows.append(self.row_heading(tr('Your goals')))
        for i, g in enumerate(goals):
            rows.append(self.row_line('g%d' % i, g['title'], sub=goal_when(g['at']), height=50,
                                      buttons=[(tr('Watch'), lambda g=g: eng.watch(g['name'], g['seek']), 'go'),
                                               (tr('Share'), lambda g=g: eng.share(g['name']), 'second')]))
        rows.append(self.row_heading(tr('Your replays')))
        for i, (name, size, mtime) in enumerate(reps):
            title = tr('Last game (not saved yet)') if name == '__lastReplay' else name
            sub = '%s \u00b7 %s' % (time.strftime('%d.%m %H:%M', time.localtime(mtime)), size_text(size))
            rows.append(self.row_line('r%d' % i, title, sub=sub, height=54,
                                      buttons=[(tr('Watch'), lambda n=name: eng.watch(n), 'go'),
                                               ('...', lambda b, n=name: eng.replay_menu(n, b), 'second')]))
        if not reps:
            rows.append(self.row_info(tr('No replays yet. The game records every match you play or watch.'),
                                      color=COLOR_ROW_DIM, scale=0.68))
        rows.append(self.row_heading(tr('Import')))
        rows.append(self.row_line('link', tr('From a bs.bsm.best link'), sub='bs.bsm.best/r/...',
                                  buttons=[(tr('Enter link'), self._link, 'go')]))
        files = eng.export_files()
        folder_buttons = [(tr('Open folder'), eng.open_export_folder, 'second')] if platform_name() == 'windows' else []
        rows.append(self.row_line('folder', tr('From the BSM replays folder'), sub=eng.export_dir(),
                                  buttons=folder_buttons))
        for i, fname in enumerate(files[:12]):
            rows.append(self.row_line('f%d' % i, fname, height=48,
                                      buttons=[(tr('Import'), lambda f=fname: eng.import_file(f), 'plain')]))
        if not files:
            rows.append(self.row_info(tr('Put .brp files into that folder to import them.'), color=COLOR_ROW_DIM,
                                      scale=0.6))
        p = eng.prefs()
        rows.append(self.row_heading(tr('Options')))
        rows.append(self.row_check('o_bar', tr('Toolbar while a replay plays'), p['toolbar'],
                                   lambda v: eng.set_pref('toolbar', bool(v))))
        rows.append(self.row_check('o_cam', tr('Free camera and movie maker (replays only)'), p['free_cam'],
                                   lambda v: eng.set_pref('free_cam', bool(v))))
        rows.append(self.row_check('o_pause', tr('Save moment in the pause menu'), p['pause_save'],
                                   lambda v: eng.set_pref('pause_save', bool(v))))
        rows.append(self.row_check('o_watch', tr('BSM button in Watch > My Replays'), p['watch_button'],
                                   lambda v: eng.set_pref('watch_button', bool(v))))
        rows.append(self.row_info(tr('The free camera works only in replays, never in a live game.'),
                                  color=COLOR_ROW_DIM, scale=0.6))
        return rows + self.rows_about(ctx)

    def _link(self, btn: bui.Widget) -> None:
        eng = replays_engine()
        clip = _clipboard_text()
        TextPromptWindow(tr('Import a replay'), tr('Paste a bs.bsm.best/r/... link.'), eng.import_link,
                         initial=clip if '/r/' in clip else '', max_chars=120, ok_text=tr('Download'), origin=btn)


STRINGS.update({
    'BSM Replays': ('BSM Replays', 'BSM Replays', 'BSM Replays', 'BSM Replays'),
    'its own replay tools': ('свои инструменты повторов', 'kendi tekrar araçları', 'أدوات إعادة خاصة به',
                             'sus propias herramientas de repeticiones'),
    'While a replay plays, a toolbar at the bottom gives seek, speed, pause and a free camera with a small movie maker. Save moment is in the pause menu.': (
        'Во время повтора снизу есть панель: перемотка, скорость, пауза и свободная камера с мини-режиссёром. '
        '«Сохранить момент» — в меню паузы.',
        'Tekrar oynarken altta bir araç çubuğu vardır: sarma, hız, duraklatma ve küçük bir film yapıcıyla serbest '
        'kamera. Anı kaydet duraklatma menüsündedir.',
        'أثناء تشغيل الإعادة يظهر شريط أدوات في الأسفل: تقديم وسرعة وإيقاف مؤقت وكاميرا حرة مع صانع أفلام صغير. '
        'حفظ اللحظة في قائمة الإيقاف.',
        'Mientras se reproduce una repetición, una barra abajo ofrece avanzar, velocidad, pausa y una cámara libre '
        'con un pequeño editor de películas. Guardar momento está en el menú de pausa.'),
    'Share': ('Поделиться', 'Paylaş', 'مشاركة', 'Compartir'),
    'Your goals': ('Ваши голы', 'Gollerin', 'أهدافك', 'Tus goles'),
    'Your replays': ('Ваши повторы', 'Tekrarlarınız', 'إعاداتك', 'Tus repeticiones'),
    'Last game (not saved yet)': ('Последняя игра (ещё не сохранена)', 'Son oyun (henüz kaydedilmedi)',
                                  'آخر لعبة (لم تُحفظ بعد)', 'Última partida (aún sin guardar)'),
    'No replays yet. The game records every match you play or watch.': (
        'Повторов пока нет. Игра записывает каждый матч, который вы играете или смотрите.',
        'Henüz tekrar yok. Oyun oynadığınız veya izlediğiniz her maçı kaydeder.',
        'لا إعادات بعد. تسجّل اللعبة كل مباراة تلعبها أو تشاهدها.',
        'Aún no hay repeticiones. El juego graba cada partido que juegas o ves.'),
    'Import': ('Импорт', 'İçe aktar', 'استيراد', 'Importar'),
    'From a bs.bsm.best link': ('По ссылке bs.bsm.best', 'bs.bsm.best bağlantısından', 'من رابط bs.bsm.best',
                                'Desde un enlace de bs.bsm.best'),
    'Enter link': ('Ввести ссылку', 'Bağlantı gir', 'أدخل الرابط', 'Introducir enlace'),
    'Open folder': ('Открыть папку', 'Klasörü aç', 'فتح المجلد', 'Abrir carpeta'),
    'From the BSM replays folder': ('Из папки BSM replays', 'BSM replays klasöründen', 'من مجلد BSM replays',
                                    'Desde la carpeta BSM replays'),
    'Put .brp files into that folder to import them.': ('Положите файлы .brp в эту папку, чтобы импортировать их.',
                                                        'İçe aktarmak için .brp dosyalarını o klasöre koyun.',
                                                        'ضع ملفات ‎.brp في ذلك المجلد لاستيرادها.',
                                                        'Pon archivos .brp en esa carpeta para importarlos.'),
    'Options': ('Параметры', 'Seçenekler', 'الخيارات', 'Opciones'),
    'Toolbar while a replay plays': ('Панель во время повтора', 'Tekrar oynarken araç çubuğu',
                                     'شريط الأدوات أثناء الإعادة', 'Barra durante una repetición'),
    'Free camera and movie maker (replays only)': ('Свободная камера и режиссёр (только повторы)',
                                                   'Serbest kamera ve film yapıcı (yalnızca tekrarlar)',
                                                   'الكاميرا الحرة وصانع الأفلام (الإعادات فقط)',
                                                   'Cámara libre y editor (solo repeticiones)'),
    'Save moment in the pause menu': ('«Сохранить момент» в меню паузы', 'Duraklatma menüsünde Anı kaydet',
                                      'حفظ اللحظة في قائمة الإيقاف', 'Guardar momento en el menú de pausa'),
    'BSM button in Watch > My Replays': ('Кнопка BSM в Смотреть > Мои повторы', 'İzle > Tekrarlarım\'da BSM düğmesi',
                                         'زر BSM في مشاهدة > إعاداتي', 'Botón BSM en Ver > Mis repeticiones'),
    'The free camera works only in replays, never in a live game.': (
        'Свободная камера работает только в повторах, никогда в живой игре.',
        'Serbest kamera yalnızca tekrarlarda çalışır, canlı oyunda asla.',
        'تعمل الكاميرا الحرة في الإعادات فقط، وليس في اللعب المباشر أبدًا.',
        'La cámara libre solo funciona en repeticiones, nunca en una partida en vivo.'),
    'Import a replay': ('Импорт повтора', 'Tekrar içe aktar', 'استيراد إعادة', 'Importar una repetición'),
    'Paste a bs.bsm.best/r/... link.': ('Вставьте ссылку bs.bsm.best/r/...', 'Bir bs.bsm.best/r/... bağlantısı yapıştırın.',
                                        'الصق رابط bs.bsm.best/r/...', 'Pega un enlace bs.bsm.best/r/...'),
    'Download': ('Скачать', 'İndir', 'تنزيل', 'Descargar'),
})


# ==================================================================================================
# plugins/replays/plugin.py: BSM Replays: the plugin class (entry point the game loads).
# ==================================================================================================
def _open_from_watch() -> None:
    """From Watch > My Replays > BSM...: the replays window slides in as the next page (Back returns)."""
    open_plugin_window(lambda: ReplaysWindow(transition='in_right'))


# ba_meta export babase.Plugin
class BsmReplays(babase.Plugin):
    """BSM Replays: replay toolbar, free camera (replays only), movie maker, Save moment, share / import."""

    def on_app_running(self) -> None:
        ctx = BsmContext(REPLAYS_ID, REPLAYS_VERSION, __file__)
        engine = ReplaysEngine(ctx)
        engine.open_window = _open_from_watch
        _REPLAYS_ENGINE[0] = engine
        ctx.coexistence_notice()
        engine.start()

    def has_settings_ui(self) -> bool:
        return True

    def show_settings_ui(self, source_widget=None) -> None:
        del source_widget
        if _REPLAYS_ENGINE[0] is None:
            bui.getsound('error').play()
            return
        open_plugin_window(lambda: ReplaysWindow(transition='in_right'))
