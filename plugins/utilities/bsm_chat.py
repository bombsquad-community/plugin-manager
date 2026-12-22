# ba_meta require api 9
# Copyright 2026 BSM (https://github.com/bsmpy). MIT License.
"""BSM Chat: the game's own chat window with the time of each line, reply, copy, translate on tap, quick phrases,
Up / Down for your last lines, private messages and bs.bsm.best messages and notifications.

Settings > Advanced > Plugins > BSM Chat > Settings. The chat log stays on this device.

Discord: https://discord.gg/Jhx2cQusMb
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import secrets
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
    plugin_name="bsm_chat",
    description="The game's chat with time, reply, copy, translate on tap, quick phrases and private messages.",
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
# The server's own lines meant for plugins only ("BSM: " + U+2063 + "BSM..."): never shown to the player.
PLUGIN_LINE_PREFIX = 'BSM: \u2063BSM'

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


# The one place outside the BSM site a BSM plugin may talk to: Google's public translate endpoint, used by
# BSM Chat only when the player taps "Translate" on a line and the BSM site has no translation service yet.
# Only that one line's text and the target language are sent; nothing identifies the player.
TRANSLATE_FALLBACK = 'https://translate.googleapis.com'


def translate_fallback(text: str, lang: str, timeout: float = 6.0, context=None) -> tuple[str, str] | None:
    """(translation, detected language) or None. Fixed host, GET only, no cookies, no account data."""
    import urllib.parse
    query = urllib.parse.urlencode({'client': 'gtx', 'sl': 'auto', 'tl': lang, 'dt': 't', 'q': text[:500]})
    url = TRANSLATE_FALLBACK + '/translate_a/single?' + query
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    try:
        resp = _open(TRANSLATE_FALLBACK, req, timeout, context)
        with resp:
            raw = resp.read(256 * 1024)
        data = json.loads(raw.decode('utf-8'))
        return parse_google_translation(data)
    except Exception:
        return None


def parse_google_translation(data) -> tuple[str, str] | None:
    """The answer of translate_a/single (nested lists) -> (text, source language) or None."""
    try:
        out = ''.join(str(seg[0]) for seg in data[0] if seg and seg[0])
        src = str(data[2] or '') if len(data) > 2 else ''
    except (TypeError, IndexError, KeyError):
        return None
    return (out, src) if out.strip() else None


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


def bsm_hosts() -> set:
    """Addresses of the BSM game servers (fallback list + whatever the live list added this run)."""
    hosts = {h for _m, _t, h, _p in BSM_SERVERS_FALLBACK}
    hosts.update(registry().get('bsm_hosts', ()))
    return hosts


def on_bsm_server() -> bool:
    """True while connected to a BSM room."""
    info = host_info()
    if info is None:
        return False
    return str(info.address or '') in bsm_hosts()


def calm_moment() -> bool:
    """True in the main menu or in this device's own lobby (choosing characters): never in a match, a replay or on a
    server."""
    try:
        from bascenev1lib.activity.multiteamjoin import MultiTeamJoinActivity
        from bascenev1lib.mainmenu import MainMenuSession
        if host_info() is not None:
            return False
        return isinstance(bs.get_foreground_host_session(), MainMenuSession) or \
            isinstance(bs.get_foreground_host_activity(), (bs.JoinActivity, MultiTeamJoinActivity))
    except Exception:
        return False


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


def on_link_change(plugin_id: str, call: Callable[[], Any]) -> None:
    """call() when linking starts and when it ends (well or not)."""
    registry().setdefault('link_listeners', {})[plugin_id] = call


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


def open_side_window(win_type: type, make: Callable[[], bui.MainWindow]) -> None:
    """Open one of our windows as a 'side' window from anywhere (the store button, the chat window), the way
    the game opens its own Account / Store windows. In a game with no menu up, the pause menu comes first."""
    def go() -> None:
        try:
            bui.app.ui_v1.auxiliary_window_activate(win_type=win_type, win_create_call=make)
        except Exception:
            bui.getsound('error').play()
    try:
        if bui.app.ui_v1.get_main_window() is None and bui.app.classic is not None:
            bui.app.classic.request_main_ui()
            bui.apptimer(0.05, go)
            return
    except Exception:
        pass
    go()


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
# plugins/chat/lines.py: BSM Chat: reading chat lines. Pure Python: no game imports.
# ==================================================================================================
MAX_SENDER = 48
CUT = '...'            # how the game ends a name it cut
TIME_GAP = 300.0       # seconds between two times in the room chat


def strip_icons(text: str) -> str:
    """Drop the game's private-use icon characters (account logos etc.) and trim."""
    return ''.join(ch for ch in str(text or '') if not 0xE000 <= ord(ch) <= 0xF8FF).strip()


def split_line(msg: str) -> tuple:
    """'Name: text' -> ('Name', 'text'); a system line -> (None, msg)."""
    if ': ' not in msg:
        return None, msg
    sender, body = msg.split(': ', 1)
    if not 0 < len(sender) <= MAX_SENDER:
        return None, msg
    return sender, body


def relay_parse(sender: str) -> tuple:
    """BSM relays lines between rooms as '[Room 2] Name' -> ('[Room 2]', 'Name'), else ('', sender)."""
    if sender.startswith('[') and '] ' in sender:
        tag, name = sender.split('] ', 1)
        if tag[1:].startswith(('Room', 'Elite')):
            return tag + ']', name
    return '', sender


def pm_parse(msg: str, pm_icon: str) -> tuple | None:
    """A private message line of the BSM servers: '<icon>[Name]: text' -> ('Name', 'text'), else None.
    The game cuts long names, and the closing bracket with them: '<icon>[LongName...: text'."""
    sender, body = split_line(msg)
    if sender is None or not pm_icon or not sender.startswith(pm_icon + '[') or not sender.endswith((']', CUT)):
        return None
    name = sender[len(pm_icon) + 1:]
    return strip_icons(name[:-1] if name.endswith(']') else name), body.strip()


def same_name(shown: str, full: str) -> bool:
    """Is `shown` this name, maybe cut by the game ('LongName...')?"""
    shown, full = strip_icons(shown).lower(), strip_icons(full).lower()
    if not shown or not full:
        return False
    return shown == full or (shown.endswith(CUT) and len(shown) > len(CUT) + 2 and full.startswith(shown[:-len(CUT)]))


def find_person(name: str, people: list) -> dict | None:
    """The one player a name belongs to. people: [{'cid', 'shown', 'names'}]. None: nobody, or more than one."""
    want = strip_icons(name).lower()
    hits = [p for p in people if any(strip_icons(n).lower() == want for n in p['names'])] or \
        [p for p in people if any(same_name(name, n) for n in p['names'])]
    return hits[0] if len(hits) == 1 else None


def time_marks(times: list, last: float | None = None) -> list:
    """Which lines get the time above them: the first one, and the first after TIME_GAP seconds."""
    out = []
    for t in times:
        mark = bool(t) and (last is None or t - last >= TIME_GAP)
        if mark:
            last = t
        out.append(mark)
    return out


def group_ends(rows: list) -> list:
    """rows: [(minute shown, mine)] -> True for the last message of every group (same side, same minute)."""
    return [i + 1 == len(rows) or rows[i + 1] != row for i, row in enumerate(rows)]


def line_sender(msg: str, pm_icon: str = '') -> str | None:
    """The player a line belongs to (relayed / private lines: the real name), or None for system lines."""
    sender, _body = split_line(msg)
    if sender is None:
        return None
    pm = pm_parse(msg, pm_icon) if pm_icon else None
    if pm is not None:
        return pm[0]
    return relay_parse(sender)[1]


def is_plugin_line(msg: str) -> bool:
    """Lines the BSM server sends to plugins only (votes feed, prefs ack): never shown."""
    return msg.startswith(PLUGIN_LINE_PREFIX)


def new_lines(old: list, new: list) -> list:
    """Lines added since the last look. The game keeps a capped list, so the overlap is matched."""
    if new == old:
        return []
    for k in range(min(len(old), len(new)), 0, -1):
        if old[-k:] == new[:k]:
            return new[k:]
    return list(new[-3:]) if old else list(new)


class Timeline:
    """Arrival time of every chat line the game currently keeps, in the game's order."""

    def __init__(self, keep: int = 400):
        self.keep = keep
        self._seen: list | None = None
        self.entries: list = []         # [(msg, unix time)]

    def update(self, messages: list, now: float | None = None) -> list:
        """Feed the game's current list. Returns the new lines (the first call returns none: those lines were
        there before the plugin started, they get the start time)."""
        now = time.time() if now is None else now
        messages = list(messages)
        if self._seen is None:
            self._seen = messages
            self.entries = [(m, now) for m in messages][-self.keep:]
            return []
        added = new_lines(self._seen, messages)
        self._seen = messages
        for m in added:
            self.entries.append((m, now))
        del self.entries[:-self.keep]
        return added

    def time_of(self, msg: str) -> float | None:
        for m, t in reversed(self.entries):
            if m == msg:
                return t
        return None

    def aligned(self, messages: list) -> list:
        """[(msg, time or None)] for the game's list (newest entries matched from the end)."""
        out: list = []
        pool = list(self.entries)
        for m in reversed(list(messages)):
            t = None
            for i in range(len(pool) - 1, -1, -1):
                if pool[i][0] == m:
                    t = pool[i][1]
                    del pool[i:]
                    break
            out.append((m, t))
        out.reverse()
        return out


def clock(t: float | None) -> str:
    return time.strftime('%H:%M', time.localtime(t)) if t else ''


# ----------------------------------------------------------------------------------- site data
def first(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ''):
            return d[k]
    return default


def items_of(d, *keys) -> list:
    if isinstance(d, list):
        return [x for x in d if isinstance(x, dict)]
    for k in keys:
        if isinstance(d, dict) and isinstance(d.get(k), list):
            return [x for x in d[k] if isinstance(x, dict)]
    return []


def to_ts(v) -> float | None:
    """Seconds since 1970 of a site time: a number, or ISO text such as '2026-12-21T18:30:00Z'."""
    if isinstance(v, bool) or v in (None, ''):
        return None
    try:
        t = float(v)
    except (TypeError, ValueError):
        try:
            t = datetime.datetime.fromisoformat(str(v).strip().replace('Z', '+00:00')).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return t / 1000.0 if t > 1e11 else t if t > 0 else None


def when_text(v, now: float | None = None) -> str:
    now = time.time() if now is None else now
    t = to_ts(v)
    if t is None:
        return '' if v in (None, 0, '0') else str(v)[:16].replace('T', ' ')
    return time.strftime('%d.%m %H:%M' if now - t > 86400 else '%H:%M', time.localtime(t))


def day_of(v) -> str:
    t = to_ts(v)
    return time.strftime('%d.%m.%Y', time.localtime(t)) if t else ''


_BOT_WORDS = {'bot', 'system'}
_BOT_NAMES = {'bsm', 'bank', 'bsm bank', 'save', 'saved'}


def thread_is_person(t) -> bool:
    """Site conversations with real people only (numeric id, no bot-like name)."""
    if not isinstance(t, dict):
        return False
    tid = first(t, 'id', 'with', 'user_id')
    if not (isinstance(tid, int) or (isinstance(tid, str) and tid.isdigit())):
        return False
    name = str(t.get('name') or '').strip().lower()
    return name not in _BOT_NAMES and not _BOT_WORDS & set(name.replace('|', ' ').split())


def is_read(n: dict) -> bool:
    return bool(first(n, 'read', 'is_read', 'seen', default=False))


NOTIF_TEMPLATES = {'follow': '%s followed you', 'friend': '%s added you as a friend',
                   'friend_request': '%s sent you a friend request', 'message': 'New message from %s',
                   'club_offer': 'Club offer from %s', 'club_invite': 'Club invite from %s',
                   'mention': '%s mentioned you', 'like': '%s liked your post', 'comment': '%s commented'}
# Kinds that ask the player to do something: only these are counted and announced (owner rule).
NOTIF_IMPORTANT = ('message', 'club', 'club_offer', 'club_invite', 'group_invite', 'support_reply', 'report',
                   'security', 'friend_req', 'friend_request', 'support_new', 'staffmsg')


def notif_parts(n: dict) -> tuple:
    """(English template or None, name, ready text or None). The site sends kind + data.name, or a title."""
    ready = first(n, 'title', 'text')
    if ready:
        return None, '', str(ready)
    data = n.get('data') if isinstance(n.get('data'), dict) else {}
    who = str(data.get('name') or 'BSM')
    kind = str(n.get('kind') or 'notification')
    tpl = NOTIF_TEMPLATES.get(kind)
    if tpl:
        return tpl, who, None
    return None, who, '%s: %s' % (kind.replace('_', ' ').capitalize(), who)


def notif_url(n: dict, site: str) -> str:
    """The notification's link, only when it points to the BSM site."""
    url = str(first(n, 'url', 'link', default=''))
    if url.startswith('/') and not url.startswith('//'):
        url = site.rstrip('/') + url
    return url if url.startswith(site.rstrip('/') + '/') else ''


def parse_friends(doc) -> list:
    """/api/plugin/friends-live/ -> [{id, name, server, host, port}], the ones who play now first."""
    out = []
    for e in items_of(doc, 'items', 'friends'):
        name = str(e.get('name') or '').strip()[:40]
        if not name:
            continue
        host, _sep, port = str(e.get('address') or '').rpartition(':')
        ok = bool(host) and port.isdigit() and 0 < int(port) < 65536
        tid = first(e, 'user_id', 'id')
        out.append({'id': tid if str(tid).isdigit() else None, 'name': name, 'seen': e.get('last_seen'),
                    'character': str(e.get('character') or ''), 'server': str(e.get('server_name') or '')[:60], 'host': host if ok else '',
                    'port': int(port) if ok else 0})
    out.sort(key=lambda f: (not f['server'], f['name'].lower()))
    return out[:200]


REPLY_ICON = '\u21a9'
_REPLY_END = ' \u00bb '
REPLY_QUOTE_MAX = 32


def reply_make(name: str, quoted: str, answer: str) -> str:
    """The chat line of a reply. It is a plain line, so players without the plugin can read it too."""
    old = reply_parse(quoted)
    quoted = ' '.join((old[2] if old else str(quoted)).replace(_REPLY_END.strip(), '').split())
    if len(quoted) > REPLY_QUOTE_MAX:
        quoted = quoted[:REPLY_QUOTE_MAX - 1].rstrip() + '\u2026'
    return '%s %s: %s%s%s' % (REPLY_ICON, name, quoted, _REPLY_END, answer.strip())


def reply_parse(body: str) -> tuple | None:
    """The text of a reply line -> (name, quoted text, answer), else None."""
    body = str(body).strip()
    if not body.startswith(REPLY_ICON) or _REPLY_END not in body:
        return None
    head, answer = body[len(REPLY_ICON):].split(_REPLY_END, 1)
    name, sep, quoted = head.strip().partition(': ')
    return (name, quoted, answer) if sep and name and answer.strip() else None


def said(body: str) -> str:
    """What the player wrote, without the quote of a reply."""
    got = reply_parse(body)
    return got[2] if got else str(body)


TOKENS = ('$n', '$c', '$a')


def has_tokens(phrase: str) -> bool:
    return any(t in phrase for t in TOKENS)


def expand_tokens(phrase: str, name: str, account: str, client_id) -> str:
    """'$n' = the player's name, '$c' = the number in this room, '$a' = the account name."""
    values = {'$n': str(name), '$c': str(client_id), '$a': str(account)}
    return re.sub(r'\$[nca]', lambda m: values[m.group()], phrase)


# ----------------------------------------------------------------------------------- translation
LANG_CODES = {'English': 'en', 'Russian': 'ru', 'Spanish': 'es', 'SpanishLatinAmerica': 'es', 'Arabic': 'ar',
              'Turkish': 'tr', 'Portuguese': 'pt', 'PortugueseBrazil': 'pt', 'French': 'fr', 'German': 'de',
              'Hindi': 'hi', 'Persian': 'fa', 'Indonesian': 'id', 'Italian': 'it', 'Ukrainian': 'uk',
              'Polish': 'pl', 'Vietnamese': 'vi', 'Korean': 'ko', 'Japanese': 'ja', 'Chinese': 'zh-CN',
              'ChineseTraditional': 'zh-TW', 'Uzbek': 'uz', 'Belarussian': 'be', 'Thai': 'th', 'Malay': 'ms',
              'Filipino': 'tl'}


def target_language(setting: str, game_language: str) -> str:
    """'game' -> the game's language as a code ('Russian' -> 'ru'); anything else is already a code."""
    if setting and setting != 'game':
        return setting
    return LANG_CODES.get(str(game_language or ''), 'en')


# ==================================================================================================
# plugins/chat/stores.py: BSM Chat: what it keeps on the device (settings, quick phrases, chat log, recent people).
# ==================================================================================================
PREF_DEFAULTS = {
    'tabs': False,          # Room / Private / Site / Friends on top of the chat window
    'times': True,          # show the time of each line
    'tap_first': False,     # the first tap on a line translates it (the second one opens the menu)
    'out_lang': 'en',       # last language you translated your own line into
    'log': True,            # save the chat on this device
    'log_days': 30,
    'screen': 'game',       # chat on the screen: 'game' (stock, bottom) | 'top' (top right) | 'off'
    'notices': True,        # screen line for new BSM messages / notifications
    'al_friend': True,      # alert lines in the main menu and lobby (alerts.py)
    'al_rcf': True,
    'al_place': False,
    'al_daily': False,
    'tr_lang': 'game',
    'google': True,         # translate through Google when the BSM site has no translation yet
    'muted': [],
}
LOG_KEEP_CHOICES = (7, 30, 90, 365)
SCREEN_CHOICES = ('game', 'top', 'off')


class ChatPrefs:
    def __init__(self, path: str):
        self.path = path
        self._cache: dict | None = None

    def all(self) -> dict:
        if self._cache is None:
            d = read_json(self.path, {})
            d = d if isinstance(d, dict) else {}
            out = dict(PREF_DEFAULTS)
            for k, v in d.items():
                if k in PREF_DEFAULTS and isinstance(v, type(PREF_DEFAULTS[k])):
                    out[k] = v
            if out['screen'] not in SCREEN_CHOICES:
                out['screen'] = 'game'
            if out['log_days'] not in LOG_KEEP_CHOICES:
                out['log_days'] = 30
            out['muted'] = [str(x)[:48] for x in out['muted'] if str(x).strip()][:200]
            self._cache = out
        return dict(self._cache)

    def get(self, key: str):
        return self.all().get(key, PREF_DEFAULTS.get(key))

    def set(self, key: str, value) -> None:
        d = self.all()
        d[key] = value
        self._cache = None
        write_json(self.path, {k: v for k, v in d.items() if k in PREF_DEFAULTS})


# ----------------------------------------------------------------------------------- quick phrases
PHRASE_GROUPS = ('Thanks', 'Sorry', 'GG', 'Wow', 'Mine')
DEFAULT_PHRASES = {
    'Thanks': ['Thanks!', 'Thank you!', 'Thanks for the pass!', 'Nice assist, thanks', 'Thanks team!'],
    'Sorry': ['Sorry!', 'My bad', 'Sorry, my fault', 'Oops', 'Lag, sorry'],
    'GG': ['GG', 'GG WP', 'Good game!', 'GG all', 'Rematch?'],
    'Wow': ['What a goal!', 'Wow!', 'What a save!', 'Nice shot!', 'Beautiful pass'],
    'Mine': [],
}
MAX_PHRASES = 12
MAX_PHRASE_LEN = 120


