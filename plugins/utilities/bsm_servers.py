# ba_meta require api 9
# Copyright 2026 BSM (https://github.com/bsmpy). MIT License.
"""BSM Servers: tabs in Gather > Public (All, BSM, My, Recent), recent servers in the pause menu, your own
server groups, where friends and target players play, and match reminders.

Settings > Advanced > Plugins > BSM Servers > Settings.

Discord: https://discord.gg/Jhx2cQusMb
"""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
import weakref
from dataclasses import dataclass
from typing import Any, Callable

import _babase
import babase
import bascenev1 as bs
import bauiv1 as bui
from bauiv1lib.confirm import ConfirmWindow

plugman = dict(
    plugin_name="bsm_servers",
    description="Recent servers, your own server groups, try again until a full server lets you in, and where your friends play.",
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
BSM_SERVERS_FALLBACK = (
    # mode, title, host, port
    ('3v3', 'BSM | Soccer 3v3', BSM_GAME_HOST, 43221),
    ('4v4', 'BSM | Soccer 4v4', BSM_GAME_HOST, 43211),
    ('volleyball', 'BSM | Volleyball', BSM_GAME_HOST, 43231),
    ('basketball', 'BSM | Basketball', BSM_GAME_HOST, 43229),
    ('try', 'BSM | Try', BSM_GAME_HOST, 43227),
    ('br_43221', 'BSM | Futbol 3v3 (Suda)', '216.238.118.183', 43221),
)
SERVERS_API_PATH = '/api/plugin/servers/'
# Live rooms the site list does not name yet: shown anyway, until the site names them (then the site's word counts).
BSM_EXTRA_MODES = ('volleyball', 'basketball')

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


class FormWindow:
    """A stock-style dialog with a few labelled text fields (e.g. a server: name, address, port, group)."""

    def __init__(self, title: str, fields: list, on_ok: Callable[[dict], Any], ok_text: str | None = None,
                 origin: bui.Widget | None = None, note: str = ''):
        self._on_ok = on_ok
        self._id_prefix = bui.app.ui_v1.new_id_prefix('bsmform')
        width = 540.0
        note_lines = wrap_text(note, width * 0.86, 0.7) if note else []
        height = 150.0 + len(fields) * 58.0 + len(note_lines) * 20.0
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
            parent=bui.get_special_widget('overlay_stack'), scale=_scale_pick(1.8, 1.4, 1.0),
            scale_origin_stack_offset=scale_origin, darken_behind=True)
        bui.textwidget(parent=self.root_widget, position=(width * 0.5, height - 40), size=(0, 0),
                       h_align='center', v_align='center', text=title, color=bui.app.ui_v1.title_color,
                       maxwidth=width * 0.8)
        v = height - 70.0
        for line in note_lines:
            bui.textwidget(parent=self.root_widget, position=(width * 0.5, v), size=(0, 0), h_align='center',
                           v_align='center', text=line, scale=0.7, color=bui.app.ui_v1.infotextcolor,
                           maxwidth=width * 0.9)
            v -= 20.0
        self._fields: dict = {}
        first = None
        for key, label, initial, max_chars in fields:
            v -= 58.0
            bui.textwidget(parent=self.root_widget, position=(150, v + 23), size=(0, 0), h_align='right',
                           v_align='center', text=label, scale=0.75, color=bui.app.ui_v1.infotextcolor,
                           maxwidth=125)
            fld = bui.textwidget(
                parent=self.root_widget, id=f'{self._id_prefix}|{key}', position=(162, v), size=(width - 200, 46),
                text=str(initial or ''), h_align='left', v_align='center', max_chars=max_chars,
                color=(0.9, 0.9, 0.9, 1.0), description=label, editable=True, autoselect=True, padding=4)
            self._fields[key] = fld
            if first is None:
                first = fld
        cancel = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|cancel', autoselect=True,
                                  position=(20, 20), size=(150, 50), label=bui.Lstr(resource='cancelText'),
                                  on_activate_call=self._cancel)
        okb = bui.buttonwidget(parent=self.root_widget, id=f'{self._id_prefix}|ok', autoselect=True,
                               position=(width - 170, 20), size=(150, 50),
                               label=ok_text if ok_text else bui.Lstr(resource='okText'),
                               on_activate_call=self._ok)
        for fld in self._fields.values():
            bui.textwidget(edit=fld, on_return_press_call=okb.activate)
        bui.containerwidget(edit=self.root_widget, cancel_button=cancel, start_button=okb,
                            selected_child=first if first is not None else okb)

    def _cancel(self) -> None:
        if self.root_widget:
            bui.containerwidget(edit=self.root_widget, transition=self._transition_out)

    def _ok(self) -> None:
        if not self.root_widget:
            return
        values = {k: str(bui.textwidget(query=w) or '').strip() for k, w in self._fields.items()}
        if self._on_ok(values) is False:        # the caller refused the values: keep the dialog open
            return
        bui.containerwidget(edit=self.root_widget, transition=self._transition_out)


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
# plugins/servers/serverlist.py: BSM Servers data: the BSM server list, recent servers, your own servers and groups, friends / targets,
# ==================================================================================================
FRIENDS_API_PATH = '/api/plugin/friends-live/'     # live (needs the BSM link)
PLAYERS_LIVE_PATH = '/api/plugin/players-live/'    # new (SITE_API.md section 7): where targets play
REMINDERS_API_PATH = '/api/plugin/reminders/'      # live (needs the BSM link)

BROWSER_TABS = (('all', 'All'), ('bsm', 'BSM'), ('my', 'My'), ('recent', 'Recent'))


@dataclass
class BsmServer:
    mode: str
    title: str
    host: str
    port: int
    online: bool = True
    players: int = -1
    slots: int = -1
    description: str = ''


def fallback_servers() -> list:
    return [BsmServer(mode=m, title=t, host=h, port=p, online=True) for m, t, h, p in BSM_SERVERS_FALLBACK]


def split_address(address: str, port=None) -> tuple:
    """'1.2.3.4:43221' -> ('1.2.3.4', 43221). Returns ('', 0) when it is not usable."""
    address = str(address or '').strip()
    host, _sep, tail = address.rpartition(':')
    if not host:
        host, tail = address, str(port or '')
    try:
        p = int(port if port not in (None, '') else tail)
    except (TypeError, ValueError):
        return '', 0
    if not host or not 0 < p < 65536:
        return '', 0
    return host, p


def parse_bsm_servers(doc) -> list:
    """/api/plugin/servers/ -> [BsmServer]. Empty list when the answer is not usable."""
    if not isinstance(doc, dict) or not isinstance(doc.get('servers'), list):
        return []
    out = []
    for s in doc['servers']:
        if not isinstance(s, dict):
            continue
        host, port = split_address(s.get('address', ''), s.get('port'))
        if not host:
            continue
        try:
            players = int(s.get('online')) if s.get('online') is not None else -1
            slots = int(s.get('slots')) if s.get('slots') is not None else -1
        except (TypeError, ValueError):
            players, slots = -1, -1
        out.append(BsmServer(mode=str(s.get('mode') or ''), title=str(s.get('title') or s.get('mode') or host)[:60],
                             host=host, port=port, online=str(s.get('status') or 'online') == 'online',
                             players=players, slots=slots, description=str(s.get('description') or '')[:120]))
    return out[:40]


def shown_servers(listed: list) -> list:
    """The site's list as players see it: rooms that are switched off are left out, and the live rooms the site
    does not name yet (volleyball, basketball) are added before the ones in other regions."""
    named = {(s.host, s.port) for s in listed} | {s.mode for s in listed}
    extra = [s for s in fallback_servers() if s.mode in BSM_EXTRA_MODES
             and s.mode not in named and (s.host, s.port) not in named]
    out = [s for s in listed if s.online]
    home = [i for i, s in enumerate(out) if extra and s.host == extra[0].host]
    at = home[-1] + 1 if home else len(out)
    return out[:at] + extra + out[at:]


# ----------------------------------------------------------------------------------- recent servers
RECENT_MAX = 12


