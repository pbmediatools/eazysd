from __future__ import annotations

import hashlib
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
from typing import List, Optional, Tuple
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

# Category name → subfolder path within the project folder
CATEGORIES = {
    'B-Roll':     '02_Video/B-Roll',
    'Interviews': '02_Video/Interviews',
    'Drone':      '02_Video/Drone',
    'Audio':      '03_Audio',
    'Stills':     '04_Stills',
    'Documents':  '01_Documents',
    'Assets':     '05_Assets',
}
CATEGORY_NAMES: List[str] = list(CATEGORIES.keys())

# Categories shown in the UI for video files only
VIDEO_CATEGORY_NAMES: List[str] = ['B-Roll', 'Interviews', 'Drone']

# All folders to create when setting up a new project
PROJECT_FOLDERS = [
    '01_Documents',
    '02_Video',
    '02_Video/B-Roll',
    '02_Video/Interviews',
    '02_Video/Drone',
    '03_Audio',
    '04_Stills',
    '05_Assets',
    '06_Projects',
    '07_Renders',
]

# Fixed template file paths (on the pbmedia drive)
TEMPLATE_AEP    = Path('/Volumes/pbmedia/production/Clients/TEMPLATE FOLDER (COPY THIS)/05_Projects/Template.aep')
TEMPLATE_PRPROJ = Path('/Volumes/pbmedia/production/Clients/TEMPLATE FOLDER (COPY THIS)/05_Projects/Template.prproj')

# ---------------------------------------------------------------------------
# Proxy settings
# ---------------------------------------------------------------------------

FFMPEG_PATH = '/opt/homebrew/bin/ffmpeg'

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
            ss = ['-ss', '00:00:01'] if ext in VIDEO_EXTS else []
            cmd = [FFMPEG_PATH, '-y'] + ss + [
                '-i', str(src),
                '-vframes', '1',
                '-vf', 'scale=220:-2',
                '-q:v', '3',
                '-loglevel', 'error',
                str(thumb_path),
            ]
            result = subprocess.run(cmd, capture_output=True, timeout=30)
            if result.returncode != 0 or not thumb_path.exists():
                return None
    except Exception:
        return None

    return thumb_path if thumb_path.exists() else None

PROXY_FORMATS = {
    'ProRes Proxy':  (['-c:v', 'prores_ks', '-profile:v', '0', '-vendor', 'apl0', '-c:a', 'pcm_s16le'], '.mov'),
    'H.264 (MP4)':   (['-c:v', 'libx264', '-crf', '23', '-preset', 'fast', '-c:a', 'aac', '-b:a', '128k'], '.mp4'),
    'DNxHR LT':      (['-c:v', 'dnxhd', '-profile:v', 'dnxhr_lt', '-c:a', 'pcm_s16le'], '.mov'),
}