class Phrases:
    def __init__(self, path: str):
        self.path = path

    def all(self) -> dict:
        d = read_json(self.path, {})
        d = d if isinstance(d, dict) else {}
        out = {}
        for g in PHRASE_GROUPS:
            lst = d.get(g)
            if isinstance(lst, list):
                out[g] = [str(x)[:MAX_PHRASE_LEN] for x in lst if str(x).strip()][:MAX_PHRASES]
            else:
                out[g] = list(DEFAULT_PHRASES[g])
        return out

    def _save(self, d: dict) -> None:
        write_json(self.path, d)

    def add(self, group: str, text: str) -> bool:
        text = ' '.join(str(text).split())[:MAX_PHRASE_LEN]
        d = self.all()
        if group not in d or not text or len(d[group]) >= MAX_PHRASES or text in d[group]:
            return False
        d[group].append(text)
        self._save(d)
        return True

    def edit(self, group: str, index: int, text: str) -> bool:
        text = ' '.join(str(text).split())[:MAX_PHRASE_LEN]
        d = self.all()
        if group not in d or not 0 <= index < len(d[group]) or not text:
            return False
        d[group][index] = text
        self._save(d)
        return True

    def remove(self, group: str, index: int) -> bool:
        d = self.all()
        if group not in d or not 0 <= index < len(d[group]):
            return False
        d[group].pop(index)
        self._save(d)
        return True

    def reset(self, group: str) -> None:
        d = self.all()
        if group in d:
            d[group] = list(DEFAULT_PHRASES[group])
            self._save(d)


# ----------------------------------------------------------------------------------- private messages (device only)
class PrivateChats:
    """The private messages of the game rooms, kept between game runs: {player: [{'t', 'out', 'text'}]}."""

    def __init__(self, path: str, peers: int = 40, lines: int = 80):
        self.path, self.peers, self.lines = path, peers, lines
        self.chats: dict = {}
        d = read_json(path, {})
        for name, rows in (d.items() if isinstance(d, dict) else ()):
            good = [{'t': float(r['t']), 'out': bool(r.get('out')), 'text': str(r['text'])[:400]}
                    for r in (rows if isinstance(rows, list) else ())
                    if isinstance(r, dict) and isinstance(r.get('t'), (int, float)) and r.get('text')]
            if good:
                self.chats[str(name)[:48]] = good[-lines:]

    def save(self, keep: bool) -> None:
        """keep: the player's "save the chat on this device" setting; off = nothing stays on the disk."""
        newest = sorted(self.chats, key=lambda n: -self.chats[n][-1]['t'])
        for name in newest[self.peers:]:
            del self.chats[name]
        for rows in self.chats.values():
            del rows[:-self.lines]
        if keep:
            write_json(self.path, self.chats)
        else:
            remove_file(self.path)


# ----------------------------------------------------------------------------------- chat log (device only)
_DAY = re.compile(r'^\d{4}-\d\d-\d\d$')


