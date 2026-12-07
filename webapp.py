"""
EazySD: native Mac window (pywebview) around the web UI in ui/.

The UI calls the methods of `Api` through window.pywebview.api.*.
Long jobs (scan thumbnails, import, batch proxies) run on threads and post
event dicts to one queue; the UI collects them with poll().
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import logging.handlers
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional

import importer as I

APP_VERSION = "1.1.0"
RELEASES_API = "https://api.github.com/repos/pbmediatools/eazysd/releases/latest"
MAX_DESTINATIONS = 3
LUCID_VOLUMES = ('pbmedia',)
# Where the folder picker opens for a drive suggestion (pick the client folder inside it)
PICKER_START = {'pbmedia': '/Volumes/pbmedia/production/Clients'}

SETTINGS_PATH = Path.home() / 'Library' / 'Application Support' / 'EazySD' / 'settings.json'
LOG_PATH = Path.home() / 'Library' / 'Logs' / 'EazySD' / 'eazysd.log'

PERMISSION_HELP = ('macOS is blocking EazySD from reading it. Open System Settings › Privacy & Security › '
                   'Files and Folders › EazySD and turn on "Removable Volumes" (and "Desktop Folder" or '
                   '"Documents Folder" if your footage is there), then try again.')

log = logging.getLogger('eazysd')


def _setup_logging() -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2)
        h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    except OSError:
        pass
THUMB_DIR = Path(tempfile.gettempdir()) / 'eazysd_thumbs_v2'
STRIP_FRAMES = 30          # frames pulled from a clip for skimming in the preview

DEFAULT_SETTINGS = {
    'destinations': [],
    'project': '',
    'proxy': {'enabled': True, 'format': 'ProRes Proxy', 'resolution': '720p'},
    'duplicates': 'skip',
    'sort': 'date',
    'batch': {'recurse': True, 'format': 'ProRes Proxy', 'resolution': '720p'},
}


def resource_path(rel: str) -> str:
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def _parse_version(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.lstrip('vV').split('.'))
    except ValueError:
        return (0,)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def describe_location(path: str) -> dict:
    """A friendly name + subtitle for a destination folder, plus free space."""
    p = Path(path)
    parts = p.parts
    if len(parts) >= 3 and parts[1] == 'Volumes':
        name = parts[2]
        rest = '/'.join(parts[3:])
        sub = rest or 'Whole drive'
    else:
        name = p.name or str(p)
        home = str(Path.home())
        parent = str(p.parent)
        sub = '~' + parent[len(home):] if parent.startswith(home) else parent
    kind = 'cloud' if ('lucid' in path.lower() or name.lower() in LUCID_VOLUMES) else (
        'drive' if parts[1:2] == ('Volumes',) else 'folder')
    try:
        free = shutil.disk_usage(p).free
        ok = p.is_dir() and os.access(p, os.W_OK)
    except OSError:
        free, ok = None, False
    return {'path': str(p), 'name': name, 'sub': sub, 'free': free, 'kind': kind, 'available': ok}


def _fmt_free(n: int) -> str:
    return f'{n / 1e12:.1f} TB' if n >= 1e12 else f'{n / 1e9:.0f} GB'


def _mount_of(path: Path) -> Optional[Path]:
    parts = path.parts
    if len(parts) >= 3 and parts[1] == 'Volumes':
        return Path('/', 'Volumes', parts[2])
    return None


def _shot_time(st: os.stat_result) -> float:
    return getattr(st, 'st_birthtime', st.st_mtime)


def _format_line(info: dict) -> str:
    bits = []
    if info.get('width') and info.get('height'):
        bits.append(f"{info['width']}×{info['height']}")
    fps = info.get('fps')
    if fps:
        bits.append(f"{fps:g}p" if abs(fps - round(fps)) < 0.01 else f"{fps:.2f}p")
    pf = info.get('pix_fmt') or ''
    depth = '10-bit' if '10' in pf else ('12-bit' if '12' in pf else ('8-bit' if pf else ''))
    chroma = '4:2:2' if '422' in pf else ('4:4:4' if '444' in pf else ('4:2:0' if pf else ''))
    if depth:
        bits.append(f"{depth} {chroma}".strip())
    return ' · '.join(bits)


def probe_details(path: Path) -> dict:
    """Duration, size, frame rate and pixel format for the clip inspector."""
    try:
        r = subprocess.run(
            [I.FFPROBE_PATH, '-v', 'error', '-show_entries',
             'format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,channels',
             '-of', 'json', str(path)],
            capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        data = json.loads(r.stdout or '{}')
    except Exception:
        return {}
    streams = data.get('streams', [])
    v = next((s for s in streams if s.get('codec_type') == 'video'), {})
    audio = [s for s in streams if s.get('codec_type') == 'audio']
    fps = None
    try:
        n, d = (v.get('r_frame_rate') or '0/1').split('/')
        fps = float(n) / float(d) if float(d) else None
    except ValueError:
        pass
    try:
        duration = float(data.get('format', {}).get('duration') or 0)
    except ValueError:
        duration = 0.0
    info = {
        'duration': duration,
        'width': v.get('width'), 'height': v.get('height'),
        'fps': fps, 'pix_fmt': v.get('pix_fmt'), 'codec': v.get('codec_name'),
        'channels': sum(int(a.get('channels') or 0) for a in audio),
    }
    info['format'] = _format_line(info)
    return info


def make_thumb(src: Path, key: str) -> Optional[str]:
    """480-wide JPEG thumbnail as a data: URI (cached on disk)."""
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    out = THUMB_DIR / f'{key}.jpg'
    if not out.exists():
        ext = src.suffix.lower()
        try:
            if ext in {'.jpg', '.jpeg', '.png', '.bmp', '.tiff', '.tif'}:
                from PIL import Image, ImageOps
                with Image.open(src) as img:
                    img = ImageOps.exif_transpose(img)
                    img.thumbnail((480, 480))
                    img.convert('RGB').save(str(out), 'JPEG', quality=82)
            else:
                seeks = [['-ss', '1'], []] if ext in I.VIDEO_EXTS else [[]]
                for ss in seeks:
                    subprocess.run([I.FFMPEG_PATH, '-nostdin', '-y', *ss, '-i', str(src),
                                    '-frames:v', '1', '-vf', 'scale=480:-2', '-q:v', '4',
                                    '-loglevel', 'error', str(out)],
                                   capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
                    if out.exists() and out.stat().st_size > 0:
                        break
        except Exception:
            return None
    if not out.exists() or out.stat().st_size == 0:
        return None
    return 'data:image/jpeg;base64,' + base64.b64encode(out.read_bytes()).decode('ascii')


def _strip_order(n: int) -> List[int]:
    """Coarse-to-fine order (0, n/2, n/4, 3n/4 ...) so skimming works before every frame is in."""
    order, seen, step = [], set(), n
    while step >= 1:
        for i in range(0, n, step):
            if i not in seen:
                seen.add(i); order.append(i)
        step //= 2
    order += [i for i in range(n) if i not in seen]
    return order


def make_strip_frame(src: Path, t: float, out: Path) -> Optional[str]:
    """One skim frame at time t (fast keyframe seek), as a data: URI."""
    # Keyframes only first (about 3x faster on long-GOP camera files, at most ~1 s off);
    # an exact decode if that finds nothing, e.g. right at the end of a clip.
    for fast in (True, False):
        if out.exists() and out.stat().st_size > 0:
            break
        try:
            subprocess.run([I.FFMPEG_PATH, '-nostdin', '-y', *(['-skip_frame', 'nokey'] if fast else []),
                            '-ss', f'{t:.3f}', '-i', str(src),
                            '-frames:v', '1', '-vf', 'scale=480:-2', '-q:v', '5', '-loglevel', 'error', str(out)],
                           capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        except Exception:
            continue
    if not out.exists() or out.stat().st_size == 0:
        return None
    return 'data:image/jpeg;base64,' + base64.b64encode(out.read_bytes()).decode('ascii')


# ---------------------------------------------------------------------------
# The API the web UI calls
# ---------------------------------------------------------------------------

class Api:
    def __init__(self):
        self._window = None
        self._events: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._settings = self._load_settings()
        self._clips: dict = {}              # id -> {'path': Path, 'kind': ...}
        self._source: Optional[Path] = None
        self._scan_gen = 0
        self._import_thread: Optional[threading.Thread] = None
        self._import_cancel = threading.Event()
        self._batch_thread: Optional[threading.Thread] = None
        self._batch_cancel = threading.Event()
        self._src_hash = ''
        self._strip_want: Optional[str] = None
        self._strip_pool = ThreadPoolExecutor(max_workers=3)

    # ---- settings -----------------------------------------------------------

    def _load_settings(self) -> dict:
        s = json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            saved = json.loads(SETTINGS_PATH.read_text())
            for k, v in saved.items():
                if isinstance(v, dict) and isinstance(s.get(k), dict):
                    s[k].update(v)
                else:
                    s[k] = v
        except (OSError, ValueError):
            pass
        s['destinations'] = [d for d in s.get('destinations', []) if isinstance(d, str)][:MAX_DESTINATIONS]
        return s

    def _save_settings(self) -> None:
        try:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = SETTINGS_PATH.with_suffix('.tmp')
            tmp.write_text(json.dumps(self._settings, indent=2))
            os.replace(tmp, SETTINGS_PATH)
        except OSError:
            pass

    def save_settings(self, partial: dict) -> dict:
        for k in ('project', 'duplicates', 'sort'):
            if k in partial:
                self._settings[k] = partial[k]
        for k in ('proxy', 'batch'):
            if isinstance(partial.get(k), dict):
                self._settings[k].update(partial[k])
        self._save_settings()
        return self._settings

    # ---- start-up -----------------------------------------------------------

    def init(self) -> dict:
        threading.Thread(target=self._check_update, daemon=True).start()
        return {
            'version': APP_VERSION,
            'settings': self._settings,
            'destinations': [describe_location(d) for d in self._settings['destinations']],
            'cards': I.list_cards(),
            'ffmpeg': os.path.isfile(I.FFMPEG_PATH),
            'formats': list(I.PROXY_FORMATS.keys()),
            'resolutions': list(I.PROXY_RESOLUTIONS.keys()),
        }

    def _check_update(self) -> None:
        try:
            req = urllib.request.Request(RELEASES_API, headers={'User-Agent': 'EazySD-updater'})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read())
            tag = data.get('tag_name', '')
            if _parse_version(tag) > _parse_version(APP_VERSION):
                self._events.put({'type': 'update', 'version': tag, 'url': data.get('html_url', '')})
        except Exception:
            pass

    def list_cards(self) -> list:
        return I.list_cards()

    def blocked_volumes(self) -> list:
        """Mounted volumes macOS won't let us look inside (privacy permission refused)."""
        out = []
        try:
            for v in Path('/Volumes').iterdir():
                if v.name.startswith('.') or v.is_symlink():
                    continue
                try:
                    next(v.iterdir(), None)
                except PermissionError:
                    out.append(v.name)
                except OSError:
                    pass
        except OSError:
            pass
        return out

    def log_js(self, message: str) -> bool:
        log.error('ui: %s', str(message)[:2000])
        return True

    def log_path(self) -> str:
        return str(LOG_PATH)

    # ---- dialogs --------------------------------------------------------------

    def _folder_dialog(self, start: str = '') -> Optional[str]:
        if self._window is None:
            return None
        import webview
        kind = getattr(getattr(webview, 'FileDialog', None), 'FOLDER', None) or webview.FOLDER_DIALOG
        res = self._window.create_file_dialog(kind, directory=start or '')
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else str(res)

    def choose_folder(self, start: str = '') -> Optional[str]:
        return self._folder_dialog(start)

    # ---- destinations ---------------------------------------------------------

    def destinations(self) -> list:
        return [describe_location(d) for d in self._settings['destinations']]

    def suggest_locations(self) -> list:
        """Connected drives to pick a destination on (each opens the folder picker)."""
        have = set(self._settings['destinations'])
        out = []
        try:
            vols = sorted(Path('/Volumes').iterdir())
        except OSError:
            vols = []
        for v in vols:
            try:
                if v.name.startswith('.') or v.is_symlink() or not v.is_dir() or I.is_card_root(v) or str(v) in have:
                    continue
                free = shutil.disk_usage(v).free
            except OSError:
                continue
            start = PICKER_START.get(v.name.lower(), '')
            start = start if start and Path(start).is_dir() else str(v)
            out.append({'path': str(v), 'start': start, 'title': v.name,
                        'sub': ('Choose the client folder in production/Clients' if start != str(v)
                                else f'Choose a folder on this drive · {_fmt_free(free)} free'),
                        'pick': True, 'kind': 'cloud' if v.name.lower() in LUCID_VOLUMES else 'drive'})
        return out[:4]

    def add_destination(self, path: Optional[str] = None, start: str = '') -> dict:
        if path is None:
            if not start:   # open where client folders live when LucidLink is connected
                start = next((p for p in PICKER_START.values() if Path(p).is_dir()), '/Volumes')
            path = self._folder_dialog(start)
            if not path:
                return {'ok': False, 'cancelled': True, 'destinations': self.destinations()}
        path = str(Path(path))
        dests = self._settings['destinations']
        if path in dests:
            return {'ok': False, 'error': 'That folder is already a destination.', 'destinations': self.destinations()}
        if len(dests) >= MAX_DESTINATIONS:
            return {'ok': False, 'error': f'You can copy to up to {MAX_DESTINATIONS} places.', 'destinations': self.destinations()}
        if not Path(path).is_dir():
            return {'ok': False, 'error': 'That folder no longer exists.', 'destinations': self.destinations()}
        dests.append(path)
        self._save_settings()
        return {'ok': True, 'destinations': self.destinations()}

    def remove_destination(self, path: str) -> list:
        self._settings['destinations'] = [d for d in self._settings['destinations'] if d != path]
        self._save_settings()
        return self.destinations()

    def open_existing(self, path: Optional[str] = None) -> dict:
        """Pick an existing project folder: its name becomes the project, its parent a destination."""
        if path is None:
            path = self._folder_dialog()
            if not path:
                return {'ok': False, 'cancelled': True}
        p = Path(path)
        name = p.name
        parent = str(p.parent)
        note = None
        if parent not in self._settings['destinations']:
            if len(self._settings['destinations']) < MAX_DESTINATIONS:
                self._settings['destinations'].append(parent)
            else:
                note = f'Remove a destination first: you can copy to up to {MAX_DESTINATIONS} places.'
        self._settings['project'] = name
        self._save_settings()
        return {'ok': True, 'project': name, 'note': note, 'destinations': self.destinations()}

    # ---- scanning ---------------------------------------------------------------

    def scan(self, path: str) -> dict:
        src = Path(path)
        log.info('scan %s', src)
        if not src.is_dir():
            return {'ok': False, 'error': 'That card or folder is no longer available.'}
        try:
            tagged = I.scan_media(src)
        except PermissionError as e:
            log.warning('scan permission denied: %s', e)
            return {'ok': False, 'error': PERMISSION_HELP}
        except OSError as e:
            log.exception('scan failed')
            return {'ok': False, 'error': f"Couldn't read the card: {e}"}
        log.info('scan found %d files', len(tagged))

        with self._lock:
            self._scan_gen += 1
            gen = self._scan_gen
            self._source = src
            self._clips = {}

        clips = []
        fp = hashlib.md5()
        for i, tf in enumerate(tagged):
            st = tf.source.stat()
            cid = f'c{i}'
            kind = 'video' if I.is_video(tf.source) else 'photo'
            self._clips[cid] = {'path': tf.source, 'kind': kind}
            fp.update(f'{tf.source}:{st.st_size}:{st.st_mtime}\n'.encode())
            try:
                rel = str(tf.source.parent.relative_to(src))
            except ValueError:
                rel = ''
            clips.append({
                'id': cid, 'name': tf.source.name, 'path': str(tf.source), 'folder': '' if rel == '.' else rel,
                'kind': kind, 'category': tf.category, 'size': st.st_size,
                'shot': _shot_time(st), 'mtime': st.st_mtime,
            })
        src_hash = fp.hexdigest()[:12]
        self._src_hash = src_hash

        mount = _mount_of(src)
        try:
            usage = shutil.disk_usage(mount or src)
            card = {'total': usage.total, 'used': usage.used}
        except OSError:
            card = {}
        name = (mount.name if mount else src.name) or str(src)

        threading.Thread(target=self._scan_extras, args=(gen, src_hash, list(self._clips.items())),
                         daemon=True).start()
        return {'ok': True, 'source': str(src), 'name': name, 'is_card': I.is_card_root(mount or src),
                'clips': clips, **card}

    def _scan_extras(self, gen: int, src_hash: str, items: list) -> None:
        """Thumbnails and clip details, posted as events as they finish."""
        def work(item):
            cid, c = item
            if gen != self._scan_gen:
                return
            data = make_thumb(c['path'], f'{src_hash}_{cid}')
            if data:
                self._events.put({'type': 'thumb', 'gen': gen, 'id': cid, 'data': data})
            if c['kind'] == 'video' and gen == self._scan_gen:
                info = probe_details(c['path'])
                if info:
                    self._events.put({'type': 'meta', 'gen': gen, 'id': cid, **info})

        # Videos first: they are what the table shows by default
        items.sort(key=lambda it: it[1]['kind'] != 'video')
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(work, items))

    # ---- skimming -------------------------------------------------------------------

    def filmstrip(self, cid: str) -> dict:
        """Start pulling STRIP_FRAMES frames across a clip; each arrives as a 'strip' event."""
        c = self._clips.get(cid)
        if not c or c['kind'] != 'video':
            return {'ok': False}
        info = I.probe_media(c['path']) or {}
        duration = info.get('duration') or 0.0
        if duration <= 0:
            return {'ok': False}
        self._strip_want = cid
        gen, key = self._scan_gen, f'{self._src_hash}_{cid}'
        n = STRIP_FRAMES
        # stay a little clear of the very end, where a seek can land past the last frame
        span = max(0.0, duration - min(0.25, duration * 0.05))

        def job(i: int):
            if gen != self._scan_gen or self._strip_want != cid:
                return     # selection moved on; frames already made stay cached
            data = make_strip_frame(c['path'], span * i / max(1, n - 1), THUMB_DIR / f'{key}_s{n}_{i}.jpg')
            if data:
                self._events.put({'type': 'strip', 'gen': gen, 'id': cid, 'i': i, 'data': data})

        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        for i in _strip_order(n):
            self._strip_pool.submit(job, i)
        return {'ok': True, 'count': n, 'duration': duration}

    def open_file(self, cid: str) -> bool:
        """Open a clip in its default app (QuickTime, IINA ...)."""
        c = self._clips.get(cid)
        if not c or not c['path'].exists():
            return False
        subprocess.Popen(['open', str(c['path'])])
        return True

    # ---- import -----------------------------------------------------------------

    def _session_from(self, payload: dict, dests: List[Path]) -> I.ImportSession:
        files = []
        for f in payload.get('files', []):
            c = self._clips.get(f.get('id'))
            if c is None:
                continue
            cat = f.get('category') if c['kind'] == 'video' else 'Stills'
            if cat not in I.CATEGORIES:
                cat = 'B-Roll' if c['kind'] == 'video' else 'Stills'
            files.append(I.TaggedFile(source=c['path'], category=cat))
        proxy = payload.get('proxy') or {}
        return I.ImportSession(
            project_name=I.sanitize_project_name(payload.get('project') or 'Project'),
            destinations=dests,
            tagged_files=files,
            sort_by='date' if payload.get('sort') == 'date' else 'name',
            on_duplicate='overwrite' if payload.get('duplicates') == 'overwrite' else 'skip',
            proxy=I.ProxySettings(
                enabled=bool(proxy.get('enabled')),
                format=proxy.get('format') if proxy.get('format') in I.PROXY_FORMATS else 'ProRes Proxy',
                resolution=proxy.get('resolution') if proxy.get('resolution') in I.PROXY_RESOLUTIONS else '720p',
                subfolder='Proxies',
            ),
        )

    def preview(self, payload: dict) -> dict:
        """New names each clip will get, without copying anything."""
        try:
            dests = [Path(d) for d in self._settings['destinations'] if Path(d).is_dir()]
            session = self._session_from(payload, dests)
            if not session.tagged_files:
                return {'ok': True, 'names': {}}
            groups = I.build_copy_plan(session, dests or [Path('/nonexistent-eazysd-preview')])
        except ValueError as e:
            return {'ok': False, 'error': str(e), 'names': {}}
        except OSError as e:
            return {'ok': False, 'error': str(e), 'names': {}}
        by_path = {str(c['path']): cid for cid, c in self._clips.items()}
        ext = I.PROXY_FORMATS[session.proxy.format][1]
        names = {}
        for g in groups:
            t = g[0]
            cid = by_path.get(str(t.source))
            if cid:
                sub = I.CATEGORIES[t.category]
                names[cid] = {
                    'new_name': t.new_name,
                    'folder': sub,
                    'proxy': f"{I.VIDEO_ROOT}/Proxies/{I.proxy_subpath(t.category).as_posix()}/{Path(t.new_name).stem}{ext}"
                             if I.is_video(t.source) else None,
                }
        return {'ok': True, 'names': names, 'project': session.project_name}

    def start_import(self, payload: dict) -> dict:
        if self._import_thread and self._import_thread.is_alive():
            return {'ok': False, 'error': 'An import is already running.'}
        problems = []
        try:
            project = I.sanitize_project_name(payload.get('project') or '')
        except ValueError:
            project = None
            problems.append('Give the project a name.')
        dests = [Path(d) for d in self._settings['destinations']]
        if not dests:
            problems.append('Add a destination to copy to.')
        missing = [str(d) for d in dests if not d.is_dir()]
        if missing:
            problems.append('These destinations are not connected:\n' + '\n'.join(missing))
        if not payload.get('files'):
            problems.append('There are no clips selected to import.')
        if self._source is not None and not self._source.is_dir():
            problems.append('The card was removed. Insert it again and rescan.')
        if problems:
            return {'ok': False, 'error': '\n\n'.join(problems)}

        payload = dict(payload, project=project)
        session = self._session_from(payload, dests)
        self._settings['project'] = project
        self._settings['proxy'].update({k: payload['proxy'][k] for k in ('enabled', 'format', 'resolution')
                                        if k in (payload.get('proxy') or {})})
        self._settings['duplicates'] = session.on_duplicate
        self._settings['sort'] = session.sort_by
        self._save_settings()

        self._import_cancel.clear()
        self._import_thread = threading.Thread(
            target=I.start_import, args=(session, self._events, self._import_cancel), daemon=True)
        self._import_thread.start()
        return {'ok': True, 'project': project,
                'total_bytes': sum(tf.source.stat().st_size for tf in session.tagged_files)}

    def stop_import(self) -> bool:
        self._import_cancel.set()
        return True

    # ---- batch proxies ----------------------------------------------------------

    def start_batch(self, payload: dict) -> dict:
        if self._batch_thread and self._batch_thread.is_alive():
            return {'ok': False, 'error': 'Proxies are already being made.'}
        src = Path(payload.get('source') or '')
        if not payload.get('source') or not src.is_dir():
            return {'ok': False, 'error': 'Choose a folder of clips first.'}
        out = Path(payload['output']) if payload.get('output') else None
        settings = I.ProxySettings(
            enabled=True,
            format=payload.get('format') if payload.get('format') in I.PROXY_FORMATS else 'ProRes Proxy',
            resolution=payload.get('resolution') if payload.get('resolution') in I.PROXY_RESOLUTIONS else '720p',
        )
        self._settings['batch'].update({'recurse': bool(payload.get('recurse', True)),
                                        'format': settings.format, 'resolution': settings.resolution})
        self._save_settings()
        self._batch_cancel.clear()
        self._batch_thread = threading.Thread(
            target=I.start_proxy_batch,
            args=(src, out, settings, self._events, self._batch_cancel, bool(payload.get('recurse', True))),
            daemon=True)
        self._batch_thread.start()
        return {'ok': True}

    def stop_batch(self) -> bool:
        self._batch_cancel.set()
        return True

    # ---- events -------------------------------------------------------------------

    def poll(self) -> list:
        out = []
        latest_progress = {}
        try:
            while len(out) < 800:
                ev = self._events.get_nowait()
                if ev.get('type') in ('proxy_progress', 'batch_proxy_progress'):
                    latest_progress[(ev['type'], ev['source'])] = ev   # keep only the newest
                    continue
                if ev.get('type') in ('thumb', 'meta', 'strip') and ev.get('gen') != self._scan_gen:
                    continue
                out.append(ev)
        except queue.Empty:
            pass
        out.extend(latest_progress.values())
        return out

    # ---- Finder / disks ---------------------------------------------------------------

    def reveal(self, path: str) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        subprocess.Popen(['open', '-R', str(p)] if p.is_file() else ['open', str(p)])
        return True

    def eject(self, path: str) -> dict:
        mount = _mount_of(Path(path))
        if mount is None:
            return {'ok': False, 'error': "That isn't a card or drive."}
        if self._import_thread and self._import_thread.is_alive():
            return {'ok': False, 'error': 'Wait for the import to finish first.'}
        r = subprocess.run(['diskutil', 'eject', str(mount)], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return {'ok': False, 'error': (r.stderr or r.stdout).strip() or 'The card could not be ejected.'}
        return {'ok': True, 'name': mount.name}

    def open_url(self, url: str) -> bool:
        if url.startswith('https://'):
            webbrowser.open(url)
            return True
        return False

    # ---- shutdown ----------------------------------------------------------------------

    def _shutdown(self) -> None:
        """Stop work cleanly when the window closes: kills FFmpeg, removes .partial files."""
        self._import_cancel.set()
        self._batch_cancel.set()
        for t in (self._import_thread, self._batch_thread):
            if t and t.is_alive():
                t.join(timeout=5)


def main() -> None:
    import webview
    _setup_logging()
    log.info('EazySD %s starting (ffmpeg: %s)', APP_VERSION, I.FFMPEG_PATH)
    api = Api()
    menu = []
    try:
        from webview.menu import Menu, MenuAction
        menu = [Menu('Settings', [
            MenuAction('Proxy Settings…', lambda: api._events.put({'type': 'open_settings'})),
        ])]
    except Exception:
        log.exception('menu unavailable')
    window = webview.create_window(
        'EazySD', url=resource_path(os.path.join('ui', 'index.html')), js_api=api,
        width=1280, height=820, min_size=(1200, 720), background_color='#FFFFFF', menu=menu,
    )
    api._window = window
    window.events.closing += api._shutdown
    webview.start(debug=bool(os.environ.get('EAZYSD_DEBUG')))


if __name__ == '__main__':
    main()
