# Copyright 2025 - Solely by BrotherBoard
# Intended for personal use only
# Bug? Feedback? Telegram >> @BroBordd

"""
FileMan v1.0.1 - Advanced File Manager Plugin

A comprehensive suite for in-game file management, including:
- Core Operations: Copy, Move, Delete (with confirmation), Rename.
- File Creation: Create New Files and Folders.
- Download: Fetch files from HTTP(S) URLs, plain domains (auto-adds https://), data URIs (with base64 support for images/files), handles redirects, empty responses, and auto-generates filenames from MIME types or domains.
- Navigation & Utilities: Editable Path Bar, Go Up, Refresh, Sort, Filter, and Bookmark (Star) favorite directories.
- Text & Code Handling: View, Paginate, and Edit text/code files, featuring basic Python syntax highlighting.
- Media Previews: Display/Preview built-in Textures (by asset name), Preview Replays, and Play/Pause Audio (.ogg) files.
- 3D Mesh Visualization: Render Basic 3D Mesh Illustrations (.bob) with rotation and zoom controls.
- Customization: Full UI Color Editor with RGB control and Reset to Default options.
- Accessibility: Adds an access button to the main Settings Menu.
"""

from babase import (
    PluginSubsystem as SUB,
    pushcall,
    Plugin,
    env
)
from bauiv1 import (
    get_virtual_screen_size as res,
    clipboard_set_text as COPY,
    get_string_height as strh,
    get_string_width as strw,
    get_special_widget as zw,
    get_replays_dir as rdir,
    containerwidget as cw,
    hscrollwidget as hsw,
    screenmessage as SM,
    buttonwidget as obw,
    scrollwidget as sw,
    SpecialChar as sc,
    imagewidget as iw,
    textwidget as tw,
    apptimer as teck,
    AppTimer as tuck,
    MainWindow,
    open_url,
    CallPartial,
    app
)
from bascenev1 import new_replay_session as REP
from http.client import HTTPSConnection as GO
from datetime import datetime as DT
from math import radians, cos, sin
from mimetypes import guess_type
from random import uniform as UF
from threading import Thread
from pathlib import Path
import os
import re
import shutil
from bauiv1 import _commonassets as _CMA, _uiv1assets as _UIA, _classicassets as _CLA
def cs(c): return c.value


__version__ = '1.0.1'

plugman = dict(
    plugin_name="fileman",
    description="Advanced in-game file manager. Copy, move, delete, rename, download, edit, preview. Adds a button to the settings menu.",
    external_url="https://BroBordd.github.io/byBordd",
    authors=[
        {
            "name": "BrotherBoard",
            "email": "brobordd@gmail.com",
            "discord": "BrotherBoard",
            "github": "BroBordd"
        },
    ],
    version=__version__,
    min_engine_build=23058,
)


