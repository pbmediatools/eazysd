from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple
import re

# ---------------------------------------------------------------------------
# File type sets
# ---------------------------------------------------------------------------

PHOTO_EXTS: frozenset = frozenset({
    '.jpg', '.jpeg', '.png', '.gif', '.bmp',
    '.tiff', '.tif', '.heic', '.heif',
    '.raw', '.cr2', '.cr3', '.nef', '.arw',
    '.dng', '.orf', '.rw2', '.pef', '.srw', '.raf',
})

VIDEO_EXTS: frozenset = frozenset({
    '.mp4', '.mov', '.avi', '.mkv',
    '.mts', '.m2ts', '.mxf', '.r3d',
    '.braw', '.wmv', '.flv', '.webm', '.m4v',
})

AUDIO_EXTS: frozenset = frozenset({
    '.mp3', '.wav', '.aiff', '.aif', '.flac',
    '.m4a', '.ogg', '.wma', '.opus', '.aac',
})

INVALID_NAME_CHARS = re.compile(r'[/\\:*?"<>|\x00-\x1f]')

# ---------------------------------------------------------------------------
# Project structure
# ---------------------------------------------------------------------------

# Matches '/Volumes/pbmedia/production/Clients/TEMPLATE FOLDER (COPY THIS)'.
# When that folder is reachable, new projects are a copy of it (create_project_structure);
# the lists below are the fallback when LucidLink isn't mounted.
TEMPLATE_DIR = Path('/Volumes/pbmedia/production/Clients/TEMPLATE FOLDER (COPY THIS)')
TEMPLATE_STEM = 'template'          # Template.prproj / Template.aep are renamed to the project
VIDEO_ROOT = '03_Video'

# Category name → subfolder path within the project folder
CATEGORIES = {
    'B-Roll':     '03_Video/01_Ground/B-Roll',
    'Interview':  '03_Video/01_Ground/Interviews',
    'Drone':      '03_Video/02_Drone',
    'Audio':      '04_Audio',
    'Stills':     '06_Stills',
    'Documents':  '01_Documents',
    'Assets':     '05_Assets',
}
CATEGORY_NAMES: List[str] = list(CATEGORIES.keys())

# Category name → label put in renamed files, e.g. ProjectName_BRoll_001.mov
CATEGORY_LABELS = {
    'B-Roll':     'BRoll',
    'Interview':  'Interview',
    'Drone':      'Drone',
    'Audio':      'Audio',
    'Stills':     'Still',
    'Documents':  'Doc',
    'Assets':     'Asset',
}

# Categories shown in the UI for video files only
VIDEO_CATEGORY_NAMES: List[str] = ['B-Roll', 'Interview', 'Drone']

# Folders made when the template folder can't be reached
PROJECT_FOLDERS = [
    '01_Documents',
    '02_Projects',
    '03_Video',
    '03_Video/01_Ground',
    '03_Video/01_Ground/B-Roll',
    '03_Video/01_Ground/Interviews',
    '03_Video/02_Drone',
    '03_Video/03_Phone',
    '03_Video/04_MISC',
    '04_Audio',
    '05_Assets',
    '06_Stills',
    '07_Renders',
    '07_Renders/01_Editing Exports',   # renders not yet signed off
    '07_Renders/02_Final',             # signed-off clean + captioned versions
]

# ---------------------------------------------------------------------------
# Proxy settings
# ---------------------------------------------------------------------------

def _find_tool(name: str) -> str:
    """Find an FFmpeg binary. Apps launched from Finder don't get Homebrew on PATH."""
    for folder in ('/opt/homebrew/bin', '/usr/local/bin', '/usr/bin'):
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return shutil.which(name) or f'/opt/homebrew/bin/{name}'


FFMPEG_PATH  = _find_tool('ffmpeg')
FFPROBE_PATH = _find_tool('ffprobe')

# ---------------------------------------------------------------------------
# Thumbnail generation
# ---------------------------------------------------------------------------

_THUMB_DIR = Path(tempfile.gettempdir()) / 'sd_importer_thumbs'


def generate_thumbnail(src: Path, idx: int, src_hash: str) -> Optional[Path]:
    """
    Generate a small JPEG thumbnail for a video or photo file.
    Uses Pillow for standard images, FFmpeg for video and RAW/HEIC.
    Returns the thumbnail path, or None on failure.
    Thumbnails are cached per source folder hash so the same SD card
    reuses existing thumbs on re-scan.
    """
    thumb_dir = _THUMB_DIR / src_hash
    thumb_dir.mkdir(parents=True, exist_ok=True)
    thumb_path = thumb_dir / f'thumb_{idx}.jpg'

    if thumb_path.exists():
        return thumb_path

    ext = src.suffix.lower()
    try:
        if ext in {'.jpg', '.jpeg', '.png', '.bmp', '.tiff', '.tif'}:
            from PIL import Image
            with Image.open(src) as img:
                img.thumbnail((220, 220), Image.LANCZOS)
                img.convert('RGB').save(str(thumb_path), 'JPEG', quality=85)
        else:
            # Video or RAW/HEIC — FFmpeg handles all of these
            seeks = [['-ss', '00:00:01'], []] if ext in VIDEO_EXTS else [[]]
            for ss in seeks:   # clips shorter than 1 s have no frame at 00:00:01
                cmd = [FFMPEG_PATH, '-nostdin', '-y'] + ss + [
                    '-i', str(src),
                    '-vframes', '1',
                    '-vf', 'scale=220:-2',
                    '-q:v', '3',
                    '-loglevel', 'error',
                    str(thumb_path),
                ]
                result = subprocess.run(cmd, capture_output=True, timeout=30,
                                        stdin=subprocess.DEVNULL)
                if result.returncode == 0 and thumb_path.exists():
                    break
            else:
                return None
    except Exception:
        return None

    return thumb_path if thumb_path.exists() else None