class RecentServers:
    def __init__(self, path: str):
        self.path = path

    def all(self) -> list:
        rows = read_json(self.path, [])
        out = []
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict) and r.get('host') and str(r.get('port', '')).isdigit():
                seen = r.get('t')
                out.append({'host': str(r['host'])[:80], 'port': int(r['port']), 'name': str(r.get('name') or '')[:60],
                            't': int(seen) if isinstance(seen, (int, float)) else 0})
        return out[:RECENT_MAX]

    def add(self, host: str, port: int, name: str, now: float | None = None) -> None:
        """Newest first, one row per address. A real name is never replaced by the bare address (the game
        knows the name only a moment after joining)."""
        key = (str(host), int(port))
        rows = self.all()
        old = next((r for r in rows if (r['host'], r['port']) == key), {})
        name = str(name or '').strip()
        if (not name or name == host) and old.get('name') and old['name'] != host:
            name = old['name']
        rows = [r for r in rows if (r['host'], r['port']) != key]
        rows.insert(0, {'host': key[0], 'port': key[1], 'name': (name or key[0])[:60],
                        't': int(time.time() if now is None else now)})
        write_json(self.path, rows[:RECENT_MAX])

    def remove(self, host: str, port: int) -> None:
        write_json(self.path, [r for r in self.all() if (r['host'], r['port']) != (host, int(port))])

    def clear(self) -> None:
        write_json(self.path, [])


def server_label(row: dict) -> str:
    name = str(row.get('name') or '').strip()
    if not name or name == row.get('host'):
        name = '%s:%s' % (row.get('host'), row.get('port'))
    return name


# ----------------------------------------------------------------------------------- my servers
MY_MAX = 60
_HOST_RE = re.compile(r'^[A-Za-z0-9.\-:\[\]]{1,80}$')


def check_server_fields(name: str, host: str, port: str, group: str) -> tuple:
    """-> (row dict, '') or (None, English error)."""
    host = str(host or '').strip()
    port_s = str(port or '').strip()
    if not host or not _HOST_RE.match(host):
        return None, 'Enter the server address (IP or host name).'
    if not port_s.isdigit() or not 0 < int(port_s) < 65536:
        return None, 'Enter a port from 1 to 65535.'
    return {'name': ' '.join(str(name or '').split())[:40] or host, 'host': host, 'port': int(port_s),
            'group': ' '.join(str(group or '').split())[:24]}, ''


class MyServers:
    def __init__(self, path: str):
        self.path = path

    def all(self) -> list:
        rows = read_json(self.path, [])
        out = []
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict):
                row, _err = check_server_fields(r.get('name', ''), r.get('host', ''), str(r.get('port', '')),
                                                r.get('group', ''))
                if row is not None:
                    out.append(row)
        return out[:MY_MAX]

    def put(self, row: dict, index: int | None = None) -> bool:
        """Add (index None) or replace a row. One row per address."""
        rows = self.all()
        if index is not None and 0 <= index < len(rows):
            rows[index] = row
        else:
            if len(rows) >= MY_MAX:
                return False
            rows.append(row)
        seen: set = set()
        uniq = []
        for r in reversed(rows):            # the newest entry for an address wins
            key = (r['host'], r['port'])
            if key not in seen:
                seen.add(key)
                uniq.append(r)
        uniq.reverse()
        write_json(self.path, uniq)
        return True

    def remove(self, index: int) -> None:
        rows = self.all()
        if 0 <= index < len(rows):
            rows.pop(index)
            write_json(self.path, rows)

    def groups(self) -> list:
        out: list = []
        for r in self.all():
            if r['group'] and r['group'] not in out:
                out.append(r['group'])
        return out


def my_label(row: dict) -> str:
    return ('[%s] %s' % (row['group'], row['name'])) if row.get('group') else row['name']


def category_matches(cat: str, address: str, port: int, bsm: set, mine: set, recent: set) -> bool:
    key = (str(address), int(port))
    if cat == 'bsm':
        return key in bsm
    if cat == 'my':
        return key in mine
    if cat == 'recent':
        return key in recent
    return True


# ----------------------------------------------------------------------------------- friends, targets
def parse_live_players(doc) -> list:
    """/api/plugin/friends-live/ or /players-live/ -> [{name, code, server, host, port, last_seen}]."""
    if not isinstance(doc, dict):
        return []
    raw = doc.get('items') if isinstance(doc.get('items'), list) else doc.get('friends')
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict) or not e.get('name'):
            continue
        host, port = split_address(e.get('address', ''))
        out.append({'name': str(e['name'])[:40], 'code': str(e.get('code') or '')[:20],
                    'server': str(e.get('server_name') or '')[:60], 'host': host, 'port': port,
                    'playing_as': str(e.get('playing_as') or '')[:40], 'last_seen': e.get('last_seen')})
    return out[:200]


def is_playing(entry: dict) -> bool:
    return bool(entry.get('host') or entry.get('server'))


TARGETS_MAX = 20


class Targets:
    """Player names you want to know about (where they play now)."""

    def __init__(self, path: str):
        self.path = path

    def all(self) -> list:
        raw = read_json(self.path, [])
        out = []
        for x in raw if isinstance(raw, list) else []:
            name = str(x.get('name') if isinstance(x, dict) else x or '').strip()[:40]
            if name and name.lower() not in [n.lower() for n in out]:
                out.append(name)
        return out[:TARGETS_MAX]

    def add(self, name: str) -> bool:
        name = ' '.join(str(name or '').split())[:40]
        rows = self.all()
        if not name or len(rows) >= TARGETS_MAX or name.lower() in [n.lower() for n in rows]:
            return False
        write_json(self.path, rows + [name])
        return True

    def remove(self, name: str) -> None:
        write_json(self.path, [n for n in self.all() if n.lower() != str(name).lower()])


def newly_playing(before: dict, now_live: list) -> list:
    """Targets that started playing (or moved to another server) since the last look."""
    out = []
    for e in now_live:
        if not is_playing(e):
            continue
        old = before.get(e['name'].lower())
        if old is None or (old.get('host'), old.get('port'), old.get('server')) != \
                (e.get('host'), e.get('port'), e.get('server')):
            out.append(e)
    return out


# ----------------------------------------------------------------------------------- match reminders
REMIND_BEFORE = 600.0


def parse_reminders(doc) -> list:
    """/api/plugin/reminders/ -> [{title, starts_at, server, host, port}]."""
    if not isinstance(doc, dict) or not doc.get('ok', True):
        return []
    out = []
    for e in doc.get('items') or []:
        if not isinstance(e, dict):
            continue
        try:
            starts = float(e.get('starts_at'))
        except (TypeError, ValueError):
            continue
        host, port = split_address(e.get('address', ''))
        out.append({'title': str(e.get('title') or 'Match')[:60], 'starts_at': starts,
                    'server': str(e.get('server_name') or '')[:60], 'host': host, 'port': port})
    return out


def due_reminders(items: list, done: set, now: float | None = None) -> list:
    """Matches starting within 10 minutes that were not announced yet (marks them in `done`)."""
    now = time.time() if now is None else now
    out = []
    for e in items:
        key = (e['title'], e['starts_at'])
        if 0 < e['starts_at'] - now <= REMIND_BEFORE and key not in done:
            done.add(key)
            out.append(e)
    return out