class FileMan(MainWindow):
    def main_window_should_preserve_selection(s): return False
    VER = __version__
    INS = []

    @classmethod
    def resize(c):
        c.clean()
        [_.on_resize() for _ in c.INS]

    @classmethod
    def clean(c):
        c.INS = [_ for _ in c.INS if not _.gn and _.p.exists()]

    @classmethod
    def loadc(c):
        [setattr(c, f'COL{i}', _) for i, _ in enumerate(var('col'))]

    def __del__(s):
        s.__class__.clean()

    def on_resize(s):
        s.sweep()
        s.fresh()

    def sweep(s):
        [_.delete() for _ in s.killme]
        s.killme.clear()
        s.spyt = s.buf = None

    def __init__(s, src):
        s.__class__.clean()
        s.__class__.INS.append(s)
        s.wop()
        s.url = s.urlo = var('cwd')
        s.urlbln = s.dro = s.gn = s.rlyd = s.flon = s.msh = False
        s.amoled = sum(s.COL5) == 0
        s.pusho = s.sorti = s.rnd_x = s.rnd_y = s.covero = 0
        s.pushi = -0.1
        s.coveri = -0.1
        s.rnd_r = 64
        s.sl = (None, None)
        [setattr(s, _, None) for _ in ['pushe', 'eno', 'leno', 'clp',
                                       'gab', 'clpm', 'rlydt', 'buf', 'cursnd', 'rfl', 'rflo']]
        [setattr(s, _, []) for _ in ['trash', 'btns', 'secs', 'docs', 'drkids', 'drol',
                                     'okes', 'fkids', 'ftrash', 'statkids', 'fcons', 'flkids', 'killme']]
        s.pushq = ''
        # root
        s.p = cw(
            background=False,
            toolbar_visibility='no_menu_minimal'
        )
        s.rect = iw(
            texture=gt('softRect'),
            opacity=[0.3, 0.85][s.amoled],
            color=s.COL5,
            parent=s.p
        )
        super().__init__(
            root_widget=s.p,
            transition='in_scale',
            origin_widget=src
        )
        s.bg = iw(
            texture=gt('white'),
            parent=s.p,
            position=(-2, 0),
            color=s.COL5
        )
        s.bg2 = bw(
            bg='empty',
            parent=s.p,
            oac=s.bga
        )
        # dock
        s.docs = [iw(
            color=s.COL1,
            parent=s.p,
            texture=gt('white'),
            opacity=0.5
        ) for _ in range(3)]
        # sections
        s.secs = [tw(
            parent=s.p,
            text=_,
            h_align='center',
            color=s.COL4,
            scale=0.7
        ) for _ in ['Action', 'Extra', 'New']]
        # actions
        s.gab = bw(
            parent=s.p,
            oac=s.cancel,
            size=(0, 0),
            selectable=False
        )
        r = []
        for _ in range(6):
            l = ['Copy', 'Move', 'Delete', 'Download', 'Rename', 'Open'][_]
            r.append(bw(
                parent=s.p,
                label=l,
                oac=CallPartial(s.act, 0, _)
            ))
        s.btns.append(r)
        # extra
        r = []
        for _ in range(4):
            l = ['Star', 'Sort', 'Filter', 'Theme'][_]
            r.append(bw(
                parent=s.p,
                label=l,
                oac=CallPartial(s.act, 1, _)
            ))
        s.btns.append(r)
        s.fltxt = tw(
            editable=True,
            parent=s.p,
            v_align='center',
            glow_type='uniform',
            allow_clear_button=False
        )
        s.flh = tw(
            parent=s.p,
            v_align='center',
            color=s.COL0
        )
        s.gab2 = bw(
            parent=s.p,
            oac=s.unfl,
            size=(0, 0),
            selectable=False
        )
        # new
        r = []
        for _ in range(2):
            l = ['File', 'Folder'][_]
            r.append(bw(
                parent=s.p,
                label=l,
                oac=CallPartial(s.act, 2, _)
            ))
        s.btns.append(r)
        # back
        s.bb = bw(
            parent=s.p,
            label=cs(sc.BACK),
            oac=s.bye,
            text_scale=0.8
        )
        cw(s.p, cancel_button=s.bb)
        # up
        s.ub = bw(
            parent=s.p,
            label=cs(sc.SHIFT),
            oac=s.up
        )
        # url
        s.urlbg = bw(
            parent=s.p,
            oac=s.urled
        )
        s.urlt = tw(
            color=s.COL2,
            text=s.url,
            v_align='center',
            parent=s.p
        )
        s.urla = tw(
            editable=True,
            size=(0, 0),
            parent=s.p,
            text=s.url
        )
        s.trash.append(tuck(0.01, s.urlspy, repeat=True))
        s.trash.append(tuck(0.1, s.urlbl, repeat=True))
        # rf
        s.rfb = bw(
            parent=s.p,
            label=cs(sc.PLAY_BUTTON),
            oac=s.rf
        )
        # pre
        s.preb = bw(
            parent=s.p,
            label=cs(sc.LOGO_FLAT),
            oac=s.pre
        )
        # yes
        s.yesbg = iw(
            parent=s.p,
            texture=gt('white'),
            color=s.COL1,
            opacity=0.5,
            position=(18, 20)
        )
        s.yesbg2 = iw(
            parent=s.p,
            texture=gt('white'),
            color=s.COL5,
            opacity=0.3,
        )
        s.yesp1 = sw(
            parent=s.p,
            border_opacity=0,
            position=(17, 20),
            color=tuple([_*10 for _ in s.COL2])
        )
        s.yesp2 = cw(
            parent=s.yesp1,
            background=False
        )
        s.lmao = tw(
            parent=s.yesp2,
            text=''
        )
        # oke
        s.okes = [tw(
            parent=s.p,
            text=_,
            h_align='left',
            color=s.COL4,
            scale=0.7,
            position=(18, 20)
        ) for _ in SRT()]
        # drop
        s.drbg = iw(
            texture=gt('white'),
            parent=s.p,
            opacity=0.7,
            color=s.COL5
        )
        s.drp1 = sw(
            border_opacity=0,
            parent=s.p,
            color=s.COL5
        )
        s.drp2 = cw(
            background=False,
            parent=s.drp1
        )
        # push
        s.pushbg2 = iw(
            color=s.COL5,
            parent=s.p,
            opacity=0,
            texture=gt('softRect')
        )
        s.pushbg = iw(
            color=s.COL1,
            parent=s.p,
            opacity=0,
            texture=gt('white')
        )
        s.pusht = tw(
            color=s.COL2,
            parent=s.p,
            h_align='center',
            v_align='center'
        )
        s.trash.append(tuck(0.01, s.fpush, repeat=True))
        #  cover
        s.coverbg = iw(
            texture=gt('black'),
            opacity=0.6,
            parent=s.p,
            position=(18, 20)
        )
        s.trash.append(tuck(0.01, s.fcover, repeat=True))
        # finally
        s.fresh()

    def fcover(s):
        if s.gn:
            return
        n = s.covero + s.coveri
        if not (1 >= n >= 0):
            return
        s.covero = n
        iw(s.coverbg, opacity=n)

    def ready(s):
        s.push(f'FileMan v{s.VER} Ready!', du=1.5) if s.eno is None else 0

    def meh(s, blud=True):
        if s.sl[0] is None:
            s.btw('Select something!')
            return 1
        if s.sl[1] == '..' and blud:
            s.btw('What are you doing blud')
            return 1

    def btw(s, t, du=3):
        s.snd('block')
        s.push(t, color=s.COL3, du=du)

    def act(s, i, j, gay=False, zap=False):
        if s.gn:
            return
        s.last_gay = gay
        w = s.btns[i][j]
        match i:
            case 0:
                match j:
                    case 0:
                        if s.clp:
                            if s.clpm != j:
                                s.btw("You're already doing something else!")
                                return
                            c = var('cwd')
                            chk = os.path.join(c, os.path.basename(s.clp))
                            st1, st2 = os.path.splitext(chk)
                            nn = st1+'_copy'+st2 if os.path.exists(chk) else chk
                            if os.path.exists(nn):
                                s.btw('A copy of this '+['file', 'folder']
                                      [os.path.isdir(chk)]+' already exists!')
                                return
                            try:
                                [shutil.copy, shutil.copytree][os.path.isdir(s.clp)](s.clp, nn)
                            except Exception as e:
                                s.btw(str(e))
                                return
                            else:
                                GUN()
                                s.push('Pasted!')
                                s.clp = None
                                s.fresh()
                        else:
                            # copy
                            if s.meh():
                                return
                            s.clp = s.sl[1]
                            s.clpm = j
                            s.push(f'Copied! Now go to destination.')
                            GUN()
                            s.fresh(skip=True)
                    case 1:
                        if s.clp:
                            if s.clpm != j:
                                s.btw("You are already doing something else!")
                                return
                            c = var('cwd')
                            chk = os.path.join(c, os.path.basename(s.clp))
                            if os.path.exists(chk):
                                s.btw('There is a '+['file', 'folder']
                                      [os.path.isdir(chk)]+' with the same name here.')
                                return
                            try:
                                shutil.move(s.clp, c)
                            except Exception as e:
                                s.btw(str(e))
                                return
                            else:
                                GUN()
                                s.push('Pasted!')
                                s.clp = None
                                s.fresh()
                        else:
                            # move
                            if s.meh():
                                return
                            s.clp = s.sl[1]
                            s.clpm = j
                            s.push(f'Now go to destination and paste.')
                            GUN()
                            s.fresh(skip=True)
                    case 2:
                        # delete
                        if s.clpm is not None:
                            s.btw("Finish what you're doing first!")
                            return
                        if s.meh():
                            return
                        h = s.sl[1]
                        bn = os.path.basename(h)
                        if not s.rlyd:
                            s.beep(1, 0)
                            s.push(f"Really delete "+["the file '"+bn+"'", "the whole '"+bn+"' folder"]
                                   [os.path.isdir(h)]+" forever? Press again to confirm.", du=3, color=s.COL3)
                            s.rlydt = tuck(2.9, CallPartial(setattr, s, 'rlyd', False))
                            s.rlyd = True
                            return
                        s.rlyd = False
                        s.rlydt = None
                        f = [os.remove, shutil.rmtree][os.path.isdir(h)]
                        try:
                            f(h)
                        except Exception as e:
                            s.btw(str(e))
                            return
                        else:
                            GUN()
                            s.push('Deleted!')
                            s.sl = (None, None)
                            s.fresh()
                    case 3:
                        # download
                        xs, ys = 450, 300
                        s.wop()

                        def gcen(): return ((o := w.get_screen_space_center()),
                                            (o[0]-s.size[0]/5, o[1]) if gay else o)[1]
                        o = gcen()
                        p = cw(
                            parent=zw('overlay_stack'),
                            scale_origin_stack_offset=o,
                            size=(xs, ys),
                            background=False,
                            transition='in_scale',
                            on_outside_click_call=lambda: (cw(p, transition='out_scale'), s.laz())
                        )
                        s.killme.append(p)
                        iw(
                            parent=p,
                            size=(xs*1.2, ys*1.2),
                            texture=gt('softRect'),
                            opacity=[0.3, 0.7][s.amoled],
                            position=(-xs*0.1, -ys*0.1),
                            color=s.COL5
                        )
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL5,
                            opacity=0.7,
                            size=(xs, ys),
                            position=(-2, 0)
                        )
                        b = bw(
                            parent=p,
                            position=(20, ys-70),
                            label=cs(sc.BACK),
                            size=(50, 50),
                            text_scale=0.8,
                            oac=lambda: (cw(p, transition='out_scale'), s.laz())
                        )
                        cw(p, cancel_button=b)
                        ix = xs-110
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL1,
                            position=(88, ys-72),
                            size=(ix, 54),
                            opacity=0.5
                        )
                        tw(
                            parent=p,
                            h_align='center',
                            v_align='center',
                            position=(xs/2, ys-60),
                            text='Download from URL',
                            maxwidth=ix-40
                        )
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL1,
                            opacity=0.5,
                            position=(18, 20),
                            size=(xs-40, ys-110)
                        )
                        # instructions
                        tw(
                            parent=p,
                            text='Enter URL/Link/Data URI to download:',
                            position=(xs/2-30, ys-130),
                            h_align='center',
                            v_align='center',
                            color=s.COL4,
                            scale=0.75,
                            maxwidth=xs-60
                        )
                        url_input = tw(
                            editable=True,
                            parent=p,
                            size=(xs-80, 40),
                            position=(40, ys-180),
                            text='',
                            v_align='center',
                            glow_type='uniform',
                            allow_clear_button=True,
                            description='Any URL, domain, or data URI'
                        )

                        def do_download():
                            url = tw(query=url_input).strip()
                            if not url:
                                s.btw('Enter a URL first!')
                                return
                            s.push('Starting download...', du=2)

                            def download_thread():
                                try:
                                    import base64
                                    import re
                                    from urllib.parse import urlparse, unquote

                                    if url.startswith('data:'):
                                        match = re.match(r'data:([^;,]+)?(;base64)?,(.+)', url)
                                        if not match:
                                            pushcall(CallPartial(
                                                s.btw, 'Invalid data URI format'), from_other_thread=True)
                                            return

                                        mime_type = match.group(1) or 'text/plain'
                                        is_base64 = match.group(2) is not None
                                        data_part = match.group(3)

                                        if is_base64:
                                            try:
                                                file_data = base64.b64decode(data_part)
                                            except Exception as e:
                                                pushcall(CallPartial(
                                                    s.btw, f'Base64 decode error: {str(e)}'), from_other_thread=True)
                                                return
                                        else:
                                            file_data = unquote(data_part).encode('utf-8')

                                        ext_map = {
                                            'image/png': '.png',
                                            'image/jpeg': '.jpg',
                                            'image/gif': '.gif',
                                            'image/webp': '.webp',
                                            'image/svg+xml': '.svg',
                                            'text/html': '.html',
                                            'text/plain': '.txt',
                                            'application/json': '.json',
                                            'application/xml': '.xml',
                                            'application/pdf': '.pdf',
                                        }
                                        ext = ext_map.get(mime_type, '.bin')
                                        filename = f'data_download{ext}'

                                        dest_path = os.path.join(var('cwd'), filename)
                                        if os.path.exists(dest_path):
                                            base, extension = os.path.splitext(filename)
                                            counter = 1
                                            while os.path.exists(dest_path):
                                                dest_path = os.path.join(
                                                    var('cwd'), f"{base}_{counter}{extension}")
                                                counter += 1

                                        with open(dest_path, 'wb') as f:
                                            f.write(file_data)

                                        saved_name = os.path.basename(dest_path)
                                        pushcall(CallPartial(
                                            s.push, f'Downloaded: {saved_name}'), from_other_thread=True)
                                        pushcall(lambda: (cw(p, transition='out_scale'),
                                                 s.fresh()), from_other_thread=True)
                                        pushcall(GUN, from_other_thread=True)
                                        return

                                    if not url.startswith(('http://', 'https://', 'ftp://')):
                                        url_normalized = 'https://' + url
                                    else:
                                        url_normalized = url

                                    parsed = urlparse(url_normalized)

                                    filename = os.path.basename(unquote(parsed.path.rstrip('/')))
                                    if filename in ('', '.', '..') or '.' not in filename:
                                        domain = parsed.netloc.replace('www.', '')
                                        filename = f"{domain.replace('.', '_')}.html"

                                    dest_path = os.path.join(var('cwd'), filename)
                                    if os.path.exists(dest_path):
                                        base, ext = os.path.splitext(filename)
                                        counter = 1
                                        while os.path.exists(dest_path):
                                            dest_path = os.path.join(
                                                var('cwd'), f"{base}_{counter}{ext}")
                                            counter += 1

                                    if url_normalized.startswith('https://'):
                                        from http.client import HTTPSConnection as Connection
                                        default_port = 443
                                    else:
                                        from http.client import HTTPConnection as Connection
                                        default_port = 80

                                    host = parsed.netloc
                                    port = default_port
                                    if ':' in host:
                                        host, port_str = host.rsplit(':', 1)
                                        try:
                                            port = int(port_str)
                                        except ValueError:
                                            pass

                                    path = parsed.path or '/'
                                    if parsed.query:
                                        path += '?' + parsed.query

                                    conn = Connection(host, port)
                                    headers = {
                                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                                    }
                                    conn.request('GET', path, headers=headers)
                                    response = conn.getresponse()

                                    if response.status in (301, 302, 303, 307, 308):
                                        redirect_url = response.getheader('Location')
                                        conn.close()
                                        if redirect_url:
                                            msg = f'Redirected, follow manually: {redirect_url[:50]}...'
                                            pushcall(CallPartial(s.btw, msg),
                                                     from_other_thread=True)
                                        else:
                                            pushcall(CallPartial(
                                                s.btw, 'Redirect without location header'), from_other_thread=True)
                                        return

                                    if response.status == 200:
                                        data = response.read()
                                        conn.close()

                                        if not data:
                                            data = f'<!-- Downloaded from {url} -->\n<html><body>Empty response</body></html>'.encode(
                                                'utf-8')

                                        with open(dest_path, 'wb') as f:
                                            f.write(data)

                                        saved_name = os.path.basename(dest_path)
                                        pushcall(CallPartial(
                                            s.push, f'Downloaded: {saved_name}'), from_other_thread=True)
                                        pushcall(lambda: (cw(p, transition='out_scale'),
                                                 s.fresh()), from_other_thread=True)
                                        pushcall(GUN, from_other_thread=True)
                                    else:
                                        msg = f'Error {response.status}: {response.reason}'
                                        pushcall(CallPartial(s.btw, msg), from_other_thread=True)
                                        conn.close()
                                except Exception as e:
                                    error_msg = f'Download failed: {str(e)}'
                                    pushcall(CallPartial(s.btw, error_msg), from_other_thread=True)

                            Thread(target=download_thread, daemon=True).start()

                        bw(
                            parent=p,
                            label='Download',
                            position=(xs/2-50, 80),
                            size=(100, 30),
                            oac=do_download
                        )
                        tw(
                            parent=p,
                            text='Supports http(s), data URIs, base64, any domain.\nDownloads entire html if no file found. Beta.',
                            position=(xs/2-30, 35),
                            h_align='center',
                            v_align='center',
                            color=s.COL4,
                            scale=0.65,
                            maxwidth=xs-60
                        )
                    case 4:
                        # rename
                        if s.meh():
                            return
                        t = s.fkids[s.sl[0]]
                        fp = s.sl[1]
                        if s.clp == j:
                            q = tw(query=t)
                            try:
                                if os.path.sep in q:
                                    raise ValueError(
                                        "You can't use directory separator in filename!")
                                Path(q)
                            except Exception as e:
                                s.btw(str(e) or 'Invalid filename!')
                                return
                            else:
                                if (os.path.basename(fp) == q) and not gay:
                                    s.btw("Write a new name blud")
                                    return
                                chk = os.path.join(var('cwd'), q)
                                if os.path.exists(chk):
                                    s.btw(
                                        f"There is a {['file', 'folder'][os.path.isdir(chk)]} with this name already!")
                                    return
                                else:
                                    nfp = os.path.join(os.path.dirname(fp), q)
                                    try:
                                        os.rename(fp, nfp)
                                    except PermissionError:
                                        if os.path.exists(nfp):
                                            pass
                                        else:
                                            s.push('Permission denied!')
                                            return
                                    except Exception as e:
                                        s.btw(str(e))
                                        return
                                    else:
                                        s.push('Renamed!')
                                        s.clp = None
                                        GUN()
                                        s.fresh(sl=nfp)
                        else:
                            if s.clpm is not None:
                                s.btw("You didn't paste yet blud")
                                return
                            tw(t, editable=True, color=s.COL7)
                            cw(s.yesp2, visible_child=t)
                            s.clpm = s.clp = j
                            s.push('Now edit the filename, then press Done.')
                            if s.flon and s.rfl:
                                [_.delete() for _ in s.flkids[s.sl[0]]]
                            GUN()
                            s.fresh(skip=True)
                    case 5:
                        # open
                        if s.meh(blud=False):
                            return
                        if s.clpm is not None:
                            s.btw("Press again when you're free!")
                            return
                        h = s.sl[1]
                        bn = os.path.basename(h)
                        if os.path.isdir(h):
                            s.cd(h)
                            s.snd('deek')
                            return
                        s.stat = 1000
                        s.msh = False
                        s.wop() if zap < 1 else 0
                        k = s.fkids[s.sl[0]] if gay else w

                        def gcen(): return ((o := k.get_screen_space_center()),
                                            (o[0]-s.size[0]/5, o[1]) if gay else o)[1]
                        o = gcen()
                        xs, ys = [_*0.6 for _ in s.size]
                        p = s.kmep = cw(
                            parent=zw('overlay_stack'),
                            scale_origin_stack_offset=o,
                            size=(xs, ys),
                            background=False,
                            transition=['in_scale', None, 'in_right'][zap]
                        )
                        s.killme.append(p)
                        iw(
                            parent=p,
                            size=(xs*1.2, ys*1.2),
                            texture=gt('softRect'),
                            opacity=[0.3, 0.7][s.amoled],
                            position=(-xs*0.1, -ys*0.1),
                            color=s.COL5
                        )
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL5,
                            opacity=0.7,
                            size=(xs, ys)
                        )
                        b = bw(
                            parent=p,
                            position=(20, ys-70),
                            label=cs(sc.BACK),
                            size=(50, 50),
                            text_scale=0.8,
                            oac=CallPartial(s.statbye, p, gcen)
                        )
                        cw(p, cancel_button=b)
                        ix = xs-320
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL1,
                            position=(90, ys-72),
                            size=(ix, 54),
                            opacity=0.5
                        )
                        tw(
                            parent=p,
                            h_align='center',
                            v_align='center',
                            position=(xs/2-95, ys-60),
                            text=os.path.basename(h),
                            maxwidth=ix-60
                        )
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL1,
                            opacity=0.5,
                            position=(20, 20),
                            size=(xs-40, ys-110)
                        )
                        bw(
                            parent=p,
                            label=cs(sc.REWIND_BUTTON),
                            position=(xs-141, ys-70),
                            size=(50, 50),
                            oac=CallPartial(s.stata, -1),
                            repeat=True
                        )
                        bw(
                            parent=p,
                            label=cs(sc.FAST_FORWARD_BUTTON),
                            position=(xs-71, ys-70),
                            size=(50, 50),
                            oac=CallPartial(s.stata, 1),
                            repeat=True
                        )
                        bw(
                            parent=p,
                            label=cs(sc.PLAY_STATION_CIRCLE_BUTTON),
                            position=(xs-211, ys-70),
                            size=(50, 50),
                            oac=s.edfile,
                            repeat=True
                        )
                        s.oops = 0
                        msh = bn.lower().endswith('.bob')
                        try:
                            with open(h, 'r') as f:
                                da = f.read()
                        except Exception as ex:
                            da = ''
                            s.oops = 1
                            if isinstance(ex, PermissionError):
                                kek = 'Permission denied!'
                            elif isinstance(ex, UnicodeDecodeError):
                                kek = 'No preview avaiable'
                            else:
                                kek = str(ex)
                        else:
                            if not da:
                                s.oops = 1
                                kek = 'No data'
                        if not s.oops:
                            fxs = xs-40
                            fys = ys-110
                            s.statsz = (fxs, fys)
                            p0 = s.statp0 = sw(
                                parent=p,
                                position=(20, 20),
                                size=(fxs, fys),
                                border_opacity=0,
                                capture_arrows=True,
                                color=s.COL5
                            )
                            s.statda = da
                            s.statp = 0
                            s.statl = []
                            s.itw()
                        else:
                            ty = s.gtype(h)
                            if ty == 'Replay':
                                tw(
                                    parent=p,
                                    position=(xs/2-20, ys-150),
                                    text='Press start to preview replay.\nKeep in mind that this will destroy the current FileMan session.',
                                    h_align='center',
                                    color=s.COL4,
                                    maxwidth=xs-60
                                )
                                bw(
                                    parent=p,
                                    label='Start',
                                    oac=lambda: (b.activate(), teck(0.1, s.bye),
                                                 teck(0.3, CallPartial(REP, h))),
                                    position=(xs/2-75, ys/2-135),
                                    size=(150, 40)
                                )
                            elif ty == 'Texture':
                                if HAST(bn):
                                    wd = min(xs-80, ys-150)
                                    tex = gt(os.path.splitext(bn)[0])
                                    iw(
                                        parent=p,
                                        texture=tex,
                                        size=(wd, wd),
                                        position=(xs/2-wd/2, 40)
                                    )
                                else:
                                    tw(
                                        parent=p,
                                        position=(xs/2-20, ys-150),
                                        text='KTX Texture\nNot a built-in asset.\nLoose files cannot be loaded in 1.8;\nassets now come from asset packages.',
                                        h_align='center'
                                    )
                            elif ty == 'Audio':
                                if HASA(bn):
                                    tw(
                                        parent=p,
                                        position=(xs/2-20, ys-150),
                                        text=f'Sound is recognized by filename, not data.\nPress the buttons below to play/pause',
                                        h_align='center',
                                        maxwidth=xs-60
                                    )
                                    bw(
                                        parent=p,
                                        label=cs(sc.PLAY_BUTTON),
                                        oac=lambda: (getattr(s.cursnd, 'stop', lambda: 0)(), setattr(
                                            s, 'cursnd', gs(os.path.splitext(bn)[0])), s.cursnd.play()),
                                        position=(xs/2-60, ys/2-135),
                                        size=(40, 40)
                                    )
                                    bw(
                                        parent=p,
                                        label=cs(sc.PAUSE_BUTTON),
                                        oac=lambda: getattr(s.cursnd, 'stop', lambda: 0)(),
                                        position=(xs/2, ys/2-135),
                                        size=(40, 40)
                                    )
                                else:
                                    tw(
                                        parent=p,
                                        position=(xs/2-20, ys-150),
                                        h_align='center',
                                        text='OGG Audio\nNot a built-in asset.\nLoose files cannot be loaded in 1.8;\nassets now come from asset packages.',
                                        maxwidth=xs-60
                                    )
                            else:
                                if msh:
                                    s.msh = True
                                    render(h, p, xs-40, ys-110, s.rnd_r, s.rnd_x, s.rnd_y)
                                    kek = 'BOB Mesh\nRendered from file data.'
                                    tw(
                                        parent=p,
                                        text=kek,
                                        position=(35, ys-130),
                                        color=(0.5, 0.5, 0.5),
                                        maxwidth=xs/4,
                                        v_align='top'
                                    )
                                    s.rnd_t = tw(
                                        editable=True,
                                        parent=p,
                                        size=(xs/10, 30),
                                        color=(0.5, 0.5, 0.5),
                                        maxwidth=xs/5,
                                        text=str(s.rnd_r),
                                        position=(35, 30),
                                        allow_clear_button=False,
                                        glow_type='uniform',
                                        description='Render resolution, default is 64\nEnter'
                                    )
                                    tw(
                                        parent=p,
                                        text='Basic illustraion rendered\nSeek to control 3D axis',
                                        maxwidth=xs/5,
                                        position=(35, 75),
                                        color=(0.5, 0.5, 0.5)
                                    )
                                    tw(
                                        parent=p,
                                        text=f"{cs(sc.PLAY_STATION_CROSS_BUTTON)} {cs(sc.DPAD_CENTER_BUTTON)} {cs(sc.RIGHT_ARROW)}",
                                        rotate=s.rnd_x,
                                        position=(25, 100),
                                        h_align='center',
                                        v_align='center',
                                        scale=0.6,
                                        selectable=True,
                                        click_activate=True,
                                        glow_type='uniform',
                                        on_activate_call=CallPartial(s.rst_angle, 0),
                                        color=(0.8, 0.2, 0.2),
                                        size=(100, 100)
                                    )
                                    tw(
                                        parent=p,
                                        text=f"{cs(sc.PLAY_STATION_CIRCLE_BUTTON)} {cs(sc.DPAD_CENTER_BUTTON)} {cs(sc.RIGHT_ARROW)}",
                                        rotate=s.rnd_y,
                                        position=(95, 100),
                                        h_align='center',
                                        v_align='center',
                                        scale=0.6,
                                        selectable=True,
                                        click_activate=True,
                                        glow_type='uniform',
                                        on_activate_call=CallPartial(s.rst_angle, 1),
                                        color=(0.2, 0.8, 0.2),
                                        size=(100, 100)
                                    )
                                else:
                                    tw(
                                        parent=p,
                                        text=kek,
                                        position=(xs/2-25, ys/2-35),
                                        h_align='center',
                                        v_align='center',
                                        maxwidth=xs-100
                                    )
            case 1:
                match j:
                    case 0:
                        # star
                        star = var('star')
                        c = var('cwd')
                        if c in star:
                            star.remove(c)
                            s.push('Unstarred!')
                        else:
                            star.append(c)
                            s.push('Starred! (bomb top right)')
                        var('star', star)
                        GUN()
                        s.fresh(skip=True)
                    case 1:
                        # sort
                        xs, ys = 200, 230
                        s.wop()

                        def gcen(): return ((o := w.get_screen_space_center()),
                                            (o[0]-s.size[0]/5, o[1]) if gay else o)[1]
                        o = gcen()
                        p = cw(
                            parent=zw('overlay_stack'),
                            scale_origin_stack_offset=o,
                            size=(xs, ys),
                            background=False,
                            transition='in_scale',
                            stack_offset=(o[0], o[1]),
                            on_outside_click_call=lambda: (cw(p, transition='out_scale'), s.laz())
                        )
                        s.killme.append(p)
                        iw(
                            parent=p,
                            size=(xs*1.2, ys*1.2),
                            texture=gt('softRect'),
                            opacity=[0.3, 0.7][s.amoled],
                            position=(-xs*0.1, -ys*0.1),
                            color=s.COL5
                        )
                        iw(
                            parent=p,
                            texture=gt('white'),
                            color=s.COL5,
                            opacity=0.7,
                            size=(xs, ys)
                        )
                        by = 40
                        srt = SRT()
                        for _ in range(4):
                            bw(
                                position=(20, ys-20-by-(by+10)*_),
                                size=(xs-40, by),
                                label=srt[_],
                                oac=CallPartial(s.surt, _, p),
                                parent=p
                            )
                    case 2:
                        # filter
                        s.flon = True
                        s.snd('deek')
                        s.fresh(skip=True)
                    case 3:
                        # theme
                        ox, oy = s.size
                        xs = ys = min(ox / 2, oy / 2)
                        xs *= 1.3
                        s.wop()
                        s.push(
                            'FileMan uses 12 main colors. Tap on a color to edit it. Press outside to cancel.', du=6)
                        o = w.get_screen_space_center()

                        def nuke():
                            cw(p, transition='out_scale')
                            s.laz()
                            s.push('Cancelled! Nothing was saved')
                        p = cw(parent=zw('overlay_stack'), scale_origin_stack_offset=o, size=(
                            xs, ys), stack_offset=(-100, 0), background=False, transition='in_scale', on_outside_click_call=nuke)
                        bw(parent=p, size=(xs+200, ys), bg='empty')
                        s.killme.append(p)
                        iw(parent=p, size=((xs+200) * 1.2, ys * 1.2), texture=gt('softRect'),
                           opacity=[0.3, 0.7][s.amoled], position=(-xs * 0.1, -ys * 0.1), color=s.COL5)
                        iw(parent=p, texture=gt('white'), color=s.COL5,
                           opacity=0.7, size=(xs + 200, ys))
                        temp_colors, scl, sl = [getattr(s, f'COL{i}') for i in range(12)], [
                            0, 0, 0, 0], 0
                        kids, nubs, grad = [], [], []

                        def save():
                            if var('col') == temp_colors:
                                s.btw('At least change a color blud')
                                return
                            var('col', temp_colors)
                            GUN()
                            cw(p, transition='out_scale')
                            s.__class__.loadc()
                            s.bye()
                            SM('Reopen FileMan to see changes!')

                        def update_previews():
                            f3()
                            f4()
                            c = temp_colors[sl]
                            obw(kids[sl], color=c, textcolor=INV(c))

                        def f3():
                            [iw(l, position=(xs + scl[k] * ps - 16, 39 + qs * 5 - (qs) * k))
                                for k, l in enumerate(nubs)]

                        def f4():
                            c = temp_colors[sl]
                            [obw(l, color=(c[0] * (k / 19), c[1] * (k / 19), c[2] * (k / 19)))
                             for k, l in enumerate(grad)]

                        def f2(k, l):
                            nonlocal scl
                            scl[k] = l
                            val = l / 19.0
                            if k < 3:
                                c_list = list(temp_colors[sl])
                                c_list[k] = val
                                temp_colors[sl] = new_color = tuple(c_list)
                                scl[3] = int(max(new_color) * 19)
                            elif k == 3:
                                c = temp_colors[sl]
                                current_max = max(c)
                                if current_max > 0:
                                    scale = val / current_max
                                    temp_colors[sl] = new_color = (
                                        c[0] * scale, c[1] * scale, c[2] * scale)
                                    scl[:3] = [int(x * 19) for x in new_color]
                            update_previews()

                        def f(z, sh=0):
                            nonlocal sl, scl
                            [obw(_, label='') for _ in kids]
                            obw(kids[z], label=cs(sc.DPAD_CENTER_BUTTON))
                            sl = z
                            if not sh:
                                s.snd('deek')
                            c = temp_colors[sl]
                            scl[:3] = [int(x * 19) for x in c]
                            scl[3] = int(max(c) * 19) if any(c) else 0
                            update_previews()
                        bs, qs, ps = (ys - 60) / 3, (ys - 60) / 6, 9
                        for k in range(4):
                            for l in range(20):
                                ah = l / 19.0
                                b = obw(
                                    parent=p, position=(xs + l * ps, 47 + qs * 5 - qs * k), size=(ps + 2, qs / 2), label='', texture=gt('white'), enable_sound=False, on_activate_call=CallPartial(f2, k, l),
                                    color=((ah, 0, 0) if k < 1 else (0, ah, 0) if k <
                                           2 else (0, 0, ah) if k < 3 else (ah, ah, ah))
                                )
                                if k == 3:
                                    grad.append(b)
                        nubs = [iw(parent=p, size=(35, 35), texture=gt('nub'),
                                   color=(10, 10, 10), opacity=0.4) for _ in range(4)]
                        for x in range(4):
                            for y in range(3):
                                z = x * 3 + y
                                c = temp_colors[z]
                                kids.append(bw(parent=p, position=(20 + (bs + 10) * x, 20 + (bs + 10) * y),
                                            size=(bs, bs), color=c, textcolor=INV(c), oac=CallPartial(f, z)))
                        bw(parent=p, position=(xs + 5, 24 + qs),
                           size=(172, qs - 2), label='Save', oac=save)

                        def reset():
                            mem = COL()
                            if mem == temp_colors:
                                s.btw("Reset what? It's already at default")
                                return
                            for i, m in enumerate(mem):
                                temp_colors[i] = m
                            update_previews()
                            GUN()
                            s.push('Restored default colors! now press save')
                        bw(parent=p, position=(xs + 5, 18.5),
                           size=(172, qs - 3), label='Reset', oac=reset)
                        f(0, sh=1)
            case 2:
                match j:
                    case 0:
                        if s.clpm is not None:
                            s.btw("You're already in the middle of something")
                            return
                        c = var('cwd')
                        n = os.path.join(c, 'new_file')
                        while os.path.exists(n):
                            n += '_again'
                        try:
                            Path(n).touch()
                        except PermissionError:
                            s.btw('Permission denied!')
                            return
                        except Exception as ex:
                            s.btw(str(ex))
                            return
                        # rename
                        s.fresh(sl=n, pren=(True, True))
                    case 1:
                        if s.clpm is not None:
                            s.btw("You're already in the middle of something")
                            return
                        c = var('cwd')
                        n = os.path.join(c, 'new_folder')
                        while os.path.exists(n):
                            n += '_again'
                        try:
                            os.mkdir(n)
                        except PermissionError:
                            s.btw('Permission denied!')
                            return
                        except Exception as ex:
                            s.btw(str(ex))
                            return
                        # rename
                        s.fresh(sl=n, pren=(True, False))

    def edfile_s(s):
        da = []
        for _ in s.edfile_k:
            da.append(tw(query=_)+'\n')
        n = len(da)
        h = s.sl[1]
        try:
            with open(h, 'w') as f:
                f.writelines(da)
        except Exception as e:
            s.btw(str(e))
        else:
            GUN()
            ss = ['', 's'][n != 1]
            s.push(f'Wrote {n} line'+ss)
        s.edfile_bye(True)

    def edfile(s):
        da = []
        h = s.sl[1]
        try:
            with open(h, 'r') as f:
                for _ in f.readlines():
                    da.append(_.rstrip('\n'))
        except Exception as e:
            s.btw(str(e))
            return
        s.push('', du=0)
        cw(s.kmep, transition='out_right')
        s.wop()
        s.killme.clear()
        for _ in getattr(s, 'edfile_k', []):
            _.delete()
        s.edfile_k = []
        xs, ys = s.size
        p = cw(
            parent=zw('overlay_stack'),
            size=(xs, ys),
            background=False,
            transition='in_left'
        )
        s.killme.append(p)
        iw(
            parent=p,
            size=(xs*1.2, ys*1.2),
            texture=gt('softRect'),
            opacity=[0.1, 0.3][s.amoled],
            position=(-xs*0.1, -ys*0.1),
            color=s.COL5
        )
        iw(
            parent=p,
            texture=gt('white'),
            color=s.COL5,
            opacity=0.8,
            size=(xs, ys)
        )
        bw(
            parent=p,
            position=(xs-135, ys-70),
            label='Save',
            size=(110, 50),
            text_scale=0.8,
            oac=s.edfile_s
        )
        c = s.__class__
        s.edfile_bye = lambda b: (
            cw(p, transition='out_left'),
            s.act(0, 5, zap=2),
            s.laz(),
            b or s.push('Nothing was saved!')
        )
        b = bw(
            parent=p,
            position=(20, ys-70),
            label=cs(sc.BACK),
            size=(50, 50),
            text_scale=0.8,
            oac=CallPartial(s.edfile_bye, False)
        )
        cw(p, cancel_button=b)
        ix = xs-250
        iw(
            parent=p,
            texture=gt('white'),
            color=s.COL1,
            position=(90, ys-72),
            size=(ix, 54),
            opacity=0.5
        )
        tw(
            parent=p,
            h_align='center',
            v_align='center',
            position=(xs/2-65, ys-60),
            text=os.path.basename(h),
            maxwidth=ix-50
        )
        fxs = xs-40
        fys = ys-110
        iw(
            parent=p,
            texture=gt('white'),
            color=s.COL1,
            opacity=0.5,
            position=(20, 20),
            size=(fxs, fys)
        )
        if not da:
            return
        n = len(da)
        p2 = sw(
            size=(fxs, fys),
            parent=p,
            position=(20, 20),
            border_opacity=0,
            color=s.COL5
        )
        rys = 30*n
        p3 = cw(
            background=False,
            size=(fxs, rys),
            parent=p2
        )
        p4 = hsw(
            parent=p3,
            border_opacity=0,
            size=(fxs, rys)
        )
        rxs = max(GSW(max(da, key=GSW)+' '*5), fxs)
        p5 = cw(
            background=False,
            parent=p4,
            size=(rxs, rys)
        )
        for i, l in enumerate(da):
            s.edfile_k.append(tw(
                editable=True,
                parent=p5,
                position=(20, rys-i*30-35),
                size=(rxs, 30),
                text=l,
                glow_type='uniform',
                allow_clear_button=False,
                maxwidth=rxs
            ))
        tl = tw(
            text='',
            position=(0, rys-60),
            parent=p5
        )
        cw(p5, visible_child=tl)

    def surt(s, _, p):
        if _ == s.sorti:
            s.btw('Already sorted by '+SRT()[_]+'!')
            return
        s.sorti = _
        GUN()
        cw(p, transition='out_scale')
        s.fresh(sl=s.sl[1])

    def statbye(s, p, gcen):
        try:
            cen = gcen()
        except:
            p.delete()
        else:
            cw(p, transition='out_scale', scale_origin_stack_offset=cen)
        s.laz()
        s.statda = None
        s.statl = []
        s.statp = 0

    def itw(s):
        PYTHON_KEYWORDS = {
            'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue', 'def',
            'del', 'elif', 'else', 'except', 'False', 'finally', 'for', 'from',
            'global', 'if', 'import', 'in', 'is', 'lambda', 'None', 'nonlocal',
            'not', 'or', 'pass', 'raise', 'return', 'True', 'try', 'while', 'with', 'yield'
        }
        PYTHON_BUILTINS = {
            'abs', 'all', 'any', 'ascii', 'bin', 'bool', 'bytearray', 'bytes', 'callable',
            'chr', 'classmethod', 'compile', 'complex', 'delattr', 'dict', 'dir', 'divmod',
            'enumerate', 'eval', 'exec', 'filter', 'float', 'format', 'frozenset', 'getattr',
            'globals', 'hasattr', 'hash', 'help', 'hex', 'id', 'input', 'int', 'isinstance',
            'issubclass', 'iter', 'len', 'list', 'locals', 'map', 'max', 'memoryview',
            'min', 'next', 'object', 'oct', 'open', 'ord', 'pow', 'print', 'property',
            'range', 'repr', 'reversed', 'round', 'set', 'setattr', 'slice', 'sorted',
            'staticmethod', 'str', 'sum', 'super', 'tuple', 'type', 'vars', 'zip'
        }
        OPERATORS = {'+', '-', '*', '/', '%', '=', '!', '<', '>', '&', '|', '^', '~'}
        BRACKETS = {'(', ')', '{', '}', '[', ']', ':', ',', '.'}

        s.COL_KEYWORD = getattr(s, 'COL_KEYWORD', (1.5, 0.9, 0.4))
        s.COL_BUILTIN = getattr(s, 'COL_BUILTIN', (0.7, 1.2, 1.8))
        s.COL_STRING = getattr(s, 'COL_STRING', (0.5, 1.5, 0.5))
        s.COL_NUMBER = getattr(s, 'COL_NUMBER', (1.2, 1.2, 0.5))
        s.COL_OPERATOR = getattr(s, 'COL_OPERATOR', (1.5, 1.5, 1.5))
        s.COL_BRACKET = getattr(s, 'COL_BRACKET', (0.9, 0.9, 0.9))
        s.COL_END_MARKER = getattr(s, 'COL_END_MARKER', (1.8, 0.6, 0.6))

        da = s.statda
        end_marker = f'[End of chunk | Press {cs(sc.FAST_FORWARD_BUTTON)}]'
        if len(da) > s.stat:
            if len(da) > s.statp + int(s.stat / 2):
                da = da[s.statp:s.stat + s.statp] + end_marker
            else:
                da = da[s.statp:s.stat + s.statp]
        az = sum(s.statl)
        lines = [_ for _ in da.splitlines(True)]
        zc = len(str(az + len(lines)))
        ah = '\\n'
        da = ah.join([f"{str(i+1+az).zfill(zc)} | {_.rstrip()}" for i, _ in enumerate(lines)])
        z = len(da)
        p0 = s.statp0
        fxs, fys = s.statsz
        [_.delete() for _ in s.statkids]
        s.statkids.clear()
        hh = 35
        m = max(da.replace('\\n', '') or ' ', key=GSW)
        l = GSW(str(m)) / 1.5
        l = max(15, l)
        l = min(l, 20)
        das = da.split('\\n')
        mm = len(max(das, key=len) or '')
        ldas = len(das)
        s.statl.append(ldas-1)
        rxs = max(l * mm + 30, fxs)
        rys = max(hh * ldas, fys - 15)
        pos = (0, rys - 40)
        po = list(pos)
        q0 = cw(parent=p0, size=(fxs, rys), background=False)
        p1 = hsw(parent=q0, size=(fxs, rys), border_opacity=0)
        q1 = cw(parent=p1, background=False, size=(rxs, fys))
        s.statkids += [q0, p1, q1]

        i = 0
        nc = 0
        in_triple_comment = False
        triple_quote_char = None
        is_first_char_offset_applied = False
        off = zc + 3
        try:
            mud = 0
            try:
                line_end = da.find('\\n', off)
                if line_end == -1:
                    line_end = len(da)
                first_line = da[off:line_end]
                if '#' in first_line:
                    mud = 1
            except IndexError:
                mud = 0
        except IndexError:
            mud = 0

        while i < z:
            if not in_triple_comment and not mud and da.startswith(end_marker, i):
                if not is_first_char_offset_applied:
                    po[0] -= l * 1.5
                    is_first_char_offset_applied = True
                for c in end_marker:
                    big = nc < zc
                    po[0] += l
                    s.statkids.append(tw(text=c, position=(
                        po[0], po[1] - (3 if big else 0)), h_align='center', v_align='top', parent=q1, big=big, color=s.COL_END_MARKER))
                    nc += 1
                i += len(end_marker)
                continue

            if i + 2 < z and da[i:i+3] in ('"'*3, "'"*3):
                chunk = da[i:i+3]
                if not in_triple_comment or chunk == triple_quote_char * 3:
                    if not is_first_char_offset_applied:
                        po[0] -= l * 1.5
                        is_first_char_offset_applied = True
                    if not in_triple_comment:
                        in_triple_comment = True
                        triple_quote_char = chunk[0]
                    else:
                        in_triple_comment = False
                        triple_quote_char = None
                    for _ in range(3):
                        big = nc < zc
                        po[0] += l
                        s.statkids.append(tw(text=da[i], position=(
                            po[0], po[1] - (3 if big else 0)), h_align='center', v_align='top', parent=q1, big=big, color=s.COL3 if big else s.COL0))
                        nc += 1
                        i += 1
                    continue
            if i + 3 <= z and da[i] == '\\' and da[i+1:i+3] == ah:
                if not is_first_char_offset_applied:
                    po[0] -= l * 1.5
                    is_first_char_offset_applied = True
                big = nc < zc
                po[0] += l
                s.statkids.append(tw(text='\\', position=(
                    po[0], po[1] - (3 if big else 0)), h_align='center', v_align='top', parent=q1, big=big, color=s.COL_OPERATOR))
                nc += 1
                po[0] = pos[0] - l * 1.5
                po[1] -= hh
                nc = 0
                i += 3
                try:
                    mud = 0
                    if not in_triple_comment:
                        line_end = da.find('\\n', i)
                        if line_end == -1:
                            line_end = len(da)
                        current_line = da[i:line_end]
                        if '#' in current_line:
                            mud = 1
                except IndexError:
                    mud = 0
                continue
            if i + 1 < z and da[i:i+2] == ah:
                po[0] = pos[0]-l*1.5
                po[1] -= hh
                nc = 0
                try:
                    mud = 0
                    if not in_triple_comment:
                        try:
                            line_start = i + 2
                            line_end = da.find('\\n', line_start)
                            if line_end == -1:
                                line_end = len(da)
                            current_line = da[line_start:line_end]
                            if '#' in current_line:
                                mud = 1
                        except IndexError:
                            mud = 0
                except IndexError:
                    mud = 0
                i += 2
                continue

            if not is_first_char_offset_applied:
                po[0] -= l * 1.5
                is_first_char_offset_applied = True

            if in_triple_comment or mud:
                big = nc < zc
                color = (s.COL0 if big else s.COL3) if in_triple_comment else (
                    s.COL10 if big else s.COL11)
                po[0] += l
                s.statkids.append(tw(text=da[i], position=(
                    po[0], po[1] - (3 if big else 0)), h_align='center', v_align='top', parent=q1, big=big, color=color))
                nc += 1
                i += 1
                continue

            char = da[i]
            token = char
            token_color = s.COL2
            if char in ("'", '"'):
                k = i + 1
                while k < z and (da[k] != char or da[k-1] == '\\'):
                    k += 1
                token = da[i:k+1]
                token_color = s.COL_STRING
            elif char.isdigit() or (char == '.' and i + 1 < z and da[i+1].isdigit()):
                k = i
                while k < z and (da[k].isdigit() or da[k] == '.'):
                    k += 1
                token = da[i:k]
                token_color = s.COL_NUMBER
            elif char.isalpha() or char == '_':
                k = i
                while k < z and (da[k].isalnum() or da[k] == '_'):
                    k += 1
                token = da[i:k]
                if token in PYTHON_KEYWORDS:
                    token_color = s.COL_KEYWORD
                elif token in PYTHON_BUILTINS:
                    token_color = s.COL_BUILTIN
            elif char in OPERATORS:
                token_color = s.COL_OPERATOR
            elif char in BRACKETS:
                token_color = s.COL_BRACKET

            for c in token:
                big = nc < zc
                po[0] += l
                s.statkids.append(tw(text=c, position=(
                    po[0], po[1] - (3 if big else 0)), h_align='center', v_align='top', parent=q1, big=big, color=token_color))
                nc += 1
            i += len(token)

        cw(q0, visible_child=tw(parent=q0, text='', position=(0, rys)))
        cw(q1, visible_child=tw(parent=q1, text='', position=(0, rys)))

    def rst_angle(s, what):
        if what:
            s.rnd_y = 0
        else:
            s.rnd_x = 0
        [_.delete() for _ in s.killme]
        s.killme.clear()
        s.act(0, 5, zap=True, gay=s.last_gay)
        GUN()
        s.push(f"Resetted {['X', 'Y'][what]} angle to 0 degrees")

    def stata(s, i):
        if not s.oops:
            n = s.statp+s.stat*i
            ok = len(s.statda)
            if ok <= n:
                s.btw('Reached EOF!', du=1)
                return
            if n < 0:
                s.btw('Already at first chunk!', du=1)
                return
            s.snd('deek')
            s.statp = n
            if i < 0:
                [s.statl.pop(-1) for _ in [0, 0]]
            s.itw()
        elif s.msh:
            t = tw(query=s.rnd_t)
            if t.isdigit():
                t = int(t)
                if t > 0:
                    if t > 1000:
                        s.btw('Resolution too big!')
                    else:
                        s.rnd_r = t
            if i > 0:
                s.rnd_x += i*10
                if s.rnd_x < 0:
                    s.rnd_x = 360
                elif s.rnd_x > 360:
                    s.rnd_x = 0
                s.push(f'Rendering X angle at {s.rnd_x} degrees')
            else:
                s.rnd_y += i*10
                if s.rnd_y < 0:
                    s.rnd_y = 360
                elif s.rnd_y > 360:
                    s.rnd_y = 0
                s.push(f'Rendering Y angle at {s.rnd_y} degrees')
            [_.delete() for _ in s.killme]
            s.killme.clear()
            s.act(0, 5, zap=True, gay=s.last_gay)
        else:
            s.btw('No buffers to cycle!')

    def ding(s, i, j):
        a = ['Small', '']
        x, y = a[i], a[j]
        s.snd('ding'+x)
        teck(0.1, gs('ding'+y).play)

    def beep(s, i, j):
        s.snd(f'raceBeep{str(i+1)}')
        teck(0.1, gs(f'raceBeep{str(j+1)}').play)

    def spy(s, f):
        if s.buf is None:
            return
        b = s.buf
        s.buf = None
        f(b)
        s.spyt = None

    def cancel(s):
        c = s.clp
        s.clp = None
        s.push('Cancelled!')
        s.snd('deek')
        s.fresh(skip=c != 4)

    def fresh(s, skip=False, sl=None, pren=(False, False)):
        if s.gn:
            return
        rx, ry = res()
        z = s.size = (rx*0.8, ry*0.8)
        x, y = z
        # root
        cw(s.p, size=z)
        iw(s.bg, size=z)
        obw(s.bg2, size=z)
        iw(s.rect, size=(x*1.2, y*1.2), position=(-x*0.1, -y*0.1))
        # cover
        iw(s.coverbg, size=(x-40, y-270))
        h = (x-80)
        f = y-191
        v = 18
        for i in range(3):
            e = h/[2, 3, 6][i]
            iw(s.docs[i], size=(e, 100), position=(v, f))
            tw(s.secs[i], position=(v+e/2-23, f+1))
            a = s.btns[i]
            l = int(len(a)/2)
            bh = (e-[6, 5, 4][i]*10-(l-1)*10)/l
            for j in range(l):
                for k in [0, l]:
                    zz = bh
                    of = 20
                    ga = (
                        (i == k == 0 and s.clpm == j)
                        or
                        (i == 0 and j == 1 and k == 3 and s.clpm == 4)
                    )
                    if ga and s.clp:
                        zz -= 40
                        of -= 2
                    po = v+of+(bh+20)*j, f+60-30*bool(k)
                    ww = a[j+k]
                    obw(ww, position=po, size=(zz, 25))
                    if not ga:
                        if i == 1 and j == k == 0:
                            obw(ww, label=['Star', 'Unstar'][var('cwd') in var('star')])
                        elif i == 1 and j == 0 and k:
                            tw(s.fltxt, position=(po[0]-2, po[1]-2))
                            tw(s.flh, position=(po[0], po[1]-2), max_height=37, maxwidth=zz-42)
                            obw(s.gab2, position=(po[0]+zz-32, po[1]))
                            if s.flon:
                                obw(ww, size=(0, 0), label='')
                                tw(s.fltxt, size=(zz-38, 27))
                                tw(s.flh, text='' if s.rfl else 'Write something...')
                                obw(s.gab2, size=(bh-(zz-38), 25), label='X')
                                if not s.fltk:
                                    s.rflo = s.fltk = ''
                                    s.fltk = tuck(0.1, s.onfl, repeat=True)
                            else:
                                obw(ww, size=(zz, 25), label='Filter')
                                tw(s.fltxt, size=(0, 0), text='')
                                tw(s.flh, text='')
                                obw(s.gab2, size=(0, 0), label='')
                                s.rfl = s.rflo = s.fltk = None
                        continue
                    he = bool(s.clp)
                    obw(s.gab, position=(po[0]+zz+11, po[1]),
                        size=(bh-3-zz, 25), label=['', 'X'][he], selectable=he)
                    obw(ww, label=[['Copy', 'Move', 0, 0, 'Rename']
                        [s.clpm], ['Paste', 'Done'][s.clpm == 4]][he])
                    if not he:
                        s.clpm = None
            v += e+20
        # back
        f = y-70
        obw(s.bb, position=(20, f), size=(50, 50))
        # up
        obw(s.ub, position=(90, f), size=(50, 50))
        # url
        e = x - 398
        obw(s.urlbg, size=(e, 50), position=(195, f))
        tw(s.urlt, position=(180, y-60), maxwidth=x-370)
        # rf
        obw(s.rfb, position=(251+e, f), size=(50, 50))
        # pre
        obw(s.preb, position=(323+e, f), size=(50, 50))
        if skip:
            return
        s.coveri = 0.1
        s.spyt = tuck(0.05, lambda: s.spy(CallPartial(s._fresh, x, y, sl, pren)), repeat=True)
        aa = Thread(target=s.gfl)
        aa.daemon = True
        aa.start()

    def gfl(s):
        s.buf = s.gfull()

    def _fresh(s, x, y, sl, pren, fl, greet=False):
        s.coveri = -0.1
        # drop
        s.droc()
        # oke
        fly = 35
        sx, sy = x-37, y-230
        h = sx/6
        v = 30
        rat = [3, 1, 1, 1]
        for i, _ in enumerate(s.okes):
            j = rat[i]
            tw(_, position=(v+[30, 0][i != 0], sy-15))
            v += h*j
        # push
        s.rpush()
        # files
        p = s.yesp2
        for aa in [s.fkids, s.ftrash, s.fcons]:
            for ab in aa:
                ab.delete()
            aa.clear()
        [[i.delete() for i in j] for j in s.flkids]
        s.flkids.clear()
        u = s.rfl
        if s.flon and s.rfl:
            fl = [_ for _ in fl if (_ == '..') or (u in os.path.basename(_))]
            cur = s.sl[1]
            if cur:
                if cur in fl:
                    sl = cur
                else:
                    s.sl = (None, None)
        # yes
        rsy = len(fl)*fly
        sw(s.yesp1, size=(sx, sy-40))
        cw(s.yesp2, size=(sx, rsy))
        tw(s.lmao, position=(0, rsy))
        iw(s.yesbg, size=(sx-3, sy))
        iw(s.yesbg2, size=(sx, 40), position=(16, sy-20))
        # files
        for i, _ in enumerate(fl):
            if _ == sl:
                s.sl = (i, _)
            v = 15
            hm = s.gdata(_)
            for k in range(4):
                j = rat[k]
                e = h*j
                ee = [30, 0][k != 0]
                po = (v+ee, rsy-fly-fly*i)
                t = tw(
                    parent=p,
                    size=(e-15-ee, fly),
                    position=po,
                    text=hm[k],
                    maxwidth=e-15-ee,
                    v_align='center',
                    selectable=True,
                    click_activate=True,
                    on_activate_call=CallPartial(s._sl, i, _, fl),
                    glow_type='uniform',
                    allow_clear_button=False,
                    color=s.COL2
                )
                if s.flon and u and not k:
                    ci = 0
                    bn = os.path.basename(_)
                    ret = []
                    while True:
                        nxt = bn.find(u, ci)
                        if nxt == -1:
                            break
                        bf = bn[:nxt]
                        ret.append(tw(
                            parent=p,
                            text=u,
                            position=(po[0]+GSW(bf), po[1]+3),
                            v_align='center'
                        ))
                        ci = nxt + len(u)
                    s.flkids.append(ret)
                if ee:
                    s.fcons.append(iw(
                        position=(po[0]-ee-8, po[1]+1),
                        texture=s.gtex(_),
                        size=(ee+1, ee+1),
                        parent=p
                    ))
                v += e
                if k:
                    s.ftrash.append(t)
                else:
                    s.fkids.append(t)
            if _ == sl:
                cw(s.yesp2, visible_child=t)
        s.slco(fl)
        if greet:
            s.ready()
        if pren[0]:
            s.act(0, 4, gay=pren[1])

    def onfl(s):
        s.rfl = tw(query=s.fltxt)
        if s.rfl != s.rflo:
            s.rflo = s.rfl
            s.fresh(sl=s.sl[1])

    def unfl(s):
        s.flon = False
        s.snd('deek')
        s.fresh(sl=s.sl[1])

    def gtex(s, _):
        ty = s.gtype(_)
        t = (
            'replayIcon' if _ == '..' else
            'folder' if os.path.isdir(_) else
            'tv' if ty == 'Replay' else
            'audioIcon' if ty == 'Audio' else
            'graphicsIcon' if ty == 'Texture' else
            'star' if ty == 'Mesh' else
            'achievementOutline' if ty == 'Font' else
            'file'
        )
        return gt(t)

    def slco(s, fl):
        if s.clp == 4:
            s.cancel()
        sli = s.sl[0]
        for i, g in enumerate(zip(fl, s.fkids, s.fcons)):
            _, w, r = g
            c = [(s.COL10, s.COL11), (s.COL8, s.COL9)][os.path.isdir(_)][sli == i]
            tw(w, color=c, editable=False)
            iw(r, color=c)
        for i, z in enumerate(s.flkids):
            for j in z:
                tw(j, color=[s.COL0, s.COL3][sli == i])

    def _sl(s, i, _, fl):
        if s.sl[0] == i:
            if os.path.isdir(_):
                s.cd(_)
            else:
                s.act(0, 5, gay=True)
            return
        s.sl = (i, _)
        s.slco(fl)

    def gdata(s, _):
        b = os.path.isdir(_)
        try:
            mt = DT.fromtimestamp(os.path.getmtime(_)).strftime('%m/%d/%Y %I:%M %p')
        except:
            mt = '?'
        try:
            sz = FMT(os.path.getsize(_))
        except:
            sz = '?'
        return (
            os.path.basename(_),
            s.gtype(_),
            '' if b else mt,
            '' if b else sz
        )

    def gtype(s, _):
        if os.path.isdir(_):
            return ['Folder', 'Parent'][_ == '..']
        f = 'File'
        h = guess_type(_)[0] or f
        if not '.' in _:
            return h.title()
        if h == f:
            return {
                'brp': 'Replay',
                'bob': 'Mesh',
                'cob': 'Mesh',
                'ogg': 'Audio',
                'ktx': 'Texture',
                'fdata': 'Font'
            }.get(_.split('.')[-1], f)
        else:
            return h.title()

    def gfull(s):
        c = var('cwd')
        h = ['..'] if os.path.dirname(c) != c else []
        if not os.access(c, os.R_OK):
            return h
        sort_key_map = {0: 1, 1: 2, 2: 3}
        sort_index = sort_key_map.get(s.sorti, 4)
        items_with_metadata = []
        try:
            with os.scandir(c) as it:
                for entry in it:
                    try:
                        _, item_type, date_modified_str, _ = s.gdata(entry.path)
                        try:
                            date_sortable = DT.strptime(
                                date_modified_str, '%m/%d/%Y %I:%M %p') if date_modified_str else DT.min
                        except ValueError:
                            date_sortable = DT.min
                        items_with_metadata.append(
                            (
                                entry.path,
                                entry.name.lower(),
                                item_type.lower(),
                                date_sortable,
                                entry.stat().st_mtime,
                                not entry.is_dir()
                            )
                        )
                    except OSError:
                        continue
        except OSError:
            return h
        sorted_list = sorted(items_with_metadata, key=lambda item: (item[5], item[sort_index]))
        final_paths = [item[0] for item in sorted_list]
        return h + final_paths

    def pre(s):
        s.wop()
        r = s._pre()
        xs = 200
        ys = 160
        pc = s.preb.get_screen_space_center()
        p = s.prep = cw(
            parent=zw('overlay_stack'),
            background=False,
            transition='in_scale',
            scale_origin_stack_offset=pc,
            on_outside_click_call=lambda: (cw(p, transition='out_scale'), s.laz()),
            size=(xs, ys),
            stack_offset=(pc[0]-xs/2+27, pc[1]-ys/2+27)
        )
        s.killme.append(p)
        iw(
            parent=p,
            size=(xs*1.2, ys*1.2),
            texture=gt('softRect'),
            opacity=[0.2, 0.55][s.amoled],
            position=(-xs*0.1, -ys*0.1),
            color=s.COL5
        )
        iw(
            parent=p,
            size=(xs, ys),
            texture=gt('white'),
            color=s.COL1,
            opacity=0.7
        )
        p2 = sw(
            parent=p,
            size=(xs, ys),
            color=s.COL5
        )
        rys = 30*len(r)
        p3 = cw(
            parent=p2,
            size=(xs, max(ys, rys)),
            background=False
        )
        for i, _ in enumerate(r):
            j, k = _
            tw(
                parent=p3,
                size=(xs, 30),
                position=(0, rys-30-30*i),
                maxwidth=xs-20,
                text=j,
                click_activate=True,
                selectable=True,
                glow_type='uniform',
                on_activate_call=CallPartial(s.pres, k)
            )

    def pres(s, k):
        GUN()
        cw(s.prep, transition='out_scale')
        s.cd(k)

    def _pre(s):
        e = app.env
        c = e.cache_directory
        d = os.path.dirname
        f = os.path.join(d(c), 'ballistica_files', 'ba_data')
        g = cs(sc.LOGO_FLAT)+' '
        return [
            *[(cs(sc.DPAD_CENTER_BUTTON)+' '+(os.path.basename(_) or _), _) for _ in var('star')],
            (g+'Mods', e.python_directory_user),
            (g+'Replays', rdir()),
            (g+'Config', e.config_directory),
            (g+'Cache', c),
            (g+'Files', f),
            (g+'Python', os.path.join(f, 'python'))
        ]

    def rf(s):
        s.snd('ding')
        s.fresh()
        c = var('cwd')
        s.push('Refreshed '+(os.path.basename(c) or c))

    def up(s):
        o = var('cwd')
        n = os.path.dirname(o)
        if o == n:
            s.eno = 2
            s.nah()
            s.snd('block')
            return
        s.cd(n)
        s.snd('deek')

    def glike(s):
        c = var('cwd')
        if not os.access(c, os.R_OK):
            s.eno = not os.access(c, os.X_OK)
            s.nah()
            return []
        a = os.listdir(c)
        f = []
        for _ in a:
            j = os.path.join(c, _)
            if os.path.isdir(j):
                f.append(j)
        r = [_ for _ in f if _.startswith(s.url)]
        return r

    def nah(s):
        if s.eno == s.leno:
            return
        s.leno = s.eno
        s.push([
            "I can't list files here! Write next folder name manually.",
            "I can't even enter there! Select another folder.",
            "Already reached root!"
        ][s.eno], color=s.enoc(), du=[3, 3, 2][s.eno])

    def enoc(s):
        return [
            s.COL7,
            s.COL4,
            s.COL2
        ][s.eno]

    def drop(s, i):
        if s.gn:
            return
        s.dro = i > 0
        s.droc()

    def droc(s):
        s.drol = s.glike()
        s.rdrop()

    def rdrop(s):
        if s.gn:
            return
        [_.delete() for _ in s.drkids]
        s.drkids.clear()
        l = len(s.drol)
        if not s.dro or not s.drol or (l == 1 and s.drol[0] == s.url):
            iw(s.drbg, size=(0, 0))
            sw(s.drp1, size=(0, 0))
            return
        x, y = s.size
        of = 20
        ys = 30*l+of
        fys = min(300, ys)
        yp = y-71-fys
        xs = x-325
        xp = 160
        iw(s.drbg, size=(xs, fys), position=(xp, yp))
        sw(s.drp1, size=(xs, fys), position=(xp, yp))
        cw(s.drp2, size=(xs, ys-of))
        for i, _ in enumerate(s.drol):
            p = (0, ys-30-30*i-of)
            s.drkids.append(tw(
                parent=s.drp2,
                position=p,
                text=_,
                color=s.COL9,
                selectable=True,
                click_activate=True,
                glow_type='uniform',
                on_activate_call=CallPartial(s.cd, _),
                size=(GSW(_), 30)
            ))
            s.drkids.append(tw(
                parent=s.drp2,
                position=p,
                text=s.url,
                color=s.COL4,
            ))

    def push(s, t, color=None, du=2):
        if s.gn:
            return
        s.rly = False
        s.rlydt = None
        tw(s.pusht, color=color or s.COL2)
        s.pushe = tuck(du, s.upush)
        s.pushi = 0.05
        s.pushq = t
        s.rpush()

    def upush(s):
        if s.gn:
            return
        s.pushi = -abs(s.pushi)
        s.pushq = ''
        s.rpush(1)

    def rpush(s, mode=0):
        if s.gn:
            return
        if mode:
            tw(s.pusht, text=s.pushq, color=s.COL2)
            return
        x = s.size[0]
        t = s.pushq
        w = GSW(t+' '*3)
        iw(s.pushbg, size=(w, 30), position=(x/2-w/2, 40))
        iw(s.pushbg2, size=(w*1.1, 30*1.2), position=((x/2-w/2)-w*0.05, (40)-30*0.1))
        tw(s.pusht, text=t, maxwidth=w*0.95, position=(x/2-25, 40))

    def fpush(s):
        if s.gn:
            return
        n = s.pusho + s.pushi
        if not (1 >= n >= 0):
            return
        s.pusho = n
        iw(s.pushbg, opacity=n)
        iw(s.pushbg2, opacity=[n*0.4, n][s.amoled])

    def urlbl(s):
        if s.gn:
            return
        if s.p.get_selected_child() not in [s.ub, s.drp2, s.drp1, s.urlbg]+s.drkids:
            s.urlbln = False
            if s.dro:
                s.drop(-1)
            return
        s.urlbln = not s.urlbln
        if not s.dro:
            s.drop(1)

    def ragequit(s):
        try:
            s.bye()
        except:
            pass

    def urlspy(s):
        if s.gn:
            return
        try:
            s.url = tw(query=s.urla)
        except:
            s.ragequit()
            return
        b1 = os.path.exists(s.url)
        b2 = os.path.isdir(s.url)
        g1 = os.access(var('cwd'), os.R_OK)
        g2 = os.access(s.url, os.X_OK)
        b = b1 and b2 and g1 and g2
        av = not b1 and g1 and not g2 and s.drol
        if b or av:
            s.eno = None
        q = s.url != s.urlo
        if q:
            s.droc()
        lurl = var('cwd')
        can = b1 and b2 and s.url != lurl
        if can:
            s.cd(s.url)
            lurl = s.url
        co = (
            s.COL2 if b else
            s.COL3 if av else
            s.COL6 if not b1 else
            s.enoc()
        )
        tw(s.urlt, text=s.url+[' ', '|'][s.urlbln or q], color=co)
        s.urlo = s.url
        if can or os.path.isdir(s.url):
            return
        # complete
        f = os.path.dirname(s.url)
        if not os.path.exists(f):
            return
        if f == lurl:
            return
        s.cd(f, dry=True)

    def cd(s, t, dry=False):
        if t == '..':
            t = os.path.dirname(var('cwd'))
        s.sl = (None, None)
        if s.flon and s.rfl:
            s.push("Filter is active! Press 'X' to cancel.", du=1.2, color=s.COL3)
        var('cwd', t)
        if s.eno != 1 and not os.access(t, os.X_OK):
            s.eno = 1
            s.nah()
        0 if dry else tw(s.urla, text=t)
        cw(s.yesp2, visible_child=s.lmao)
        s.fresh()

    def urled(s):
        if s.gn:
            return
        s.snd('deek')
        s.urla.activate()

    def wop(s):
        s.snd('powerup01')

    def laz(s):
        s.snd('laser')

    def bye(s):
        s.gn = True
        s.trash.clear()
        s.laz()
        s.main_window_back()
        s.__class__.clean()
        del s

    def snd(s, t):
        s.sn = gs(t)
        s.sn.play()
        teck(UF(0.13, 0.15), s.sn.stop)

    def bga(s):
        s.urlbln = False


