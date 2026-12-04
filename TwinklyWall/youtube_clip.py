"""YouTube clip URL and time-range helpers.

Pure functions used by ``POST /api/youtube/download``. They do not start
Flask and they do not touch the network, so unit tests can import this
module on its own.

Request fields (also documented on the Flask route):

- ``url``: http(s) YouTube URL with a real video id.
- ``start``: optional clip start. Seconds (number or numeric string),
  ``mm:ss``, or ``hh:mm:ss``. Defaults to 0.
- ``end``: optional clip end, same formats. Must be greater than start.
- ``duration``: optional clip length, same formats. Used when ``end`` is
  omitted (``end = start + duration``). If both are set they must agree
  within half a second.

The downloaded span is hard-capped at 30 minutes. A longer request is
clamped; omitting both ``end`` and ``duration`` downloads at most 30
minutes from ``start``.

Format and retry helpers used by the download route also live here.
They do not import yt-dlp, Flask, or the network. The route still sets
``download_ranges`` so only the requested section is fetched.
"""

from __future__ import annotations

import math
import re
import shutil
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MAX_CLIP_SECONDS = 30 * 60
# Bytes actually written for one clip. A 30-minute 720p file is normally
# well under 1 GB; 2 GiB is the abort line for a runaway download.
# This is intentionally NOT yt-dlp's max_filesize: that option is compared
# to the full format size and would reject a short section of a long video.
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
MAX_TIMESTAMP_SECONDS = 100 * 3600

_VIDEO_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')
_SECTION_KINDS = frozenset({'shorts', 'embed', 'live', 'v'})
_MEDIA_SUFFIXES = frozenset({'.mp4', '.mkv', '.webm', '.mov', '.m4v'})


class YouTubeUrlError(ValueError):
    """The URL is missing or is not a YouTube video link."""


class ClipRangeError(ValueError):
    """start/end/duration is missing, negative, or otherwise unusable."""


class ClipTooLargeError(Exception):
    """The clip exceeded the on-disk size guard."""