# Pixel formats are set explicitly: 10-bit 4:2:2 camera footage (e.g. A7S III)
# otherwise produces H.264 4:2:2 10-bit, which Premiere/macOS play badly, and
# DNxHR LB (Avid's proxy tier; FFmpeg has no "LT" profile) needs 8-bit 4:2:2.
PROXY_FORMATS = {
    'ProRes Proxy':  (['-c:v', 'prores_ks', '-profile:v', '0', '-vendor', 'apl0',
                       '-pix_fmt', 'yuv422p10le', '-c:a', 'pcm_s16le'], '.mov'),
    'H.264 (MP4)':   (['-c:v', 'libx264', '-crf', '23', '-preset', 'fast',
                       '-pix_fmt', 'yuv420p', '-profile:v', 'high',
                       '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart'], '.mp4'),
    'DNxHR LB':      (['-c:v', 'dnxhd', '-profile:v', 'dnxhr_lb',
                       '-pix_fmt', 'yuv422p', '-c:a', 'pcm_s16le'], '.mov'),
}


def _fit_short_side(px: int) -> str:
    """Scale so the SHORT side is px (works for landscape and vertical), never upscale,
    and keep both dimensions even so every codec accepts them."""
    return (f"scale=w='if(gte(iw,ih),-2,min({px},iw))'"
            f":h='if(gte(iw,ih),min({px},ih),-2)'")


PROXY_RESOLUTIONS = {
    '720p':       _fit_short_side(720),
    '1080p':      _fit_short_side(1080),
    '1/2 scale':  'scale=trunc(iw/4)*2:trunc(ih/4)*2',
    '1/4 scale':  'scale=trunc(iw/8)*2:trunc(ih/8)*2',
    'Full res':   None,
}

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ProxySettings:
    enabled: bool = False
    format: str = 'ProRes Proxy'
    resolution: str = '720p'
    subfolder: str = 'Proxies'


@dataclass
class TaggedFile:
    """A source file paired with the user's chosen destination category."""
    source: Path
    category: str  # key into CATEGORIES


@dataclass
class ImportSession:
    project_name: str
    destinations: List[Path]
    tagged_files: List[TaggedFile]
    sort_by: str = 'name'           # 'name' | 'date'
    on_duplicate: str = 'skip'      # 'skip' | 'overwrite'
    proxy: ProxySettings = field(default_factory=ProxySettings)


@dataclass
class CopyTask:
    source: Path
    dest_dir: Path
    new_name: str
    category: str = ''


@dataclass
class ImportResult:
    total: int = 0
    copied: int = 0
    skipped: int = 0
    errors: int = 0
    proxies_done: int = 0
    proxy_errors: int = 0
    elapsed_seconds: float = 0.0
    error_messages: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def sanitize_project_name(name: str) -> str:
    cleaned = INVALID_NAME_CHARS.sub('_', name.strip().strip('.'))
    if not cleaned:
        raise ValueError("Project name cannot be empty or consist only of special characters.")
    return cleaned


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTS


def is_photo(path: Path) -> bool:
    return path.suffix.lower() in PHOTO_EXTS


def is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_EXTS


def guess_category(path: Path) -> str:
    """Return a sensible default category for a file based on its name and extension."""
    if is_video(path):
        if 'DJI' in path.name.upper() or 'DJI' in str(path.parent).upper():
            return 'Drone'
        return 'B-Roll'
    elif is_photo(path):
        return 'Stills'
    elif is_audio(path):
        return 'Audio'
    else:
        return 'Documents'


# ---------------------------------------------------------------------------
# Card detection and card-aware scanning
# ---------------------------------------------------------------------------

# Folders cameras write that hold no footage of their own (thumbnails, sidecars)
SKIP_DIRS = frozenset({'thmbnl', 'sub', 'misc', 'general', 'avf_info', 'proxies',
                       '.spotlight-v100', '.trashes', '.fseventsd', '.temporaryitems'})
CARD_MARKERS = ('DCIM', 'PRIVATE', 'AVCHD', 'CLIP', 'M4ROOT', 'XDROOT')


def is_card_root(path: Path) -> bool:
    try:
        names = {p.name.upper() for p in path.iterdir() if p.is_dir()}
    except OSError:
        return False
    return any(m in names for m in CARD_MARKERS)


def list_cards(volumes_dir: Path = Path('/Volumes')) -> List[dict]:
    """Mounted volumes that look like camera cards (DCIM / PRIVATE / AVCHD ...)."""
    cards = []
    try:
        vols = sorted(volumes_dir.iterdir())
    except OSError:
        return cards
    for v in vols:
        try:
            if v.is_symlink() or not v.is_dir() or not is_card_root(v):
                continue
            usage = shutil.disk_usage(v)
        except OSError:
            continue
        cards.append({'name': v.name, 'path': str(v),
                      'total': usage.total, 'used': usage.used, 'free': usage.free})
    return cards