def render(h, p, xs, ys, resolution=64, x_angle=0, y_angle=0):
    with open(h, 'rb') as f:
        data = f.read()
    vertices = []
    offset = 16
    best_vertices = []
    for stride in [12, 24, 32]:
        test_vertices = []
        test_offset = offset
        while test_offset + 12 <= len(data):
            try:
                import struct
                x, y, z = struct.unpack('<fff', data[test_offset:test_offset+12])
                if (all(abs(coord) < 1000 for coord in [x, y, z]) and
                        all(not (coord != coord) for coord in [x, y, z])):
                    test_vertices.append((x, y, z))
                test_offset += stride
            except struct.error:
                break
        if len(test_vertices) > len(best_vertices):
            best_vertices = test_vertices
    vertices = best_vertices
    if vertices and len(vertices) > 10:
        x_rad = radians(x_angle)
        y_rad = radians(y_angle)
        rotated_vertices = []
        cos_x, sin_x = cos(x_rad), sin(x_rad)
        cos_y, sin_y = cos(y_rad), sin(y_rad)
        for x, y, z in vertices:
            y1 = y * cos_x - z * sin_x
            z1 = y * sin_x + z * cos_x
            x2 = x * cos_y + z1 * sin_y
            z2 = -x * sin_y + z1 * cos_y
            rotated_vertices.append((x2, y1, z2))
        vertex_xs = [v[0] for v in rotated_vertices]
        vertex_ys = [v[1] for v in rotated_vertices]
        vertex_zs = [v[2] for v in rotated_vertices]
        min_x, max_x = min(vertex_xs), max(vertex_xs)
        min_y, max_y = min(vertex_ys), max(vertex_ys)
        min_z, max_z = min(vertex_zs), max(vertex_zs)
        range_x = max_x - min_x
        range_y = max_y - min_y
        range_z = max_z - min_z
        if range_x > 0 and range_y > 0:
            grid_size = resolution
            occupancy_grid = {}
            depth_grid = {}
            for vx, vy, vz in rotated_vertices:
                grid_x = int((vx - min_x) / range_x * (grid_size - 1))
                grid_y = int((vy - min_y) / range_y * (grid_size - 1))
                key = (grid_x, grid_y)
                occupancy_grid[key] = True
                if range_z > 0:
                    normalized_depth = (vz - min_z) / range_z
                else:
                    normalized_depth = 0.5
                depth_grid[key] = normalized_depth
            filled_grid = dict(occupancy_grid)
            if occupancy_grid:
                occupied_xs = [k[0] for k in occupancy_grid.keys()]
                occupied_ys = [k[1] for k in occupancy_grid.keys()]
                bound_min_x, bound_max_x = min(occupied_xs), max(occupied_xs)
                bound_min_y, bound_max_y = min(occupied_ys), max(occupied_ys)
                for scan_y in range(bound_min_y, bound_max_y + 1):
                    line_cells = [
                        (x, scan_y) for x in range(bound_min_x, bound_max_x + 1)
                        if (x, scan_y) in occupancy_grid
                    ]
                    if len(line_cells) >= 2:
                        line_cells.sort(key=lambda cell: cell[0])
                        left_x = line_cells[0][0]
                        right_x = line_cells[-1][0]
                        for fill_x in range(left_x, right_x + 1):
                            fill_key = (fill_x, scan_y)
                            if fill_key not in filled_grid:
                                depth_ratio = (fill_x - left_x) / max(1, right_x - left_x)
                                left_depth = depth_grid.get((left_x, scan_y), 0.5)
                                right_depth = depth_grid.get((right_x, scan_y), 0.5)
                                interpolated_depth = left_depth + \
                                    (right_depth - left_depth) * depth_ratio
                                filled_grid[fill_key] = True
                                depth_grid[fill_key] = interpolated_depth
            if filled_grid:
                center_x = xs // 2
                center_y = ys // 2
                max_range = max(range_x, range_y)
                scale = min(xs, ys) * 0.8 / max_range
                pixel_size = max(1, int(scale / grid_size * 2))
                for (gx, gy), _ in filled_grid.items():
                    world_x = min_x + (gx / (grid_size - 1)) * range_x
                    world_y = min_y + (gy / (grid_size - 1)) * range_y
                    scaled_x = (world_x - (min_x + max_x) / 2) * scale
                    scaled_y = (world_y - (min_y + max_y) / 2) * scale
                    x = int(center_x + scaled_x - pixel_size // 2)
                    y = int(center_y + scaled_y - pixel_size // 2)
                    depth = depth_grid.get((gx, gy), 0.5)
                    brightness = 0.3 + depth * 0.7
                    r = brightness
                    g = brightness
                    b = brightness
                    if 0 <= x < xs - pixel_size and 0 <= y < ys - pixel_size:
                        iw(
                            parent=p,
                            position=(x+20, y+20),
                            size=(pixel_size, pixel_size),
                            texture=gt('white'),
                            color=(r, g, b)
                        )


def UI(): return app.ui_v1


def SCL(a, b, c=None): return [a, b, c][UI().uiscale.value] or b
def GSW(t): return strw(t, suppress_warning=True)
def GSH(t): return strh(t, suppress_warning=True)


def FMT(size): return (
    f"{size / 1024**3:.1f} GB" if size >= 1024**3 else (
        f"{size / 1024**2:.1f} MB" if size >= 1024**2 else (
            f"{size / 1024:.1f} KB" if size >= 1024 else f"{size} B"))
)
def GUN(): return gs('gunCocking').play()


def _snake(n):
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', n).lower()


def _find(kind, name):
    n = _snake(os.path.splitext(name)[0])
    for w in (_CMA, _UIA, _CLA):
        grp = getattr(w, kind, None)
        h = getattr(grp, n, None) if grp is not None else None
        if h is not None and callable(getattr(h, 'get', None)):
            return h


def gt(n):
    h = _find('textures', n)
    if h is None:
        raise KeyError(f'No texture asset named {n!r}')
    return h.get()


def gs(n):
    h = _find('audio', n)
    if h is None:
        raise KeyError(f'No sound asset named {n!r}')
    return h.get()


def HAST(bn): return _find('textures', bn) is not None
def HASA(bn): return _find('audio', bn) is not None


def SRT(): return ['Name', 'Type', 'Date Modifed', 'Size']
def INV(c): return ((1-c[0])*2, (1-c[1])*2, (1-c[2])*2)


def COL(): return [
    (0.5, 0.5, 0),
    (0.17, 0.17, 0.17),
    (1, 1, 1),
    (1, 1, 0),
    (0.6, 0.6, 0.6),
    (0, 0, 0),
    (1, 0, 0),
    (1, 0, 1),
    (0.5, 0.25, 0),
    (1, 0.5, 0),
    (0, 0.5, 0.5),
    (0, 1, 1)
]


def var(s, v=None):
    cfg = app.config
    s = 'fm_'+s
    return cfg.get(s, v) if v is None else (cfg.__setitem__(s, v), cfg.commit())


def con(v, t):
    if var(v) is None:
        var(v, t)


con('cwd', os.getcwd())
con('star', [])
con('col', COL())

f = SUB.on_screen_size_change
SUB.on_screen_size_change = lambda *a, **k: (FileMan.resize(), f(*a, **k))
bw = lambda *a, color=None, textcolor=None, oac=None, bg='white', label='', **k: obw(
    *a,
    on_activate_call=oac,
    texture=gt(bg),
    label=label,
    enable_sound=False,
    color=color or FileMan.COL1,
    textcolor=textcolor or FileMan.COL2,
    **k
)

# brobord collide grass
# ba_meta require api 9
# ba_meta export babase.Plugin


class byBordd(Plugin):
    def __init__(s): return FileMan.loadc()
    def on_app_running(s): return teck(0.1, s.kang)
    def on_reload(s): return None

    def post_reload(s):
        for _ in FileMan.INS:
            _.sweep()
            _.bye()

    def kang(s):
        from dataclasses import replace
        from typing import override
        import bauiv1lib.settings.allsettingsdocui as sd
        import bacommon.docui.v2 as dui2
        from bacommon.docui.routes import PressSound
        from bacommon.langstr import LangStrSpecValue
        from bauiv1 import _classicassets as cla
        from babase import UIScale
        ACT = 'fileman'
        Base = sd.AllSettingsController

        class FileManSettingsController(Base):
            @override
            def fulfill_route(self, route):
                resp = super().fulfill_route(route)
                row = resp.page.rows[0]
                if app.ui_v1.uiscale is not UIScale.SMALL:
                    row.layout = dui2.ButtonRowLayout.FIXED
                t = row.buttons[-1]
                icon, label = t.decorations
                row.buttons.append(replace(
                    t,
                    widget_id=ACT,
                    selected=False,
                    action=dui2.Local(immediate_local_action=ACT),
                    decorations=[
                        replace(icon, texture=cla.textures.folder),
                        replace(label, text=LangStrSpecValue.literal('File Manager'))
                    ]
                ))
                return resp

            @override
            def get_local_action_press_sound(self, name):
                if name == ACT:
                    return PressSound.SWISH
                return super().get_local_action_press_sound(name)

            @override
            def local_action(self, action):
                if action.name != ACT:
                    return super().local_action(action)
                w = action.window
                if not w.main_window_has_control():
                    return
                w.main_window_replace(lambda: FileMan(action.widget))
        sd.AllSettingsController = FileManSettingsController