def format_clock(seconds: float) -> str:
    """Format seconds as m:ss or h:mm:ss."""
    total = int(round(max(0.0, float(seconds))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f'{hours}:{minutes:02d}:{secs:02d}'
    return f'{minutes}:{secs:02d}'


def _round_seconds(value: float) -> float:
    return round(float(value), 3)


def _present(data: dict, key: str) -> bool:
    if key not in data:
        return False
    value = data.get(key)
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def parse_time_value(value, field_name: str) -> float:
    """Parse seconds, mm:ss, or hh:mm:ss. Raises ClipRangeError."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ClipRangeError(
            f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
        )

    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ClipRangeError(
                f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
            )
        if ':' in text:
            parts = [part.strip() for part in text.split(':')]
            if len(parts) not in (2, 3) or any(not part for part in parts):
                raise ClipRangeError(
                    f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
                )
            try:
                numbers = [float(part) for part in parts]
            except ValueError as exc:
                raise ClipRangeError(
                    f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
                ) from exc
            if any((not math.isfinite(number) or number < 0) for number in numbers):
                raise ClipRangeError(f'{field_name} cannot be negative')
            if len(numbers) == 2:
                minutes, seconds = numbers
                if seconds >= 60:
                    raise ClipRangeError(f'{field_name} seconds must be under 60')
                parsed = minutes * 60 + seconds
            else:
                hours, minutes, seconds = numbers
                if minutes >= 60 or seconds >= 60:
                    raise ClipRangeError(
                        f'{field_name} minutes and seconds must be under 60'
                    )
                parsed = hours * 3600 + minutes * 60 + seconds
        else:
            try:
                parsed = float(text)
            except ValueError as exc:
                raise ClipRangeError(
                    f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
                ) from exc
    else:
        parsed = float(value)

    if not math.isfinite(parsed):
        raise ClipRangeError(
            f'{field_name} is not a valid time (use seconds, mm:ss, or hh:mm:ss)'
        )
    if parsed < 0:
        raise ClipRangeError(f'{field_name} cannot be negative')
    if parsed > MAX_TIMESTAMP_SECONDS:
        raise ClipRangeError(f'{field_name} is too large')
    return _round_seconds(parsed)


def resolve_clip_range(data: dict) -> dict:
    """Resolve start/end/duration and apply the 30-minute cap.

    Returns a dict with start, end, duration (seconds), clamped (bool),
    and message (str or None). ``clamped`` is true only when the caller
    asked for more than 30 minutes and the span was shortened.
    """
    if not isinstance(data, dict):
        raise ClipRangeError('JSON body must be an object')

    has_start = _present(data, 'start')
    has_end = _present(data, 'end')
    has_duration = _present(data, 'duration')

    start = parse_time_value(data.get('start'), 'start') if has_start else 0.0
    end = parse_time_value(data.get('end'), 'end') if has_end else None
    duration = parse_time_value(data.get('duration'), 'duration') if has_duration else None

    if duration is not None and duration <= 0:
        raise ClipRangeError('duration must be greater than 0')
    if end is not None and end <= start:
        raise ClipRangeError('end must be greater than start')
    if end is not None and duration is not None and abs((start + duration) - end) > 0.5:
        raise ClipRangeError('end and duration do not match')

    clamped = False
    message = None
    if end is None and duration is None:
        end = _round_seconds(start + MAX_CLIP_SECONDS)
        span = _round_seconds(end - start)
        if has_start:
            message = (
                'No end or duration given; downloading 30 minutes '
                f'from {format_clock(start)} to {format_clock(end)}.'
            )
        else:
            message = (
                'No time range given; downloading the first 30 minutes '
                f'({format_clock(0)}–{format_clock(end)}).'
            )
    else:
        if end is None:
            end = _round_seconds(start + float(duration))
        span = _round_seconds(float(end) - start)
        if span > MAX_CLIP_SECONDS + 0.5:
            end = _round_seconds(start + MAX_CLIP_SECONDS)
            span = _round_seconds(float(end) - start)
            clamped = True
            message = (
                'Requested clip is longer than 30 minutes, so it was clamped '
                f'to 30 minutes ({format_clock(start)}–{format_clock(end)}).'
            )

    if span <= 0 or float(end) <= start:
        raise ClipRangeError('end must be greater than start')

    return {
        'start': _round_seconds(start),
        'end': _round_seconds(float(end)),
        'duration': span,
        'clamped': clamped,
        'message': message,
    }


def apply_video_duration(clip: dict, video_duration) -> dict:
    """Shrink a resolved clip to a known video length.

    Does not flip ``clamped``; that flag is only the 30-minute policy.
    ``video_duration`` None leaves the clip unchanged. Raises ClipRangeError
    when start is already at or past the end of the video.
    """
    result = {
        'start': clip['start'],
        'end': clip['end'],
        'duration': clip['duration'],
        'clamped': bool(clip['clamped']),
        'message': clip.get('message'),
    }
    if video_duration is None:
        return result
    try:
        length = float(video_duration)
    except (TypeError, ValueError):
        return result
    if not math.isfinite(length) or length <= 0:
        return result

    if result['start'] >= length - 0.001:
        raise ClipRangeError(
            f'start is past the end of the video ({format_clock(length)})'
        )
    if result['end'] <= length:
        return result

    result['end'] = _round_seconds(length)
    result['duration'] = _round_seconds(result['end'] - result['start'])
    start_clock = format_clock(result['start'])
    end_clock = format_clock(result['end'])
    if result['clamped']:
        result['message'] = (
            'Requested clip is longer than 30 minutes, so it was clamped to '
            f'30 minutes. The video ends at {end_clock}, so the clip is '
            f'{start_clock}–{end_clock}.'
        )
    else:
        result['message'] = (
            f'Downloading {start_clock}–{end_clock} '
            '(the video is shorter than the 30-minute cap).'
        )
    return result


def yt_dlp_section_ranges(clip: dict) -> list:
    """Bounds for ``yt_dlp.utils.download_range_func([], ranges)``.

    That callback is the Python form of ``--download-sections "*start-end"``
    and is what makes yt-dlp fetch only this span.
    """
    start = float(clip['start'])
    end = float(clip['end'])
    if end <= start:
        raise ClipRangeError('end must be greater than start')
    return [[start, end]]


def download_section_spec(clip: dict) -> str:
    """yt-dlp CLI section string, e.g. ``*60.000-180.000``."""
    start, end = yt_dlp_section_ranges(clip)[0]
    return f'*{start:.3f}-{end:.3f}'


def _too_large_message(num_bytes: int) -> str:
    limit_mb = MAX_DOWNLOAD_BYTES / (1024 * 1024)
    got_mb = num_bytes / (1024 * 1024)
    return (
        f'Downloaded clip is too large ({got_mb:.0f} MB). '
        f'Limit is {limit_mb:.0f} MB.'
    )


def check_clip_filesize(num_bytes: int) -> None:
    """Raise ClipTooLargeError if the saved clip is absurdly large."""
    try:
        size = int(num_bytes)
    except (TypeError, ValueError) as exc:
        raise ClipTooLargeError('Clip file size is invalid') from exc
    if size > MAX_DOWNLOAD_BYTES:
        raise ClipTooLargeError(_too_large_message(size))


def note_download_progress(status: dict) -> None:
    """yt-dlp progress hook body.

    Aborts once bytes actually received pass the size guard. Advertised
    total size is ignored: yt-dlp often reports the full video size even
    while fetching a section.
    """
    if not isinstance(status, dict) or status.get('status') != 'downloading':
        return
    downloaded = status.get('downloaded_bytes') or 0
    try:
        downloaded = int(downloaded)
    except (TypeError, ValueError):
        return
    if downloaded > MAX_DOWNLOAD_BYTES:
        raise ClipTooLargeError(_too_large_message(downloaded))


def _is_youtube_host(host: str) -> bool:
    if host in {'youtu.be', 'www.youtu.be'}:
        return True
    return host == 'youtube.com' or host.endswith('.youtube.com')


def _video_id_from_parsed(host: str, parsed) -> str | None:
    path = parsed.path or ''
    parts = [part for part in path.split('/') if part]
    if host in {'youtu.be', 'www.youtu.be'}:
        if len(parts) == 1 and _VIDEO_ID_RE.fullmatch(parts[0]):
            return parts[0]
        return None
    if path.rstrip('/') == '/watch':
        values = parse_qs(parsed.query).get('v') or []
        if values and _VIDEO_ID_RE.fullmatch(values[0]):
            return values[0]
        return None
    if (
        len(parts) == 2
        and parts[0] in _SECTION_KINDS
        and _VIDEO_ID_RE.fullmatch(parts[1])
    ):
        return parts[1]
    return None


def validate_youtube_url(url) -> str:
    """Return the video id, or raise YouTubeUrlError.

    Hosts must be youtube.com (any subdomain, including www, m, and music)
    or youtu.be. A different host is rejected even when the string contains
    ``youtube.com``. http and https are allowed. A video id is required
    (``watch?v=``, ``youtu.be/<id>``, ``/shorts/``, ``/embed/``, ``/live/``,
    or ``/v/``).
    """
    if not isinstance(url, str) or not url.strip():
        raise YouTubeUrlError('No URL provided')
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or '').lower()
    if scheme not in {'http', 'https'}:
        raise YouTubeUrlError('URL must use http or https')
    host = (parsed.hostname or '').lower().rstrip('.')
    if not host or not _is_youtube_host(host):
        raise YouTubeUrlError('URL must be a YouTube link (youtube.com or youtu.be)')
    video_id = _video_id_from_parsed(host, parsed)
    if not video_id:
        raise YouTubeUrlError(
            'URL must include a YouTube video id '
            '(watch?v=, youtu.be/id, shorts, embed, or live)'
        )
    return video_id


def choose_downloaded_file(info, prepared: Path) -> Path:
    """Pick the media file yt-dlp actually wrote.

    Prefers an existing mp4 listed on the info dict, then any other media
    file among the candidates. Raises FileNotFoundError when nothing is on
    disk.
    """
    candidates: list[Path] = []
    requested = []
    if isinstance(info, dict):
        requested.extend(info.get('requested_downloads') or [])
        if info.get('filepath'):
            candidates.append(Path(info['filepath']))
        for entry in info.get('entries') or []:
            if isinstance(entry, dict):
                requested.extend(entry.get('requested_downloads') or [])
    for item in requested:
        if not isinstance(item, dict):
            continue
        for key in ('filepath', 'filename'):
            if item.get(key):
                candidates.append(Path(item[key]))
    prepared_path = Path(prepared)
    candidates.append(prepared_path)
    for suffix in _MEDIA_SUFFIXES:
        candidates.append(prepared_path.with_suffix(suffix))

    seen = set()
    existing: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if (
            resolved.is_file()
            and resolved.stat().st_size > 0
            and resolved.suffix.lower() in _MEDIA_SUFFIXES
        ):
            existing.append(resolved)
    if not existing:
        raise FileNotFoundError('yt-dlp finished but the clip file was not found')
    existing.sort(key=lambda path: (path.suffix.lower() != '.mp4', -path.stat().st_mtime))
    return existing[0]


# 720p mp4 when it is a single file, otherwise a DASH video+audio merge.
# https is sorted ahead of m3u8 so HLS is used only when DASH does not match.
YOUTUBE_DASH_FORMAT = (
    'best[ext=mp4][height<=720]/'
    'bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/'
    'bestvideo[height<=720]+bestaudio/'
    'best[height<=720]/best'
)
# Single combined file. No bestvideo+bestaudio merge, so ffmpeg is not required.
YOUTUBE_SINGLE_FORMAT = 'best[ext=mp4][height<=720]/best[height<=720]/best'
YOUTUBE_FORMAT_SORT = ('proto:https',)

# None means yt-dlp's own recommended player clients (the set that listed
# DASH and HLS on the Pi). android and ios are the extra clients. The last
# merge attempt allows HLS on that recommended set. tv_embedded was removed
# in yt-dlp 2026.01, and web is SABR-only in 2026.11, so neither is pinned.
_MERGE_CLIENT_PLAN = (
    (None, True),
    (('android',), True),
    (('ios',), True),
    (None, False),
)
_SINGLE_CLIENT_PLAN = (
    (None, False),
    (('android',), False),
    (('ios',), False),
)

_FORMAT_UNAVAILABLE_MARKERS = (
    'requested format is not available',
    'no video formats',
    'format is not available',
)
_ERROR_MESSAGE_LIMIT = 240


def ffmpeg_available() -> bool:
    """True when ffmpeg is on PATH (needed to merge DASH video and audio)."""
    return shutil.which('ffmpeg') is not None


def youtube_download_attempts(ffmpeg_present: bool) -> list[dict]:
    """Short ordered list of format / client attempts.

    With ffmpeg, the first attempts skip HLS only and request a DASH merge.
    The last attempt allows HLS. Without ffmpeg, every attempt uses a
    single combined progressive or HLS format and does not ask for a merge.

    Each attempt dict has format, format_sort, skip, player_client, merge.
    ``player_client`` is None or a tuple of client names. ``skip`` is a
    list of yt-dlp youtube skip tokens (``hls`` only, never both).
    """
    if ffmpeg_present:
        plan = _MERGE_CLIENT_PLAN
        chosen = YOUTUBE_DASH_FORMAT
        merge = True
    else:
        plan = _SINGLE_CLIENT_PLAN
        chosen = YOUTUBE_SINGLE_FORMAT
        merge = False

    attempts = []
    for player_client, skip_hls in plan:
        attempts.append({
            'format': chosen,
            'format_sort': list(YOUTUBE_FORMAT_SORT),
            'skip': ['hls'] if skip_hls else [],
            'player_client': None if player_client is None else tuple(player_client),
            'merge': merge,
        })
    return attempts


def youtube_ydl_options(attempt: dict, outtmpl: str, *, quiet: bool = False) -> dict:
    """yt-dlp options for one attempt.

    Does not set ``download_ranges``. The route adds that so the section
    limit stays in the caller.
    """
    opts = {
        'format': attempt['format'],
        'outtmpl': outtmpl,
        'quiet': quiet,
        'no_warnings': quiet,
        'noplaylist': True,
        'overwrites': True,
        'socket_timeout': 30,
        'format_sort': list(attempt.get('format_sort') or YOUTUBE_FORMAT_SORT),
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        },
    }
    if attempt.get('merge'):
        opts['merge_output_format'] = 'mp4'
    youtube_args: dict = {}
    skip = [item for item in (attempt.get('skip') or []) if item]
    if skip:
        youtube_args['skip'] = list(skip)
    player_client = attempt.get('player_client')
    if player_client:
        youtube_args['player_client'] = [str(name) for name in player_client]
    if youtube_args:
        opts['extractor_args'] = {'youtube': youtube_args}
    return opts


def _exception_text(exc: BaseException) -> str:
    parts: list[str] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(str(current))
        current = current.__cause__ or current.__context__
    return '\n'.join(parts)


def _is_format_unavailable(text: str) -> bool:
    return any(marker in text for marker in _FORMAT_UNAVAILABLE_MARKERS)


def _is_forbidden(text: str) -> bool:
    return '403' in text or 'forbidden' in text


def youtube_error_kind(exc: BaseException) -> str | None:
    """``format``, ``forbidden``, or None.

    The primary message wins, so a format dump that happens to contain
    ``403`` inside a media URL stays a format error.
    """
    primary = str(exc).lower()
    if _is_format_unavailable(primary):
        return 'format'
    if _is_forbidden(primary):
        return 'forbidden'
    full = _exception_text(exc).lower()
    if _is_format_unavailable(full):
        return 'format'
    if _is_forbidden(full):
        return 'forbidden'
    return None


def youtube_error_is_retryable(exc: BaseException) -> bool:
    """True for format-unavailable and HTTP 403 / Forbidden."""
    return youtube_error_kind(exc) in {'format', 'forbidden'}


def youtube_error_message(exc: BaseException, *, ffmpeg_present: bool | None = None) -> str:
    """Short JSON error text. Format and 403 messages are fixed sentences."""
    kind = youtube_error_kind(exc)
    if kind == 'forbidden':
        return 'YouTube blocked this download (HTTP 403). Wait a moment and try again.'
    if kind == 'format':
        if ffmpeg_present is False:
            return (
                'YouTube did not offer a single combined file for this clip, '
                'and ffmpeg is not available to merge separate audio and video.'
            )
        return (
            'YouTube did not offer a usable video format for this clip. '
            'Try again, or choose another video.'
        )
    text = str(exc).strip()
    line = text.splitlines()[0].strip() if text else ''
    if line.lower().startswith('error:'):
        line = line.split(':', 1)[1].strip()
    if len(line) > _ERROR_MESSAGE_LIMIT:
        line = line[:_ERROR_MESSAGE_LIMIT].rstrip() + '...'
    return line or 'YouTube download failed'