def _walk_media(root: Path, max_depth: int, allowed) -> List[Path]:
    found: List[Path] = []
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - root_depth
        dirnames[:] = [d for d in dirnames
                       if not d.startswith('.') and d.lower() not in SKIP_DIRS]
        if depth >= max_depth:
            dirnames[:] = []
        for f in filenames:
            if f.startswith('.'):
                continue
            ext = os.path.splitext(f)[1].lower()
            if ext in allowed:
                found.append(Path(dirpath) / f)
    return found


def scan_media(source: Path) -> List[TaggedFile]:
    """
    Find the videos and photos to import from a card or folder.
    A card root (DCIM, PRIVATE/M4ROOT ...) is searched through, skipping the
    camera's thumbnail and sidecar folders. A plain folder with media in it is
    read as it is; a folder of folders is searched a few levels down.
    """
    allowed = VIDEO_EXTS | PHOTO_EXTS
    if is_card_root(source):
        files = _walk_media(source, 6, allowed)
    else:
        files = [p for p in source.iterdir()
                 if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in allowed]
        if not files:
            files = _walk_media(source, 3, allowed)
    files.sort(key=lambda p: (p.stem.lower(), p.suffix.lower(), str(p)))
    out = []
    for f in files:
        out.append(TaggedFile(source=f, category=guess_category(f)))
    return out


def scan_for_tagging(
    source_folder: Path,
    file_filter: str = 'all',           # 'all' | 'photos' | 'videos' | 'audio' | 'custom'
    custom_extensions: List[str] = None,
) -> List[TaggedFile]:
    """
    Scan source_folder and return a TaggedFile list with guessed categories.
    Files are sorted by name for consistent ordering.
    """
    if file_filter == 'photos':
        allowed = PHOTO_EXTS
    elif file_filter == 'videos':
        allowed = VIDEO_EXTS
    elif file_filter == 'audio':
        allowed = AUDIO_EXTS
    elif file_filter == 'custom' and custom_extensions:
        allowed = frozenset(
            (e if e.startswith('.') else f'.{e}').lower()
            for e in custom_extensions
        )
    else:
        allowed = None  # all files

    files = [
        p for p in source_folder.iterdir()
        if p.is_file()
        and not p.name.startswith('.')
        and (allowed is None or p.suffix.lower() in allowed)
    ]
    files.sort(key=lambda p: (p.stem.lower(), p.suffix.lower()))
    return [TaggedFile(source=f, category=guess_category(f)) for f in files]


# ---------------------------------------------------------------------------
# Project structure creation
# ---------------------------------------------------------------------------

def create_project_structure(
    project_name: str,
    destinations: List[Path],
    event_queue: queue.Queue,
) -> bool:
    """
    Make the project folder at each destination as a copy of the template folder
    (TEMPLATE_DIR): every subfolder, and every file, with Template.prproj /
    Template.aep (any file named "Template") renamed to the project name.
    Nothing that already exists is touched, so this is safe on card 2, 3 ...
    Falls back to PROJECT_FOLDERS when the template can't be reached.
    Posts events to event_queue. Returns True if all destinations succeeded.
    """
    all_ok = True
    template_ok = TEMPLATE_DIR.is_dir()
    if not template_ok:
        event_queue.put({
            'type': 'structure_warning',
            'message': ("Couldn't reach the template folder (is LucidLink connected?). "
                        "Made the standard folders without the Premiere and After Effects projects."),
        })

    for dest in destinations:
        project_root = dest / project_name
        try:
            for subpath in PROJECT_FOLDERS:
                (project_root / subpath).mkdir(parents=True, exist_ok=True)

            if template_ok:
                for dirpath, dirnames, filenames in os.walk(TEMPLATE_DIR):
                    dirnames[:] = [d for d in dirnames if not d.startswith('.')]
                    rel = Path(dirpath).relative_to(TEMPLATE_DIR)
                    (project_root / rel).mkdir(parents=True, exist_ok=True)
                    for f in filenames:
                        if f.startswith('.'):
                            continue
                        src = Path(dirpath) / f
                        name = f"{project_name}{src.suffix}" if src.stem.lower() == TEMPLATE_STEM else f
                        target = project_root / rel / name
                        if not target.exists():
                            tmp = target.with_name(f'.{target.name}.partial')
                            shutil.copy2(src, tmp)
                            os.replace(tmp, target)
                            event_queue.put({'type': 'structure_file', 'name': str(rel / name), 'dest': str(dest)})

            for name in VIDEO_CATEGORY_NAMES:          # e.g. 03_Video/01_Ground/B-Roll
                (project_root / CATEGORIES[name]).mkdir(parents=True, exist_ok=True)

            event_queue.put({'type': 'structure_done', 'dest': str(dest)})

        except PermissionError as e:
            all_ok = False
            event_queue.put({'type': 'structure_error', 'dest': str(dest), 'error': f"Permission denied: {e}"})
        except OSError as e:
            all_ok = False
            event_queue.put({'type': 'structure_error', 'dest': str(dest), 'error': str(e)})

    return all_ok


# ---------------------------------------------------------------------------
# Import: pre-flight
# ---------------------------------------------------------------------------