class ChatLog:
    """One text file per day: 'HH:MM:SS [server] line'."""

    def __init__(self, folder: str):
        self.folder = folder

    def add(self, line: str, server: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if not ensure_dir(self.folder):
            return
        path = os.path.join(self.folder, time.strftime('%Y-%m-%d', time.localtime(now)) + '.txt')
        row = '%s [%s] %s\n' % (time.strftime('%H:%M:%S', time.localtime(now)),
                                str(server).replace('\n', ' ')[:60], str(line).replace('\n', ' '))
        try:
            with open(path, 'a', encoding='utf-8') as f:
                f.write(row)
        except OSError:
            pass

    def days(self) -> list:
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        return sorted((n[:-4] for n in names if n.endswith('.txt') and _DAY.match(n[:-4])), reverse=True)

    def read(self, day: str, query: str = '', limit: int = 400) -> list:
        if not _DAY.match(str(day or '')):
            return []
        try:
            with open(os.path.join(self.folder, day + '.txt'), encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except OSError:
            return []
        q = str(query or '').strip().lower()
        if q:
            lines = [ln for ln in lines if q in ln.lower()]
        return lines[-limit:]

    def search_all(self, query: str, limit: int = 200) -> list:
        """'day  line' for every day (newest first)."""
        out: list = []
        for day in self.days():
            for ln in reversed(self.read(day, query, limit)):
                out.append('%s  %s' % (day, ln))
                if len(out) >= limit:
                    return out
        return out

    def prune(self, keep_days: int, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cut = time.strftime('%Y-%m-%d', time.localtime(now - int(keep_days) * 86400))
        n = 0
        for day in self.days():
            if day < cut and remove_file(os.path.join(self.folder, day + '.txt')):
                n += 1
        return n

    def clear(self) -> None:
        for day in self.days():
            remove_file(os.path.join(self.folder, day + '.txt'))


# ----------------------------------------------------------------------------------- recent people
class People:
    """Players you were in a room with: name, account, server, last seen. Capped."""

    MAX = 1500

    def __init__(self, path: str):
        self.path = path
        self._d: dict | None = None

    def all(self) -> dict:
        if self._d is None:
            d = read_json(self.path, {})
            self._d = d if isinstance(d, dict) else {}
        return self._d

    def update(self, players: list, server: str, now: float | None = None) -> bool:
        """players = [(shown name, account name)]. Returns True when something was saved."""
        now = int(time.time() if now is None else now)
        d = self.all()
        changed = False
        for name, acc in players:
            name, acc = str(name or '').strip()[:40], str(acc or '').strip()[:40]
            if not name and not acc:
                continue
            key = (acc or name).lower()
            old = d.get(key) or {}
            if now - int(old.get('last', 0)) > 50 or old.get('server') != server:
                d[key] = {'name': name or acc, 'acc': acc, 'server': str(server)[:60], 'last': now}
                changed = True
        if changed:
            if len(d) > self.MAX:
                for k in sorted(d, key=lambda k: d[k].get('last', 0))[:len(d) - self.MAX]:
                    d.pop(k, None)
            write_json(self.path, d)
        return changed

    def search(self, query: str = '', limit: int = 80) -> list:
        rows = sorted(self.all().values(), key=lambda e: -int(e.get('last', 0)))
        q = str(query or '').strip().lower()
        if q:
            rows = [e for e in rows if q in str(e.get('name', '')).lower() or q in str(e.get('acc', '')).lower()
                    or q in str(e.get('server', '')).lower()]
        return rows[:limit]

    def clear(self) -> None:
        self._d = {}
        remove_file(self.path)


def ago(t, now: float | None = None) -> tuple:
    """(English template, number) for 'N min ago' / 'N h ago' / 'N days ago'."""
    s = max(0, int((time.time() if now is None else now) - float(t or 0)))
    if s < 3600:
        return '%d min ago', s // 60
    if s < 86400:
        return '%d h ago', s // 3600
    return '%d days ago', s // 86400


# ==================================================================================================
# plugins/chat/alerts.py: BSM Chat: which alert line to show, and when. Pure Python: no game imports.
# ==================================================================================================
ALERT_GAP = 300.0
ALERT_AGAIN = 1800.0            # the same friend or room is not named again for half an hour
RCF_BEFORE = 1800.0
ALERT_KINDS = ('rcf', 'friend', 'place', 'daily')          # the most urgent first


def alert_rooms(doc) -> dict:
    """/api/plugin/servers/ -> {'host:port': (title, free places)}; rooms without numbers are left out."""
    out = {}
    for s in (doc.get('servers') or []) if isinstance(doc, dict) else []:
        try:
            used = s.get('on_pitch') if s.get('on_pitch') is not None else s['online']
            if str(s.get('status') or 'online') == 'online' and int(s['slots']) > 0:
                out[str(s['address'])] = (str(s.get('title') or s['address'])[:60], int(s['slots']) - int(used))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out


def alert_matches(doc) -> list:
    """/api/plugin/reminders/ -> [(title, starts_at)]."""
    out = []
    for e in (doc.get('items') or []) if isinstance(doc, dict) and doc.get('ok', True) else []:
        try:
            out.append((str(e.get('title') or 'Match')[:60], float(e['starts_at'])))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return out


class Alerts:
    def __init__(self, path: str):
        self.path = path
        doc = read_json(path, {})
        doc = doc if isinstance(doc, dict) else {}
        said = doc.get('said')
        self.said = {str(k): float(v) for k, v in said.items() if isinstance(v, (int, float))} \
            if isinstance(said, dict) else {}
        self.playing: dict | None = None        # friend -> server, at the last look
        self.rooms: dict | None = None          # marked room -> (title, free places), at the last look
        self.matches: list = []
        self.daily = False
        self._fresh: dict = {}                  # (kind, key): came up since the first look and is still true

    def forget(self) -> None:
        """Another account: what was seen belongs to the old one."""
        self.playing, self.matches, self.daily = None, [], False
        self._fresh = {k: v for k, v in self._fresh.items() if k[0] == 'place'}

    def see_friends(self, friends: list) -> None:
        now_on = {f['name']: f['server'] for f in friends if f.get('server')}
        if self.playing is not None:
            for name in now_on:
                if name not in self.playing:
                    self._fresh['friend', name] = True
        self.playing = now_on

    def see_rooms(self, rooms: dict, marked) -> None:
        now = {a: r for a, r in rooms.items() if a in set(marked)}
        for a, (_title, free) in now.items():
            if self.rooms and a in self.rooms and self.rooms[a][1] <= 0 < free:
                self._fresh['place', a] = True
        self.rooms = now

    def _choices(self, kind: str, now: float) -> list:
        """[(key to remember, text, values for the text, how long it is not repeated)]"""
        if kind == 'rcf':
            return [('rcf:%s:%d' % m, '%s starts in %d min.', (m[0], max(1, int((m[1] - now) // 60))), RCF_BEFORE * 2)
                    for m in sorted(self.matches, key=lambda m: m[1]) if 0 < m[1] - now <= RCF_BEFORE]
        if kind == 'friend':
            on = self.playing or {}
            return [('friend:' + n, '%s is playing on %s.', (n, on[n]), ALERT_AGAIN)
                    for k, n in self._fresh if k == 'friend' and n in on]
        if kind == 'place':
            rooms = self.rooms or {}
            return [('place:' + a, 'A place is free on %s.', (rooms[a][0],), ALERT_AGAIN)
                    for k, a in self._fresh if k == 'place' and a in rooms and rooms[a][1] > 0]
        return [('daily:' + time.strftime('%Y-%m-%d', time.localtime(now)), 'Your daily BSM reward is ready.', (), 86400.0)] \
            if self.daily else []

    def take(self, kinds, now: float | None = None) -> tuple | None:
        """The one line to show now -> (text, values), or None. It counts as said."""
        now = time.time() if now is None else now
        last = self.said.get('last', 0.0)
        if last <= now < last + ALERT_GAP:
            return None
        for kind in ALERT_KINDS:
            if kind not in kinds:
                continue
            for key, text, values, again in self._choices(kind, now):
                if 0 <= now - self.said.get(key, -1e12) < again:
                    continue
                self.said = {k: v for k, v in self.said.items() if 0 <= now - v < 86400.0}
                self.said[key] = self.said['last'] = now
                self._fresh.pop((kind, key.partition(':')[2]), None)
                write_json(self.path, {'said': self.said})
                return text, values
        return None


# ==================================================================================================
# plugins/chat/windows.py: BSM Chat: the colours of the game's chat window and the Notifications panel in the same look.
# ==================================================================================================
# The stock chat window's own colours (bauiv1lib/party.py).
PARTY_BG = (0.40, 0.55, 0.20)
PARTY_SCROLL = (0.4, 0.6, 0.3)
PARTY_TITLE = (0.5, 0.7, 0.5)
PARTY_CLOSE = (0.45, 0.63, 0.15)
PARTY_MENU = (0.55, 0.73, 0.25)
TR_COLOR = (0.72, 0.85, 0.72)
PM_COLOR = (0.92, 0.7, 1.0)
DIM = (0.75, 0.8, 0.75)


def _party_geometry() -> tuple:
    """(height, scale, stack_offset) exactly as the stock chat window."""
    uiscale = bui.app.ui_v1.uiscale
    height = 365 if uiscale is bui.UIScale.SMALL else 480 if uiscale is bui.UIScale.MEDIUM else 600
    scale = 1.8 if uiscale is bui.UIScale.SMALL else 1.3 if uiscale is bui.UIScale.MEDIUM else 0.9
    offs = (200, -10) if uiscale is bui.UIScale.SMALL else (260, 0) if uiscale is bui.UIScale.MEDIUM else (370, 60)
    return height, scale, offs


def engine_pm_icon() -> str:
    try:
        return bui.charstr(bui.SpecialChar.DICE_BUTTON2)
    except Exception:
        return ''


# ----------------------------------------------------------------------------------- side panels
class ChatPanel:
    """A window in the chat window's own look, on top of it (overlay)."""

    def __init__(self, title: str, width: float = 500.0):
        height, scale, offs = _party_geometry()
        self._width, self._height = width, float(height)
        self.root = bui.containerwidget(
            size=(width, height), transition='in_scale', color=PARTY_BG,
            parent=bui.get_special_widget('overlay_stack'), on_outside_click_call=self.close, scale=scale,
            stack_offset=offs, darken_behind=True)
        close = bui.buttonwidget(parent=self.root, scale=0.7, position=(30, height - 47), size=(50, 50),
                                 on_activate_call=self.close, autoselect=True, color=PARTY_CLOSE,
                                 label=bui.charstr(bui.SpecialChar.CLOSE))
        bui.containerwidget(edit=self.root, cancel_button=close)
        self._close_btn = close
        self._title = bui.textwidget(parent=self.root, scale=0.9, color=PARTY_TITLE, text=title, size=(0, 0),
                                     position=(width * 0.5, height - 29), maxwidth=width * 0.6, h_align='center',
                                     v_align='center')
        self._scroll: Any = None
        self._column: Any = None
        self._widgets: list = []

    def alive(self) -> bool:
        return bool(self.root) and not self.root.transitioning_out

    def close(self) -> None:
        if self.alive():
            bui.getsound('swish').play()
            bui.containerwidget(edit=self.root, transition='out_scale')

    def set_title(self, text: str) -> None:
        bui.textwidget(edit=self._title, text=text)

    def clear(self) -> None:
        for w in self._widgets:
            if w:
                w.delete()
        self._widgets = []

    def add(self, w: Any) -> Any:
        self._widgets.append(w)
        return w

    def body(self, bottom: float) -> Any:
        """A fresh scroll + column from `bottom` up to the title."""
        self._scroll = self.add(bui.scrollwidget(parent=self.root, position=(30, bottom),
                                                 size=(self._width - 50, self._height - 75 - bottom),
                                                 color=PARTY_SCROLL, border_opacity=0.6))
        self._column = bui.columnwidget(parent=self._scroll, border=2, left_border=-200, margin=0)
        return self._column

    def line(self, text: str, color: Any = (1, 1, 1), scale: float = 0.55, call: Any = None) -> Any:
        scale = 0.55        # the stock chat line size (the column's left border is tuned for it)
        w = bui.textwidget(parent=self._column, h_align='left', v_align='center', scale=scale, size=(900, 16),
                           text=text, maxwidth=(self._width - 50) * 0.94, shadow=0.3, flatness=1.0, color=color,
                           selectable=call is not None, autoselect=call is not None,
                           click_activate=call is not None)
        if call is not None:
            bui.textwidget(edit=w, on_activate_call=call)
        return w


class NotificationsPanel(ChatPanel):
    """bs.bsm.best notifications. Opening it marks them read; a tap opens the linked page on bs.bsm.best."""

    def __init__(self, engine: Any):
        self.engine = engine
        super().__init__(tr('Notifications'))
        self._render()
        unread = [n.get('id') for n in engine.notifs or [] if not is_read(n)]
        if unread:
            engine.mark_read(unread)
        btn = self.add(bui.buttonwidget(parent=self.root, size=(200, 40), position=(self._width * 0.5 - 100, 24),
                                        label=tr('Open bs.bsm.best'), autoselect=True,
                                        on_activate_call=lambda: bui.open_url(site() + '/')))
        del btn

    def _render(self) -> None:
        eng = self.engine
        self.body(76)
        items = eng.notifs
        if items is None:
            self.line(tr('Loading...'), color=DIM, scale=0.5)
            eng.poll_site()
            return
        if not items:
            self.line(tr('No notifications.'), color=DIM, scale=0.5)
        for n in items[:60]:
            url = notif_url(n, site())
            text = '%s  %s' % (when_text(first(n, 'at', 'created_at', 'ts', 'time')), eng.notif_text(n))
            self.line(text, color=(1, 1, 1) if not is_read(n) else DIM,
                      call=(lambda u=url: bui.open_url(u)) if url else None)


STRINGS.update({
    'Phrases': ('Фразы', 'Sözler', 'عبارات', 'Frases'),
    'Reply to %s': ('Ответить %s', '%s kişisine yanıt', 'الرد على %s', 'Responder a %s'),
    'Hide translation': ('Скрыть перевод', 'Çeviriyi gizle', 'إخفاء الترجمة', 'Ocultar traducción'),
    'Translate': ('Перевести', 'Çevir', 'ترجمة', 'Traducir'),
    'Private message': ('Личное сообщение', 'Özel mesaj', 'رسالة خاصة', 'Mensaje privado'),
    'Mute %s': ('Скрыть %s', '%s sustur', 'كتم %s', 'Silenciar a %s'),
    '%s is muted in your chat. Unmute in the ... menu.': (
        '%s скрыт в вашем чате. Вернуть можно в меню «...».', '%s sohbetinizde susturuldu. ... menüsünden açın.',
        'تم كتم %s في دردشتك. ألغِ الكتم من قائمة «...».', '%s está silenciado en tu chat. Quítalo en el menú ....'),
    'Private message to %s': ('Личное сообщение для %s', '%s kişisine özel mesaj', 'رسالة خاصة إلى %s',
                              'Mensaje privado para %s'),
    'Edit phrases...': ('Изменить фразы...', 'Sözleri düzenle...', 'تعديل العبارات...', 'Editar frases...'),
    'Thanks': ('Спасибо', 'Teşekkürler', 'شكرًا', 'Gracias'),
    'Sorry': ('Извини', 'Pardon', 'آسف', 'Perdón'),
    'GG': ('GG', 'GG', 'GG', 'GG'),
    'Wow': ('Вау', 'Vay', 'واو', 'Guau'),
    'Mine': ('Мои', 'Benim', 'الخاصة بي', 'Míos'),
    'Messages': ('Сообщения', 'Mesajlar', 'الرسائل', 'Mensajes'),
    'Notifications': ('Уведомления', 'Bildirimler', 'الإشعارات', 'Notificaciones'),
    'Unmute players (%d)': ('Вернуть игроков (%d)', 'Oyuncuların sesini aç (%d)', 'إلغاء كتم اللاعبين (%d)',
                            'Quitar silencio (%d)'),
    'Chat settings...': ('Настройки чата...', 'Sohbet ayarları...', 'إعدادات الدردشة...',
                         'Ajustes del chat...'),
    'In this room (BSM servers)': ('В этой комнате (серверы BSM)', 'Bu odada (BSM sunucuları)',
                                   'في هذه الغرفة (سيرفرات BSM)', 'En esta sala (servidores BSM)'),
    'you': ('вы', 'siz', 'أنت', 'tú'),
    'No private messages yet. Tap a line in the chat > Private message.': (
        'Личных сообщений пока нет. Нажмите строку в чате > Личное сообщение.',
        'Henüz özel mesaj yok. Sohbette bir satıra dokunun > Özel mesaj.',
        'لا رسائل خاصة بعد. اضغط سطرًا في الدردشة > رسالة خاصة.',
        'Aún no hay mensajes privados. Toca una línea del chat > Mensaje privado.'),
    'Link your BSM account (Plugins > BSM Chat > Settings) to see them here.': (
        'Привяжите аккаунт BSM (Плагины > BSM Chat > Настройки), чтобы видеть их здесь.',
        'Burada görmek için BSM hesabınızı bağlayın (Eklentiler > BSM Chat > Ayarlar).',
        'اربط حساب BSM (الإضافات > BSM Chat > الإعدادات) لرؤيتها هنا.',
        'Vincula tu cuenta BSM (Plugins > BSM Chat > Ajustes) para verlos aquí.'),
    'Loading...': ('Загрузка...', 'Yükleniyor...', 'جارٍ التحميل...', 'Cargando...'),
    'No messages.': ('Сообщений нет.', 'Mesaj yok.', 'لا رسائل.', 'No hay mensajes.'),
    'Private message...': ('Личное сообщение...', 'Özel mesaj...', 'رسالة خاصة...', 'Mensaje privado...'),
    'Message on bs.bsm.best...': ('Сообщение на bs.bsm.best...', 'bs.bsm.best\'te mesaj...',
                                  'رسالة على bs.bsm.best...', 'Mensaje en bs.bsm.best...'),
    'Open bs.bsm.best': ('Открыть bs.bsm.best', 'bs.bsm.best\'i aç', 'افتح bs.bsm.best', 'Abrir bs.bsm.best'),
    'No notifications.': ('Уведомлений нет.', 'Bildirim yok.', 'لا إشعارات.', 'No hay notificaciones.'),
})


# ==================================================================================================
# plugins/chat/cards.py: BSM Chat: the look of the Private, Site and Friends tabs. Cards with an avatar for people, bubbles for messages.
# ==================================================================================================
CARD = (0.33, 0.44, 0.2)
CARD_NEW = (0.5, 0.52, 0.16)
CARD_LIVE = (0.27, 0.5, 0.24)
BUBBLE_IN = (0.3, 0.37, 0.24)
BUBBLE_OUT = (0.27, 0.5, 0.62)
CARD_GO = (0.35, 0.75, 0.25)
CARD_WRITE = (0.3, 0.52, 0.68)
CARD_DOT = (0.35, 1.0, 0.35)
CARD_BADGE = (0.95, 0.25, 0.2)
CARD_HEAD = (0.8, 0.95, 0.6)
CARD_TIME = (0.56, 0.61, 0.56)
CARD_SOFT = (0.74, 0.8, 0.7)
BUBBLE_TEXT = 0.6


def _card_text(c: Any, pos: tuple, text: str, scale: float, color: Any, maxwidth: float, align: str = 'left',
          owner: Any = None) -> Any:
    return bui.textwidget(parent=c, position=pos, size=(0, 0), text=text, scale=scale, color=color, h_align=align,
                          v_align='center', maxwidth=maxwidth, flatness=1.0, shadow=0.4, draw_controller=owner)


def _character_icon(character: Any) -> tuple | None:
    """(icon, tint mask) textures of a BombSquad character, when the site names one the game has."""
    try:
        look = bui.app.classic.spaz_appearances.get(str(character)) if character else None
        if look is None:
            return None
        refs = (look.icon_texture, look.icon_mask_texture)
        if isinstance(refs[0], str):
            return tuple(bui.gettexture(r) for r in refs)
        from bauiv1 import _assetref            # 1.8: references instead of names
        return tuple(_assetref.TextureHandle.from_spec(r).get() for r in refs)
    except Exception:
        return None


def avatar(c: Any, x: float, y: float, size: float, name: str, color: tuple, live: bool = False, character: Any = None,
           owner: Any = None) -> None:
    """The player's character, else a round picture with the first letter; a green dot while playing."""
    icon = _character_icon(character)
    if icon:
        bui.imagewidget(parent=c, position=(x, y), size=(size, size), texture=icon[0],
                        tint_texture=icon[1], tint_color=color, tint2_color=(1, 1, 1),
                        mask_texture=bui.gettexture('characterIconMask'), draw_controller=owner)
    else:
        bui.imagewidget(parent=c, position=(x, y), size=(size, size), texture=bui.gettexture('circle'),
                        color=tuple(v * 0.62 for v in color), draw_controller=owner)
        letter = next((ch for ch in name if ch.isalnum()), '?').upper()
        _card_text(c, (x + size * 0.5, y + size * 0.5), letter, size / 38.0, (1, 1, 1), size, 'center', owner)
    if live:
        bui.imagewidget(parent=c, position=(x + size * 0.68, y - 1), size=(size * 0.36, size * 0.36),
                        texture=bui.gettexture('circle'), color=CARD_DOT, draw_controller=owner)


def row_head(text: str) -> tuple:
    return 26.0, lambda c, w, y: _card_text(c, (12, y + 11), text, 0.62, CARD_HEAD, w - 24)


def row_note(text: str, width: float, color: Any = CARD_SOFT) -> tuple:
    lines = wrap_text(text, width - 60, 0.62)

    def build(c: Any, w: float, y: float) -> None:
        for i, line in enumerate(lines):
            _card_text(c, (w * 0.5, y + 10 + (len(lines) - 1 - i) * 18), line, 0.62, color, w - 40, 'center')
    return 18.0 * len(lines) + 10, build


def row_action(label: str, call: Any, color: Any = CARD_GO) -> tuple:
    def build(c: Any, w: float, y: float) -> None:
        btn = bui.buttonwidget(parent=c, position=(w * 0.5 - 130, y + 4), size=(260, 36), label=label, color=color,
                               textcolor=(1, 1, 1), text_scale=0.7, button_type='square', autoselect=True)
        bui.buttonwidget(edit=btn, on_activate_call=lambda: call(btn))
    return 46.0, build


def row_person(name: str, sub: str, call: Any, color: tuple, right: str = '', unread: int = 0, live: bool = False,
               character: Any = None, buttons: Any = ()) -> tuple:
    """buttons: [(label, colour, call(widget))] at the right end of the card."""
    def build(c: Any, w: float, y: float) -> None:
        btn = bui.buttonwidget(parent=c, position=(-14, y + 2), size=(w + 28, 46), label='', button_type='square',
                               color=CARD_NEW if unread else CARD_LIVE if live else CARD, autoselect=True)
        bui.buttonwidget(edit=btn, on_activate_call=lambda: call(btn))
        avatar(c, 22, y + 8, 34, name, color, live, character, btn)
        x = w - 24
        for label, bcol, bcall in reversed(list(buttons)):
            x -= 74
            b = bui.buttonwidget(parent=c, position=(x, y + 10), size=(72, 30), label=label, color=bcol,
                                 textcolor=(1, 1, 1), text_scale=0.6, button_type='square', autoselect=True)
            bui.buttonwidget(edit=b, on_activate_call=lambda cb=bcall, bw=b: cb(bw))
        if unread:
            bui.imagewidget(parent=c, position=(x - 24, y + 8), size=(22, 22), texture=bui.gettexture('circle'),
                            color=CARD_BADGE, draw_controller=btn)
            _card_text(c, (x - 13, y + 19), str(min(unread, 99)), 0.5, (1, 1, 1), 18, 'center', btn)
        if right:
            _card_text(c, (x - 4, y + 37), right, 0.45, CARD_SOFT, 100, 'right', btn)
        room = x - 67 - (100 if right else 8)
        _card_text(c, (66, y + 33), name, 0.74, (1, 1, 1), room, owner=btn)
        _card_text(c, (66, y + 15), sub, 0.52, (1.0, 0.95, 0.7) if unread else CARD_DOT if live else CARD_SOFT,
              x - 67 - (30 if unread else 8), owner=btn)
    return 50.0, build


def row_day(text: str) -> tuple:
    return 22.0, lambda c, w, y: _card_text(c, (w * 0.5, y + 10), text, 0.5, CARD_SOFT, w - 40, 'center')


def row_bubble(text: str, when: str, out: bool, width: float, call: Any, made: Any) -> tuple:
    """One message: the other player's at the left, mine at the right. made(text widget): for the Up / Down keys."""
    most = width * 0.68
    lines = wrap_text(text, most - 26, BUBBLE_TEXT)[:14] or ['']
    textw = max(text_width(s) * BUBBLE_TEXT for s in lines)
    bw = min(most, max(64.0, textw + 28))
    h = 17.0 * len(lines) + 13

    def build(c: Any, w: float, y: float) -> None:
        x = w - bw - 8 if out else 8.0
        btn = bui.buttonwidget(parent=c, position=(x, y + 2), size=(bw, h), label='', button_type='square',
                               color=BUBBLE_OUT if out else BUBBLE_IN, autoselect=True)
        bui.buttonwidget(edit=btn, on_activate_call=lambda: call(btn))
        tw = bui.textwidget(parent=c, position=(x + 13, y + 2 + h * 0.5), size=(0, 0), text='\n'.join(lines),
                            scale=BUBBLE_TEXT, color=(1, 1, 1), h_align='left', v_align='center', maxwidth=bw - 20,
                            flatness=1.0, shadow=0.3, draw_controller=btn)
        _card_text(c, (x - 6 if out else x + bw + 6, y + 11), when, 0.36, CARD_TIME, 60, 'right' if out else 'left')
        made(tw)
    return h + 5, build


# ==================================================================================================
# plugins/chat/window.py: BSM Chat: the chat window. Four tabs (this room, private messages in the room, bs.bsm.best messages, friends),
# ==================================================================================================
WARN_COLOR = (1.0, 0.75, 0.4)
UNREAD_COLOR = (1.0, 0.85, 0.3)
PICK_COLOR = (0.2, 1.0, 0.2)         # the line picked with the arrows
QUOTE_COLOR = (0.55, 0.75, 0.95)
LINE_SCALE = 0.58
TIME_COLOR = (0.56, 0.61, 0.56)       # the time stays in the background
SIDE_W = 66.0
LEFT = 26.0
TABS = (('room', 'Room'), ('pm', 'Private'), ('site', 'Site'), ('friends', 'Friends'))
OUT_LANGS = (('en', 'English'), ('ru', 'Русский'), ('tr', 'Türkçe'), ('ar', 'العربية'), ('es', 'Español'),
             ('fa', 'فارسی'), ('pt', 'Português'), ('hi', 'हिन्दी'), ('id', 'Indonesia'), ('uz', 'Oʻzbek'))
NAME_COLORS = ((1.0, 0.72, 0.72), (1.0, 0.84, 0.6), (0.98, 0.96, 0.62), (0.76, 1.0, 0.66), (0.62, 1.0, 0.86),
               (0.62, 0.92, 1.0), (0.72, 0.8, 1.0), (0.86, 0.74, 1.0), (1.0, 0.72, 0.94), (0.94, 0.94, 0.94))


def name_color(name: str) -> tuple:
    """The same player always has the same soft colour."""
    return NAME_COLORS[sum(ord(c) * (i + 3) for i, c in enumerate(strip_icons(name).lower())) % len(NAME_COLORS)]


def roster_name(ent: dict) -> str:
    players = ent.get('players') or []
    if len(players) == 1:
        return str(players[0].get('name_full') or players[0].get('name') or '???')
    if players:
        return '/'.join(str(p.get('name') or '') for p in players)[:25]
    return str(ent.get('display_string') or '???')


def _geometry() -> tuple:
    """(width, height, scale, stack_offset): wider than the stock window, so there is room for the tools."""
    uiscale = bui.app.ui_v1.uiscale
    if uiscale is bui.UIScale.SMALL:
        return 640.0, 385.0, 1.6, (110, -14)
    if uiscale is bui.UIScale.MEDIUM:
        return 640.0, 510.0, 1.2, (190, 0)
    return 660.0, 640.0, 0.88, (300, 40)


def make_window_class(base: type, engine: Any) -> type:
    """A class that takes the place of the game's PartyWindow (the game keeps opening and closing it)."""

    class BsmChatWindow(base):          # type: ignore[valid-type, misc]
        _bsm_chat = True

        def __new__(cls, origin: Any = (0, 0)) -> Any:
            """Our window; if it cannot be made (a newer game, another mod), the game's own one opens instead."""
            win = object.__new__(cls)
            try:
                win._start(origin)
                return win
            except Exception:
                logging.getLogger('bsm.chat').exception('BSM Chat window failed; opening the stock one.')
                root = getattr(win, '_root_widget', None)
                if root:
                    root.delete()
                return base(origin)

        def __init__(self, origin: Any = (0, 0)):
            del origin          # all done in __new__

        def _start(self, origin: Any) -> None:
            # Only bui.Window's own constructor runs: every widget below is ours.
            self._uiopenstate = bui.UIOpenState('classicparty')
            self._popup_type: str | None = None
            self._popup_party_member_client_id: int | None = None
            self._popup_party_member_is_host: bool | None = None
            self._menu_popup: Any = None
            self._panel: Any = None
            self._width, self._height, scale, offs = _geometry()
            bui.Window.__init__(
                self, root_widget=bui.containerwidget(
                    size=(self._width, self._height), transition='in_scale', color=PARTY_BG,
                    parent=bui.get_special_widget('overlay_stack'), on_outside_click_call=self.close_with_sound,
                    scale_origin_stack_offset=origin, scale=scale, stack_offset=offs, darken_behind=True),
                prevent_main_window_auto_recreate=False)
            self._tabs = TABS if engine.prefs.get('tabs') else ()
            self._tab = 'room'                      # always opens ready to write to the room
            self._mark: float | None = None         # the last time shown in the room chat
            self._peer: tuple | None = None         # ('pm', name) or ('site', id, name): the open conversation
            self._site_msgs: Any = None
            self._chat_texts: list = []
            self._names: list = []
            self._roster: Any = None
            self._muted = engine.muted_by_player()
            self._ticks = 0
            self._scroll: Any = None
            self._column: Any = None
            self._entries: list = []        # the messages on show: {'body', 'color', 'widgets'}
            self._picked: dict | None = None
            self._draft = ''                # what was in the field before the arrows were used
            self._reply: tuple | None = None        # (name, text) being answered
            self._reply_widgets: list = []
            self._top = 0.0
            self._build()
            self._show_tab(self._tab)
            self._seen_rev = engine.revision
            self._update_timer = bui.AppTimer(1.0, bui.WeakCallStrict(self._update), repeat=True)
            engine.poll_site()
            engine.poll_friends()
            engine.ping()

        # ---------------------------------------------------------- frame
        def _build(self) -> None:
            root, w, h = self._root_widget, self._width, self._height
            close = bui.buttonwidget(parent=root, scale=0.7, position=(LEFT, h - 45), size=(50, 50),
                                     on_activate_call=self.close, autoselect=True, color=PARTY_CLOSE,
                                     label=bui.charstr(bui.SpecialChar.CLOSE))
            bui.containerwidget(edit=root, cancel_button=close)
            self._menu_button = bui.buttonwidget(
                parent=root, scale=0.7, position=(w - 58, h - 45), size=(50, 50), label='...', autoselect=True,
                button_type='square', color=PARTY_MENU, on_activate_call=bui.WeakCallStrict(self._menu_pressed))
            self._title = bui.textwidget(parent=root, scale=0.85, color=PARTY_TITLE, text='', size=(0, 0),
                                         position=(w * 0.5, h - 27), maxwidth=w * 0.5, h_align='center',
                                         v_align='center')
            self._ping_text = bui.textwidget(parent=root, scale=0.6, text='', size=(0, 0), position=(w - 68, h - 27),
                                             h_align='right', v_align='center', maxwidth=80)
            self._tab_btns: dict = {}
            tw = 136.0          # on the top edge of the window, out of the way of everything else
            for i, (key, label) in enumerate(self._tabs):
                self._tab_btns[key] = bui.buttonwidget(
                    parent=root, position=(w * 0.5 + (i - 2) * tw + 5, h - 2), size=(tw - 10, 30), label=tr(label),
                    button_type='square', autoselect=True, text_scale=0.65, enable_sound=False,
                    on_activate_call=bui.WeakCallStrict(self._tab_pressed, key))
            chars = bui.SpecialChar
            tools = ((bui.charstr(chars.UP_ARROW), self._older), (bui.charstr(chars.DOWN_ARROW), self._newer),
                     (bui.Lstr(resource='copyText').evaluate(), self._copy_pressed),
                     (tr('Phrases'), self._phrases_pressed), (tr('Translate'), self._out_translate_pressed),
                     (tr('Server'), self._server_pressed))
            self._tools: list = []
            for i, (label, call) in enumerate(tools):
                self._tools.append(bui.buttonwidget(
                    parent=root, position=(w - SIDE_W - 14, 80 + (len(tools) - 1 - i) * 41), size=(SIDE_W, 36),
                    label=label, button_type='square', autoselect=True, text_scale=0.85,
                    color=PARTY_MENU, on_activate_call=bui.WeakCallStrict(call)))
            send_x = w - SIDE_W - 14
            fw = (send_x - 44) / 0.7
            self._text_field = bui.textwidget(
                parent=root, editable=True, size=(fw, 40), position=(34, 36), text='', maxwidth=fw * 0.94,
                shadow=0.3, flatness=1.0, description=bui.Lstr(resource='partyWindow.chatMessageText'),
                autoselect=True, v_align='center', corner_scale=0.7)
            send = bui.buttonwidget(parent=root, size=(SIDE_W, 36), label=bui.Lstr(resource='partyWindow.sendText'),
                                    button_type='square', autoselect=True, position=(send_x, 34),
                                    on_activate_call=bui.WeakCallStrict(self._send_chat_message))
            bui.textwidget(edit=self._text_field, on_return_press_call=send.activate)
            bui.widget(edit=self._text_field, right_widget=send)
            self._hint = bui.textwidget(parent=root, position=(38, 24), size=(0, 0), h_align='left', v_align='center',
                                        text='', scale=0.55, color=PM_COLOR, maxwidth=w * 0.7)
            bui.containerwidget(edit=root, selected_child=self._text_field)

        def _paint_frame(self) -> None:
            info = host_info()
            if self._peer is not None:
                title: Any = str(self._peer[-1])
            elif info is not None and info.name:
                title = bui.Lstr(value=info.name)
            else:
                title = bui.Lstr(resource='partyWindow.titleText')
            bui.textwidget(edit=self._title, text=title)
            unread = {'pm': engine.pm_unread, 'site': engine.site_unread}
            for key, label in self._tabs:
                n = unread.get(key, 0)
                on = key == self._tab
                bui.buttonwidget(edit=self._tab_btns[key], label=tr(label) + (' (%d)' % n if n else ''),
                                 color=PARTY_MENU if on else PARTY_CLOSE,
                                 textcolor=(1, 1, 1) if on else UNREAD_COLOR if n else (0.72, 0.82, 0.66))
            ms = engine.ping_ms if info is not None else None
            bui.textwidget(edit=self._ping_text, text='' if ms is None else '%d ms' % ms,
                           color=(0.3, 1, 0.3) if (ms or 0) < 100 else (1, 0.9, 0.2) if (ms or 0) < 200
                           else (1, 0.35, 0.3))
            hint = ''
            if self._peer is not None:
                hint = tr('Private message to %s') % self._peer[-1]
                if self._peer[0] == 'site':
                    hint += ' (bs.bsm.best)'
            bui.textwidget(edit=self._hint, text=hint)

        def _popup(self, origin: Any, items: list, pick: Any, **kwargs: Any) -> None:
            popup_menu(origin, items, pick, owner=self._root_widget, **kwargs)

        def close(self) -> None:
            """Everything opened from the chat goes away with it."""
            if self._panel is not None:
                self._panel.close()
            super().close()

        # ---------------------------------------------------------- the list
        def _body(self, top: float | None = None) -> None:
            """A fresh list between the field and `top`."""
            self._top = top = self._height - 54 if top is None else top
            bottom = self._bottom()
            self._entries = []
            if self._scroll:
                self._scroll.delete()
            self._chat_texts = []
            self._scroll_width = self._width - LEFT - SIDE_W - 24
            self._scroll = bui.scrollwidget(
                parent=self._root_widget, position=(LEFT, bottom),
                size=(self._scroll_width, max(70.0, top - bottom)),
                color=PARTY_SCROLL, border_opacity=0.6, autoselect=True)
            self._column = bui.columnwidget(parent=self._scroll, border=2, left_border=4 - 450 * (1 - LINE_SCALE),
                                            margin=0)
            bui.widget(edit=self._column, autoselect=True)

        def _bottom(self) -> float:
            return 106.0 if self._reply is not None else 80.0

        def _line(self, text: str, color: Any = (1, 1, 1), call: Any = None) -> list:
            """One entry; long text goes on to the next lines instead of getting tiny. call(widget) on a tap."""
            made = []
            for i, part in enumerate(wrap_text(text, self._scroll_width * 0.9, LINE_SCALE)[:8]):
                w = bui.textwidget(
                    parent=self._column, h_align='left', v_align='center', scale=LINE_SCALE, size=(900, 15),
                    text=part if i == 0 else '       ' + part, maxwidth=self._scroll_width * 0.94, shadow=0.3,
                    flatness=1.0, color=color, selectable=call is not None, autoselect=call is not None,
                    click_activate=call is not None)
                if call is not None:
                    bui.textwidget(edit=w, on_activate_call=lambda c=call, x=w: c(x))
                self._chat_texts.append(w)
                made.append(w)
            while len(self._chat_texts) > 160:
                self._chat_texts.pop(0).delete()
            return made

        def _time_line(self, text: str) -> None:
            """The time, small and grey, on a line of its own: only now and then, never in front of the words."""
            self._chat_texts.append(bui.textwidget(
                parent=self._column, h_align='left', v_align='center', scale=0.4, size=(1300, 16), text=text,
                shadow=0.0, flatness=1.0, color=TIME_COLOR, selectable=False, autoselect=False))

        def _message(self, head: str, body: str, color: Any, call: Any) -> None:
            """One chat message; a reply shows what it answers in a line of its own above it."""
            quote = reply_parse(body)
            widgets = []
            if quote is not None:
                self._line('       %s %s: %s' % (REPLY_ICON, quote[0], quote[1]), QUOTE_COLOR, call)
                body = quote[2]
            widgets += self._line(head + body, color, call)
            self._entries.append({'body': body.strip(), 'color': color, 'widgets': widgets,
                                  'text': str(bui.textwidget(query=widgets[0]) or '')})

        def _to_end(self) -> None:
            if self._chat_texts:
                bui.containerwidget(edit=self._column, visible_child=self._chat_texts[-1])

        # ---------------------------------------------------------- tabs
        def _tab_pressed(self, key: str) -> None:
            bui.getsound('click01').play()
            self._peer = None
            self._set_reply(None)
            self._show_tab(key)
            if key == 'room':
                bui.containerwidget(edit=self._root_widget, selected_child=self._text_field)

        def _show_tab(self, key: str) -> None:
            if not self._root_widget:
                return
            self._tab = key
            for w in self._names:
                w.delete()
            self._names = []
            picked, self._picked = self._picked, None
            {'room': self._draw_room, 'pm': self._draw_pm, 'site': self._draw_site,
             'friends': self._draw_friends}[key]()
            if picked is not None:          # the list was only drawn again: the same line stays picked
                self._picked = next((e for e in reversed(self._entries) if e['body'] == picked['body']), None)
                self._paint_picked(True)
            self._paint_frame()

        def _redraw(self) -> None:
            self._show_tab(self._tab)

        def _open_peer(self, peer: tuple) -> None:
            if peer[0] == 'pm':
                peer = ('pm', engine.peer_key(peer[1]))
            self._peer = peer
            self._site_msgs = None
            self._set_reply(None)
            self._show_tab(peer[0])
            if peer[0] == 'site':
                self._load_site()
            bui.containerwidget(edit=self._root_widget, selected_child=self._text_field)

        # room
        @staticmethod
        def _get_roster() -> list:
            try:
                return list(bs.get_game_roster() or [])
            except Exception:
                return []

        def _draw_names(self, press: Any) -> float:
            """The players of this room above the list. press(player, widget). Returns where the list may start."""
            roster = self._roster = self._get_roster()
            top = self._height - 52
            if roster:
                cols, max_rows = 4, 5
                cw = (self._width - LEFT - SIDE_W - 20) / cols       # never under the column of tools
                for i, ent in enumerate(roster[:cols * max_rows]):
                    name = roster_name(ent)
                    muted = strip_icons(name) in engine.prefs.get('muted')
                    w = bui.textwidget(
                        parent=self._root_widget, position=(LEFT + 4 + (i % cols) * cw, top - 22 - (i // cols) * 21),
                        scale=0.62, size=(cw * 0.94 / 0.62, 24), maxwidth=cw * 0.9, text=name, h_align='left',
                        v_align='center', selectable=True, autoselect=True, click_activate=True,
                        color=(0.5, 0.5, 0.5) if muted else (0.4, 1.0, 0.4) if ent.get('client_id') == -1
                        else name_color(name))
                    bui.textwidget(edit=w, on_activate_call=lambda e=dict(ent), x=w: press(e, x))
                    self._names.append(w)
                top -= min((len(roster) + cols - 1) // cols, max_rows) * 21 + 6
            return top

        def _draw_room(self) -> None:
            self._body(self._draw_names(self._player_pressed))
            if engine.muted_by_player():
                self._line(bui.Lstr(resource='chatMutedText').evaluate(), DIM)
                return
            try:
                msgs = list(bs.get_chat_messages())
            except Exception:
                msgs = []
            self._mark = None
            for msg, t in engine.timeline.aligned(msgs):
                self._room_line(msg, t)
            if not msgs:
                self._line(tr('No messages yet. Say hi!'), DIM)
            self._to_end()

        def on_chat_message(self, msg: str) -> None:
            if self._root_widget and self._tab == 'room' and not engine.muted_by_player():
                self._room_line(msg, time.time())
                self._to_end()

        def _room_line(self, msg: str, t: float | None) -> None:
            if engine.is_hidden(msg) or engine.is_muted_line(msg):
                return
            body = split_line(msg)[1]
            head = msg[:len(msg) - len(body)]
            if engine.prefs.get('times') and time_marks([t], self._mark)[0]:
                self._mark = t
                self._time_line(clock(t))
            self._message(head, body, (1, 1, 1),
                          lambda w, m=msg: self._tap_line(m, w))
            if engine.translations.get(msg):
                self._line('       \u21b3 ' + engine.translations[msg], TR_COLOR)

        # private messages in this room
        # ---------------------------------------------------------- cards (Private, Site, Friends)
        def _cards(self, rows: list, top: float | None = None, end: bool = False) -> None:
            """Rows of cards.py from top to bottom; end: show the last one."""
            self._body(top)
            self._column.delete()
            width = self._scroll_width - 14
            total = sum(h for h, _b in rows) + 8.0
            self._column = bui.containerwidget(parent=self._scroll, size=(width, total), background=False,
                                               claims_left_right=True)
            y = total - 4.0
            for h, build in rows:
                y -= h
                build(self._column, width, y)
            if end and self._entries:
                bui.containerwidget(edit=self._column, visible_child=self._entries[-1]['widgets'][0])

        def _head(self, name: str, sub: str, live: bool, join: Any = None, character: Any = None) -> float:
            """The strip over an open conversation: back, who it is, Join. Returns where the list may start."""
            root, y, right = self._root_widget, self._height - 92, LEFT + self._width - LEFT - SIDE_W - 24
            back = bui.buttonwidget(parent=root, position=(LEFT, y + 2), size=(44, 32), autoselect=True,
                                    label=bui.charstr(bui.SpecialChar.BACK), button_type='square', color=PARTY_CLOSE,
                                    on_activate_call=lambda: self._tab_pressed(self._tab if self._tabs else 'room'))
            face = bui.containerwidget(parent=root, position=(LEFT + 52, y), size=(300, 38), background=False)
            avatar(face, 0, 2, 32, name, name_color(name), live, character)
            texts = [bui.textwidget(parent=root, position=(LEFT + 94, y + 26), size=(0, 0), text=name, scale=0.72,
                                    h_align='left', v_align='center', maxwidth=right - LEFT - 190),
                     bui.textwidget(parent=root, position=(LEFT + 94, y + 9), size=(0, 0), text=sub, scale=0.5,
                                    h_align='left', v_align='center', maxwidth=right - LEFT - 190, flatness=1.0,
                                    color=(0.4, 1.0, 0.4) if live else DIM)]
            self._names += [back, face] + texts
            if join is not None:
                self._names.append(bui.buttonwidget(
                    parent=root, position=(right - 80, y + 2), size=(78, 32), label=tr('Join'), color=CARD_GO,
                    textcolor=(1, 1, 1), text_scale=0.65, button_type='square', autoselect=True, on_activate_call=join))
            return self._height - 94

        def _bubbles(self, msgs: list, other: str) -> list:
            """msgs: [(text, time, mine)] -> rows with a line for every new day."""
            rows, day = [], ''
            ends = group_ends([(clock(to_ts(at)), out) for _text, at, out in msgs])
            for (text, at, out), end in zip(msgs, ends):
                if day_of(at) != day:
                    day = day_of(at)
                    if day:
                        rows.append(row_day(tr('Today') if day == day_of(time.time()) else day))
                body = said(text)
                rows.append(row_bubble(
                    body, clock(to_ts(at)) if end and engine.prefs.get('times') else '', out, self._scroll_width - 14,
                    lambda w, x=body, n=self._me() if out else other: self._text_menu(n, x, w),
                    lambda tw, x=body: self._entries.append({
                        'body': x.strip(), 'color': (1, 1, 1), 'widgets': [tw],
                        'text': str(bui.textwidget(query=tw) or '')})))
            return rows

        def _draw_pm(self) -> None:
            here = {strip_icons(roster_name(e)) for e in self._get_roster()}
            for name in list(engine.pms):       # one person, one conversation
                engine.peer_key(name)
            known = {n for p in engine.room_people() if p['names'] & set(engine.pms) for n in p['names']}
            bsm, width = on_bsm_server(), self._scroll_width_now()
            if self._peer is not None:
                name = engine.pm_moved.get(self._peer[1], self._peer[1])
                self._peer = ('pm', name)
                self._roster = self._get_roster()
                engine.pm_new.pop(name, None)
                live = engine.client_id_of(name) is not None
                top = self._head(name, tr('In this room') if live else tr('%s is not in this room now.') % name, live)
                rows = self._bubbles([(m['text'], m['t'], m['out']) for m in engine.pms.get(name, [])], name)
                self._cards(rows or [row_note(tr('No messages yet. Say hi!'), width)], top, end=True)
                return
            rows = []
            if not bsm:
                rows.append(row_note(tr('Private messages inside a room work on BSM servers.'), width))
            write = lambda n: (lambda _w: self._open_peer(('pm', n)))       # noqa: E731
            if engine.pms:
                rows.append(row_head(tr('Conversations')))
            for name in sorted(engine.pms, key=lambda n: -engine.pms[n][-1]['t']):
                last = engine.pms[name][-1]
                rows.append(row_person(name, (tr('you') + ': ' if last['out'] else '') + said(last['text'])[:70],
                                       write(name), name_color(name), when_text(last['t']), engine.pm_new.get(name, 0),
                                       engine.client_id_of(name) is not None))
            others = sorted(here - engine.my_names() - set(engine.pms) - known - {''} -
                            {strip_icons(roster_name(e)) for e in self._get_roster() if e.get('client_id') == -1})
            if bsm and others:
                rows.append(row_head(tr('In this room')))
                rows += [row_person(n, tr('Tap to write'), write(n), name_color(n), live=True) for n in others]
            self._roster = self._get_roster()
            self._cards(rows)

        # bs.bsm.best
        def _scroll_width_now(self) -> float:
            return self._width - LEFT - SIDE_W - 24

        def _site_wait(self, again: Any) -> list | None:
            """Rows to show instead of the list: not linked, no connection."""
            width = self._scroll_width_now()
            if not engine.linked():
                if engine.linking:
                    return [row_note(tr('Linking...'), width, WARN_COLOR)]
                return [row_note(tr('Your BSM link has run out.') if engine.link_lost else
                                 tr('Your bs.bsm.best messages and friends show here.'), width),
                        row_action(tr('Link my BSM account (one tap)'), lambda w: open_link_window(engine.ctx, w))]
            if again is None:
                return None
            if engine.site_down:
                return [row_note(tr('No connection to the BSM site.'), width, WARN_COLOR),
                        row_action(tr('Try again'), lambda _w: again())]
            return [row_note(tr('Loading...'), width)]

        def _friend_of(self, tid: Any, name: str) -> dict:
            for f in engine.friends or []:
                if (f['id'] is not None and str(f['id']) == str(tid)) or f['name'].lower() == name.lower():
                    return f
            return {}

        def _join_friend(self, f: dict) -> None:
            self.close()
            join_server(f['host'], f['port'])

        def _thread_row(self, t: dict) -> tuple:
            tid = first(t, 'id', 'with', 'user_id')
            name = str(first(t, 'name', 'with_name', 'title', default=tid))
            last = t.get('last') if isinstance(t.get('last'), dict) else {}
            text = str(first(last, 'text', default=first(t, 'last_text', 'preview', 'text', default='')))
            mine = bool(first(last, 'mine', 'from_me', 'out', default=False))
            at = first(last, 'at', 'created_at', default=first(t, 'at', 'last_at', 'updated_at'))
            f = self._friend_of(tid, name)
            return row_person(name, (tr('you') + ': ' if mine else '') + said(text)[:70],
                              lambda _w: self._open_peer(('site', tid, name)), name_color(name), when_text(at),
                              int(first(t, 'unread', 'unread_count', default=0) or 0), bool(f.get('server')),
                              f.get('character') or t.get('character'))

        def _draw_site(self) -> None:
            width = self._scroll_width_now()
            wait = self._site_wait(engine.poll_site if engine.site_threads is None else None)
            if self._peer is not None and engine.linked():
                name = str(self._peer[2])
                f = self._friend_of(self._peer[1], name)
                top = self._head(name, tr('Playing on %s') % f['server'] if f.get('server') else 'bs.bsm.best',
                                 bool(f.get('server')), (lambda: self._join_friend(f)) if f.get('host') else None,
                                 f.get('character'))
                if self._site_msgs is None:
                    self._cards([row_note(tr('Loading...'), width)], top)
                    return
                rows = self._bubbles([(str(first(m, 'text', 'body', default='')), first(m, 'at', 'created_at', 'ts'),
                                       bool(first(m, 'mine', 'from_me', 'out', 'is_mine', default=False)) or
                                       str(m.get('direction', '')) == 'out') for m in self._site_msgs[-60:]], name)
                self._cards(rows or [row_note(tr('No messages yet. Say hi!'), width)], top, end=True)
                return
            if wait is not None:
                self._cards(wait)
                return
            rows = []
            n = engine.notif_unread
            if engine.notifs:
                rows.append(row_person(tr('Notifications'), tr('%d new') % n if n else tr('Nothing new'),
                                       lambda _w: self._menu_pick('notifs'), (1.0, 0.8, 0.3), unread=n))
            rows.append(row_head(tr('Messages from bs.bsm.best')))
            threads = sorted(engine.site_threads or [],
                             key=lambda t: not int(first(t, 'unread', 'unread_count', default=0) or 0))
            rows += [self._thread_row(t) for t in threads]
            if not threads:
                rows.append(row_note(tr('No messages yet. Write to a friend in the Friends tab.'), width))
            self._cards(rows)

        def _load_site(self) -> None:
            if self._peer is not None and self._peer[0] == 'site':
                engine.load_thread(self._peer[1], bui.WeakCallPartial(self._site_got, self._peer[1]))

        def _site_got(self, tid: Any, data: Any) -> None:
            if not self._root_widget or self._peer is None or self._peer[:2] != ('site', tid):
                return
            if not isinstance(data, dict):
                if self._site_msgs is None:
                    self._cards([row_note(tr('No connection to the BSM site.'), self._scroll_width_now(), WARN_COLOR),
                                 row_action(tr('Try again'), lambda _w: self._load_site())], self._height - 94)
                return
            msgs = items_of(data, 'messages', 'items')
            if msgs != self._site_msgs:
                self._site_msgs = msgs
                self._redraw()
                engine.poll_site()

        # friends
        def _draw_friends(self) -> None:
            width = self._scroll_width_now()
            wait = self._site_wait(engine.poll_friends if engine.friends is None else None)
            if wait is not None:
                self._cards(wait)
                return
            rows: list = []
            friends = engine.friends or []
            if engine.friends_down:
                rows.append(row_note(tr('The site does not see the servers right now, so it is not known who plays.'), width,
                                     WARN_COLOR))
            for title, group in ((tr('Playing now'), [f for f in friends if f['server']]),
                                 (tr('Not playing'), [f for f in friends if not f['server']])):
                if group:
                    rows.append(row_head('%s  (%d)' % (title, len(group))))
                rows += [self._friend_row(f) for f in group]
            if not friends:
                rows.append(row_note(tr('None of your friends is playing right now. The people you wrote with are below.')
                                     if engine.site_threads else
                                     tr('None of your friends is playing right now.'), width))
                rows.append(row_action(tr('Try again'), lambda _w: engine.poll_friends()))
                rows += [self._thread_row(t) for t in engine.site_threads or []]
            self._cards(rows)

        def _friend_row(self, f: dict) -> tuple:
            tid = engine.thread_of(f)
            buttons = []
            if f['host']:
                buttons.append((tr('Join'), CARD_GO, lambda _w: self._join_friend(f)))
            if tid is not None:
                buttons.append((tr('Write'), CARD_WRITE, lambda _w: self._open_peer(('site', tid, f['name']))))
            seen = when_text(f.get('seen'))
            return row_person(f['name'], f['server'] or (tr('Last seen: %s') % seen if seen else tr('not playing now')),
                              lambda w: self._friend_menu(f, w), name_color(f['name']), live=bool(f['server']),
                              character=f.get('character'), buttons=buttons)

        def _friend_menu(self, f: dict, w: Any) -> None:
            tid = engine.thread_of(f)
            items = []
            if f['host']:
                items.append(('join', tr('Join %s') % (f['server'] or f['host'])))
            if tid is not None:
                items.append(('write', tr('Write a message')))
            items.append(('page', tr('Open bs.bsm.best')))

            def pick(c: str) -> None:
                if c == 'join':
                    self._join_friend(f)
                elif c == 'write':
                    self._open_peer(('site', tid, f['name']))
                else:
                    bui.open_url(site() + '/')
            self._popup(w, items, pick, width=260)

        # ---------------------------------------------------------- once a second
        def _update(self) -> None:
            if not self._root_widget:
                return
            self._ticks += 1
            if self._ticks % 5 == 0:
                engine.ping()
            if self._ticks % 10 == 0:
                self._load_site()
            if self._ticks % 20 == 0 and self._tab == 'friends':
                engine.poll_friends()
            muted = engine.muted_by_player()
            if self._tab == 'room' or (self._tab == 'pm' and self._get_roster() != self._roster):
                if muted != self._muted or self._get_roster() != self._roster:
                    self._redraw()
            elif engine.revision != self._seen_rev and not (self._tab == 'site' and self._peer is not None):
                self._redraw()
            self._muted = muted
            self._seen_rev = engine.revision
            self._paint_frame()

        # ---------------------------------------------------------- a line
        def _tap_line(self, msg: str, widget: Any) -> None:
            if engine.prefs.get('tap_first') and msg not in engine.translations and split_line(msg)[1].strip():
                engine.translate_line(msg, bui.WeakCallStrict(self._redraw))
                return
            sender = line_sender(msg, engine_pm_icon())
            name = strip_icons(sender) if sender else ''
            items: list = []
            at = engine.timeline.time_of(msg)
            if name:
                items.append(('reply', '%s  %s' % (REPLY_ICON, tr('Reply to %s') % name)))
            items.append(('untranslate', tr('Hide translation')) if msg in engine.translations else
                         ('translate', tr('Translate')))
            if bui.clipboard_is_supported():
                items.append(('copy', bui.Lstr(resource='copyText').evaluate()))
            items.append(('quote', tr('Put into my line')))
            if name and on_bsm_server():
                items.append(('pm', tr('Private message')))
            if name:
                items.append(('mute', tr('Mute %s') % name))
            if at:
                items.append(('time', '%s  %s' % (tr('Time'), clock(at))))
            self._popup(widget, items, lambda c: self._line_pick(c, msg, name), width=240)

        def _line_pick(self, choice: str, msg: str, name: str) -> None:
            if not self._root_widget:
                return
            body = said(split_line(msg)[1]).strip()
            if choice == 'reply':
                self._set_reply((name, body))
            elif choice == 'copy':
                self._copy(body)
            elif choice == 'quote':
                self._set_field((self._field() + ' ' + body).strip())
            elif choice == 'translate':
                engine.translate_line(msg, bui.WeakCallStrict(self._redraw))
            elif choice == 'untranslate':
                engine.translations.pop(msg, None)
                self._redraw()
            elif choice == 'pm':
                self._open_peer(('pm', name))
            elif choice == 'mute':
                self._mute(name, True)

        def _me(self) -> str:
            return sorted(engine.my_names() or {tr('you')})[0]

        def _text_menu(self, name: str, text: str, w: Any) -> None:
            text = said(text).strip()

            def pick(c: str) -> None:
                if c == 'reply':
                    self._set_reply((name, text))
                elif c == 'copy':
                    self._copy(text)
                elif c == 'quote':
                    self._set_field((self._field() + ' ' + text).strip())
                else:
                    engine.translate(text, lambda r: say(r[0] if r else
                                                         tr('Translation is not available right now.')))
            self._popup(w, [('reply', '%s  %s' % (REPLY_ICON, tr('Reply to %s') % name)),
                           ('translate', tr('Translate')), ('copy', bui.Lstr(resource='copyText').evaluate()),
                           ('quote', tr('Put into my line'))], pick, width=220)

        @staticmethod
        def _copy(text: str) -> None:
            if bui.clipboard_is_supported():
                bui.clipboard_set_text(text)
                bui.screenmessage(bui.Lstr(resource='copyConfirmText'), color=(0, 1, 0))

        def _mute(self, name: str, on: bool) -> None:
            engine.mute(name, on)
            if on:
                say(tr('%s is muted in your chat. Unmute in the ... menu.') % name)
            self._redraw()

        # ---------------------------------------------------------- a player
        def _player_pressed(self, ent: dict, widget: Any) -> None:
            name = strip_icons(roster_name(ent))
            acc_full = str(ent.get('display_string') or '').strip()
            acc = strip_icons(acc_full)
            played = [str(p.get('name_full') or p.get('name') or '').strip() for p in ent.get('players') or []]
            # Shown as they are, copied with their icons; a name equal to the account's is there once.
            texts = [t for t in dict.fromkeys(played) if t and strip_icons(t) != acc] + ([acc_full] if acc_full else [])
            cid = ent.get('client_id')
            is_host = cid == -1
            hosting = bs.get_foreground_host_session() is not None
            kick = bui.Lstr(resource='kickText' if hosting else 'kickVoteText').evaluate()
            own = [expand_tokens(p, name, acc, cid) for lst in engine.phrases.all().values() for p in lst
                   if has_tokens(p)][:8]
            items: list = [] if is_host else [('kick', kick)] + [('own%d' % i, p) for i, p in enumerate(own)]
            if not is_host and on_bsm_server():
                items.append(('pm', tr('Private message')))
            if bui.clipboard_is_supported():
                items += [('copy%d' % i, t) for i, t in enumerate(texts)]
                if not is_host:
                    items.append(('id', 'Client ID: %s' % cid))
            if not is_host:
                items.append(('unmute', tr('Unmute %s') % name) if name in engine.prefs.get('muted') else
                             ('mute', tr('Mute %s') % name))

            def pick(c: str) -> None:
                if not self._root_widget:
                    return
                if c == 'pm':
                    self._open_peer(('pm', name))
                elif c == 'id':
                    self._copy(str(cid))
                elif c.startswith('copy'):
                    self._copy(texts[int(c[4:])])
                elif c in ('mute', 'unmute'):
                    self._mute(name, c == 'mute')
                elif c.startswith('own'):
                    engine.send(own[int(c[3:])])
                elif c == 'kick':
                    self._popup_type = 'partyMemberPress'       # the game's own kick code does the rest
                    self._popup_party_member_client_id = cid
                    self._popup_party_member_is_host = is_host
                    ask('%s: %s?' % (name, kick), lambda: self.popup_menu_selected_choice(None, 'kick'),
                        cancel_selected=True)
            self._popup(widget, items, pick, width=260)

        # ---------------------------------------------------------- the field
        def _field(self) -> str:
            return str(bui.textwidget(query=self._text_field) or '')

        def _set_field(self, text: str) -> None:
            if self._root_widget:
                bui.textwidget(edit=self._text_field, text=text)
                bui.containerwidget(edit=self._root_widget, selected_child=self._text_field)

        def _send_chat_message(self) -> None:
            text = self._field()
            if not text.strip():
                return
            if self._reply is not None and not text.startswith('/'):
                text = reply_make(self._reply[0], self._reply[1], text)
            if self._deliver(text):
                bui.textwidget(edit=self._text_field, text='')
                self._draft = ''
                self._paint_picked(False)
                self._picked = None
                self._set_reply(None)

        def _deliver(self, text: str) -> bool:
            if self._tab == 'room':
                return engine.send(text)
            if self._peer is None:
                say(tr('Pick a conversation first.'), 'warn')
                return False
            if self._peer[0] == 'pm':
                return engine.send(text, self._peer[1])

            def sent(res: Any) -> None:
                if not self._root_widget:
                    return
                if isinstance(res, dict) and res.get('ok') is not False:
                    self._load_site()
                elif not self._field():
                    self._set_field(text)       # not sent: give the text back
            engine.send_site(self._peer[1], text, sent)
            return True

        # ---------------------------------------------------------- tools
        def _older(self) -> None:
            self._pick_line(-1)

        def _newer(self) -> None:
            self._pick_line(1)

        def _pick_line(self, step: int) -> None:
            """The arrows walk through every message on show, whoever wrote it, and put it into the field. Below the
            newest one the player's own draft comes back."""
            self._entries = [e for e in self._entries if e['widgets'] and e['widgets'][0]]
            usable = [e for e in self._entries if e['body']]
            at = next((i for i, e in enumerate(usable) if e is self._picked), len(usable))
            if at == len(usable):
                if step > 0 or not usable:
                    return
                self._draft = self._field()
            at = max(0, at + step)
            self._paint_picked(False)
            self._picked = usable[at] if at < len(usable) else None
            self._paint_picked(True)
            bui.textwidget(edit=self._text_field, text=self._picked['body'] if self._picked else self._draft)
            if self._picked is None:
                self._to_end()

        def _paint_picked(self, on: bool) -> None:
            if self._picked is None:
                return
            for w in self._picked['widgets']:
                if w:
                    bui.textwidget(edit=w, color=PICK_COLOR if on else self._picked['color'])
            w = self._picked['widgets'][0]
            if w:           # an arrow right next to the message, too
                bui.textwidget(edit=w, text=bui.charstr(bui.SpecialChar.RIGHT_ARROW) + ' ' + self._picked['text'] if on
                               else self._picked['text'])
                if on:
                    bui.containerwidget(edit=self._column, visible_child=w)

        def _copy_pressed(self) -> None:
            text = self._field().strip()
            if text:
                self._copy(text)
            else:
                say(tr('Pick a message with the arrows, then copy it here.'))

        def _set_reply(self, reply: tuple | None) -> None:
            """The strip above the field: what is being answered, and an x to drop it."""
            if not self._root_widget or (reply is None and self._reply is None):
                return
            self._reply = reply
            for w in self._reply_widgets:
                w.delete()
            self._reply_widgets = []
            if self._scroll:
                bottom = self._bottom()
                bui.scrollwidget(edit=self._scroll, position=(LEFT, bottom),
                                 size=(self._scroll_width, max(70.0, self._top - bottom)))
            if reply is None:
                return
            root, right = self._root_widget, LEFT + self._scroll_width
            self._reply_widgets = [
                bui.imagewidget(parent=root, position=(LEFT, 79), size=(self._scroll_width, 25),
                                texture=bui.gettexture('white'), color=(0.12, 0.2, 0.3), opacity=0.55),
                bui.textwidget(parent=root, position=(LEFT + 16, 92), size=(0, 0), h_align='center', v_align='center',
                               text=REPLY_ICON, scale=0.85, color=QUOTE_COLOR),
                bui.textwidget(parent=root, position=(LEFT + 34, 92), size=(0, 0), h_align='left', v_align='center',
                               text='%s: %s' % (reply[0], reply[1][:70]), scale=0.6, color=QUOTE_COLOR, flatness=1.0,
                               maxwidth=self._scroll_width - 74),
                bui.buttonwidget(parent=root, position=(right - 27, 80), size=(24, 23), label='\u2715',
                                 button_type='square', text_scale=0.8, color=PARTY_CLOSE, autoselect=True,
                                 on_activate_call=bui.WeakCallStrict(self._set_reply, None))]
            bui.containerwidget(edit=root, selected_child=self._text_field)

        def _phrases_pressed(self) -> None:
            groups = engine.phrases.all()
            items = [(g, tr(g)) for g in PHRASE_GROUPS if groups.get(g)]
            items.append(('_edit', tr('Edit phrases...')))
            self._popup(self._tools[3], items, self._phrase_group, width=200)

        def _phrase_group(self, group: str) -> None:
            if group == '_edit':
                self._settings('phrases')
                return
            lst = engine.phrases.all().get(group) or []

            def pick(i: str) -> None:
                if not self._root_widget:
                    return
                if has_tokens(lst[int(i)]):
                    say(tr('This phrase is about a player: tap a name at the top.'))
                else:
                    self._deliver(lst[int(i)])
            self._popup(self._tools[3], [(str(i), p) for i, p in enumerate(lst)], pick, width=280)

        def _out_translate_pressed(self) -> None:
            """Translate what is in the field, before sending."""
            text = self._field().strip()
            if not text:
                say(tr('Write your line first, then translate it here.'))
                return

            def got(res: Any) -> None:
                if res is None:
                    say(tr('Translation is not available right now.'), 'warn')
                else:
                    self._set_field(res[0])

            def pick(lang: str) -> None:
                engine.prefs.set('out_lang', lang)
                engine.translate(text, got, lang)
            self._popup(self._tools[4], list(OUT_LANGS), pick, current=engine.prefs.get('out_lang'), width=180)

        def _server_pressed(self) -> None:
            info = host_info()
            if info is None or not info.address:
                say(tr('You are not on a server.'))
                return
            addr = '%s:%s' % (info.address, info.port)
            items = [('copy', tr('Copy %s') % addr), ('send', tr('Send the address to the chat')),
                     ('ping', tr('Send my ping to the chat')),
                     ('fav', bui.Lstr(resource='addToFavoritesText').evaluate()), ('rejoin', tr('Reconnect'))]

            def pick(c: str) -> None:
                if c == 'copy':
                    self._copy(addr)
                elif c == 'send':
                    engine.send('%s  %s' % (info.name, addr))
                elif c == 'ping':
                    if engine.ping_ms is None:
                        say(tr('The ping is not known yet.'))
                    else:
                        engine.send('ping: %d ms' % engine.ping_ms)
                elif c == 'fav':
                    self._add_to_favorites(name=info.name, address=info.address, port_num=info.port)
                else:
                    self.close()
                    join_server(str(info.address), int(info.port))
            self._popup(self._tools[5], items, pick, width=300)

        # ---------------------------------------------------------- the '...' menu
        def _menu_pressed(self) -> None:
            muted = engine.muted_by_player()
            items = [('mutechat', bui.Lstr(resource='chatUnMuteText' if muted else 'chatMuteText').evaluate())]
            if not engine.linked():
                items.append(('link', tr('Link your BSM account')))
            else:
                items.append(('notifs', tr('Notifications') + (' (%d)' % engine.notif_unread
                                                               if engine.notif_unread else '')))
            if engine.prefs.get('muted'):
                items.append(('unmute_all', tr('Unmute players (%d)') % len(engine.prefs.get('muted'))))
            items += [('log', tr('Chat log')), ('people', tr('Players you met')),
                      ('settings', tr('Chat settings...'))]
            self._popup(self._menu_button, items, self._menu_pick, width=260)

        def _menu_pick(self, choice: str) -> None:
            if not self._root_widget:
                return
            if choice == 'mutechat':
                cfg = bui.app.config
                cfg['Chat Muted'] = not engine.muted_by_player()
                cfg['BSM Chat Muted'] = False
                cfg.apply_and_commit()
                self._peer = None
                self._show_tab('room')
            elif choice == 'link':
                open_link_window(engine.ctx, self._menu_button)
            elif choice == 'notifs':
                self._panel = NotificationsPanel(engine)
            elif choice == 'unmute_all':
                engine.prefs.set('muted', [])
                self._redraw()
            else:
                self._settings('' if choice == 'settings' else choice)

        def _settings(self, page: str) -> None:
            if engine.open_settings is not None:
                self.close()
                engine.open_settings(page)

    return BsmChatWindow


STRINGS.update({
    'Join': ('Зайти', 'Katıl', 'ادخل', 'Entrar'),
    'Write': ('Написать', 'Yaz', 'اكتب', 'Escribir'),
    'Today': ('Сегодня', 'Bugün', 'اليوم', 'Hoy'),
    'In this room': ('В этой комнате', 'Bu odada', 'في هذه الغرفة', 'En esta sala'),
    'Conversations': ('Переписки', 'Sohbetler', 'المحادثات', 'Conversaciones'),
    'Tap to write': ('Нажмите, чтобы написать', 'Yazmak için dokunun', 'اضغط للكتابة', 'Toca para escribir'),
    'Try again': ('Повторить', 'Tekrar dene', 'حاول مجددًا', 'Reintentar'),
    'No connection to the BSM site.': ('Нет связи с сайтом BSM.', 'BSM sitesine bağlanılamadı.', 'لا اتصال بموقع BSM.',
                                       'Sin conexión con el sitio BSM.'),
    'Playing on %s': ('Играет: %s', 'Oynuyor: %s', 'يلعب في %s', 'Juega en %s'),
    'Playing now': ('Играют сейчас', 'Şu an oynuyor', 'يلعبون الآن', 'Jugando ahora'),
    'Not playing': ('Не играют', 'Oynamıyor', 'لا يلعبون', 'No están jugando'),
    'Last seen: %s': ('Был(а): %s', 'Son görülme: %s', 'آخر ظهور: %s', 'Última vez: %s'),
    '%d new': ('Новых: %d', '%d yeni', '%d جديد', '%d nuevas'),
    'Nothing new': ('Нового нет', 'Yeni bir şey yok', 'لا جديد', 'Nada nuevo'),
    'Messages from bs.bsm.best': ('Сообщения с bs.bsm.best', 'bs.bsm.best mesajları', 'رسائل bs.bsm.best',
                                  'Mensajes de bs.bsm.best'),
    'No messages yet. Write to a friend in the Friends tab.': (
        'Сообщений пока нет. Напишите другу во вкладке «Друзья».', 'Henüz mesaj yok. Arkadaşlar sekmesinden yazın.',
        'لا رسائل بعد. اكتب لصديق من لسان الأصدقاء.', 'Aún no hay mensajes. Escribe a un amigo en Amigos.'),
    'The site does not see the servers right now, so it is not known who plays.': (
        'Сайт сейчас не видит серверы, поэтому неизвестно, кто играет.', 'Site şu an sunucuları görmüyor; kimin oynadığı bilinmiyor.',
        'الموقع لا يرى السيرفرات الآن، لذا لا يُعرف من يلعب.', 'El sitio no ve los servidores ahora; no se sabe quién juega.'),
    'None of your friends is playing right now. The people you wrote with are below.': (
        'Сейчас никто из друзей не играет. Ниже те, с кем вы переписывались.',
        'Şu anda hiçbir arkadaşın oynamıyor. Aşağıda yazıştığınız kişiler var.',
        'لا أحد من أصدقائك يلعب الآن. بالأسفل من راسلتهم.',
        'Ninguno de tus amigos está jugando ahora. Abajo, con quienes hablaste.'),
    'None of your friends is playing right now.': (
        'Сейчас никто из друзей не играет.',
        'Şu anda hiçbir arkadaşın oynamıyor.',
        'لا أحد من أصدقائك يلعب الآن.',
        'Ninguno de tus amigos está jugando ahora.'),
    'Room': ('Комната', 'Oda', 'الغرفة', 'Sala'),
    'Private': ('Личные', 'Özel', 'خاص', 'Privado'),
    '%s is not in this room now.': ('%s сейчас не в этой комнате.', '%s şu an bu odada değil.', '%s ليس في هذه الغرفة الآن.',
                                    '%s no está en esta sala ahora.'),
    'Your BSM link has run out.': ('Срок привязки BSM закончился.', 'BSM bağlantınızın süresi doldu.',
                                   'انتهت مدة ربط BSM.', 'Tu vínculo BSM ha caducado.'),
    'Your bs.bsm.best messages and friends show here.': (
        'Здесь будут ваши сообщения и друзья с bs.bsm.best.', 'bs.bsm.best mesajlarınız ve arkadaşlarınız burada görünür.',
        'تظهر هنا رسائلك وأصدقاؤك من bs.bsm.best.', 'Aquí se ven tus mensajes y amigos de bs.bsm.best.'),
    'Link my BSM account (one tap)': ('Привязать аккаунт BSM (одно нажатие)', 'BSM hesabımı bağla (tek dokunuş)',
                                      'ربط حساب BSM (بضغطة واحدة)', 'Vincular mi cuenta BSM (un toque)'),
    'Site': ('Сайт', 'Site', 'الموقع', 'Sitio'),
    'Friends': ('Друзья', 'Arkadaşlar', 'الأصدقاء', 'Amigos'),
    'Server': ('Сервер', 'Sunucu', 'السيرفر', 'Servidor'),
    'No messages yet. Say hi!': ('Сообщений пока нет. Поздоровайтесь!', 'Henüz mesaj yok. Selam ver!',
                                 'لا رسائل بعد. قل مرحبًا!', 'Aún no hay mensajes. ¡Saluda!'),
    'Private messages inside a room work on BSM servers.': (
        'Личные сообщения в комнате работают на серверах BSM.', 'Oda içi özel mesajlar BSM sunucularında çalışır.',
        'الرسائل الخاصة داخل الغرفة تعمل على سيرفرات BSM.',
        'Los mensajes privados en la sala funcionan en servidores BSM.'),
    'not playing now': ('сейчас не играет', 'şu an oynamıyor', 'لا يلعب الآن', 'no está jugando'),
    'Join %s': ('Зайти: %s', 'Katıl: %s', 'انضم: %s', 'Entrar: %s'),
    'Write a message': ('Написать сообщение', 'Mesaj yaz', 'اكتب رسالة', 'Escribir un mensaje'),
    'Put into my line': ('Вставить в мою строку', 'Satırıma ekle', 'ضعها في سطري', 'Poner en mi línea'),
    'Pick a message with the arrows, then copy it here.': (
        'Выберите сообщение стрелками, потом скопируйте его здесь.', 'Oklarla bir mesaj seçin, sonra burada kopyalayın.',
        'اختر رسالة بالأسهم ثم انسخها هنا.', 'Elige un mensaje con las flechas y luego cópialo aquí.'),
    'Unmute %s': ('Показывать %s', '%s sesini aç', 'إلغاء كتم %s', 'Quitar silencio a %s'),
    'Pick a conversation first.': ('Сначала выберите переписку.', 'Önce bir konuşma seçin.',
                                   'اختر محادثة أولًا.', 'Elige primero una conversación.'),
    'This phrase is about a player: tap a name at the top.': (
        'Эта фраза для игрока: нажмите на ник вверху.', 'Bu söz bir oyuncu için: üstteki bir isme dokunun.',
        'هذه العبارة عن لاعب: اضغط اسمًا في الأعلى.', 'Esta frase es para un jugador: toca un nombre arriba.'),
    'Write your line first, then translate it here.': (
        'Сначала напишите строку, потом переведите её здесь.', 'Önce satırınızı yazın, sonra burada çevirin.',
        'اكتب سطرك أولًا ثم ترجمه هنا.', 'Escribe primero tu línea y luego tradúcela aquí.'),
    'You are not on a server.': ('Вы не на сервере.', 'Bir sunucuda değilsiniz.', 'لست على سيرفر.',
                                 'No estás en un servidor.'),
    'Copy %s': ('Скопировать %s', 'Kopyala: %s', 'نسخ %s', 'Copiar %s'),
    'Send the address to the chat': ('Отправить адрес в чат', 'Adresi sohbete gönder',
                                     'إرسال العنوان إلى الدردشة', 'Enviar la dirección al chat'),
    'Send my ping to the chat': ('Отправить мой пинг в чат', 'Pingimi sohbete gönder',
                                 'إرسال البنغ إلى الدردشة', 'Enviar mi ping al chat'),
    'The ping is not known yet.': ('Пинг пока не измерен.', 'Ping henüz bilinmiyor.', 'البنغ غير معروف بعد.',
                                   'El ping aún no se conoce.'),
    'Reconnect': ('Переподключиться', 'Yeniden bağlan', 'إعادة الاتصال', 'Reconectar'),
    'Chat log': ('Журнал чата', 'Sohbet kaydı', 'سجل الدردشة', 'Registro del chat'),
})


# ==================================================================================================
# plugins/chat/engine.py: BSM Chat engine: watches the chat, keeps times / log / people, private messages, site messages and
# ==================================================================================================
CHAT_ID = 'bsm_chat'
CHAT_VERSION = '1.2.0'
MESSAGES_API_PATH = '/api/plugin/messages/'        # live: GET threads; ?with=<id>; POST {with, text}
FRIENDS_API_PATH = '/api/plugin/friends-live/?all=1'     # live: friends and where they play
NOTIF_API_PATH = '/api/plugin/notifications/'      # live: GET list; POST {ids} = mark read
TRANSLATE_API_PATH = '/api/plugin/translate/'      # new (SITE_API.md section 6): POST {text, to}
SITE_POLL = 90.0
ALERT_REMINDERS_PATH = '/api/plugin/reminders/'
ALERT_DAILY_PATH = '/api/plugin/daily/'


class ChatEngine:
    def __init__(self, ctx: BsmContext):
        self.ctx = ctx
        self.prefs = ChatPrefs(os.path.join(ctx.dir, 'prefs.json'))
        self.phrases = Phrases(os.path.join(ctx.dir, 'phrases.json'))
        self.log = ChatLog(os.path.join(ctx.dir, 'log'))
        self.people = People(os.path.join(ctx.dir, 'people.json'))
        self.timeline = Timeline()
        self.translations: dict = {}        # chat line -> translated text (this run)
        self._tr_cache: dict = {}
        self._tr_site_missing = False
        self.pm_store = PrivateChats(os.path.join(ctx.dir, 'private.json'))
        self.pms = self.pm_store.chats      # peer -> [{'t', 'out', 'text'}] (private messages inside the game)
        self.pm_new: dict = {}              # peer -> unread count
        self._pm_pending: list = []         # what I sent and the server has not shown yet: [(peer, text, time)]
        self._pm_last: tuple | None = None  # (sender, time, its row or None): a long message goes on in more lines
        self.pm_moved: dict = {}            # peer -> the name its conversation has now
        self.site_threads: list | None = None
        self.site_unread = 0
        self.friends_down = False           # the site does not see the game servers right now
        self.site_down = False              # the last look at the site failed (no connection)
        self.link_lost = False              # the site no longer takes the saved link (it lives 90 days)
        self.notifs: list | None = None
        self.notif_unread = 0
        self._notif_seen: set | None = None
        self.revision = 0
        self.friends: list | None = None
        self.ping_ms: int | None = None
        self._ping_busy = False
        self._ping_addr: tuple | None = None
        self.orig_window: Any = None
        self._timer: Any = None
        self._site_timer: Any = None
        self._people_t = 0.0
        self.alerts = Alerts(os.path.join(ctx.dir, 'alerts.json'))
        self._alert_timer: Any = None
        self._alert_asked: dict = {}        # kind -> when the site was asked
        self.open_settings: Callable[[str], Any] | None = None     # set by the plugin class

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        if self.ctx.passive:
            return
        self.install_window()
        on_link_change(CHAT_ID, self._link_changed)
        self._timer = bui.AppTimer(0.5, self._tick, repeat=True)
        self._site_timer = bui.AppTimer(SITE_POLL, self.poll_site, repeat=True)
        babase.apptimer(12.0, self.poll_site)
        self._alert_timer = bui.AppTimer(10.0, self._alerts_tick, repeat=True)
        babase.apptimer(30.0, lambda: self.log.prune(int(self.prefs.get('log_days'))))
        self.apply_screen_mode()

    def install_window(self) -> None:
        import bauiv1lib.party as party
        if self.orig_window is None:
            self.orig_window = party.PartyWindow
        party.PartyWindow = make_window_class(self.orig_window, self)

    def open_window(self) -> Any:
        """The chat window, if it is open."""
        try:
            ref = bui.app.classic.party_window
            return ref() if ref is not None else None
        except Exception:
            return None

    # ------------------------------------------------------------------ chat watcher
    def _tick(self) -> None:
        try:
            msgs = list(bs.get_chat_messages())
        except Exception:
            return
        new = self.timeline.update(msgs)
        if new:
            self._on_new(new)
        now = time.time()
        if now - self._people_t > 10.0:
            self._people_t = now
            self._people_tick()
        self.apply_screen_mode()

    def _server_name(self) -> str:
        info = host_info()
        return str(info.name or info.address) if info is not None else tr('this device')

    def _on_new(self, lines: list) -> None:
        mode = self.prefs.get('screen')
        win_open = self.open_window() is not None
        shown = 0
        for msg in lines:
            if self.is_hidden(msg):
                continue
            self._pm_record(msg)
            if self.prefs.get('log'):
                self.log.add(msg, self._server_name())
            if mode == 'top' and not win_open and shown < 4 and not self.is_muted_line(msg):
                with babase.ContextRef.empty():
                    bs.broadcastmessage(msg[:220], color=(0.45, 0.86, 1.0), top=True)
                shown += 1

    def is_hidden(self, msg: str) -> bool:
        return (is_plugin_line(msg) and on_bsm_server()) or '/plugin auto ' in msg     # (the one-time link word)

    def is_muted_line(self, msg: str) -> bool:
        snd = line_sender(msg, engine_pm_icon())
        return bool(snd) and any(same_name(snd, m) or same_name(m, snd) for m in self.prefs.get('muted'))

    # ------------------------------------------------------------------ the game's on-screen chat
    def apply_screen_mode(self) -> None:
        """'game' = stock (untouched). 'top' / 'off' = the game's own bottom lines are muted ('top' draws them
        at the top right instead). The game's setting is changed only by us and put back only if we set it."""
        try:
            cfg = bui.app.config
            want = self.prefs.get('screen') in ('top', 'off') and not self.ctx.passive
            muted = bool(cfg.resolve('Chat Muted'))
            ours = bool(cfg.get('BSM Chat Muted', False))
            if want and not muted:
                cfg['Chat Muted'] = True
                cfg['BSM Chat Muted'] = True
                cfg.apply_and_commit()
            elif not want and muted and ours:
                cfg['Chat Muted'] = False
                cfg['BSM Chat Muted'] = False
                cfg.apply_and_commit()
        except Exception:
            pass

    def muted_by_player(self) -> bool:
        """The game's 'Mute chat' was chosen by the player (not set by BSM Chat for 'top' / 'off')."""
        cfg = bui.app.config
        return bool(cfg.resolve('Chat Muted')) and not bool(cfg.get('BSM Chat Muted', False))

    # ------------------------------------------------------------------ people
    def _people_tick(self) -> None:
        info = host_info()
        if info is None:
            return
        try:
            roster = bs.get_game_roster() or []
        except Exception:
            return
        players = []
        for ent in roster:
            if ent.get('client_id') == -1:
                continue
            acc = strip_icons(str(ent.get('display_string') or ''))
            names = [strip_icons(str(p.get('name_full') or p.get('name') or '')) for p in ent.get('players') or []]
            players.append((names[0] if names else acc, acc))
        self.people.update(players, str(info.name or info.address or ''))

    def roster_names(self) -> list:
        """[(name, client id)] of everyone in this room except the host."""
        out = []
        try:
            for ent in bs.get_game_roster() or []:
                cid = ent.get('client_id')
                if cid in (None, -1):
                    continue
                names = {strip_icons(str(ent.get('display_string') or ''))}
                for p in ent.get('players') or []:
                    names |= {strip_icons(str(p.get('name_full') or '')), strip_icons(str(p.get('name') or ''))}
                for n in names:
                    if n:
                        out.append((n, cid))
        except Exception:
            pass
        return out

    def client_id_of(self, name: str) -> int | None:
        person = find_person(name, self.room_people())
        return person['cid'] if person is not None else None

    def room_people(self) -> list:
        """[{'cid', 'shown', 'names'}] of everyone in this room except the host: account and player names."""
        out = []
        try:
            for ent in bs.get_game_roster() or []:
                cid, players = ent.get('client_id'), ent.get('players') or []
                if cid in (None, -1):
                    continue
                account = strip_icons(str(ent.get('display_string') or ''))
                full = [strip_icons(str(p.get('name_full') or p.get('name') or '')) for p in players]
                names = {account, *full, *(strip_icons(str(p.get('name') or '')) for p in players)} - {''}
                out.append({'cid': cid, 'shown': full[0] if len(full) == 1 and full[0] else account, 'names': names})
        except Exception:
            pass
        return out

    def peer_key(self, name: str) -> str:
        """The conversation a name belongs to. The server signs private messages with the account name (cut when it is
        long), the player list shows the player's name: one person, so one conversation."""
        name = strip_icons(name)
        person = find_person(name, self.room_people())
        if person is None:
            near = [k for k in self.pms if same_name(name, k)]
            return near[0] if len(near) == 1 else name
        mine = [k for k in self.pms if k in person['names'] or any(same_name(k, n) for n in person['names'])]
        whole = [k for k in mine if k in person['names']]
        key = person['shown'] if person['shown'] in whole or not whole else whole[0]
        for old in mine:
            if old != key:              # kept apart before: put together
                self.pms[key] = sorted(self.pms.get(key, []) + self.pms.pop(old), key=lambda m: m['t'])
                self.pm_new[key] = self.pm_new.get(key, 0) + self.pm_new.pop(old, 0)
                self.pm_moved[old] = key
        return key

    # ------------------------------------------------------------------ sending
    def send(self, text: str, pm_to: str | None = None) -> bool:
        text = str(text).rstrip()
        if not text.strip():
            return False
        if pm_to:
            cid = self.client_id_of(pm_to)
            if cid is None or not on_bsm_server():
                say(tr('%s is not in this room. Private messages work on BSM servers, inside one room.') % pm_to,
                    'warn')
                return False
            self._pm_pending.append((self.peer_key(pm_to), text.strip(), time.time()))
            ok = send_chat('/pm %d %s' % (cid, text))
        else:
            ok = send_chat(text)
        if not ok:
            say(tr('Join a server or start a game to chat.'), 'warn')
        return ok

    def _pm_record(self, msg: str) -> None:
        got = pm_parse(msg, engine_pm_icon())
        if got is None:
            return
        (sender, text), now = got, time.time()
        body = split_line(msg)[1]
        last, self._pm_last = self._pm_last, None
        if last is not None and last[0] == sender and now - last[1] < 3.0 and body and not body.startswith(' '):
            self._pm_last = (sender, now, last[2])      # the rest of a long message (only its first line is indented)
            if last[2] is None:
                return
            last[2]['text'] = (last[2]['text'] + ' ' + text)[:400]
        else:
            self._pm_pending = pend = [p for p in self._pm_pending if now - p[2] < 20.0]
            key = self.peer_key(sender)
            mine = any(same_name(sender, n) for n in self.my_names())
            sent = next((p for p in pend if p[1] == text and p[0] != key), None) or (pend[0] if mine and pend else None)
            if sent is not None:
                pend.remove(sent)
                self.pms.setdefault(sent[0], []).append({'t': now, 'out': True, 'text': sent[1]})
            elif not mine:
                row = {'t': now, 'out': False, 'text': text}
                self.pms.setdefault(key, []).append(row)
                self.pm_new[key] = self.pm_new.get(key, 0) + 1
                self._pm_last = (sender, now, row)
            if sent is not None or mine:
                self._pm_last = (sender, now, None)
        self.pm_store.save(bool(self.prefs.get('log')))
        self.revision += 1

    @property
    def pm_unread(self) -> int:
        return sum(self.pm_new.values())

    def unread_total(self) -> int:
        return int(self.pm_unread) + int(self.site_unread) + int(self.notif_unread)

    # ------------------------------------------------------------------ site: messages + notifications
    def linked(self) -> bool:
        return bool(self.ctx.link_token())

    def _ask_site(self, path: str, done: Callable[[Any], Any], body: dict | None = None) -> None:
        """A request with the player's link. When the site says the link is no longer valid, it is dropped, so the
        chat offers to link again instead of loading for ever."""
        key, token = account_key(), self.ctx.link_token()

        def got(res: Any) -> None:
            if isinstance(res, NetError) and res.status == 401 and token and self.ctx.links.token_for(key) == token:
                self.ctx.links.set_token(key, None)
                self.link_lost = True
                self.site_threads = self.friends = self.notifs = None
                self.alerts.forget()
                self.site_unread = self.notif_unread = 0
                self.revision += 1
            done(res)
        self.ctx.site_json(path, got, body=body, auth=True)

    @property
    def linking(self) -> bool:
        return link_busy()

    def _link_changed(self) -> None:
        self.revision += 1
        self.alerts.forget()
        self._alert_asked.clear()
        if self.linked() and not link_busy():
            self.link_lost = False
            self.poll_site()
            self.poll_friends()

    def poll_site(self) -> None:
        if self.ctx.passive or not self.linked():
            return
        self._ask_site(NOTIF_API_PATH, self._notifs_got)
        self._ask_site(MESSAGES_API_PATH, self._threads_got)

    def _threads_got(self, data: Any) -> None:
        down = isinstance(data, NetError)
        if down != self.site_down:
            self.site_down = down
            self.revision += 1
        if not isinstance(data, dict) or data.get('ok') is False:
            return
        before = self.site_unread
        was = self.site_threads
        self.site_threads = [t for t in items_of(data, 'threads', 'conversations', 'items') if thread_is_person(t)]
        self.site_unread = sum(int(first(t, 'unread', 'unread_count', default=0) or 0) for t in self.site_threads)
        if self.site_unread > before and self.prefs.get('notices'):
            say(tr('New message on bs.bsm.best. Open the chat > Site.') if self.prefs.get('tabs') else
                tr('New message on bs.bsm.best.'))
        if self.site_threads != was:
            self.revision += 1

    def _notifs_got(self, data: Any) -> None:
        if not isinstance(data, dict) or data.get('ok') is False:
            return
        items = items_of(data, 'items', 'notifications')
        self.notifs = items
        self.notif_unread = sum(1 for n in items if not is_read(n) and str(n.get('kind') or '') in NOTIF_IMPORTANT)
        ids = {n.get('id') for n in items}
        if self._notif_seen is None:
            self._notif_seen = ids          # first look after start: remember, do not flood
        else:
            for n in items:
                if n.get('id') not in self._notif_seen and not is_read(n):
                    self._notif_seen.add(n.get('id'))
                    if self.prefs.get('notices') and str(n.get('kind') or '') in NOTIF_IMPORTANT:
                        say(self.notif_text(n))
                    break
        self.revision += 1

    @staticmethod
    def notif_text(n: dict) -> str:
        tpl, who, ready = notif_parts(n)
        return ready if tpl is None else tr(tpl) % who

    def mark_read(self, ids: list) -> None:
        ids = [i for i in ids if i is not None]
        if not ids or not self.linked():
            return
        for n in self.notifs or []:
            if n.get('id') in ids:
                n['read'] = True
        self.notif_unread = sum(1 for n in self.notifs or [] if not is_read(n)
                                and str(n.get('kind') or '') in NOTIF_IMPORTANT)
        self.revision += 1
        self._ask_site(NOTIF_API_PATH, lambda _d: None, body={'ids': ids})

    def load_thread(self, tid: Any, done: Callable[[Any], Any]) -> None:
        import urllib.parse
        self._ask_site(MESSAGES_API_PATH + '?with=' + urllib.parse.quote(str(tid)), done)

    def send_site(self, tid: Any, text: str, done: Callable[[Any], Any]) -> None:
        def got(res: Any) -> None:
            if not (isinstance(res, dict) and res.get('ok') is not False):
                why = res.reason if isinstance(res, NetError) else ''
                say(tr('Too many messages. Wait a minute.') if why == 'rate_limited' or
                    (isinstance(res, NetError) and res.code == 'http_429') else tr('The message was not sent.'),
                    'error')
            done(res)
        self._ask_site(MESSAGES_API_PATH, got, body={'with': tid, 'text': str(text)[:500]})

    # ------------------------------------------------------------------ translation
    def target_lang(self) -> str:
        try:
            game_lang = babase.app.lang.language
        except Exception:
            game_lang = 'English'
        return target_language(str(self.prefs.get('tr_lang')), game_lang)

    def translate(self, text: str, done: Callable[[Any], Any], lang: str | None = None) -> None:
        """done((translation, source language) | None). BSM site first; Google only if the site has no
        translation service yet and the player allows it. On tap only, one line at a time."""
        lang = lang or self.target_lang()
        key = (lang, text)
        if key in self._tr_cache:
            done(self._tr_cache[key])
            return

        def finish(res: Any) -> None:
            if res is not None:
                self._tr_cache[key] = res
            done(res)

        def google() -> None:
            if not self.prefs.get('google'):
                finish(None)
                return
            ctx = self.ctx.ssl_context()
            run_bg(lambda: translate_fallback(text, lang, context=ctx),
                   lambda r: finish(r if isinstance(r, tuple) else None))

        if self._tr_site_missing:
            google()
            return

        def got(res: Any) -> None:
            if isinstance(res, dict) and res.get('ok') and res.get('text'):
                finish((str(res['text']), str(res.get('from') or '')))
            elif isinstance(res, NetError) and res.code in ('http_404', 'http_405', 'json'):
                self._tr_site_missing = True
                google()
            elif isinstance(res, NetError) and res.code == 'network':
                finish(None)
            else:
                google()
        self.ctx.site_json(TRANSLATE_API_PATH, got, body={'text': text[:500], 'to': lang},
                           auth=bool(self.ctx.link_token()))

    def translate_line(self, msg: str, done: Callable[[], Any]) -> None:
        _snd, body = split_line(msg)

        def got(res: Any) -> None:
            if res is None:
                say(tr('Translation is not available right now.'), 'warn')
            else:
                self.translations[msg] = res[0]
            self.revision += 1
            done()
        self.translate(said(body), got)

    # ------------------------------------------------------------------ alerts in the main menu and lobby
    def alert_kinds(self) -> list:
        """The ticked kinds, without what BSM Servers or BSM Shop already says on this device."""
        kinds = [k for k in ALERT_KINDS if self.prefs.get('al_' + k)]
        others = registry().get('plugins', {})
        if 'bsm_servers' in others:
            servers = read_json(os.path.join(os.path.dirname(self.ctx.dir), 'servers', 'prefs.json'), {})
            if not isinstance(servers, dict) or servers.get('reminders', True):
                kinds = [k for k in kinds if k != 'rcf']
        if 'bsm_shop' in others:
            kinds = [k for k in kinds if k != 'daily']
        return kinds

    def _alerts_tick(self) -> None:
        if self.ctx.passive or not calm_moment():
            return
        kinds = self.alert_kinds()
        if not self.linked():
            kinds = [k for k in kinds if k == 'place']          # the room list is public, the rest needs the link
        now = babase.apptime()
        for kind, wait in (('friend', 60.0), ('place', 60.0), ('rcf', 900.0), ('daily', 900.0)):
            if kind in kinds and now - self._alert_asked.get(kind, -1e9) >= wait:
                self._alert_asked[kind] = now
                self._alert_ask(kind)
        line = self.alerts.take(kinds)
        if line is not None:
            say(tr(line[0]) % line[1])

    def _alert_ask(self, kind: str) -> None:
        al = self.alerts

        def rooms(res: Any) -> None:
            saved = bui.app.config.get('Saved Servers')         # Gather > Manual > Favorites, the game's own list
            rows = [r for r in saved.values() if isinstance(r, dict)] if isinstance(saved, dict) else []
            if isinstance(res, dict):
                al.see_rooms(alert_rooms(res), ['%s:%s' % (r.get('addr'), r.get('port')) for r in rows])

        def matches(res: Any) -> None:
            if isinstance(res, dict):
                al.matches = alert_matches(res)

        def daily(res: Any) -> None:
            if isinstance(res, dict) and res.get('ok') is not False:
                al.daily = not res.get('claimed_today', True)
        if kind == 'friend':
            self.poll_friends()
        elif kind == 'place':
            self.ctx.site_json(SERVERS_API_PATH, rooms)
        elif kind == 'rcf':
            self._ask_site(ALERT_REMINDERS_PATH, matches)
        else:
            self._ask_site(ALERT_DAILY_PATH, daily)

    # ------------------------------------------------------------------ friends, ping, my names
    def poll_friends(self) -> None:
        if self.ctx.passive or not self.linked():
            return

        def got(data: Any) -> None:
            if not isinstance(data, dict) or data.get('ok') is False:
                return
            new, down = parse_friends(data), data.get('source_online') is False
            if not new and down and self.friends:
                new = self.friends          # the site cannot see the servers right now: keep who we know
                new = [dict(f, server='', host='', port=0) for f in new]
            if new != self.friends or down != self.friends_down:
                self.friends, self.friends_down = new, down
                self.revision += 1
            if not down:
                self.alerts.see_friends(new)
        self._ask_site(FRIENDS_API_PATH, got)

    def thread_of(self, friend: dict) -> Any:
        """The conversation id of a friend: from the friends list, else an open conversation with that name."""
        if friend.get('id') is not None:
            return friend['id']
        want = friend['name'].strip().lower()
        for t in self.site_threads or []:
            if str(first(t, 'name', 'with_name', 'title', default='')).strip().lower() == want:
                return first(t, 'id', 'with', 'user_id')
        return None

    def ping(self) -> None:
        """The game's own simple ping (one byte there, one back), off the main thread."""
        info = host_info()
        if info is None or not info.address:
            self.ping_ms = None
            return
        addr = (str(info.address), int(info.port))
        if addr != self._ping_addr:
            self._ping_addr, self.ping_ms = addr, None
        if self._ping_busy:
            return
        self._ping_busy = True

        def work() -> Any:
            import socket
            with socket.socket(socket.AF_INET6 if ':' in addr[0] else socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(1.5)
                sock.connect(addr)
                start = time.perf_counter()
                sock.send(b'\x0b')
                return int((time.perf_counter() - start) * 1000) if sock.recv(10) == b'\x0c' else None

        def done(res: Any) -> None:
            self._ping_busy = False
            if isinstance(res, int) and addr == self._ping_addr:
                self.ping_ms = res
        run_bg(work, done)

    def my_names(self) -> set:
        """My account name and my players' names in this room."""
        tag = strip_icons(str(account_tag() or ''))
        out = {tag}
        try:
            for ent in bs.get_game_roster() or []:
                if tag and strip_icons(str(ent.get('display_string') or '')) == tag:
                    out |= {strip_icons(str(p.get('name_full') or p.get('name') or ''))
                            for p in ent.get('players') or []}
        except Exception:
            pass
        return out - {''}

    # ------------------------------------------------------------------ muting
    def mute(self, name: str, on: bool = True) -> None:
        name = strip_icons(name)
        muted = [m for m in self.prefs.get('muted') if m != name]
        if on:
            muted.append(name)
        self.prefs.set('muted', muted)
        self.revision += 1


STRINGS.update({
    '%s starts in %d min.': ('%s: начало через %d мин.', '%s %d dakika sonra başlıyor.', '%s يبدأ بعد %d دقيقة.',
                             '%s empieza en %d min.'),
    '%s is playing on %s.': ('%s играет на %s.', '%s şu sunucuda oynuyor: %s.', '%s يلعب على %s.', '%s está jugando en %s.'),
    'A place is free on %s.': ('Есть свободное место: %s.', 'Boş yer var: %s.', 'يوجد مكان شاغر في %s.',
                               'Hay un sitio libre en %s.'),
    'Your daily BSM reward is ready.': ('Ежедневная награда BSM готова.', 'Günlük BSM ödülün hazır.',
                                        'مكافأة BSM اليومية جاهزة.', 'Tu recompensa diaria de BSM está lista.'),
    'this device': ('это устройство', 'bu cihaz', 'هذا الجهاز', 'este dispositivo'),
    '%s is not in this room. Private messages work on BSM servers, inside one room.': (
        '%s нет в этой комнате. Личные сообщения работают на серверах BSM внутри одной комнаты.',
        '%s bu odada değil. Özel mesajlar BSM sunucularında, aynı odada çalışır.',
        '%s ليس في هذه الغرفة. الرسائل الخاصة تعمل على سيرفرات BSM داخل غرفة واحدة.',
        '%s no está en esta sala. Los mensajes privados funcionan en servidores BSM, dentro de una sala.'),
    'Join a server or start a game to chat.': ('Зайдите на сервер или начните игру, чтобы писать в чат.',
                                              'Sohbet için bir sunucuya girin veya oyun başlatın.',
                                              'ادخل سيرفرًا أو ابدأ لعبة للدردشة.',
                                              'Entra en un servidor o empieza una partida para chatear.'),
    'New message on bs.bsm.best.': ('Новое сообщение на bs.bsm.best.', 'bs.bsm.best\'te yeni mesaj.',
                                    'رسالة جديدة على bs.bsm.best.', 'Mensaje nuevo en bs.bsm.best.'),
    'New message on bs.bsm.best. Open the chat > Site.': (
        'Новое сообщение на bs.bsm.best. Откройте чат > Сайт.',
        'bs.bsm.best\'te yeni mesaj. Sohbet > Site\'yi açın.',
        'رسالة جديدة على bs.bsm.best. افتح الدردشة > الموقع.',
        'Nuevo mensaje en bs.bsm.best. Abre el chat > Sitio.'),
    'Too many messages. Wait a minute.': ('Слишком много сообщений. Подождите минуту.',
                                          'Çok fazla mesaj. Bir dakika bekleyin.',
                                          'رسائل كثيرة. انتظر دقيقة.', 'Demasiados mensajes. Espera un minuto.'),
    'The message was not sent.': ('Сообщение не отправлено.', 'Mesaj gönderilmedi.', 'لم تُرسل الرسالة.',
                                  'El mensaje no se envió.'),
    'Translation is not available right now.': ('Перевод сейчас недоступен.', 'Çeviri şu anda kullanılamıyor.',
                                                'الترجمة غير متاحة الآن.', 'La traducción no está disponible ahora.'),
    '%s followed you': ('%s подписался на вас', '%s sizi takip etti', '%s تابعك', '%s te sigue'),
    '%s added you as a friend': ('%s добавил вас в друзья', '%s sizi arkadaş ekledi', '%s أضافك صديقًا',
                                 '%s te agregó como amigo'),
    '%s sent you a friend request': ('%s хочет добавить вас в друзья', '%s size arkadaşlık isteği gönderdi',
                                     '%s أرسل لك طلب صداقة', '%s te envió una solicitud de amistad'),
    'New message from %s': ('Новое сообщение от %s', '%s kişisinden yeni mesaj', 'رسالة جديدة من %s',
                            'Nuevo mensaje de %s'),
    'Club offer from %s': ('Предложение клуба %s', '%s kulübünden teklif', 'عرض من نادي %s', 'Oferta del club %s'),
    'Club invite from %s': ('Приглашение в клуб %s', '%s kulübünden davet', 'دعوة من نادي %s',
                            'Invitación del club %s'),
    '%s mentioned you': ('%s упомянул вас', '%s sizden bahsetti', '%s أشار إليك', '%s te mencionó'),
    '%s liked your post': ('%s понравился ваш пост', '%s gönderinizi beğendi', 'أعجب %s بمنشورك',
                           'A %s le gustó tu publicación'),
    '%s commented': ('%s оставил комментарий', '%s yorum yaptı', 'علّق %s', '%s comentó'),
})


# ==================================================================================================
# plugins/chat/ui.py: BSM Chat settings window and its pages (quick phrases, chat log, recent players).
# ==================================================================================================
_CHAT_ENGINE: list = [None]
_PAGE_STATE: dict = {'group': 'Thanks', 'day': '', 'query': '', 'people_query': ''}

TR_LANGS = (('game', 'Game language'), ('en', 'English'), ('ru', 'Русский'), ('tr', 'Türkçe'), ('ar', 'العربية'),
            ('es', 'Español'), ('pt', 'Português'), ('fr', 'Français'), ('de', 'Deutsch'), ('hi', 'हिन्दी'),
            ('fa', 'فارسی'), ('id', 'Indonesia'), ('uz', "O'zbek"))


def chat_engine() -> ChatEngine:
    return _CHAT_ENGINE[0]


class ChatSettingsWindow(BsmWindow):
    TITLE = 'BSM Chat'

    def __init__(self, transition: str | None = 'in_right', origin_widget: bui.Widget | None = None):
        self._shown: Any = None
        super().__init__(transition=transition, origin_widget=origin_widget)
        self._poll_timer = bui.AppTimer(0.5, bui.WeakCallStrict(self._poll), repeat=True)

    def _signature(self) -> tuple:
        eng = chat_engine()
        return eng.ctx.update is not None, eng.ctx.update_installed, bool(eng.ctx.link_token())

    def _poll(self) -> None:
        if self.alive() and self._signature() != self._shown:
            self.refresh()

    def rows(self) -> list:
        eng = chat_engine()
        ctx = eng.ctx
        self._shown = self._signature()
        p = eng.prefs
        rows: list = []
        if ctx.passive:
            rows.append(self.row_passive(tr('its own chat window')))
            return rows + self.rows_about(ctx)
        rows.append(self.row_info(tr('Open the chat with the game\'s chat button. Tap a line or a player for more: '
                                     'reply, translate, copy, private message, mute, vote kick.'),
                                  scale=0.68))
        rows.append(self.row_heading(tr('Chat window')))
        rows.append(self.row_check('tabs', tr('Tabs on top: Room, Private, Site, Friends'), p.get('tabs'),
                                   lambda v: self._set('tabs', bool(v))))
        rows.append(self.row_check('times', tr('Show the time in the chat'), p.get('times'),
                                   lambda v: self._set('times', bool(v))))
        rows.append(self.row_check('tap', tr('A tap on a line translates it'), p.get('tap_first'),
                                   lambda v: self._set('tap_first', bool(v))))
        lang = p.get('tr_lang')
        lang_label = next((tr(lab) if code == 'game' else lab for code, lab in TR_LANGS if code == lang), lang)
        rows.append(self.row_line('trlang', tr('Translate into'), right=lang_label,
                                  buttons=[(tr('Change'), self._pick_lang, 'second')], height=52))
        rows.append(self.row_check('google', tr('Use Google Translate while BSM has no translator'),
                                   p.get('google'), lambda v: self._set('google', bool(v))))
        rows.append(self.row_info(tr('Only the line you choose to translate is sent, nothing else.'), color=COLOR_ROW_DIM,
                                  scale=0.6))
        rows.append(self.row_radio('screen', tr('Chat lines on the game screen'),
                                   [('game', tr('At the bottom (the game\'s own)')), ('top', tr('At the top right')),
                                    ('off', tr('Hidden (only in the chat window)'))],
                                   p.get('screen'), lambda v: self._set('screen', v, apply=True)))
        phrases = eng.phrases.all()
        rows.append(self.row_line('phr', tr('Quick phrases'),
                                  sub=tr('%d phrases on the Phrases button') % sum(len(v) for v in phrases.values()),
                                  buttons=[(tr('Edit'), lambda: self.open_page(PhrasesPage), 'second')]))
        muted = p.get('muted')
        if muted:
            rows.append(self.row_line('muted', tr('Muted players'), sub=', '.join(muted[:6]) +
                                      (' ...' if len(muted) > 6 else ''),
                                      buttons=[(tr('Unmute all'), lambda: self._set('muted', []), 'second')]))
        rows.append(self.row_heading(tr('On this device')))
        rows.append(self.row_check('log', tr('Save the chat on this device'), p.get('log'),
                                   lambda v: self._set('log', bool(v))))
        rows.append(self.row_line('logdays', tr('Keep the chat log'), right=tr('%d days') % p.get('log_days'),
                                  buttons=[(tr('Change'), self._pick_days, 'second'),
                                           (tr('Open'), lambda: self.open_page(ChatLogPage), 'plain')], height=52))
        rows.append(self.row_line('people', tr('Players you met'), sub=tr('names, server, last seen'),
                                  buttons=[(tr('Open'), lambda: self.open_page(PeoplePage), 'plain')]))
        rows.append(self.row_info(tr('The chat log and the player list never leave this device.'),
                                  color=COLOR_ROW_DIM, scale=0.6))
        rows.append(self.row_heading('bs.bsm.best'))
        rows.append(self.row_check('notices', tr('A screen line for new BSM messages and notifications'),
                                   p.get('notices'), lambda v: self._set('notices', bool(v))))
        rows.append(self.row_heading(tr('Alerts in the main menu')))
        for key, text in (('al_friend', 'A friend starts playing on a BSM server'),
                          ('al_rcf', 'Your RCF match starts soon'),
                          ('al_place', 'A place is free in a saved room'),
                          ('al_daily', 'The daily reward is ready')):
            rows.append(self.row_check(key, tr(text), p.get(key), lambda v, k=key: self._set(k, bool(v))))
        rows.append(self.row_info(tr('One short line, at most every 5 minutes, never during a match. Saved rooms are the '
                                     'ones in Gather > Manual > Favorites.'), color=COLOR_ROW_DIM, scale=0.6))
        if not eng.linked():
            rows.append(self.row_info(tr('Link your BSM account below to get your bs.bsm.best messages and '
                                         'notifications in the chat (Site tab).'),
                                      color=COLOR_ROW_WARN, scale=0.65))
        return rows + self.rows_about(ctx)

    def _set(self, key: str, value: Any, apply: bool = False) -> None:
        eng = chat_engine()
        eng.prefs.set(key, value)
        if apply:
            eng.apply_screen_mode()
        bui.apptimer(0.01, bui.WeakCallStrict(self._refresh_if_alive))

    def _pick_lang(self, btn: bui.Widget) -> None:
        popup_menu(btn, [(c, tr(lab) if c == 'game' else lab) for c, lab in TR_LANGS],
                   lambda c: self._set('tr_lang', c), current=chat_engine().prefs.get('tr_lang'), width=220)

    def _pick_days(self, btn: bui.Widget) -> None:
        popup_menu(btn, [(str(d), tr('%d days') % d) for d in LOG_KEEP_CHOICES],
                   lambda d: self._set('log_days', int(d)), current=str(chat_engine().prefs.get('log_days')),
                   width=180)


class PhrasesPage(BsmWindow):
    TITLE = 'Quick phrases'

    def rows(self) -> list:
        eng = chat_engine()
        group = _PAGE_STATE['group'] if _PAGE_STATE['group'] in PHRASE_GROUPS else 'Thanks'
        rows: list = [self.row_info(tr('These lines are on the Phrases button in the chat window. One tap sends '
                                       'the line.'), scale=0.68)]
        rows.append(self.row_tabs('grp', [(g, tr(g)) for g in PHRASE_GROUPS], group, self._group))
        lst = eng.phrases.all().get(group, [])
        for i, text in enumerate(lst):
            rows.append(self.row_line('p%d' % i, text, height=50,
                                      buttons=[(tr('Edit'), lambda b, i=i: self._edit(i, b), 'second'),
                                               ('\u2715', lambda i=i: self._remove(i), 'second')]))
        if not lst:
            rows.append(self.row_info(tr('No phrases here yet.'), color=COLOR_ROW_DIM, scale=0.7))
        rows.append(self.row_button('add', tr('Add a phrase'), self._add, width=300.0,
                                    color=(0.55, 0.73, 0.25)))
        if group == 'Mine':
            rows.append(self.row_info(tr('In a phrase $n = name, $c = number in the room, $a = account. Such a phrase '
                                         'is in the menu of a player.'), color=COLOR_ROW_DIM, scale=0.62))
        else:
            rows.append(self.row_button('reset', tr('Back to the standard phrases'), self._reset, width=300.0,
                                        color=(0.6, 0.53, 0.63)))
        return rows

    def _group(self, g: str) -> None:
        _PAGE_STATE['group'] = g
        self.refresh()

    def _edit(self, i: int, btn: bui.Widget) -> None:
        eng = chat_engine()
        g = _PAGE_STATE['group']
        lst = eng.phrases.all().get(g, [])
        if 0 <= i < len(lst):
            TextPromptWindow(tr('Edit phrase'), '', lambda t: (eng.phrases.edit(g, i, t), self._refresh_if_alive()),
                             initial=lst[i], max_chars=120, origin=btn)

    def _remove(self, i: int) -> None:
        chat_engine().phrases.remove(_PAGE_STATE['group'], i)
        self.refresh()

    def _add(self, btn: bui.Widget) -> None:
        eng = chat_engine()
        g = _PAGE_STATE['group']

        def done(text: str) -> None:
            if not eng.phrases.add(g, text):
                bui.getsound('error').play()
            self._refresh_if_alive()
        TextPromptWindow(tr('Add a phrase'), tr('Up to 12 phrases per button.'), done, max_chars=120, origin=btn)

    def _reset(self, btn: bui.Widget) -> None:
        g = _PAGE_STATE['group']
        ask(tr('Put back the standard phrases of this button?'),
            lambda: (chat_engine().phrases.reset(g), self._refresh_if_alive()), origin=btn, cancel_selected=True)


class ChatLogPage(BsmWindow):
    TITLE = 'Chat log'

    def rows(self) -> list:
        eng = chat_engine()
        days = eng.log.days()
        q = _PAGE_STATE['query']
        day = _PAGE_STATE['day'] if _PAGE_STATE['day'] in days else (days[0] if days else '')
        rows: list = []
        buttons = [(tr('Search'), self._search, 'second')]
        if q:
            buttons.append((tr('Clear search'), self._clear_search, 'plain'))
        if days:
            buttons.insert(0, (tr('Day'), self._pick_day, 'second'))
        rows.append(self.row_line('head', (tr('Search: %s') % q) if q else (day or tr('No chat saved yet.')),
                                  sub=tr('Days saved: %d') % len(days), buttons=buttons))
        lines = eng.log.search_all(q, 200) if q else eng.log.read(day, '', 300) if day else []
        for ln in lines[-300:]:
            rows.append(self.row_info(ln, color=COLOR_ROW_TEXT, scale=0.55, align='left'))
        if (q or day) and not lines:
            rows.append(self.row_info(tr('Nothing found.'), color=COLOR_ROW_DIM, scale=0.7))
        if days:
            rows.append(self.row_button('clear', tr('Delete the chat log'), self._clear, width=300.0,
                                        color=(0.6, 0.53, 0.63)))
        return rows

    def _pick_day(self, btn: bui.Widget) -> None:
        days = chat_engine().log.days()[:40]
        popup_menu(btn, [(d, d) for d in days], self._day, current=_PAGE_STATE['day'], width=200)

    def _day(self, d: str) -> None:
        _PAGE_STATE['day'] = d
        _PAGE_STATE['query'] = ''
        self.refresh()

    def _search(self, btn: bui.Widget) -> None:
        def done(text: str) -> None:
            _PAGE_STATE['query'] = text.strip()
            self._refresh_if_alive()
        TextPromptWindow(tr('Search'), tr('A name or a word, in every saved day.'), done,
                         initial=_PAGE_STATE['query'], max_chars=40, origin=btn)

    def _clear_search(self) -> None:
        _PAGE_STATE['query'] = ''
        self.refresh()

    def _clear(self, btn: bui.Widget) -> None:
        ask(tr('Delete the whole chat log from this device?'),
            lambda: (chat_engine().log.clear(), self._refresh_if_alive()), ok_text=tr('Delete'), origin=btn,
            cancel_selected=True)


class PeoplePage(BsmWindow):
    TITLE = 'Players you met'

    def rows(self) -> list:
        eng = chat_engine()
        q = _PAGE_STATE['people_query']
        found = eng.people.search(q, 80)
        buttons = [(tr('Search'), self._search, 'second')]
        if q:
            buttons.append((tr('Clear search'), self._clear_search, 'plain'))
        rows: list = [self.row_line('head', (tr('Search: %s') % q) if q else tr('Newest first'),
                                    sub=tr('Players saved: %d') % len(eng.people.all()), buttons=buttons)]
        for i, e in enumerate(found):
            name = str(e.get('name') or '')
            if e.get('acc') and e['acc'] != name:
                name += '  (%s)' % e['acc']
            tpl, n = ago(e.get('last'))
            rows.append(self.row_line('p%d' % i, name, sub=str(e.get('server') or ''), right=tr(tpl) % n,
                                      height=50))
        if not found:
            rows.append(self.row_info(tr('Nobody yet: names are saved while you play online.'),
                                      color=COLOR_ROW_DIM, scale=0.7))
        return rows

    def _search(self, btn: bui.Widget) -> None:
        def done(text: str) -> None:
            _PAGE_STATE['people_query'] = text.strip()
            self._refresh_if_alive()
        TextPromptWindow(tr('Search'), tr('A name or a server.'), done, initial=_PAGE_STATE['people_query'],
                         max_chars=40, origin=btn)

    def _clear_search(self) -> None:
        _PAGE_STATE['people_query'] = ''
        self.refresh()


STRINGS.update({
    'Alerts in the main menu': ('Подсказки в главном меню', 'Ana menüdeki bildirimler', 'تنبيهات في القائمة الرئيسية',
                                'Avisos en el menú principal'),
    'A friend starts playing on a BSM server': (
        'Друг начал играть на сервере BSM', 'Bir arkadaş BSM sunucusunda oynamaya başladı', 'صديق بدأ اللعب على سيرفر BSM',
        'Un amigo empieza a jugar en un servidor BSM'),
    'Your RCF match starts soon': ('Скоро ваш матч RCF', 'RCF maçın yakında başlıyor', 'مباراتك في RCF تبدأ قريبًا',
                                   'Tu partido de RCF empieza pronto'),
    'A place is free in a saved room': ('Свободное место в сохранённой комнате', 'Kayıtlı bir odada boş yer var',
                                        'مكان شاغر في غرفة محفوظة', 'Hay sitio en una sala guardada'),
    'The daily reward is ready': ('Ежедневная награда готова', 'Günlük ödül hazır', 'المكافأة اليومية جاهزة',
                                  'La recompensa diaria está lista'),
    'One short line, at most every 5 minutes, never during a match. Saved rooms are the ones in Gather > Manual > Favorites.': (
        'Одна короткая строка, не чаще раза в 5 минут, никогда во время матча. Сохранённые комнаты: Gather > Manual > Favorites.',
        'Tek kısa satır, en fazla 5 dakikada bir, maç sırasında asla. Kayıtlı odalar: Gather > Manual > Favorites.',
        'سطر قصير واحد كل 5 دقائق على الأكثر، وليس أثناء المباراة. الغرف المحفوظة: Gather > Manual > Favorites.',
        'Una línea corta, como mucho cada 5 minutos, nunca durante un partido. Salas guardadas: Gather > Manual > Favorites.'),
    'Tabs on top: Room, Private, Site, Friends': (
        'Вкладки сверху: Комната, Личные, Сайт, Друзья', 'Üstteki sekmeler: Oda, Özel, Site, Arkadaşlar',
        'الألسنة بالأعلى: الغرفة، خاص، الموقع، الأصدقاء', 'Pestañas arriba: Sala, Privado, Sitio, Amigos'),
    'its own chat window': ('свой собственный чат', 'kendi sohbet penceresi', 'نافذة دردشة خاصة به',
                            'su propia ventana de chat'),
    'Open the chat with the game\'s chat button. Tap a line or a player for more: reply, translate, copy, private message, mute, vote kick.': (
        'Откройте чат игровой кнопкой чата. Нажмите на строку или игрока: ответить, перевести, скопировать, личное сообщение, скрыть, голосование за кик.',
        'Sohbeti oyunun sohbet düğmesiyle açın. Bir satıra veya oyuncuya dokunun: yanıtla, çevir, kopyala, özel mesaj, sustur, atma oylaması.',
        'افتح الدردشة بزر الدردشة في اللعبة. اضغط سطرًا أو لاعبًا: رد، ترجمة، نسخ، رسالة خاصة، كتم، تصويت طرد.',
        'Abre el chat con el botón del juego. Toca una línea o un jugador: responder, traducir, copiar, mensaje privado, silenciar, votar expulsión.'),
    'Chat window': ('Окно чата', 'Sohbet penceresi', 'نافذة الدردشة', 'Ventana de chat'),
    'Time': ('Время', 'Saat', 'الوقت', 'Hora'),
    'Show the time in the chat': ('Показывать время в чате', 'Sohbette saati göster',
                                  'إظهار الوقت في الدردشة', 'Mostrar la hora en el chat'),
    'A tap on a line translates it': ('Нажатие на строку переводит её', 'Satıra dokunmak onu çevirir',
                                      'الضغط على السطر يترجمه', 'Tocar una línea la traduce'),
    'Translate into': ('Переводить на', 'Şu dile çevir', 'الترجمة إلى', 'Traducir al'),
    'Game language': ('Язык игры', 'Oyun dili', 'لغة اللعبة', 'Idioma del juego'),
    'Change': ('Изменить', 'Değiştir', 'تغيير', 'Cambiar'),
    'Use Google Translate while BSM has no translator': (
        'Использовать Google Переводчик, пока у BSM нет своего',
        'BSM\'nin çevirmeni olana kadar Google Çeviri\'yi kullan',
        'استخدام ترجمة Google ما دام BSM بلا مترجم',
        'Usar Google Translate mientras BSM no tenga traductor'),
    'Only the line you choose to translate is sent, nothing else.': (
        'Отправляется только строка, которую вы переводите, больше ничего.', 'Yalnızca çevirdiğiniz satır gönderilir, başka hiçbir şey.',
        'يُرسل فقط السطر الذي تترجمه، ولا شيء غيره.', 'Solo se envía la línea que traduces, nada más.'),
    'In a phrase $n = name, $c = number in the room, $a = account. Such a phrase is in the menu of a player.': (
        'Во фразе $n = ник, $c = номер в комнате, $a = аккаунт. Такая фраза появляется в меню игрока.',
        'Sözde $n = isim, $c = odadaki numara, $a = hesap. Böyle bir söz oyuncunun menüsünde çıkar.',
        'في العبارة $n = الاسم، $c = الرقم في الغرفة، $a = الحساب. تظهر هذه العبارة في قائمة اللاعب.',
        'En una frase $n = nombre, $c = número en la sala, $a = cuenta. Esa frase aparece en el menú del jugador.'),
    'Chat lines on the game screen': ('Строки чата на экране игры', 'Oyun ekranında sohbet satırları',
                                      'أسطر الدردشة على شاشة اللعبة', 'Líneas del chat en la pantalla del juego'),
    'At the bottom (the game\'s own)': ('Внизу (как в игре)', 'Altta (oyunun kendi)', 'في الأسفل (كما في اللعبة)',
                                        'Abajo (el del juego)'),
    'At the top right': ('Справа вверху', 'Sağ üstte', 'أعلى اليمين', 'Arriba a la derecha'),
    'Hidden (only in the chat window)': ('Скрыты (только в окне чата)', 'Gizli (yalnızca sohbet penceresinde)',
                                         'مخفية (في نافذة الدردشة فقط)', 'Ocultas (solo en la ventana de chat)'),
    'Quick phrases': ('Быстрые фразы', 'Hızlı sözler', 'عبارات سريعة', 'Frases rápidas'),
    '%d phrases on the Phrases button': ('%d фраз на кнопке «Фразы»', 'Sözler düğmesinde %d söz',
                                         '%d عبارة على زر العبارات', '%d frases en el botón Frases'),
    'Edit': ('Изменить', 'Düzenle', 'تعديل', 'Editar'),
    'Muted players': ('Скрытые игроки', 'Susturulan oyuncular', 'اللاعبون المكتومون', 'Jugadores silenciados'),
    'Unmute all': ('Вернуть всех', 'Hepsinin sesini aç', 'إلغاء كتم الجميع', 'Quitar todos'),
    'On this device': ('На этом устройстве', 'Bu cihazda', 'على هذا الجهاز', 'En este dispositivo'),
    'Save the chat on this device': ('Сохранять чат на этом устройстве', 'Sohbeti bu cihaza kaydet',
                                     'حفظ الدردشة على هذا الجهاز', 'Guardar el chat en este dispositivo'),
    'Keep the chat log': ('Хранить журнал чата', 'Sohbet kaydını sakla', 'الاحتفاظ بسجل الدردشة',
                          'Conservar el registro del chat'),
    'Open': ('Открыть', 'Aç', 'فتح', 'Abrir'),
    'Players you met': ('Встреченные игроки', 'Karşılaştığınız oyuncular', 'اللاعبون الذين قابلتهم',
                        'Jugadores que conociste'),
    'names, server, last seen': ('имена, сервер, когда видели', 'adlar, sunucu, son görülme',
                                 'الأسماء والسيرفر وآخر ظهور', 'nombres, servidor, última vez'),
    'The chat log and the player list never leave this device.': (
        'Журнал чата и список игроков никогда не покидают это устройство.',
        'Sohbet kaydı ve oyuncu listesi bu cihazdan asla çıkmaz.',
        'سجل الدردشة وقائمة اللاعبين لا يغادران هذا الجهاز أبدًا.',
        'El registro del chat y la lista de jugadores nunca salen de este dispositivo.'),
    'A screen line for new BSM messages and notifications': (
        'Строка на экране о новых сообщениях и уведомлениях BSM',
        'Yeni BSM mesajları ve bildirimleri için ekranda bir satır',
        'سطر على الشاشة لرسائل وإشعارات BSM الجديدة',
        'Una línea en pantalla para nuevos mensajes y notificaciones de BSM'),
    'Link your BSM account below to get your bs.bsm.best messages and notifications in the chat (Site tab).': (
        'Привяжите аккаунт BSM ниже, чтобы получать сообщения и уведомления bs.bsm.best в чате (вкладка «Сайт»).',
        'bs.bsm.best mesaj ve bildirimlerinizi sohbette almak için aşağıdan BSM hesabınızı bağlayın (Site sekmesi).',
        'اربط حساب BSM أدناه لتصلك رسائل وإشعارات bs.bsm.best في الدردشة (تبويب «الموقع»).',
        'Vincula tu cuenta BSM abajo para recibir tus mensajes y notificaciones de bs.bsm.best en el chat '
        '(pestaña Sitio).'),
    'These lines are on the Phrases button in the chat window. One tap sends the line.': (
        'Эти строки — на кнопке «Фразы» в окне чата. Одно нажатие отправляет строку.',
        'Bu satırlar sohbet penceresindeki Sözler düğmesindedir. Tek dokunuş satırı gönderir.',
        'هذه الأسطر على زر العبارات في نافذة الدردشة. ضغطة واحدة ترسل السطر.',
        'Estas líneas están en el botón Frases de la ventana de chat. Un toque envía la línea.'),
    'No phrases here yet.': ('Здесь пока нет фраз.', 'Burada henüz söz yok.', 'لا عبارات هنا بعد.',
                             'Aún no hay frases aquí.'),
    'Add a phrase': ('Добавить фразу', 'Söz ekle', 'إضافة عبارة', 'Añadir una frase'),
    'Back to the standard phrases': ('Вернуть стандартные фразы', 'Standart sözlere dön',
                                     'العودة إلى العبارات القياسية', 'Volver a las frases estándar'),
    'Edit phrase': ('Изменить фразу', 'Sözü düzenle', 'تعديل العبارة', 'Editar frase'),
    'Up to 12 phrases per button.': ('До 12 фраз на кнопку.', 'Düğme başına en fazla 12 söz.',
                                     'حتى 12 عبارة لكل زر.', 'Hasta 12 frases por botón.'),
    'Put back the standard phrases of this button?': ('Вернуть стандартные фразы этой кнопки?',
                                                      'Bu düğmenin standart sözleri geri konsun mu?',
                                                      'إعادة العبارات القياسية لهذا الزر؟',
                                                      '¿Restaurar las frases estándar de este botón?'),
    'Chat log': ('Журнал чата', 'Sohbet kaydı', 'سجل الدردشة', 'Registro del chat'),
    'Search': ('Поиск', 'Ara', 'بحث', 'Buscar'),
    'Clear search': ('Сбросить поиск', 'Aramayı temizle', 'مسح البحث', 'Borrar búsqueda'),
    'Day': ('День', 'Gün', 'اليوم', 'Día'),
    'Search: %s': ('Поиск: %s', 'Arama: %s', 'بحث: %s', 'Búsqueda: %s'),
    'No chat saved yet.': ('Чат ещё не сохранялся.', 'Henüz kaydedilmiş sohbet yok.', 'لم تُحفظ أي دردشة بعد.',
                           'Aún no hay chat guardado.'),
    'Days saved: %d': ('Сохранено дней: %d', 'Kayıtlı gün: %d', 'الأيام المحفوظة: %d', 'Días guardados: %d'),
    'Nothing found.': ('Ничего не найдено.', 'Hiçbir şey bulunamadı.', 'لم يُعثر على شيء.', 'No se encontró nada.'),
    'Delete the chat log': ('Удалить журнал чата', 'Sohbet kaydını sil', 'حذف سجل الدردشة',
                            'Borrar el registro del chat'),
    'A name or a word, in every saved day.': ('Имя или слово, во всех сохранённых днях.',
                                              'Kayıtlı tüm günlerde bir ad ya da kelime.',
                                              'اسم أو كلمة، في كل الأيام المحفوظة.',
                                              'Un nombre o una palabra, en todos los días guardados.'),
    'Delete the whole chat log from this device?': ('Удалить весь журнал чата с этого устройства?',
                                                    'Tüm sohbet kaydı bu cihazdan silinsin mi?',
                                                    'حذف سجل الدردشة كاملًا من هذا الجهاز؟',
                                                    '¿Borrar todo el registro del chat de este dispositivo?'),
    'Delete': ('Удалить', 'Sil', 'حذف', 'Borrar'),
    'Newest first': ('Сначала новые', 'Önce en yeniler', 'الأحدث أولًا', 'Primero los más nuevos'),
    'Players saved: %d': ('Сохранено игроков: %d', 'Kayıtlı oyuncu: %d', 'اللاعبون المحفوظون: %d', 'Jugadores guardados: %d'),
    '%d min ago': ('%d мин назад', '%d dk önce', 'منذ %d دقيقة', 'hace %d min'),
    '%d h ago': ('%d ч назад', '%d sa önce', 'منذ %d ساعة', 'hace %d h'),
    '%d days ago': ('%d дн. назад', '%d gün önce', 'منذ %d يومًا', 'hace %d días'),
    'Nobody yet: names are saved while you play online.': (
        'Пока никого: имена сохраняются, когда вы играете онлайн.',
        'Henüz kimse yok: adlar çevrimiçi oynarken kaydedilir.',
        'لا أحد بعد: تُحفظ الأسماء أثناء اللعب عبر الإنترنت.',
        'Aún nadie: los nombres se guardan mientras juegas en línea.'),
    'A name or a server.': ('Имя или сервер.', 'Bir ad ya da sunucu.', 'اسم أو سيرفر.', 'Un nombre o un servidor.'),
    'BSM Chat': ('BSM Chat', 'BSM Chat', 'BSM Chat', 'BSM Chat'),
})


# ==================================================================================================
# plugins/chat/plugin.py: BSM Chat: the plugin class (entry point the game loads).
# ==================================================================================================
def _open_settings_aux(page: str) -> None:
    """From the chat window's '...' menu: the settings open as a side window (like the game's own windows)."""
    cls = {'phrases': PhrasesPage, 'log': ChatLogPage, 'people': PeoplePage}.get(page, ChatSettingsWindow)
    open_side_window(cls, lambda: cls(transition='in_right'))


# ba_meta export babase.Plugin
class BsmChat(babase.Plugin):
    """BSM Chat: the game's chat window with times, reply, copy, translate, quick phrases and BSM messages."""

    def on_app_running(self) -> None:
        ctx = BsmContext(CHAT_ID, CHAT_VERSION, __file__)
        engine = ChatEngine(ctx)
        engine.open_settings = _open_settings_aux
        _CHAT_ENGINE[0] = engine
        ctx.coexistence_notice()
        engine.start()

    def has_settings_ui(self) -> bool:
        return True

    def show_settings_ui(self, source_widget=None) -> None:
        del source_widget
        if _CHAT_ENGINE[0] is None:
            bui.getsound('error').play()
            return
        open_plugin_window(lambda: ChatSettingsWindow(transition='in_right'))