PROXY_RESOLUTIONS = {
    '720p':       'scale=-2:720',
    '1080p':      'scale=-2:1080',
    '1/2 scale':  'scale=iw/2:ih/2',
    '1/4 scale':  'scale=iw/4:ih/4',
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


@dataclass
class ImportResult:
    total: int = 0
    copied: int = 0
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
    """Return a sensible default category for a file based on its extension."""
    if is_video(path):
        return 'B-Roll'
    elif is_photo(path):
        return 'Stills'
    elif is_audio(path):
        return 'Audio'
    else:
        return 'Documents'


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
    Create the standard folder structure at each destination and copy
    the template .aep / .prproj files, renaming them to the project name.
    Posts events to event_queue. Returns True if all destinations succeeded.
    """
    all_ok = True

    for dest in destinations:
        project_root = dest / project_name
        try:
            for subpath in PROJECT_FOLDERS:
                (project_root / subpath).mkdir(parents=True, exist_ok=True)

            # Copy & rename template files into 06_Projects/
            projects_dir = project_root / '06_Projects'
            for template, ext in [(TEMPLATE_AEP, '.aep'), (TEMPLATE_PRPROJ, '.prproj')]:
                target = projects_dir / f"{project_name}{ext}"
                if template.exists():
                    if not target.exists():
                        shutil.copy2(template, target)
                    event_queue.put({
                        'type': 'structure_file',
                        'name': target.name,
                        'dest': str(dest),
                    })
                else:
                    event_queue.put({
                        'type': 'structure_warning',
                        'message': (
                            f"Template not found (pbmedia drive mounted?): {template.name}"
                        ),
                    })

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

def build_copy_plan(
    session: ImportSession,
    valid_dests: List[Path],
) -> List[List[CopyTask]]:
    """
    Build copy tasks routing each TaggedFile to its category subfolder.
    Sequential numbering is per-category so each folder has its own
    ProjectName_001, ProjectName_002 … series.
    """
    project = session.project_name
    tagged = list(session.tagged_files)

    # Sort
    if session.sort_by == 'date':
        def _date_key(tf: TaggedFile) -> float:
            s = tf.source.stat()
            return getattr(s, 'st_birthtime', s.st_mtime)
        tagged.sort(key=_date_key)
    else:
        tagged.sort(key=lambda tf: (tf.source.stem.lower(), tf.source.suffix.lower()))

    # Count per category to determine zero-padding width
    cat_total: dict = defaultdict(int)
    for tf in tagged:
        cat_total[tf.category] += 1

    cat_idx: dict = defaultdict(int)
    file_groups: List[List[CopyTask]] = []

    for tf in tagged:
        cat_idx[tf.category] += 1
        pad = max(3, len(str(cat_total[tf.category])))
        new_name = f"{project}_{cat_idx[tf.category]:0{pad}d}{tf.source.suffix.lower()}"
        subpath = CATEGORIES[tf.category]

        group = [
            CopyTask(
                source=tf.source,
                dest_dir=dest / project / subpath,
                new_name=new_name,
            )
            for dest in valid_dests
        ]
        file_groups.append(group)

    return file_groups


# ---------------------------------------------------------------------------
# Import: single-file copy
# ---------------------------------------------------------------------------

def copy_one_file(
    task: CopyTask,
    on_duplicate: str,
    cancel_event: threading.Event,
) -> Tuple[bool, str, Optional[str]]:
    if cancel_event.is_set():
        return (False, task.new_name, 'Cancelled')

    dest_path = task.dest_dir / task.new_name

    try:
        task.dest_dir.mkdir(parents=True, exist_ok=True)

        if dest_path.exists() and on_duplicate == 'skip':
            return (True, task.new_name, None)

        shutil.copy2(task.source, dest_path)
        return (True, task.new_name, None)

    except FileNotFoundError as e:
        return (False, task.new_name, f"Source vanished: {e}")
    except PermissionError as e:
        return (False, task.new_name, f"Permission denied: {e}")
    except OSError as e:
        return (False, task.new_name, f"OS error: {e}")


# ---------------------------------------------------------------------------
# Proxy creation
# ---------------------------------------------------------------------------

def _proxy_badge_path() -> Path:
    """
    Generate a 'PROXY' watermark PNG using Pillow and cache it in /tmp.
    Matches Premiere Pro's proxy badge: white bold text, dark semi-transparent box.
    """
    badge_path = Path(tempfile.gettempdir()) / 'eazysd_proxy_badge.png'
    if badge_path.exists():
        return badge_path

    from PIL import Image, ImageDraw, ImageFont

    W, H = 168, 52
    img  = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark semi-transparent background box
    draw.rectangle([0, 0, W - 1, H - 1], fill=(0, 0, 0, 120))

    # Try Helvetica (macOS system font), fall back to PIL default
    try:
        font = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 30)
    except Exception:
        try:
            font = ImageFont.truetype('/System/Library/Fonts/Arial.ttf', 30)
        except Exception:
            font = ImageFont.load_default()

    # White text, slightly transparent, centred in the box
    draw.text((W // 2, H // 2), 'PROXY', font=font,
              fill=(255, 255, 255, 200), anchor='mm')

    img.save(str(badge_path), 'PNG')
    return badge_path


def create_proxy(
    source: Path,
    proxy_dest_dir: Path,
    proxy_name: str,
    settings: ProxySettings,
    cancel_event: threading.Event,
) -> Tuple[bool, str, Optional[str]]:
    if cancel_event.is_set():
        return (False, proxy_name, 'Cancelled')

    codec_args, ext = PROXY_FORMATS[settings.format]
    scale_filter = PROXY_RESOLUTIONS[settings.resolution]
    stem = Path(proxy_name).stem
    proxy_filename = stem + ext
    proxy_path = proxy_dest_dir / proxy_filename

    try:
        proxy_dest_dir.mkdir(parents=True, exist_ok=True)

        if proxy_path.exists():
            return (True, proxy_filename, None)

        # Build filter_complex: scale (optional) + PROXY badge overlay
        badge = _proxy_badge_path()
        if scale_filter:
            fc = f"[0:v]{scale_filter}[sc];[sc][1:v]overlay=14:H-h-14[out]"
        else:
            fc = "[0:v][1:v]overlay=14:H-h-14[out]"

        cmd = [FFMPEG_PATH, '-y',
               '-i', str(source),
               '-i', str(badge),
               '-filter_complex', fc,
               '-map', '[out]', '-map', '0:a?']
        cmd += codec_args
        cmd += ['-loglevel', 'error', str(proxy_path)]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)

        if cancel_event.is_set():
            proxy_path.unlink(missing_ok=True)
            return (False, proxy_filename, 'Cancelled')

        if result.returncode != 0:
            return (False, proxy_filename, f"FFmpeg error: {result.stderr.strip()[-200:]}")

        return (True, proxy_filename, None)

    except subprocess.TimeoutExpired:
        return (False, proxy_filename, "Proxy timed out (>1 hour)")
    except FileNotFoundError:
        return (False, proxy_filename, f"FFmpeg not found at {FFMPEG_PATH}. Install via: brew install ffmpeg")
    except OSError as e:
        return (False, proxy_filename, f"OS error: {e}")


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

        # Pre-flight
        can_proceed, valid_dests = preflight_check(session, event_queue)
        if not can_proceed or cancel_event.is_set():
            event_queue.put({'type': 'import_cancelled'})
            return

        # Ensure the full project folder structure exists at every destination.
        # mkdir(exist_ok=True) and the template "if not target.exists()" guard
        # mean this is always safe to run — on card 2, 3, etc. it just
        # confirms everything is already there and skips silently.
        event_queue.put({'type': 'structure_ensure', 'project': session.project_name})
        create_project_structure(session.project_name, valid_dests, event_queue)

        if cancel_event.is_set():
            event_queue.put({'type': 'import_cancelled'})
            return

        # Build copy plan
        file_groups = build_copy_plan(session, valid_dests)
        max_workers = max(4, len(valid_dests) * 2)

        proxy_total = video_count if session.proxy.enabled else 0
        if proxy_total:
            event_queue.put({'type': 'proxy_queued', 'total': proxy_total})

        # Copy files
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            for file_idx, group in enumerate(file_groups, start=1):
                if cancel_event.is_set():
                    break

                src_name = group[0].source.name
                new_name = group[0].new_name
                dest_subpath = str(group[0].dest_dir).split(session.project_name + '/')[-1] if session.project_name in str(group[0].dest_dir) else ''

                event_queue.put({
                    'type': 'copy_start',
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

                for future in as_completed(future_to_task):
                    task = future_to_task[future]
                    success, name, err = future.result()

                    if err and err != 'Cancelled':
                        result.errors += 1
                        result.error_messages.append(f"[{src_name}] → {task.dest_dir}: {err}")
                        event_queue.put({
                            'type': 'copy_dest_error',
                            'file_index': file_idx,
                            'destination': str(task.dest_dir),
                            'error': err,
                        })
                    elif success:
                        event_queue.put({
                            'type': 'copy_dest_done',
                            'file_index': file_idx,
                            'destination': str(task.dest_dir),
                            'new_name': name,
                        })

                result.copied += 1
                event_queue.put({
                    'type': 'copy_file_done',
                    'file_index': file_idx,
                    'total': len(tagged),
                })

        # Proxies (one transcode from source, then copy to remaining destinations)
        if session.proxy.enabled and not cancel_event.is_set():
            video_groups = [g for g in file_groups if is_video(g[0].source)]
            proxy_idx = 0

            for group in video_groups:
                if cancel_event.is_set():
                    break

                proxy_idx += 1
                src = group[0].source
                new_name = group[0].new_name

                event_queue.put({
                    'type': 'proxy_start',
                    'source_name': src.name,
                    'new_name': new_name,
                    'proxy_index': proxy_idx,
                    'proxy_total': proxy_total,
                })

                # All proxies go into 02_Video/Proxies regardless of clip category
                first_dest = valid_dests[0]
                proxy_dir = first_dest / session.project_name / '02_Video' / session.proxy.subfolder

                success, proxy_filename, err = create_proxy(
                    src, proxy_dir, new_name, session.proxy, cancel_event
                )

                if not success:
                    result.proxy_errors += 1
                    result.error_messages.append(f"[proxy] {src.name}: {err}")
                    event_queue.put({'type': 'proxy_error', 'source_name': src.name, 'error': err})
                    continue

                result.proxies_done += 1
                event_queue.put({
                    'type': 'proxy_dest_done',
                    'destination': str(proxy_dir),
                    'proxy_filename': proxy_filename,
                })

                # Copy proxy to additional destinations
                proxy_src = proxy_dir / proxy_filename
                for dest in valid_dests[1:]:
                    if cancel_event.is_set():
                        break
                    extra_proxy_dir = dest / session.project_name / '02_Video' / session.proxy.subfolder
                    try:
                        extra_proxy_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(proxy_src, extra_proxy_dir / proxy_filename)
                        event_queue.put({
                            'type': 'proxy_dest_done',
                            'destination': str(extra_proxy_dir),
                            'proxy_filename': proxy_filename,
                        })
                    except OSError as e:
                        result.proxy_errors += 1
                        event_queue.put({
                            'type': 'proxy_error',
                            'source_name': src.name,
                            'error': f"Copy to {dest.name}: {e}",
                        })

                event_queue.put({
                    'type': 'proxy_file_done',
                    'proxy_index': proxy_idx,
                    'proxy_total': proxy_total,
                })

    except Exception as e:
        import traceback
        event_queue.put({'type': 'fatal_error', 'error': f"Unexpected error: {e}\n{traceback.format_exc()}"})
    finally:
        result.elapsed_seconds = time.monotonic() - t_start
        if cancel_event.is_set():
            event_queue.put({'type': 'import_cancelled'})
        else:
            event_queue.put({
                'type': 'import_done',
                'copied': result.copied,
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
    to a proxy. Posts typed event dicts to event_queue throughout.
    """
    t_start = time.monotonic()
    done = 0
    errors = 0

    try:
        # Scan for video files
        glob_fn = source_folder.rglob if recurse else source_folder.glob
        video_files: List[Path] = sorted(
            [
                p for p in glob_fn('*')
                if p.is_file()
                and not p.name.startswith('.')
                and p.suffix.lower() in VIDEO_EXTS
            ],
            key=lambda p: str(p).lower(),
        )

        total = len(video_files)
        event_queue.put({'type': 'batch_scan_done', 'total': total})

        if total == 0:
            return

        # Resolve output folder
        out_dir = output_folder if output_folder else source_folder / 'Proxies'
        out_dir.mkdir(parents=True, exist_ok=True)

        for idx, src in enumerate(video_files, start=1):
            if cancel_event.is_set():
                break

            event_queue.put({
                'type': 'batch_proxy_start',
                'index': idx,
                'total': total,
                'filename': src.name,
            })

            success, proxy_name, err = create_proxy(
                src, out_dir, src.name, settings, cancel_event
            )

            if success:
                done += 1
                event_queue.put({
                    'type': 'batch_proxy_done',
                    'index': idx,
                    'total': total,
                    'proxy_name': proxy_name,
                })
            else:
                errors += 1
                event_queue.put({
                    'type': 'batch_proxy_error',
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