def minutes_left(e: dict, now: float | None = None) -> int:
    return max(1, int((e['starts_at'] - (time.time() if now is None else now)) // 60))


# ----------------------------------------------------------------------------------- Gather > Manual
SAVED_KEY = 'Saved Servers'                              # the game's own list behind Gather > Manual > Favorites
RETRY_STEPS = (0, 1, 2, 3, 5, 10, 15, 30, 60)            # seconds between attempts; 0 = one normal Connect
RETRY_LIMIT = 600.0                                      # give up after ten minutes
RETRY_ANSWER = 3.0                                       # an attempt without an answer is not cut off sooner
RETRY_SETTLED = 1.5                                      # connected this long = really in (a full room drops us at once)


def step_seconds(cur: int, direction: int) -> int:
    """The next value of the - / + buttons."""
    i = min(range(len(RETRY_STEPS)), key=lambda k: abs(RETRY_STEPS[k] - cur))
    return RETRY_STEPS[max(0, min(len(RETRY_STEPS) - 1, i + direction))]


def is_saved(saved, host: str, port: int) -> bool:
    if not isinstance(saved, dict):
        return False
    return any(isinstance(r, dict) and str(r.get('addr')) == host and str(r.get('port')) == str(port)
               for r in saved.values())


def saved_entry(host: str, port: int, name: str) -> tuple:
    """(key, row) in the game's own format, so Edit / Delete / Connect there keep working without the plugin."""
    return '%s@%d' % (host, int(port)), {'addr': host, 'port': int(port), 'name': str(name or '').strip()[:200] or host}


class RetryJoin:
    """Joins one server again and again until it lets us in. Pure logic: step() says what to do now."""

    def __init__(self, host: str, port: int, name: str, every: float, now: float):
        self.host, self.port, self.name = host, int(port), name
        self.every = max(1.0, float(every))
        self.started = now
        self.tries = 0
        self._last = 0.0
        self._in_since: float | None = None

    def step(self, now: float, link: tuple | None) -> str:
        """link: None (no connection) or (host, port, answered). -> 'connect' | 'wait' | 'joined' | 'elsewhere' | 'timeout'."""
        if link is not None and link[2]:
            if (link[0], link[1]) != (self.host, self.port):
                return 'elsewhere' if self.tries else self._connect(now)
            if self._in_since is None:
                self._in_since = now
            return 'joined' if now - self._in_since >= RETRY_SETTLED else 'wait'
        self._in_since = None
        if now - self.started > RETRY_LIMIT:
            return 'timeout'
        pause = max(self.every, RETRY_ANSWER) if link is not None else self.every
        if self.tries and now - self._last < pause:
            return 'wait'
        return self._connect(now)

    def _connect(self, now: float) -> str:
        self.tries += 1
        self._last = now
        return 'connect'


# ==================================================================================================
# plugins/servers/engine.py: BSM Servers engine: BSM list, recent servers, my servers, tabs in Gather > Public, pause-menu button,
# ==================================================================================================
SERVERS_ID = 'bsm_servers'
SERVERS_VERSION = '1.2.0'
PREF_DEFAULTS = {'browser_tabs': True, 'pause_recent': True, 'reminders': True, 'target_notices': True,
                 'tab': 'all', 'manual_retry': True, 'retry_every': 0}
_INJECTED_INDEX = 900000


class ServersEngine:
    def __init__(self, ctx: BsmContext):
        self.ctx = ctx
        self.recent = RecentServers(os.path.join(ctx.dir, 'recent.json'))
        self.mine = MyServers(os.path.join(ctx.dir, 'my_servers.json'))
        self.targets = Targets(os.path.join(ctx.dir, 'targets.json'))
        self._prefs_file = os.path.join(ctx.dir, 'prefs.json')
        self.bsm = fallback_servers()
        self.bsm_live = False
        self.friends: list | None = None
        self.friends_state = ''           # '' | 'loading' | 'error'
        self.targets_live: dict | None = None
        self.targets_state = ''           # '' | 'missing' | 'error'
        self.reminders: list = []
        self._reminded: set = set()
        self.revision = 0
        self._last_here: tuple | None = None
        self._timers: list = []
        self._patched = False
        self.retry: RetryJoin | None = None
        self._retry_timer: Any = None
        self._manual_tab: Any = None          # weak reference to the open Manual tab
        self._manual_text: Any = None
        self._manual_value: Any = None

    # ------------------------------------------------------------------ prefs
    def prefs(self) -> dict:
        d = read_json(self._prefs_file, {})
        out = dict(PREF_DEFAULTS)
        if isinstance(d, dict):
            out.update({k: v for k, v in d.items() if k in PREF_DEFAULTS and isinstance(v, type(PREF_DEFAULTS[k]))})
        return out

    def set_pref(self, key: str, value: Any) -> None:
        d = self.prefs()
        d[key] = value
        write_json(self._prefs_file, d)
        if key == 'pause_recent':
            self._pause_section()
        self.revision += 1

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        if self.ctx.passive:
            return
        self._timers = [bui.AppTimer(2.0, self._watch_connection, repeat=True),
                        bui.AppTimer(600.0, self.load_bsm_list, repeat=True),
                        bui.AppTimer(300.0, self.poll_reminders, repeat=True),
                        bui.AppTimer(30.0, self._check_reminders, repeat=True),
                        bui.AppTimer(120.0, self.poll_targets, repeat=True)]
        babase.apptimer(4.0, self.load_bsm_list)
        babase.apptimer(25.0, self.poll_reminders)
        babase.apptimer(35.0, self.poll_targets)
        self._pause_section()
        self.install_browser()
        self.install_manual()

    def linked(self) -> bool:
        return bool(self.ctx.link_token())

    # ------------------------------------------------------------------ BSM list (public)
    def load_bsm_list(self) -> None:
        def got(res: Any) -> None:
            listed = parse_bsm_servers(res)
            if listed:
                self.bsm = servers = shown_servers(listed)
                self.bsm_live = True
                registry()['bsm_hosts'] = sorted({s.host for s in servers} | set(registry().get('bsm_hosts', ())))
                self.revision += 1
        self.ctx.site_json(SERVERS_API_PATH, got)

    def bsm_keys(self) -> set:
        return {(s.host, s.port) for s in self.bsm if s.mode != 'try'}

    # ------------------------------------------------------------------ recent servers
    def _watch_connection(self) -> None:
        info = host_info()
        if info is None or not info.address or not info.port:
            self._last_here = None
            return
        here = (str(info.address), int(info.port), str(info.name or ''))
        if here != self._last_here:
            self._last_here = here
            if not here[2].startswith('Private Party '):
                self.recent.add(here[0], here[1], here[2])
                self.revision += 1

    def here(self) -> tuple | None:
        info = host_info()
        return (str(info.address), int(info.port)) if info is not None and info.address and info.port else None

    def join(self, host: str, port: int) -> None:
        if self.here() == (host, int(port)):
            say(tr('You are already on this server.'))
            return
        join_server(host, int(port))

    # ------------------------------------------------------------------ pause menu
    def _pause_section(self) -> None:
        if self.ctx.passive or not self.prefs().get('pause_recent'):
            unregister_pause_section(SERVERS_ID)
            return
        register_pause_section(SERVERS_ID, 20, self._pause_rows)

    def _pause_rows(self, win: Any) -> list:
        import bascenev1 as bs
        if bs.is_in_replay() or not self.prefs().get('pause_recent'):
            return []
        return [{'text': tr('Recent servers'), 'call': lambda b: self._pause_menu(win, b)}]

    def _pause_menu(self, win: Any, btn: Any) -> None:
        here = self.here()
        rows = [r for r in self.recent.all() if (r['host'], r['port']) != here][:8]
        if not rows:
            say(tr('none yet'))
            return
        popup_menu(btn, [(str(i), server_label(r)[:34]) for i, r in enumerate(rows)],
                   lambda c: self._pause_join(win, rows[int(c)]['host'], rows[int(c)]['port']),
                   width=300, owner=win.get_root_widget())

    def _pause_join(self, win: Any, host: str, port: int) -> None:
        try:
            win._resume()
        except Exception:
            pass
        self.join(host, port)

    # ------------------------------------------------------------------ Gather > Public tabs
    def install_browser(self) -> None:
        if self._patched or self.ctx.passive:
            return
        try:
            from bauiv1lib.gather import publictab
        except Exception:
            return
        tab_cls = publictab.PublicGatherTab
        if getattr(tab_cls._build_join_tab, '_bsm_servers', False):
            self._patched = True
            return
        engine = self
        orig_build = tab_cls._build_join_tab
        orig_lists = tab_cls._update_party_lists
        orig_row_update = publictab.UIRow.update
        orig_row_clear = publictab.UIRow._clear

        def build_join_tab(tab: Any, region_width: float, region_height: float) -> None:
            orig_build(tab, region_width, region_height)
            if engine.prefs().get('browser_tabs'):
                try:
                    engine._add_tabs(tab, region_width, region_height)
                except Exception:
                    pass

        def update_party_lists(tab: Any) -> None:
            if not engine.prefs().get('browser_tabs') or not getattr(tab, '_bsm_tabs', None):
                orig_lists(tab)
                return
            if not tab._party_lists_dirty:
                return
            cat = engine.prefs().get('tab', 'all')
            if cat in ('my', 'recent', 'bsm'):
                engine._inject(tab, cat)
            orig_lists(tab)
            if cat != 'all':
                bsm, mine, recent = engine._sets()
                tab._parties_displayed = {k: v for k, v in tab._parties_displayed.items()
                                          if category_matches(cat, v.address, v.port, bsm, mine, recent)}
                if tab._selection is not None and tab._selection.entry_key not in tab._parties_displayed:
                    tab._have_user_selected_row = False
                if not tab._have_user_selected_row and tab._parties_displayed:
                    tab._selection = publictab.Selection(next(iter(tab._parties_displayed)),
                                                         publictab.SelectionComponent.NAME)

        def row_update(row: Any, index: int, party: Any, *args: Any, **kwargs: Any) -> None:
            fresh = party.clean_display_index != index       # the game rebuilds the row only then
            orig_row_update(row, index, party, *args, **kwargs)
            if party.size < 0 and getattr(row, '_size_widget', None):     # one of our added rows
                bui.textwidget(edit=row._size_widget, text='\u2014')
            if fresh:
                try:
                    engine._row_menu_button(row, index, party, *args, **kwargs)
                except Exception:
                    pass

        def row_clear(row: Any) -> None:
            orig_row_clear(row)
            btn = getattr(row, '_bsm_menu', None)
            if btn:
                btn.delete()
            row._bsm_menu = None

        build_join_tab._bsm_servers = True       # type: ignore[attr-defined]
        tab_cls._build_join_tab = build_join_tab
        tab_cls._update_party_lists = update_party_lists
        publictab.UIRow.update = row_update
        publictab.UIRow._clear = row_clear
        self._patched = True

    def _sets(self) -> tuple:
        return (self.bsm_keys(), {(r['host'], r['port']) for r in self.mine.all()},
                {(r['host'], r['port']) for r in self.recent.all()})

    def _add_tabs(self, tab: Any, region_width: float, region_height: float) -> None:
        c_height = region_height - 20
        sub_w = min(1200, region_width - 80)
        list_h = max(100.0, c_height - 125 - 48)
        if tab._host_scrollwidget is not None:
            bui.scrollwidget(edit=tab._host_scrollwidget, size=(sub_w, list_h))
        cur = self.prefs().get('tab', 'all')
        n = len(BROWSER_TABS)
        tab_w = min(150.0, (sub_w - 40) / n)
        x = (region_width - tab_w * n) * 0.5
        y = 7 + list_h + 8
        tab._bsm_tabs = {}
        prev = None
        for key, label in BROWSER_TABS:
            lit = key == cur
            btn = bui.buttonwidget(
                parent=tab._container, position=(x + 3, y), size=(tab_w - 6, 36), autoselect=True,
                button_type='tab', label=tr(label), enable_sound=False, text_scale=0.75,
                color=(0.5, 0.4, 0.93) if lit else (0.50, 0.44, 0.63),
                textcolor=(0.82, 0.72, 0.92) if lit else (0.65, 0.6, 0.7),
                on_activate_call=lambda k=key: self._tab_pressed(tab, k))
            tab._bsm_tabs[key] = btn
            if prev is not None:
                bui.widget(edit=prev, right_widget=btn)
                bui.widget(edit=btn, left_widget=prev)
            if tab._filter_text is not None:
                bui.widget(edit=btn, up_widget=tab._filter_text)
            prev = btn
            x += tab_w
        if tab._filter_text is not None and tab._bsm_tabs:
            bui.widget(edit=tab._filter_text, down_widget=tab._bsm_tabs[cur])
        self._mark_dirty(tab)

    def _tab_pressed(self, tab: Any, key: str) -> None:
        bui.getsound('click01').play()
        self.set_pref('tab', key)
        for k, btn in (getattr(tab, '_bsm_tabs', None) or {}).items():
            if btn:
                lit = k == key
                bui.buttonwidget(edit=btn, color=(0.5, 0.4, 0.93) if lit else (0.50, 0.44, 0.63),
                                 textcolor=(0.82, 0.72, 0.92) if lit else (0.65, 0.6, 0.7))
        self._mark_dirty(tab)

    @staticmethod
    def _mark_dirty(tab: Any) -> None:
        tab._party_lists_dirty = True
        tab._refresh_ui_row = 0
        for party in tab._parties.values():
            party.clean_display_index = None

    def _inject(self, tab: Any, cat: str) -> None:
        """Rows for servers that are not in the public list (your own, recent, BSM rooms that are not
        advertised): the game pings and joins them like any other row."""
        from bauiv1lib.gather.publictab import PartyEntry
        if cat == 'my':
            rows = [(r['host'], r['port'], my_label(r)) for r in self.mine.all()]
        elif cat == 'recent':
            rows = [(r['host'], r['port'], server_label(r)) for r in self.recent.all()]
        else:
            rows = [(s.host, s.port, s.title) for s in self.bsm if s.mode != 'try']
        for i, (host, port, label) in enumerate(rows):
            key = '%s_%d' % (host, port)
            if tab._parties.get(key) is None:
                party = PartyEntry(address=host, port=port, index=_INJECTED_INDEX + i, name=label,
                                   next_ping_time=bui.apptime(), ping_interval=3.0)
                tab._parties[key] = party
                tab._parties_sorted.append((key, party))

    # ------------------------------------------------------------------ '...' menu next to a server
    def _row_menu_button(self, row: Any, index: int, party: Any, sub_scroll_width: float, sub_scroll_height: float,
                         lineheight: float, columnwidget: Any, join_text: Any, filter_text: Any,
                         existing_selection: Any, tab: Any) -> None:
        del join_text, existing_selection
        from bauiv1lib.gather.publictab import Selection, SelectionComponent
        weak_tab = weakref.ref(tab)

        def selected() -> None:
            t = weak_tab()
            if t is not None:
                t.set_public_party_selection(Selection(party.get_key(), SelectionComponent.NAME))

        def pressed() -> None:
            t = weak_tab()
            if t is not None and row._bsm_menu:
                self.server_menu(row._bsm_menu, party.address, party.port, party.name, party.stats_addr or '',
                                 connect=lambda: t.on_public_party_activate(party))
        if row._stats_button:                                 # its link is in the menu, the button gives us its place
            row._stats_button.delete()
            row._stats_button = None
        row._bsm_menu = btn = bui.buttonwidget(
            parent=columnwidget, label='...', size=(80, 36), autoselect=True, color=(0.5, 0.44, 0.63),
            textcolor=(0.9, 0.85, 1.0), position=(sub_scroll_width - 252.0, sub_scroll_height - lineheight * index - 47),
            on_select_call=selected, on_activate_call=pressed)
        bui.widget(edit=btn, allow_preserve_selection=False)
        bui.widget(edit=btn, left_widget=row._name_widget)
        bui.textwidget(edit=row._name_widget, maxwidth=min(sub_scroll_width * 0.45, sub_scroll_width - 284.0))   # a long name ends before it
        bui.widget(edit=row._name_widget, right_widget=btn)
        if index == 0:
            bui.widget(edit=btn, up_widget=filter_text)

    def server_menu(self, btn: Any, host: str, port: int, name: str, stats: str = '', connect: Any = None,
                    owner: Any = None) -> None:
        """Connect / Save to Manual / the server's own link (when it gives one)."""
        saved = is_saved(bui.app.config.get(SAVED_KEY), host, port)
        items = [('connect', tr('Connect')), ('save', tr('Already in Manual') if saved else tr('Save to Manual'))]
        if stats:
            items.append(('link', tr('Stats link')))

        def pick(choice: str) -> None:
            if choice == 'connect':
                if connect is not None:
                    connect()
                else:
                    self.join(host, port)
            elif choice == 'save':
                self.save_to_manual(host, port, name)
            elif choice == 'link':
                account = 'UNKNOWN'
                if bui.app.plus is not None:
                    account = bui.app.plus.get_v1_account_misc_read_val_2('resolvedAccountID', 'UNKNOWN')
                bui.open_url(stats.replace('${ACCOUNT}', str(account)))
        popup_menu(btn, items, pick, width=240, disabled=['save'] if saved else [], owner=owner)

    def save_to_manual(self, host: str, port: int, name: str) -> None:
        cfg = bui.app.config
        if is_saved(cfg.get(SAVED_KEY), host, port):
            return
        if not isinstance(cfg.get(SAVED_KEY), dict):
            cfg[SAVED_KEY] = {}
        key, row = saved_entry(host, port, name)
        cfg[SAVED_KEY][key] = row
        cfg.commit()
        bui.getsound('gunCocking').play()
        say(tr('%s is saved in Gather > Manual > Favorites.') % row['name'], 'ok')

    # ------------------------------------------------------------------ Gather > Manual: join again and again
    def install_manual(self) -> None:
        try:
            from bauiv1lib.gather import manualtab
        except Exception:
            return
        tab_cls = manualtab.ManualGatherTab
        if getattr(tab_cls._build_favorites_tab, '_bsm_servers', False):
            return
        engine = self
        orig_build = tab_cls._build_favorites_tab
        orig_press = tab_cls._on_favorites_connect_press

        def build_favorites(tab: Any, region_width: float, region_height: float) -> None:
            orig_build(tab, region_width, region_height)
            if engine.prefs().get('manual_retry'):
                try:
                    engine._add_retry(tab, region_height)
                except Exception:
                    pass

        def connect_press(tab: Any) -> None:
            if engine.retry is not None:
                engine.stop_retry()
                return
            every = engine.prefs().get('retry_every', 0) if engine.prefs().get('manual_retry') else 0
            row = (bui.app.config.get(SAVED_KEY) or {}).get(tab._favorite_selected)
            if not every or not isinstance(row, dict):
                orig_press(tab)
                return
            engine.start_retry(str(row.get('addr') or ''), int(row.get('port') or 0),
                               str(row.get('name') or row.get('addr') or ''), every)

        build_favorites._bsm_servers = True      # type: ignore[attr-defined]
        tab_cls._build_favorites_tab = build_favorites
        tab_cls._on_favorites_connect_press = connect_press

    def _add_retry(self, tab: Any, region_height: float) -> None:
        """A row above the favorites: how often to try, with - and +."""
        small = bui.app.ui_v1.uiscale is bui.UIScale.SMALL
        list_x, list_w = (290.0 if small else 225.0), float(tab._favorites_scroll_width)
        list_top = tab._scroll_height - 20.0 - 53.0
        top = region_height - 20.0 - 30.0 - 18.0             # under the Join By Address / Favorites titles
        need = 50.0
        if top - list_top < need:                            # little room: the list gives it up
            cut = need - (top - list_top)
            height = tab._scroll_height - 20.0 - 63.0 - cut
            bui.scrollwidget(edit=tab._scrollwidget, size=(list_w, height))
            list_top -= cut
        y = min((top + list_top) * 0.5, list_top + 34.0)
        root = tab._container
        bui.textwidget(parent=root, position=(list_x + 8, y), size=(0, 0), h_align='left', v_align='center',
                       text=tr('Try again every'), scale=0.85, maxwidth=190, color=(0.6, 1.0, 0.6))
        minus = bui.buttonwidget(parent=root, position=(list_x + 208, y - 20), size=(44, 40), label='-', autoselect=True,
                                 repeat=True, color=(0.6, 0.53, 0.63), textcolor=(0.75, 0.7, 0.8),
                                 on_activate_call=lambda: self._retry_step(-1))
        self._manual_value = bui.textwidget(parent=root, position=(list_x + 306, y), size=(0, 0), h_align='center',
                                            v_align='center', text='', scale=0.95, maxwidth=96, color=(1.0, 1.0, 0.4))
        plus = bui.buttonwidget(parent=root, position=(list_x + 360, y - 20), size=(44, 40), label='+', autoselect=True,
                                repeat=True, color=(0.6, 0.53, 0.63), textcolor=(0.75, 0.7, 0.8),
                                on_activate_call=lambda: self._retry_step(1))
        self._manual_text = bui.textwidget(parent=root, position=(list_x + 418, y), size=(0, 0), h_align='left',
                                           v_align='center', text='', scale=0.8, maxwidth=165 if small else list_w - 430,
                                           color=(0.7, 0.7, 0.7))
        bui.widget(edit=minus, right_widget=plus, up_widget=tab._favorites_text, down_widget=tab._scrollwidget,
                   left_widget=tab._favorites_connect_button)
        bui.widget(edit=plus, left_widget=minus, up_widget=tab._favorites_text, down_widget=tab._scrollwidget)
        bui.widget(edit=tab._favorites_text, down_widget=plus)
        self._manual_tab = weakref.ref(tab)
        self._show_retry()

    def _retry_step(self, direction: int) -> None:
        self.set_pref('retry_every', step_seconds(int(self.prefs().get('retry_every', 0)), direction))
        if self.retry is not None:
            every = self.prefs().get('retry_every', 0)
            if not every:
                self.stop_retry()
            else:
                self.retry.every = float(every)
        self._show_retry()

    def _show_retry(self) -> None:
        """Bring the open Manual tab (if any) up to date."""
        every, run = self.prefs().get('retry_every', 0), self.retry
        if self._manual_value:
            bui.textwidget(edit=self._manual_value, text=tr('%d s') % every if every else tr('off'))
        if self._manual_text:
            if run is not None:
                text = tr('%s: try %d') % (run.name[:24], max(1, run.tries))
            else:
                text = tr('Connect tries until it gets in') if every else tr('Connect tries once')
            bui.textwidget(edit=self._manual_text, text=text,
                           color=(0.5, 1.0, 0.5) if run is not None else (0.7, 0.7, 0.7))
        tab = self._manual_tab() if self._manual_tab is not None else None
        btn = tab._favorites_connect_button if tab is not None else None
        if btn:
            bui.buttonwidget(edit=btn, label=tr('Stop') if run is not None else tr('Connect'),
                             color=(0.75, 0.3, 0.3) if run is not None else (0.6, 0.53, 0.63))

    def start_retry(self, host: str, port: int, name: str, every: float) -> None:
        self.stop_retry()

        def look_up() -> str:
            return str(socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0][4][0])

        def found(res: Any) -> None:
            if not isinstance(res, str):
                say(tr('This address was not found.'), 'error')
                return
            if self.here() == (res, port):
                say(tr('You are already on this server.'))
                return
            if bui.app.classic is not None:
                bui.app.classic.save_ui_state()
            self.retry = RetryJoin(res, port, name, every, babase.apptime())
            self._retry_timer = bui.AppTimer(0.25, self._retry_tick, repeat=True)
            self._retry_tick()
        run_bg(look_up, found)

    def stop_retry(self) -> None:
        if self.retry is None:
            return
        self.retry = self._retry_timer = None
        self.revision += 1
        info = host_info()
        if info is not None and not info.build_number:       # an attempt still on its way must not land later
            import bascenev1 as bs
            bs.disconnect_from_host()
        self._show_retry()

    def _retry_tick(self) -> None:
        run = self.retry
        if run is None:
            return
        import bascenev1 as bs
        session = bs.get_foreground_host_session()
        if session is not None and type(session).__name__ != 'MainMenuSession':      # the player began a game here
            self.stop_retry()
            return
        info = host_info()
        link = None if info is None else (str(info.address or ''), int(info.port or 0), bool(info.build_number))
        what = run.step(babase.apptime(), link)
        if what == 'connect':
            bs.connect_to_party(run.host, port=run.port, print_progress=False)
            self.revision += 1
            self._show_retry()
        elif what != 'wait':
            self.stop_retry()
            if what == 'joined':
                say(tr('You are in: %s.') % run.name, 'ok')
            elif what == 'timeout':
                say(tr('No luck with %s for 10 minutes, so the tries stopped.') % run.name, 'warn')

    # ------------------------------------------------------------------ friends / targets
    def load_friends(self) -> None:
        if not self.linked():
            return
        self.friends_state = 'loading'

        def got(res: Any) -> None:
            if isinstance(res, dict) and res.get('ok') is not False:
                self.friends = parse_live_players(res)
                self.friends_state = ''
            else:
                self.friends_state = 'error'
            self.revision += 1
        self.ctx.site_json(FRIENDS_API_PATH, got, auth=True)

    def poll_targets(self, manual: bool = False) -> None:
        names = self.targets.all()
        if self.ctx.passive or not names or not self.linked():
            return
        if self.targets_state == 'missing' and not manual:
            return

        def got(res: Any) -> None:
            if isinstance(res, dict) and res.get('ok'):
                live = parse_live_players(res)
                before = self.targets_live
                self.targets_live = {e['name'].lower(): e for e in live}
                self.targets_state = ''
                if before is not None and self.prefs().get('target_notices'):
                    for e in newly_playing(before, live)[:2]:
                        say(tr('%s is playing on %s.') % (e['name'], e['server'] or '%s:%d' % (e['host'], e['port'])))
            elif isinstance(res, NetError) and res.code in ('http_404', 'http_405'):
                self.targets_state = 'missing'
            else:
                self.targets_state = 'error'
            self.revision += 1
        self.ctx.site_json(PLAYERS_LIVE_PATH, got, body={'names': names}, auth=True)

    # ------------------------------------------------------------------ reminders
    def poll_reminders(self) -> None:
        if self.ctx.passive or not self.linked() or not self.prefs().get('reminders'):
            return

        def got(res: Any) -> None:
            if isinstance(res, dict):
                self.reminders = parse_reminders(res)
                self.revision += 1
                self._check_reminders()
        self.ctx.site_json(REMINDERS_API_PATH, got, auth=True)

    def _check_reminders(self) -> None:
        if not self.prefs().get('reminders'):
            return
        for e in due_reminders(self.reminders, self._reminded, time.time())[:1]:
            where = (' \u00b7 ' + e['server']) if e['server'] else ''
            say(tr('%s starts in %d min%s.') % (e['title'], minutes_left(e), where), 'ok')
            bui.getsound('ding').play()


STRINGS.update({
    'Connect': ('Войти', 'Bağlan', 'اتصال', 'Conectar'),
    'Save to Manual': ('Сохранить в Manual', 'Manual\'a kaydet', 'حفظ في Manual', 'Guardar en Manual'),
    'Already in Manual': ('Уже в Manual', 'Zaten Manual\'da', 'موجود في Manual', 'Ya está en Manual'),
    'Stats link': ('Ссылка (Stats)', 'Stats bağlantısı', 'رابط Stats', 'Enlace de Stats'),
    '%s is saved in Gather > Manual > Favorites.': (
        '%s сохранён: Gather > Manual > Favorites.', '%s kaydedildi: Gather > Manual > Favorites.',
        'تم حفظ %s في Gather > Manual > Favorites.', '%s guardado en Gather > Manual > Favorites.'),
    'Try again every': ('Повторять каждые', 'Tekrar dene, her', 'أعد المحاولة كل', 'Reintentar cada'),
    '%d s': ('%d с', '%d sn', '%d ث', '%d s'),
    'off': ('выкл', 'kapalı', 'إيقاف', 'no'),
    '%s: try %d': ('%s: попытка %d', '%s: deneme %d', '%s: محاولة %d', '%s: intento %d'),
    'Connect tries until it gets in': ('«Войти» пробует, пока не зайдёт', 'Bağlan, girene kadar dener',
                                       'يحاول الاتصال حتى يدخل', 'Conectar insiste hasta entrar'),
    'Connect tries once': ('«Войти» пробует один раз', 'Bağlan bir kez dener', 'يحاول الاتصال مرة واحدة',
                           'Conectar prueba una vez'),
    'Stop': ('Стоп', 'Durdur', 'إيقاف', 'Parar'),
    'This address was not found.': ('Такой адрес не найден.', 'Bu adres bulunamadı.', 'لم يُعثر على هذا العنوان.',
                                    'No se encontró esta dirección.'),
    'You are in: %s.': ('Вы зашли: %s.', 'Girdiniz: %s.', 'لقد دخلت: %s.', 'Ya estás dentro: %s.'),
    'No luck with %s for 10 minutes, so the tries stopped.': (
        'За 10 минут зайти на %s не вышло, попытки остановлены.',
        '10 dakikada %s sunucusuna girilemedi, denemeler durdu.',
        'لم ينجح الدخول إلى %s خلال 10 دقائق، فتوقفت المحاولات.',
        'No se pudo entrar en %s en 10 minutos; los intentos se detuvieron.'),
    'You are already on this server.': ('Вы уже на этом сервере.', 'Zaten bu sunucudasınız.',
                                        'أنت على هذا السيرفر بالفعل.', 'Ya estás en este servidor.'),
    'Recent servers': ('Недавние серверы', 'Son sunucular', 'السيرفرات الأخيرة', 'Servidores recientes'),
    'none yet': ('пока нет', 'henüz yok', 'لا شيء بعد', 'aún ninguno'),
    'All': ('Все', 'Tümü', 'الكل', 'Todos'),
    'BSM': ('BSM', 'BSM', 'BSM', 'BSM'),
    'My': ('Мои', 'Benim', 'خاصتي', 'Míos'),
    'Recent': ('Недавние', 'Son', 'الأخيرة', 'Recientes'),
    '%s is playing on %s.': ('%s играет на %s.', '%s, %s üzerinde oynuyor.', '%s يلعب على %s.',
                             '%s está jugando en %s.'),
    '%s starts in %d min%s.': ('%s начнётся через %d мин%s.', '%s %d dk sonra başlıyor%s.',
                               'تبدأ %s بعد %d دقيقة%s.', '%s empieza en %d min%s.'),
})


# ==================================================================================================
# plugins/servers/ui.py: BSM Servers window: BSM rooms, recent servers, your servers and groups, friends and targets, options.
# ==================================================================================================
_SERVERS_ENGINE: list = [None]


def servers_engine() -> ServersEngine:
    return _SERVERS_ENGINE[0]


class ServersWindow(BsmWindow):
    TITLE = 'BSM Servers'

    def __init__(self, transition: str | None = 'in_right', origin_widget: bui.Widget | None = None):
        self._shown: Any = None
        super().__init__(transition=transition, origin_widget=origin_widget)
        self._poll_timer = bui.AppTimer(0.5, bui.WeakCallStrict(self._poll), repeat=True)
        eng = servers_engine()
        if not eng.ctx.passive:
            eng.load_bsm_list()
            eng.load_friends()
            eng.poll_targets(manual=True)

    def _signature(self) -> tuple:
        eng = servers_engine()
        return eng.revision, eng.ctx.update is not None, eng.ctx.update_installed, bool(eng.ctx.link_token())

    def _poll(self) -> None:
        if self.alive() and self._signature() != self._shown:
            self.refresh()

    def rows(self) -> list:
        eng = servers_engine()
        ctx = eng.ctx
        self._shown = self._signature()
        rows: list = []
        if ctx.passive:
            rows.append(self.row_passive(tr('a server browser')))
            return rows + self.rows_about(ctx)
        here = eng.here()
        if eng.retry is not None:
            rows.append(self.row_line('retry', eng.retry.name, sub=tr('%s: try %d') % (tr('Joining'), eng.retry.tries),
                                      buttons=[(tr('Stop'), eng.stop_retry, 'plain')], height=54))
        # ---- BSM rooms
        rows.append(self.row_heading(tr('BSM servers')))
        for i, s in enumerate([s for s in eng.bsm if s.mode != 'try']):
            if s.players >= 0 and s.slots > 0:
                right = tr('%d / %d players') % (s.players, s.slots)
            else:
                right = ''
            if not s.online:
                right, color = tr('offline'), COLOR_ROW_DIM
            else:
                color = COLOR_ROW_ON if s.players > 0 else COLOR_ROW_DIM
            on_it = here == (s.host, s.port)
            rows.append(self.row_line('bsm%d' % i, s.title, sub=s.description, right=tr('You are here') if on_it else
                                      right, right_color=COLOR_ROW_ON if on_it else color,
                                      buttons=([] if on_it else [(tr('Join'), lambda s=s: eng.join(s.host, s.port),
                                                                  'go' if s.online else 'plain')])
                                      + [('...', lambda b, s=s: eng.server_menu(b, s.host, s.port, s.title,
                                                                                owner=self._root_widget), 'second')]))
        if not eng.bsm_live:
            rows.append(self.row_info(tr('Live player counts appear when bs.bsm.best answers.'),
                                      color=COLOR_ROW_DIM, scale=0.6))
        # ---- recent
        rows.append(self.row_heading(tr('Recent servers')))
        recent = eng.recent.all()
        for i, r in enumerate(recent):
            on_it = here == (r['host'], r['port'])
            buttons = [] if on_it else [(tr('Join'), lambda r=r: eng.join(r['host'], r['port']), 'go')]
            buttons.append(('...', lambda b, r=r: eng.server_menu(b, r['host'], r['port'], server_label(r),
                                                                  owner=self._root_widget), 'second'))
            buttons.append(('\u2715', lambda r=r: self._forget(r), 'second'))
            rows.append(self.row_line('rec%d' % i, server_label(r), sub='%s:%d' % (r['host'], r['port']),
                                      right=tr('You are here') if on_it else '', right_color=COLOR_ROW_ON,
                                      buttons=buttons, height=54))
        if recent:
            rows.append(self.row_button('recclear', tr('Clear recent servers'), self._clear_recent, width=300.0,
                                        color=COLOR_BTN_SECOND))
        else:
            rows.append(self.row_info(tr('Servers you join show here.'), color=COLOR_ROW_DIM, scale=0.65))
        # ---- my servers
        rows.append(self.row_heading(tr('My servers')))
        mine = eng.mine.all()
        groups = [''] + eng.mine.groups()
        for g in groups:
            members = [(i, r) for i, r in enumerate(mine) if r['group'] == g]
            if not members:
                continue
            if g:
                rows.append(self.row_info(tr('Group: %s') % g, color=bui.app.ui_v1.heading_color, scale=0.7,
                                          align='left'))
            for i, r in members:
                rows.append(self.row_line('my%d' % i, r['name'], sub='%s:%d' % (r['host'], r['port']), height=54,
                                          buttons=[(tr('Join'), lambda r=r: eng.join(r['host'], r['port']), 'go'),
                                                   (tr('Edit'), lambda b, i=i: self._edit(i, b), 'second'),
                                                   ('\u2715', lambda b, i=i: self._remove(i, b), 'second')]))
        if not mine:
            rows.append(self.row_info(tr('Add any server, with a group if you like (for example all rooms of '
                                         'one community).'), color=COLOR_ROW_DIM, scale=0.65))
        rows.append(self.row_button('myadd', tr('Add a server'), self._add, width=300.0, color=COLOR_BTN_GO))
        if here is not None and here not in {(r['host'], r['port']) for r in mine}:
            rows.append(self.row_button('myhere', tr('Add the server I am on'), self._add_here, width=300.0,
                                        color=COLOR_BTN_SECOND))
        # ---- friends + targets
        rows.append(self.row_heading(tr('Friends and targets')))
        if not eng.linked():
            rows.append(self.row_info(tr('Link your BSM account (below) to see where your friends play.'),
                                      color=COLOR_ROW_WARN, scale=0.65))
        else:
            friends = eng.friends
            if friends is None:
                rows.append(self.row_info(tr('Loading...') if eng.friends_state != 'error' else
                                          tr('No connection to the BSM site. Try again later.'),
                                          color=COLOR_ROW_DIM, scale=0.65))
            else:
                playing = [f for f in friends if is_playing(f)]
                for i, f in enumerate(playing[:20]):
                    rows.append(self._row_player('fr%d' % i, f))
                if not playing:
                    rows.append(self.row_info(tr('No friends are playing right now.'), color=COLOR_ROW_DIM,
                                              scale=0.65))
        targets = eng.targets.all()
        live = eng.targets_live or {}
        for i, name in enumerate(targets):
            e = live.get(name.lower())
            if e is not None and is_playing(e):
                rows.append(self._row_player('tg%d' % i, e, removable=True))
            else:
                status = tr('not playing now') if eng.targets_live is not None else ''
                rows.append(self.row_line('tg%d' % i, name, sub=tr('Target') + (' \u00b7 ' + status if status else ''),
                                          buttons=[('\u2715', lambda n=name: self._drop_target(n), 'second')],
                                          height=50))
        if targets and eng.targets_state == 'missing':
            rows.append(self.row_info(tr('Where targets play comes with the next bs.bsm.best update; the list is '
                                         'kept until then.'), color=COLOR_ROW_DIM, scale=0.6))
        rows.append(self.row_button('tgadd', tr('Add a target player'), self._add_target, width=300.0,
                                    color=COLOR_BTN_SECOND))
        # ---- options
        p = eng.prefs()
        rows.append(self.row_heading(tr('Options')))
        rows.append(self.row_check('o_tabs', tr('Tabs in Gather > Public: All, BSM, My, Recent'),
                                   p['browser_tabs'], lambda v: self._set('browser_tabs', bool(v))))
        rows.append(self.row_check('o_retry', tr('Gather > Manual: - and + for repeated joining'), p['manual_retry'],
                                   lambda v: eng.set_pref('manual_retry', bool(v))))
        rows.append(self.row_check('o_pause', tr('Recent servers in the pause menu'), p['pause_recent'],
                                   lambda v: self._set('pause_recent', bool(v))))
        rows.append(self.row_check('o_rem', tr('Match reminders, 10 minutes before (BSM link)'), p['reminders'],
                                   lambda v: self._set('reminders', bool(v))))
        rows.append(self.row_check('o_tg', tr('A screen line when a target starts playing'), p['target_notices'],
                                   lambda v: self._set('target_notices', bool(v))))
        if not p['browser_tabs']:
            rows.append(self.row_info(tr('Gather shows the change the next time it is opened.'),
                                      color=COLOR_ROW_DIM, scale=0.6))
        return rows + self.rows_about(ctx)

    def _row_player(self, name: str, e: dict, removable: bool = False):
        eng = servers_engine()
        where = e.get('server') or ('%s:%d' % (e['host'], e['port']) if e.get('host') else '')
        buttons: list = []
        if e.get('host') and e.get('port'):
            buttons.append((tr('Join'), lambda: eng.join(e['host'], e['port']), 'go'))
        if removable:
            buttons.append(('\u2715', lambda: self._drop_target(e['name']), 'second'))
        return self.row_line(name, e['name'], sub=tr('playing on %s') % where if where else '', buttons=buttons,
                             title_color=COLOR_ROW_ON, height=54)

    # ------------------------------------------------------------------ actions
    def _set(self, key: str, value: Any) -> None:
        servers_engine().set_pref(key, value)

    def _forget(self, r: dict) -> None:
        eng = servers_engine()
        eng.recent.remove(r['host'], r['port'])
        eng.revision += 1

    def _clear_recent(self, btn: bui.Widget) -> None:
        eng = servers_engine()
        ask(tr('Clear the list of recent servers?'), lambda: (eng.recent.clear(), self._bump()), origin=btn,
            cancel_selected=True)

    def _bump(self) -> None:
        servers_engine().revision += 1

    def _form(self, title: str, row: dict, on_ok: Any, origin: bui.Widget | None) -> None:
        FormWindow(title, [('name', tr('Name'), row.get('name', ''), 40),
                           ('host', tr('Address'), row.get('host', ''), 80),
                           ('port', tr('Port'), str(row.get('port') or 43210), 5),
                           ('group', tr('Group'), row.get('group', ''), 24)],
                   on_ok, ok_text=tr('Save'), origin=origin,
                   note=tr('Group is optional: servers with the same group stay together.'))

    def _check(self, values: dict):
        row, err = check_server_fields(values.get('name', ''), values.get('host', ''), values.get('port', ''),
                                       values.get('group', ''))
        if row is None:
            bui.getsound('error').play()
            bui.screenmessage(tr(err), color=(1, 0, 0))
        return row

    def _add(self, btn: bui.Widget) -> None:
        def ok(values: dict):
            row = self._check(values)
            if row is None:
                return False
            if not servers_engine().mine.put(row):
                bui.getsound('error').play()
            self._bump()
            return True
        self._form(tr('Add a server'), {}, ok, btn)

    def _add_here(self) -> None:
        eng = servers_engine()
        here = eng.here()
        if here is None:
            return
        name = next((r['name'] for r in eng.recent.all() if (r['host'], r['port']) == here), here[0])
        eng.mine.put({'name': name[:40], 'host': here[0], 'port': here[1], 'group': ''})
        bui.getsound('gunCocking').play()
        self._bump()

    def _edit(self, index: int, btn: bui.Widget) -> None:
        eng = servers_engine()
        rows = eng.mine.all()
        if not 0 <= index < len(rows):
            return

        def ok(values: dict):
            row = self._check(values)
            if row is None:
                return False
            eng.mine.put(row, index)
            self._bump()
            return True
        self._form(tr('Edit server'), rows[index], ok, btn)

    def _remove(self, index: int, btn: bui.Widget) -> None:
        eng = servers_engine()
        rows = eng.mine.all()
        if 0 <= index < len(rows):
            ask(tr('Remove %s from your servers?') % rows[index]['name'],
                lambda: (eng.mine.remove(index), self._bump()), ok_text=tr('Remove'), origin=btn,
                cancel_selected=True)

    def _add_target(self, btn: bui.Widget) -> None:
        eng = servers_engine()

        def done(name: str) -> None:
            if eng.targets.add(name):
                bui.getsound('gunCocking').play()
                eng.poll_targets(manual=True)
            else:
                bui.getsound('error').play()
            self._bump()
        TextPromptWindow(tr('Add a target player'), tr('The player\'s name. You get a screen line when the player '
                                                       'starts playing (needs the BSM link).'),
                         done, max_chars=40, origin=btn)

    def _drop_target(self, name: str) -> None:
        eng = servers_engine()
        eng.targets.remove(name)
        self._bump()


STRINGS.update({
    'Joining': ('Захожу', 'Giriliyor', 'جارٍ الدخول', 'Entrando'),
    'Gather > Manual: - and + for repeated joining': (
        'Gather > Manual: «-» и «+» для повторного входа', 'Gather > Manual: tekrarlı giriş için - ve +',
        'Gather > Manual: - و + لتكرار الدخول', 'Gather > Manual: - y + para entrar repetidamente'),
    'BSM Servers': ('BSM Servers', 'BSM Servers', 'BSM Servers', 'BSM Servers'),
    'a server browser': ('свой список серверов', 'bir sunucu tarayıcısı', 'متصفح سيرفرات',
                         'un explorador de servidores'),
    'BSM servers': ('Серверы BSM', 'BSM sunucuları', 'سيرفرات BSM', 'Servidores BSM'),
    '%d / %d players': ('%d / %d игроков', '%d / %d oyuncu', '%d / %d لاعبين', '%d / %d jugadores'),
    'offline': ('выключен', 'kapalı', 'غير متصل', 'apagado'),
    'You are here': ('Вы здесь', 'Buradasınız', 'أنت هنا', 'Estás aquí'),
    'Join': ('Войти', 'Katıl', 'انضمام', 'Entrar'),
    'Live player counts appear when bs.bsm.best answers.': (
        'Число игроков появится, когда ответит bs.bsm.best.', 'Canlı oyuncu sayıları bs.bsm.best yanıt verince görünür.',
        'يظهر عدد اللاعبين عندما يستجيب bs.bsm.best.', 'El número de jugadores aparece cuando responde bs.bsm.best.'),
    'Clear recent servers': ('Очистить недавние', 'Son sunucuları temizle', 'مسح السيرفرات الأخيرة',
                             'Borrar servidores recientes'),
    'Servers you join show here.': ('Здесь появятся серверы, на которые вы заходите.',
                                    'Katıldığınız sunucular burada görünür.', 'تظهر هنا السيرفرات التي تدخلها.',
                                    'Aquí aparecen los servidores a los que entras.'),
    'My servers': ('Мои серверы', 'Sunucularım', 'سيرفراتي', 'Mis servidores'),
    'Group: %s': ('Группа: %s', 'Grup: %s', 'المجموعة: %s', 'Grupo: %s'),
    'Edit': ('Изменить', 'Düzenle', 'تعديل', 'Editar'),
    'Add any server, with a group if you like (for example all rooms of one community).': (
        'Добавьте любой сервер, можно с группой (например, все комнаты одного сообщества).',
        'İstediğiniz sunucuyu ekleyin, isterseniz bir grupla (örneğin bir topluluğun tüm odaları).',
        'أضف أي سيرفر، مع مجموعة إن شئت (مثلًا كل غرف مجتمع واحد).',
        'Añade cualquier servidor, con un grupo si quieres (por ejemplo todas las salas de una comunidad).'),
    'Add a server': ('Добавить сервер', 'Sunucu ekle', 'إضافة سيرفر', 'Añadir un servidor'),
    'Add the server I am on': ('Добавить текущий сервер', 'Bulunduğum sunucuyu ekle', 'إضافة السيرفر الذي أنا عليه',
                               'Añadir el servidor en el que estoy'),
    'Friends and targets': ('Друзья и цели', 'Arkadaşlar ve hedefler', 'الأصدقاء والأهداف', 'Amigos y objetivos'),
    'Link your BSM account (below) to see where your friends play.': (
        'Привяжите аккаунт BSM (ниже), чтобы видеть, где играют друзья.',
        'Arkadaşlarınızın nerede oynadığını görmek için BSM hesabınızı bağlayın (aşağıda).',
        'اربط حساب BSM (أدناه) لترى أين يلعب أصدقاؤك.',
        'Vincula tu cuenta BSM (abajo) para ver dónde juegan tus amigos.'),
    'No friends are playing right now.': ('Сейчас никто из друзей не играет.', 'Şu anda oynayan arkadaş yok.',
                                          'لا يلعب أي صديق الآن.', 'Ningún amigo está jugando ahora.'),
    'not playing now': ('сейчас не играет', 'şu an oynamıyor', 'لا يلعب الآن', 'no está jugando'),
    'Target': ('Цель', 'Hedef', 'هدف', 'Objetivo'),
    'Where targets play comes with the next bs.bsm.best update; the list is kept until then.': (
        'Где играют цели — появится со следующим обновлением bs.bsm.best; список сохранится.',
        'Hedeflerin nerede oynadığı bir sonraki bs.bsm.best güncellemesiyle gelir; liste o zamana kadar saklanır.',
        'معرفة أين تلعب الأهداف تأتي مع تحديث bs.bsm.best القادم؛ تبقى القائمة محفوظة حتى ذلك.',
        'Dónde juegan los objetivos llega con la próxima actualización de bs.bsm.best; la lista se guarda.'),
    'Add a target player': ('Добавить игрока-цель', 'Hedef oyuncu ekle', 'إضافة لاعب هدف',
                            'Añadir un jugador objetivo'),
    'Options': ('Параметры', 'Seçenekler', 'الخيارات', 'Opciones'),
    'Tabs in Gather > Public: All, BSM, My, Recent': (
        'Вкладки в Собраться > Публичные: Все, BSM, Мои, Недавние',
        'Toplan > Herkese açık sekmeleri: Tümü, BSM, Benim, Son',
        'تبويبات في التجمّع > عام: الكل، BSM، خاصتي، الأخيرة',
        'Pestañas en Reunir > Público: Todos, BSM, Míos, Recientes'),
    'Recent servers in the pause menu': ('Недавние серверы в меню паузы', 'Duraklatma menüsünde son sunucular',
                                         'السيرفرات الأخيرة في قائمة الإيقاف', 'Servidores recientes en el menú de pausa'),
    'Match reminders, 10 minutes before (BSM link)': (
        'Напоминания о матчах за 10 минут (привязка BSM)', 'Maç hatırlatmaları, 10 dakika önce (BSM bağlantısı)',
        'تذكير بالمباريات قبل 10 دقائق (ربط BSM)', 'Recordatorios de partidos, 10 minutos antes (vínculo BSM)'),
    'A screen line when a target starts playing': ('Строка на экране, когда цель начинает играть',
                                                   'Hedef oynamaya başladığında ekranda bir satır',
                                                   'سطر على الشاشة عندما يبدأ الهدف اللعب',
                                                   'Una línea en pantalla cuando un objetivo empieza a jugar'),
    'Gather shows the change the next time it is opened.': (
        '«Собраться» покажет изменение при следующем открытии.', 'Toplan değişikliği bir sonraki açılışta gösterir.',
        'تظهر التغييرات في التجمّع عند فتحه في المرة القادمة.', 'Reunir muestra el cambio la próxima vez que se abra.'),
    'playing on %s': ('играет на %s', '%s üzerinde oynuyor', 'يلعب على %s', 'jugando en %s'),
    'Clear the list of recent servers?': ('Очистить список недавних серверов?', 'Son sunucular listesi temizlensin mi?',
                                          'مسح قائمة السيرفرات الأخيرة؟', '¿Borrar la lista de servidores recientes?'),
    'Name': ('Имя', 'Ad', 'الاسم', 'Nombre'),
    'Address': ('Адрес', 'Adres', 'العنوان', 'Dirección'),
    'Port': ('Порт', 'Port', 'المنفذ', 'Puerto'),
    'Group': ('Группа', 'Grup', 'المجموعة', 'Grupo'),
    'Save': ('Сохранить', 'Kaydet', 'حفظ', 'Guardar'),
    'Group is optional: servers with the same group stay together.': (
        'Группа необязательна: серверы одной группы стоят вместе.', 'Grup isteğe bağlıdır: aynı gruptaki sunucular birlikte durur.',
        'المجموعة اختيارية: تبقى سيرفرات المجموعة نفسها معًا.', 'El grupo es opcional: los servidores del mismo grupo van juntos.'),
    'Enter the server address (IP or host name).': ('Введите адрес сервера (IP или имя).',
                                                   'Sunucu adresini girin (IP veya ad).',
                                                   'أدخل عنوان السيرفر (IP أو اسم المضيف).',
                                                   'Introduce la dirección del servidor (IP o nombre).'),
    'Enter a port from 1 to 65535.': ('Введите порт от 1 до 65535.', '1 ile 65535 arasında bir port girin.',
                                      'أدخل منفذًا من 1 إلى 65535.', 'Introduce un puerto de 1 a 65535.'),
    'Edit server': ('Изменить сервер', 'Sunucuyu düzenle', 'تعديل السيرفر', 'Editar servidor'),
    'Remove %s from your servers?': ('Убрать %s из ваших серверов?', '%s sunucularınızdan kaldırılsın mı?',
                                     'إزالة %s من سيرفراتك؟', '¿Quitar %s de tus servidores?'),
    'Remove': ('Убрать', 'Kaldır', 'إزالة', 'Quitar'),
    "The player's name. You get a screen line when the player starts playing (needs the BSM link).": (
        'Имя игрока. Когда он начнёт играть, на экране появится строка (нужна привязка BSM).',
        'Oyuncunun adı. Oyuncu oynamaya başladığında ekranda bir satır görürsünüz (BSM bağlantısı gerekir).',
        'اسم اللاعب. يظهر لك سطر على الشاشة عندما يبدأ اللعب (يتطلب ربط BSM).',
        'El nombre del jugador. Verás una línea en pantalla cuando empiece a jugar (necesita el vínculo BSM).'),
    'Loading...': ('Загрузка...', 'Yükleniyor...', 'جارٍ التحميل...', 'Cargando...'),
})


# ==================================================================================================
# plugins/servers/plugin.py: BSM Servers: the plugin class (entry point the game loads).
# ==================================================================================================
# ba_meta export babase.Plugin
class BsmServers(babase.Plugin):
    """BSM Servers: BSM / My / Recent tabs in Gather, recent servers in the pause menu, friends and reminders."""

    def on_app_running(self) -> None:
        ctx = BsmContext(SERVERS_ID, SERVERS_VERSION, __file__)
        engine = ServersEngine(ctx)
        _SERVERS_ENGINE[0] = engine
        ctx.coexistence_notice()
        engine.start()

    def has_settings_ui(self) -> bool:
        return True

    def show_settings_ui(self, source_widget=None) -> None:
        del source_widget
        if _SERVERS_ENGINE[0] is None:
            bui.getsound('error').play()
            return
        open_plugin_window(lambda: ServersWindow(transition='in_right'))
