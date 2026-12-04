"""Unit tests for YouTube partial-download helpers.

Run from TwinklyWall/:

    python3 -m unittest tests.test_youtube_download -v

No Flask app and no network.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_TWINKLY = Path(__file__).resolve().parents[1]
if str(_TWINKLY) not in sys.path:
    sys.path.insert(0, str(_TWINKLY))

from unittest import mock

from youtube_clip import (  # noqa: E402
    MAX_CLIP_SECONDS,
    MAX_DOWNLOAD_BYTES,
    YOUTUBE_DASH_FORMAT,
    YOUTUBE_SINGLE_FORMAT,
    ClipRangeError,
    ClipTooLargeError,
    YouTubeUrlError,
    apply_video_duration,
    check_clip_filesize,
    choose_downloaded_file,
    ffmpeg_available,
    note_download_progress,
    resolve_clip_range,
    validate_youtube_url,
    youtube_download_attempts,
    youtube_error_is_retryable,
    youtube_error_kind,
    youtube_error_message,
    youtube_ydl_options,
    yt_dlp_section_ranges,
)

VIDEO = 'dQw4w9WgXcQ'


class YouTubeUrlTests(unittest.TestCase):
    def test_accepts_youtube_com_and_subdomains(self):
        urls = [
            f'https://www.youtube.com/watch?v={VIDEO}',
            f'https://youtube.com/watch?v={VIDEO}',
            f'https://m.youtube.com/watch?v={VIDEO}',
            f'https://music.youtube.com/watch?v={VIDEO}',
            f'http://www.youtube.com/watch?v={VIDEO}',
            f'https://www.youtube.com/watch?v={VIDEO}&list=PLxxxxxxxxxxxxxxxxxxx',
            f'  https://www.youtube.com/watch?v={VIDEO}  ',
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(validate_youtube_url(url), VIDEO)

    def test_accepts_youtu_be_shorts_embed_and_live(self):
        urls = [
            f'https://youtu.be/{VIDEO}',
            f'http://youtu.be/{VIDEO}',
            f'https://www.youtu.be/{VIDEO}?t=30',
            f'https://www.youtube.com/shorts/{VIDEO}',
            f'https://m.youtube.com/embed/{VIDEO}',
            f'https://www.youtube.com/live/{VIDEO}',
            f'https://www.youtube.com/v/{VIDEO}',
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(validate_youtube_url(url), VIDEO)

    def test_rejects_non_youtube_hosts(self):
        urls = [
            f'https://evil.example/watch?v={VIDEO}',
            f'https://evil.example/watch?v={VIDEO}&ref=youtube.com',
            f'https://notyoutube.com/watch?v={VIDEO}',
            f'https://youtube.com.evil.example/watch?v={VIDEO}',
            f'https://www.youtube.com.evil.example/watch?v={VIDEO}',
            f'https://evil.youtu.be/{VIDEO}',
            f'https://www.youtube-nocookie.com/embed/{VIDEO}',
            'https://www.youtube.com@evil.example/watch?v=' + VIDEO,
            f'https://evil.example/youtube.com/watch?v={VIDEO}',
        ]
        for url in urls:
            with self.subTest(url=url):
                with self.assertRaises(YouTubeUrlError):
                    validate_youtube_url(url)

    def test_rejects_missing_video_id_and_bad_scheme(self):
        bad = [
            '',
            None,
            '   ',
            'https://www.youtube.com/',
            'https://www.youtube.com/feed/trending',
            'https://www.youtube.com/playlist?list=PLxxxxxxxxxxxxxxxxxxx',
            'https://www.youtube.com/watch?list=PLxxxxxxxxxxxxxxxxxxx',
            f'https://www.youtube.com/watch?v=short',
            f'https://youtu.be/{VIDEO}/extra',
            f'ftp://www.youtube.com/watch?v={VIDEO}',
            f'javascript:https://www.youtube.com/watch?v={VIDEO}',
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(YouTubeUrlError):
                    validate_youtube_url(url)


class ClipRangeTests(unittest.TestCase):
    def test_cap_constant_is_30_minutes(self):
        self.assertEqual(MAX_CLIP_SECONDS, 1800)

    def test_no_range_caps_at_30_minutes_from_the_start(self):
        clip = resolve_clip_range({'url': 'ignored'})
        self.assertEqual(clip['start'], 0)
        self.assertEqual(clip['end'], 1800)
        self.assertEqual(clip['duration'], 1800)
        self.assertFalse(clip['clamped'])
        self.assertIn('30', clip['message'])
        self.assertEqual(yt_dlp_section_ranges(clip), [[0.0, 1800.0]])

    def test_over_30_minutes_is_clamped(self):
        cases = [
            {'start': 0, 'end': 3600},
            {'start': '0:00', 'end': '45:00'},
            {'start': '10:00', 'duration': '40:00'},
            {'start': 60, 'duration': 3600},
            {'end': '31:00'},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                clip = resolve_clip_range(raw)
                self.assertTrue(clip['clamped'])
                self.assertEqual(clip['duration'], 1800)
                self.assertAlmostEqual(clip['end'] - clip['start'], 1800, places=3)
                self.assertIn('clamped', clip['message'].lower())
                self.assertIn('30', clip['message'])
                bounds = yt_dlp_section_ranges(clip)
                self.assertEqual(len(bounds), 1)
                self.assertAlmostEqual(bounds[0][1] - bounds[0][0], 1800, places=3)

    def test_one_minute_to_three_minutes_stays_two_minutes(self):
        clip = resolve_clip_range({'start': '1:00', 'end': '3:00'})
        self.assertEqual(clip['start'], 60)
        self.assertEqual(clip['end'], 180)
        self.assertEqual(clip['duration'], 120)
        self.assertFalse(clip['clamped'])
        self.assertIsNone(clip['message'])
        self.assertEqual(yt_dlp_section_ranges(clip), [[60.0, 180.0]])

        clock = resolve_clip_range({'start': '00:01:00', 'end': '00:03:00'})
        self.assertEqual(clock['duration'], 120)
        self.assertFalse(clock['clamped'])

        numbered = resolve_clip_range({'start': 60, 'duration': '2:00'})
        self.assertEqual(numbered['start'], 60)
        self.assertEqual(numbered['end'], 180)
        self.assertEqual(numbered['duration'], 120)
        self.assertFalse(numbered['clamped'])

    def test_exact_30_minutes_is_not_clamped(self):
        clip = resolve_clip_range({'start': '0:00', 'end': '30:00'})
        self.assertEqual(clip['duration'], 1800)
        self.assertFalse(clip['clamped'])

    def test_invalid_ranges_rejected(self):
        cases = [
            {'start': '3:00', 'end': '1:00'},
            {'start': '1:00', 'end': '1:00'},
            {'start': -5},
            {'end': '-1:00'},
            {'start': 'nope'},
            {'start': '1:2:3:4'},
            {'duration': 0},
            {'duration': -10},
            {'start': 0, 'end': 120, 'duration': 10},
            {'start': True},
            {'start': '190:00:00'},
            {'end': '1:60'},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ClipRangeError):
                    resolve_clip_range(raw)

    def test_apply_video_duration_keeps_short_span_and_shrinks_cap(self):
        short = resolve_clip_range({'start': '1:00', 'end': '3:00'})
        kept = apply_video_duration(short, 600)
        self.assertEqual(kept['start'], 60)
        self.assertEqual(kept['end'], 180)
        self.assertEqual(kept['duration'], 120)
        self.assertFalse(kept['clamped'])

        capped = resolve_clip_range({})
        shrunk = apply_video_duration(capped, 240)
        self.assertEqual(shrunk['start'], 0)
        self.assertEqual(shrunk['end'], 240)
        self.assertEqual(shrunk['duration'], 240)
        self.assertFalse(shrunk['clamped'])
        self.assertIn('shorter', shrunk['message'])

        with self.assertRaises(ClipRangeError):
            apply_video_duration(short, 30)

    def test_filesize_guard(self):
        check_clip_filesize(1024)
        check_clip_filesize(MAX_DOWNLOAD_BYTES)
        with self.assertRaises(ClipTooLargeError):
            check_clip_filesize(MAX_DOWNLOAD_BYTES + 1)
        note_download_progress({
            'status': 'downloading',
            'downloaded_bytes': 10,
            'total_bytes': MAX_DOWNLOAD_BYTES + 50_000_000,
        })
        with self.assertRaises(ClipTooLargeError):
            note_download_progress({
                'status': 'downloading',
                'downloaded_bytes': MAX_DOWNLOAD_BYTES + 1,
            })

    def test_choose_downloaded_file_uses_existing_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / 'clip.mp4'
            real.write_bytes(b'\x00\x00\x00\x18ftyp')
            missing = root / 'missing.webm'
            chosen = choose_downloaded_file(
                {'requested_downloads': [{'filepath': str(real)}]},
                missing,
            )
            self.assertEqual(chosen, real.resolve())


class YouTubeFormatRetryTests(unittest.TestCase):
    def test_ffmpeg_check_uses_which(self):
        with mock.patch('youtube_clip.shutil.which', return_value=None) as which:
            self.assertFalse(ffmpeg_available())
        which.assert_called_once_with('ffmpeg')
        with mock.patch('youtube_clip.shutil.which', return_value=r'C:\ffmpeg\bin\ffmpeg.exe'):
            self.assertTrue(ffmpeg_available())

    def test_with_ffmpeg_prefers_dash_merge_and_skips_hls_until_the_end(self):
        attempts = youtube_download_attempts(True)
        self.assertEqual(len(attempts), 4)
        self.assertEqual(
            [item['player_client'] for item in attempts],
            [None, ('android',), ('ios',), None],
        )
        self.assertEqual(
            [item['skip'] for item in attempts],
            [['hls'], ['hls'], ['hls'], []],
        )
        for attempt in attempts:
            self.assertEqual(attempt['format'], YOUTUBE_DASH_FORMAT)
            self.assertIn('bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]', attempt['format'])
            self.assertIn('bestvideo[height<=720]+bestaudio', attempt['format'])
            self.assertEqual(attempt['format_sort'], ['proto:https'])
            self.assertTrue(attempt['merge'])
            self.assertNotIn('dash', attempt['skip'])
            self.assertNotEqual(sorted(attempt['skip']), ['dash', 'hls'])

        first = youtube_ydl_options(attempts[0], 'clip.%(ext)s')
        self.assertEqual(first['extractor_args']['youtube']['skip'], ['hls'])
        self.assertNotIn('player_client', first['extractor_args']['youtube'])
        self.assertEqual(first['merge_output_format'], 'mp4')
        self.assertEqual(first['format_sort'], ['proto:https'])
        self.assertNotIn('download_ranges', first)

        last = youtube_ydl_options(attempts[-1], 'clip.%(ext)s', quiet=True)
        youtube_args = last.get('extractor_args', {}).get('youtube', {})
        self.assertNotIn('skip', youtube_args)
        self.assertNotIn('player_client', youtube_args)
        self.assertTrue(last['quiet'])
        self.assertTrue(last['no_warnings'])

        ios = youtube_ydl_options(attempts[2], 'clip.%(ext)s')
        self.assertEqual(ios['extractor_args']['youtube']['player_client'], ['ios'])
        self.assertEqual(ios['extractor_args']['youtube']['skip'], ['hls'])

    def test_without_ffmpeg_uses_a_single_file_and_allows_hls(self):
        attempts = youtube_download_attempts(False)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(
            [item['player_client'] for item in attempts],
            [None, ('android',), ('ios',)],
        )
        for attempt in attempts:
            self.assertEqual(attempt['format'], YOUTUBE_SINGLE_FORMAT)
            self.assertNotIn('+', attempt['format'])
            self.assertNotIn('bestvideo', attempt['format'])
            self.assertEqual(attempt['skip'], [])
            self.assertFalse(attempt['merge'])
            opts = youtube_ydl_options(attempt, 'clip.%(ext)s')
            self.assertNotIn('merge_output_format', opts)
            self.assertNotIn('skip', opts.get('extractor_args', {}).get('youtube', {}))
            self.assertEqual(opts['format_sort'], ['proto:https'])

    def test_attempt_lists_are_independent(self):
        first = youtube_download_attempts(True)
        first[0]['skip'].append('dash')
        first[1]['format_sort'].append('res')
        again = youtube_download_attempts(True)
        self.assertEqual(again[0]['skip'], ['hls'])
        self.assertEqual(again[1]['format_sort'], ['proto:https'])

    def test_format_and_forbidden_errors_are_retryable_and_plain(self):
        format_dump = (
            'ERROR: [youtube] dQw4w9WgXcQ: Requested format is not available. '
            'Use --list-formats for a list of available formats\n'
            'ID  EXT   RESOLUTION\n'
            + '\n'.join(f'{index} mp4 720p https://example.test/403' for index in range(40))
        )
        format_exc = Exception(format_dump)
        self.assertEqual(youtube_error_kind(format_exc), 'format')
        self.assertTrue(youtube_error_is_retryable(format_exc))
        message = youtube_error_message(format_exc)
        self.assertNotIn('--list-formats', message)
        self.assertNotIn('RESOLUTION', message)
        self.assertNotIn('\n', message)
        self.assertIn('usable video format', message)
        self.assertLess(len(message), 200)

        missing_ffmpeg = youtube_error_message(format_exc, ffmpeg_present=False)
        self.assertIn('ffmpeg', missing_ffmpeg)
        self.assertNotIn('--list-formats', missing_ffmpeg)

        forbidden = Exception('ERROR: unable to download video data: HTTP Error 403: Forbidden')
        self.assertEqual(youtube_error_kind(forbidden), 'forbidden')
        self.assertTrue(youtube_error_is_retryable(forbidden))
        forbidden_message = youtube_error_message(forbidden)
        self.assertIn('403', forbidden_message)
        self.assertNotIn('unable to download', forbidden_message)

        wrapped = Exception('unable to download video data')
        wrapped.__cause__ = Exception('HTTP Error 403: Forbidden')
        self.assertTrue(youtube_error_is_retryable(wrapped))
        self.assertIn('403', youtube_error_message(wrapped))

        self.assertFalse(youtube_error_is_retryable(Exception('ERROR: Private video')))
        self.assertFalse(youtube_error_is_retryable(
            Exception('Downloaded clip is too large (3000 MB). Limit is 2048 MB.')
        ))

    def test_other_errors_stay_short(self):
        self.assertEqual(
            youtube_error_message(Exception('ERROR: Video unavailable')),
            'Video unavailable',
        )
        traced = Exception('network dropped\nTraceback (most recent call last):\n' + ('x' * 800))
        self.assertEqual(youtube_error_message(traced), 'network dropped')
        long_line = youtube_error_message(Exception('y' * 500))
        self.assertLessEqual(len(long_line), 243)
        self.assertTrue(long_line.endswith('...'))
        self.assertNotIn('\n', long_line)
        self.assertEqual(youtube_error_message(Exception('   ')), 'YouTube download failed')


if __name__ == '__main__':
    unittest.main()