def preflight_check(
    session: ImportSession,
    event_queue: queue.Queue,
) -> Tuple[bool, List[Path]]:
    valid_dests = []
    fatal_errors = []

    total_bytes = sum(tf.source.stat().st_size for tf in session.tagged_files) if session.tagged_files else 0

    for dest in session.destinations:
        if not os.access(dest, os.W_OK):
            event_queue.put({'type': 'preflight_error', 'error': f"Destination not writable: {dest}"})
            continue

        usage = shutil.disk_usage(dest)
        if usage.free < total_bytes * 1.1:
            needed_gb = total_bytes / 1e9
            free_gb = usage.free / 1e9
            event_queue.put({
                'type': 'preflight_warning',
                'error': (
                    f"Low disk space at {dest.name}: "
                    f"need ~{needed_gb:.1f} GB, only {free_gb:.1f} GB free"
                ),
            })

        valid_dests.append(dest)

    if not valid_dests:
        fatal_errors.append("No writable destinations available.")
    if not session.tagged_files:
        fatal_errors.append("No files selected for import.")

    for err in fatal_errors:
        event_queue.put({'type': 'fatal_error', 'error': err})

    return (len(fatal_errors) == 0, valid_dests)


# ---------------------------------------------------------------------------
# Import: copy plan
# ---------------------------------------------------------------------------

def _file_fingerprint(path: Path) -> Tuple[str, int, int]:
    """Identity of a clip that survives shutil.copy2: extension, size, mtime (s)."""
    st = path.stat()
    return (path.suffix.lower(), st.st_size, int(st.st_mtime))


def _scan_existing(project: str, label: str, folders: List[Path]) -> Tuple[int, dict]:
    """
    Look at clips already imported into a category folder (at every destination).
    Returns (highest sequence number in use, {fingerprint: existing filename}).
    Matches both labelled names (Project_BRoll_001) and the older unlabelled
    ones (Project_001), so numbering continues in folders imported before labels.
    """
    pattern = re.compile(rf'^{re.escape(project)}_(?:{re.escape(label)}_)?(\d+)$')
    highest = 0
    known: dict = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for p in folder.iterdir():
            if not p.is_file() or p.name.startswith('.'):
                continue
            m = pattern.match(p.stem)
            if not m:
                continue
            highest = max(highest, int(m.group(1)))
            try:
                known.setdefault(_file_fingerprint(p), p.name)
            except OSError:
                pass
    return highest, known


def _category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category) or re.sub(r'[^A-Za-z0-9]', '', category)


def build_copy_plan(
    session: ImportSession,
    valid_dests: List[Path],
) -> List[List[CopyTask]]:
    """
    Build copy tasks routing each TaggedFile to its category subfolder.

    Numbering is per category (ProjectName_001, _002 ...) and CONTINUES from
    whatever is already in that folder, so card 2 never reuses a number from
    card 1. A clip that is already in the folder (same extension, size and
    modified time) keeps its existing name, so re-importing a card is safe.
    """
    project = session.project_name
    tagged = list(session.tagged_files)

    if session.sort_by == 'date':
        def _date_key(tf: TaggedFile) -> float:
            s = tf.source.stat()
            return getattr(s, 'st_birthtime', s.st_mtime)
        tagged.sort(key=_date_key)
    else:
        tagged.sort(key=lambda tf: (tf.source.stem.lower(), tf.source.suffix.lower()))

    highest: dict = {}
    known: dict = {}
    for tf in tagged:
        if tf.category not in highest:
            folders = [d / project / CATEGORIES[tf.category] for d in valid_dests]
            highest[tf.category], known[tf.category] = _scan_existing(
                project, _category_label(tf.category), folders)

    # First pass: decide which clips are new and give them the next numbers
    next_num = dict(highest)
    assigned = []
    for tf in tagged:
        existing = known[tf.category].get(_file_fingerprint(tf.source))
        if existing:
            assigned.append((tf, existing, 0))
        else:
            next_num[tf.category] += 1
            assigned.append((tf, None, next_num[tf.category]))

    file_groups: List[List[CopyTask]] = []
    for tf, existing, num in assigned:
        if existing:
            new_name = existing
        else:
            pad = max(3, len(str(next_num[tf.category])))
            label = _category_label(tf.category)
            new_name = f"{project}_{label}_{num:0{pad}d}{tf.source.suffix.lower()}"
        subpath = CATEGORIES[tf.category]
        file_groups.append([
            CopyTask(
                source=tf.source,
                dest_dir=dest / project / subpath,
                new_name=new_name,
                category=tf.category,
            )
            for dest in valid_dests
        ])

    return file_groups


# ---------------------------------------------------------------------------
# Import: single-file copy
# ---------------------------------------------------------------------------

def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def copy_one_file(
    task: CopyTask,
    on_duplicate: str,
    cancel_event: threading.Event,
) -> Tuple[bool, str, Optional[str], bool]:
    """
    Copy one clip to one destination. Returns (success, name, error, skipped).
    Copies to a hidden .partial file first and renames when complete, so an
    interrupted copy can never be mistaken for a finished clip.
    """
    if cancel_event.is_set():
        return (False, task.new_name, 'Cancelled', False)

    dest_path = task.dest_dir / task.new_name
    tmp_path = task.dest_dir / f".{task.new_name}.partial"

    try:
        task.dest_dir.mkdir(parents=True, exist_ok=True)
        src_size = task.source.stat().st_size

        if dest_path.exists() and on_duplicate == 'skip':
            if dest_path.stat().st_size == src_size:
                return (True, task.new_name, None, True)
            # Same name, different size: an earlier copy was cut short. Redo it.

        shutil.copy2(task.source, tmp_path)
        if tmp_path.stat().st_size != src_size:
            _unlink_quietly(tmp_path)
            return (False, task.new_name, "Copy incomplete (size mismatch)", False)
        os.replace(tmp_path, dest_path)
        return (True, task.new_name, None, False)

    except FileNotFoundError as e:
        _unlink_quietly(tmp_path)
        return (False, task.new_name, f"Source vanished: {e}", False)
    except PermissionError as e:
        _unlink_quietly(tmp_path)
        return (False, task.new_name, f"Permission denied: {e}", False)
    except OSError as e:
        _unlink_quietly(tmp_path)
        return (False, task.new_name, f"OS error: {e}", False)


# ---------------------------------------------------------------------------
# Proxy creation
# ---------------------------------------------------------------------------

PROXY_TIMEOUT_S = 3 * 3600


def _proxy_badge_path() -> Path:
    """
    Generate a 'PROXY' watermark PNG using Pillow and cache it in /tmp.
    Matches Premiere Pro's proxy badge: white bold text, dark semi-transparent box.
    """
    badge_path = Path(tempfile.gettempdir()) / 'eazysd_proxy_badge.png'
    if badge_path.exists() and badge_path.stat().st_size > 0:
        return badge_path

    from PIL import Image, ImageDraw, ImageFont

    W, H = 168, 52
    img  = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, W - 1, H - 1], fill=(0, 0, 0, 120))

    font = None
    for font_path in ('/System/Library/Fonts/Helvetica.ttc',
                      '/System/Library/Fonts/Supplemental/Arial.ttf',
                      '/System/Library/Fonts/Arial.ttf'):
        try:
            font = ImageFont.truetype(font_path, 30)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    draw.text((W // 2, H // 2), 'PROXY', font=font,
              fill=(255, 255, 255, 200), anchor='mm')

    tmp = badge_path.with_name(f'.{badge_path.name}.{os.getpid()}.tmp')
    img.save(str(tmp), 'PNG')
    os.replace(tmp, badge_path)
    return badge_path


def _ffprobe_available() -> bool:
    return bool(FFPROBE_PATH) and os.path.isfile(FFPROBE_PATH)


def probe_media(path: Path) -> Optional[dict]:
    """Basic stream info via ffprobe, or None if the file can't be read."""
    try:
        r = subprocess.run(
            [FFPROBE_PATH, '-v', 'error',
             '-show_entries',
             'format=duration:format_tags=timecode:'
             'stream=codec_type,width,height,channels:stream_tags=timecode',
             '-of', 'json', str(path)],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        if r.returncode != 0:
            return None
        data = json.loads(r.stdout or '{}')
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None

    streams = data.get('streams', [])
    fmt = data.get('format', {})
    video = [s for s in streams if s.get('codec_type') == 'video']
    audio = [s for s in streams if s.get('codec_type') == 'audio']
    try:
        duration = float(fmt.get('duration') or 0)
    except (TypeError, ValueError):
        duration = 0.0

    timecode = (fmt.get('tags') or {}).get('timecode')
    if not timecode:
        for s in streams:
            timecode = (s.get('tags') or {}).get('timecode')
            if timecode:
                break

    return {
        'duration': duration,
        'has_video': bool(video),
        'width': int(video[0].get('width') or 0) if video else 0,
        'height': int(video[0].get('height') or 0) if video else 0,
        'audio_channels': sum(int(s.get('channels') or 0) for s in audio),
        'timecode': timecode,
    }


def check_proxy(proxy: Path, source: Path, source_info: Optional[dict] = None) -> Tuple[bool, str]:
    """
    Check a proxy is a usable stand-in for its original in Premiere:
    readable, has video, same length and same number of audio channels.
    """
    if not _ffprobe_available():
        ok = proxy.exists() and proxy.stat().st_size > 0
        return (ok, '' if ok else 'proxy file is empty')

    p = probe_media(proxy)
    if p is None:
        return (False, "proxy can't be read")
    if not p['has_video']:
        return (False, 'proxy has no video')

    s = source_info if source_info is not None else probe_media(source)
    if s is None:
        return (True, '')  # can't read the original to compare; proxy itself is fine

    if s['duration'] > 0:
        tol = max(0.5, s['duration'] * 0.01)
        if abs(p['duration'] - s['duration']) > tol:
            return (False, f"length {p['duration']:.1f}s vs original {s['duration']:.1f}s")
    if p['audio_channels'] != s['audio_channels']:
        return (False, f"{p['audio_channels']} audio channels vs original {s['audio_channels']}")
    return (True, '')


def create_proxy(
    source: Path,
    proxy_dest_dir: Path,
    proxy_name: str,
    settings: ProxySettings,
    cancel_event: threading.Event,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Tuple[bool, str, Optional[str]]:
    """
    Transcode one clip to a proxy. The proxy is written to a hidden .partial
    file, checked against the original, then renamed into place, so a failed
    or cancelled transcode never leaves a file that looks finished.
    An existing proxy is only reused if it still matches the original.
    """
    if cancel_event.is_set():
        return (False, proxy_name, 'Cancelled')
    if settings.format not in PROXY_FORMATS:
        return (False, proxy_name, f"Unknown proxy format: {settings.format}")

    codec_args, ext = PROXY_FORMATS[settings.format]
    scale_filter = PROXY_RESOLUTIONS.get(settings.resolution)
    stem = Path(proxy_name).stem
    proxy_filename = stem + ext
    proxy_path = proxy_dest_dir / proxy_filename
    tmp_path = proxy_dest_dir / f".{stem}.partial{ext}"

    try:
        proxy_dest_dir.mkdir(parents=True, exist_ok=True)

        if proxy_path.resolve() == source.resolve():
            return (False, proxy_filename,
                    "Proxy would overwrite the original clip. Pick a different proxy folder.")

        source_info = probe_media(source) if _ffprobe_available() else None
        if _ffprobe_available() and (source_info is None or not source_info['has_video']):
            return (False, proxy_filename, "Original clip can't be read (no video stream found)")

        if proxy_path.exists():
            ok, _ = check_proxy(proxy_path, source, source_info)
            if ok:
                return (True, proxy_filename, None)
            # Stale or broken proxy from an earlier run: rebuild it below.

        badge = _proxy_badge_path()
        if scale_filter:
            fc = f"[0:v:0]{scale_filter}[sc];[sc][1:v]overlay=14:H-h-14:format=auto[out]"
        else:
            fc = "[0:v:0][1:v]overlay=14:H-h-14:format=auto[out]"

        cmd = [FFMPEG_PATH, '-hide_banner', '-nostdin', '-y',
               '-i', str(source),
               '-i', str(badge),
               '-filter_complex', fc,
               '-map', '[out]', '-map', '0:a?',
               '-map_metadata', '0']
        cmd += codec_args
        if source_info and source_info.get('timecode'):
            cmd += ['-timecode', source_info['timecode']]
        cmd += ['-loglevel', 'error']
        if on_progress:
            cmd += ['-progress', 'pipe:1', '-nostats']
        cmd += [str(tmp_path)]

        duration = (source_info or {}).get('duration') or 0.0
        done_s = [0.0]

        def _read_progress(stream):
            for line in stream:
                key, _, val = line.strip().partition('=')
                if key in ('out_time_us', 'out_time_ms') and val.strip().isdigit():
                    done_s[0] = int(val) / 1_000_000   # both keys are microseconds

        with tempfile.TemporaryFile(mode='w+') as errf:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE if on_progress else subprocess.DEVNULL,
                                    stderr=errf, text=True)
            if on_progress:
                threading.Thread(target=_read_progress, args=(proc.stdout,), daemon=True).start()
            t0 = time.monotonic()
            while True:
                try:
                    rc = proc.wait(timeout=0.4)
                    break
                except subprocess.TimeoutExpired:
                    if on_progress and duration > 0:
                        try:
                            on_progress(min(0.99, done_s[0] / duration))
                        except Exception:
                            pass
                    if cancel_event.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        _unlink_quietly(tmp_path)
                        return (False, proxy_filename, 'Cancelled')
                    if time.monotonic() - t0 > PROXY_TIMEOUT_S:
                        proc.kill()
                        proc.wait()
                        _unlink_quietly(tmp_path)
                        return (False, proxy_filename, "Proxy timed out (>3 hours)")
            errf.seek(0)
            stderr = errf.read().strip()

        if rc != 0 or not tmp_path.exists():
            _unlink_quietly(tmp_path)
            return (False, proxy_filename, f"FFmpeg error: {stderr[-300:] or f'exit code {rc}'}")

        ok, why = check_proxy(tmp_path, source, source_info)
        if not ok:
            _unlink_quietly(tmp_path)
            return (False, proxy_filename, f"Proxy failed its check: {why}")

        os.replace(tmp_path, proxy_path)
        return (True, proxy_filename, None)

    except FileNotFoundError as e:
        _unlink_quietly(tmp_path)
        if not os.path.isfile(FFMPEG_PATH):
            return (False, proxy_filename, f"FFmpeg not found at {FFMPEG_PATH}. Install via: brew install ffmpeg")
        return (False, proxy_filename, f"File not found: {e}")
    except OSError as e:
        _unlink_quietly(tmp_path)
        return (False, proxy_filename, f"OS error: {e}")


def _copy_atomic(src: Path, dest: Path) -> None:
    """Copy via a hidden temp file so a half-copied file never looks complete."""
    if dest.exists() and dest.stat().st_size == src.stat().st_size:
        return
    tmp = dest.with_name(f".{dest.name}.partial")
    try:
        shutil.copy2(src, tmp)
        if tmp.stat().st_size != src.stat().st_size:
            raise OSError("copy incomplete (size mismatch)")
        os.replace(tmp, dest)
    except OSError:
        _unlink_quietly(tmp)
        raise


def proxy_subpath(category: str) -> Path:
    """Where a clip type's proxies go inside 03_Video/Proxies (same layout as the clips)."""
    rel = Path(CATEGORIES[category])
    try:
        return rel.relative_to(VIDEO_ROOT)
    except ValueError:
        return Path(rel.name)


def proxy_folder_for(dest: Path, session: ImportSession, category: str) -> Path:
    """Proxies mirror the clip folders: 03_Video/Proxies/01_Ground/B-Roll, .../02_Drone and so on."""
    sub = INVALID_NAME_CHARS.sub('_', session.proxy.subfolder or '').strip(' .') or 'Proxies'
    return dest / session.project_name / VIDEO_ROOT / sub / proxy_subpath(category)


# ---------------------------------------------------------------------------
# Main import coordinator (thread target)
# ---------------------------------------------------------------------------

def start_import(
    session: ImportSession,
    event_queue: queue.Queue,
    cancel_event: threading.Event,
) -> None:
    t_start = time.monotonic()
    result = ImportResult()
    aborted = False

    try:
        tagged = session.tagged_files
        result.total = len(tagged)
        total_bytes = sum(tf.source.stat().st_size for tf in tagged) if tagged else 0
        video_count = sum(1 for tf in tagged if is_video(tf.source))

        event_queue.put({
            'type': 'scan_done',
            'total_files': len(tagged),
            'total_size_bytes': total_bytes,
            'video_count': video_count,
        })

        can_proceed, valid_dests = preflight_check(session, event_queue)
        if not can_proceed or cancel_event.is_set():
            aborted = True
            return

        # Safe to run on every card: mkdir(exist_ok) and template guard skip
        # anything that already exists.
        event_queue.put({'type': 'structure_ensure', 'project': session.project_name})
        create_project_structure(session.project_name, valid_dests, event_queue)

        if cancel_event.is_set():
            return

        file_groups = build_copy_plan(session, valid_dests)
        max_workers = max(4, len(valid_dests) * 2)

        video_items = [(i, g) for i, g in enumerate(file_groups, start=1) if is_video(g[0].source)]
        proxy_total = len(video_items) if session.proxy.enabled else 0
        if proxy_total:
            event_queue.put({'type': 'proxy_queued', 'total': proxy_total})

        # file index -> copied clip on the first destination that succeeded
        copied_clip: dict = {}

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            for file_idx, group in enumerate(file_groups, start=1):
                if cancel_event.is_set():
                    break

                src_name = group[0].source.name
                new_name = group[0].new_name
                dest_subpath = CATEGORIES.get(group[0].category, '')

                event_queue.put({
                    'type': 'copy_start',
                    'source': str(group[0].source),
                    'file_index': file_idx,
                    'total': len(tagged),
                    'source_name': src_name,
                    'new_name': new_name,
                    'subpath': dest_subpath,
                })

                future_to_task = {
                    executor.submit(copy_one_file, t, session.on_duplicate, cancel_event): t
                    for t in group
                }

                ok_tasks = set()
                all_skipped = True
                for future in as_completed(future_to_task):
                    task = future_to_task[future]
                    success, name, err, skipped = future.result()

                    if err and err != 'Cancelled':
                        result.errors += 1
                        result.error_messages.append(f"[{src_name}] → {task.dest_dir}: {err}")
                        event_queue.put({
                            'type': 'copy_dest_error',
                            'source': str(task.source),
                            'file_index': file_idx,
                            'destination': str(task.dest_dir),
                            'error': err,
                        })
                    elif success:
                        ok_tasks.add(id(task))
                        all_skipped = all_skipped and skipped
                        event_queue.put({
                            'type': 'copy_dest_done',
                            'source': str(task.source),
                            'file_index': file_idx,
                            'destination': str(task.dest_dir),
                            'new_name': name,
                            'skipped': skipped,
                        })

                good = [t for t in group if id(t) in ok_tasks]   # keeps destination order
                if good:
                    copied_clip[file_idx] = good[0].dest_dir / good[0].new_name
                    if all_skipped:
                        result.skipped += 1
                    else:
                        result.copied += 1

                try:
                    nbytes = group[0].source.stat().st_size
                except OSError:
                    nbytes = 0
                event_queue.put({
                    'type': 'copy_file_done',
                    'source': str(group[0].source),
                    'ok': bool(good),
                    'skipped': bool(good) and all_skipped,
                    'bytes': nbytes,
                    'new_name': new_name,
                    'file_index': file_idx,
                    'total': len(tagged),
                })

        # Proxies: transcode once from the COPIED clip (not the card), then
        # copy the proxy to the other destinations.
        if session.proxy.enabled and not cancel_event.is_set():
            for proxy_idx, (file_idx, group) in enumerate(video_items, start=1):
                if cancel_event.is_set():
                    break

                src_name = group[0].source.name
                new_name = group[0].new_name
                category = group[0].category

                event_queue.put({
                    'type': 'proxy_start',
                    'source': str(group[0].source),
                    'source_name': src_name,
                    'new_name': new_name,
                    'proxy_index': proxy_idx,
                    'proxy_total': proxy_total,
                })

                clip = copied_clip.get(file_idx)
                if clip is None:
                    err = "Original wasn't copied, so no proxy was made"
                    result.proxy_errors += 1
                    result.error_messages.append(f"[proxy] {src_name}: {err}")
                    event_queue.put({'type': 'proxy_error', 'source': str(group[0].source),
                                     'source_name': src_name, 'error': err})
                    event_queue.put({'type': 'proxy_file_done', 'source': str(group[0].source),
                                     'ok': False, 'proxy_index': proxy_idx, 'proxy_total': proxy_total})
                    continue

                # Build the proxy on the destination that holds the copied clip
                home_dest = next(d for d in valid_dests
                                 if clip.is_relative_to(d / session.project_name))
                proxy_dir = proxy_folder_for(home_dest, session, category)

                src_str = str(group[0].source)
                success, proxy_filename, err = create_proxy(
                    clip, proxy_dir, new_name, session.proxy, cancel_event,
                    on_progress=lambda f, s=src_str: event_queue.put(
                        {'type': 'proxy_progress', 'source': s, 'fraction': f}),
                )

                if not success:
                    if err != 'Cancelled':
                        result.proxy_errors += 1
                        result.error_messages.append(f"[proxy] {src_name}: {err}")
                        event_queue.put({'type': 'proxy_error', 'source': src_str,
                                         'source_name': src_name, 'error': err})
                    event_queue.put({'type': 'proxy_file_done', 'source': src_str, 'ok': False,
                                     'proxy_index': proxy_idx, 'proxy_total': proxy_total})
                    continue

                result.proxies_done += 1
                event_queue.put({
                    'type': 'proxy_dest_done',
                    'source': src_str,
                    'destination': str(proxy_dir),
                    'proxy_filename': proxy_filename,
                })

                proxy_src = proxy_dir / proxy_filename
                for dest in valid_dests:
                    if dest == home_dest:
                        continue
                    if cancel_event.is_set():
                        break
                    extra_dir = proxy_folder_for(dest, session, category)
                    try:
                        extra_dir.mkdir(parents=True, exist_ok=True)
                        _copy_atomic(proxy_src, extra_dir / proxy_filename)
                        event_queue.put({
                            'type': 'proxy_dest_done',
                            'destination': str(extra_dir),
                            'proxy_filename': proxy_filename,
                        })
                    except OSError as e:
                        result.proxy_errors += 1
                        msg = f"Copy to {dest.name}: {e}"
                        result.error_messages.append(f"[proxy] {src_name}: {msg}")
                        event_queue.put({'type': 'proxy_error', 'source': src_str,
                                         'source_name': src_name, 'error': msg})

                event_queue.put({
                    'type': 'proxy_file_done',
                    'source': src_str,
                    'ok': True,
                    'proxy_path': str(proxy_src),
                    'proxy_index': proxy_idx,
                    'proxy_total': proxy_total,
                })

    except Exception as e:
        import traceback
        event_queue.put({'type': 'fatal_error', 'error': f"Unexpected error: {e}\n{traceback.format_exc()}"})
    finally:
        result.elapsed_seconds = time.monotonic() - t_start
        if cancel_event.is_set() or aborted:
            event_queue.put({'type': 'import_cancelled'})
        else:
            event_queue.put({
                'type': 'import_done',
                'project_dirs': [str(d / session.project_name) for d in session.destinations],
                'copied': result.copied,
                'skipped': result.skipped,
                'errors': result.errors,
                'proxies_done': result.proxies_done,
                'proxy_errors': result.proxy_errors,
                'elapsed_seconds': result.elapsed_seconds,
                'error_messages': result.error_messages,
            })


# ---------------------------------------------------------------------------
# Batch proxy generator — standalone, no import session needed
# ---------------------------------------------------------------------------

def start_proxy_batch(
    source_folder: Path,
    output_folder: Optional[Path],   # None → Proxies/ subfolder inside source_folder
    settings: ProxySettings,
    event_queue: queue.Queue,
    cancel_event: threading.Event,
    recurse: bool = True,
) -> None:
    """
    Thread target. Scans source_folder for video files and transcodes each
    to a proxy. Subfolders are mirrored inside the output folder so clips with
    the same name in different folders don't overwrite each other. Existing
    proxies (anything in the output folder or a folder named 'Proxies') are
    never treated as source clips.
    """
    t_start = time.monotonic()
    done = 0
    errors = 0

    try:
        out_dir = output_folder if output_folder else source_folder / 'Proxies'
        out_res = out_dir.resolve()
        in_place = out_res == source_folder.resolve()   # proxies saved beside originals

        def _is_source_clip(p: Path) -> bool:
            if not p.is_file() or p.name.startswith('.') or '.partial' in p.name:
                return False
            if p.suffix.lower() not in VIDEO_EXTS:
                return False
            if p.stem.endswith('_Proxy'):
                return False
            rp = p.resolve()
            if not in_place and (rp.parent == out_res or out_res in rp.parents):
                return False
            rel_dirs = p.relative_to(source_folder).parts[:-1]
            return not any(part.lower() == 'proxies' for part in rel_dirs)

        glob_fn = source_folder.rglob if recurse else source_folder.glob
        video_files: List[Path] = sorted(
            [p for p in glob_fn('*') if _is_source_clip(p)],
            key=lambda p: str(p).lower(),
        )

        total = len(video_files)
        event_queue.put({'type': 'batch_scan_done', 'total': total,
                         'files': [{'source': str(p), 'name': p.name,
                                    'rel': str(p.relative_to(source_folder))} for p in video_files]})

        if total == 0:
            return

        out_dir.mkdir(parents=True, exist_ok=True)

        for idx, src in enumerate(video_files, start=1):
            if cancel_event.is_set():
                break

            event_queue.put({
                'type': 'batch_proxy_start',
                'source': str(src),
                'index': idx,
                'total': total,
                'filename': src.name,
            })

            dest_dir = out_dir / src.parent.relative_to(source_folder)
            name = src.name
            if dest_dir.resolve() == src.parent.resolve():
                name = f"{src.stem}_Proxy{src.suffix}"   # output folder = source folder

            success, proxy_name, err = create_proxy(
                src, dest_dir, name, settings, cancel_event,
                on_progress=lambda f, s=str(src): event_queue.put(
                    {'type': 'batch_proxy_progress', 'source': s, 'fraction': f}),
            )

            if success:
                done += 1
                event_queue.put({
                    'type': 'batch_proxy_done',
                    'source': str(src),
                    'proxy_path': str(dest_dir / proxy_name),
                    'index': idx,
                    'total': total,
                    'proxy_name': proxy_name,
                })
            elif err != 'Cancelled':
                errors += 1
                event_queue.put({
                    'type': 'batch_proxy_error',
                    'source': str(src),
                    'filename': src.name,
                    'error': err or 'Unknown error',
                })

    except Exception as e:
        import traceback
        event_queue.put({
            'type': 'batch_fatal_error',
            'error': f"Unexpected error: {e}\n{traceback.format_exc()}",
        })
    finally:
        elapsed = time.monotonic() - t_start
        if cancel_event.is_set():
            event_queue.put({'type': 'batch_cancelled'})
        else:
            event_queue.put({
                'type': 'batch_done',
                'done': done,
                'errors': errors,
                'elapsed': elapsed,
            })
