#!/usr/bin/env python3
"""Create a tracklist (CSV) from audio files - single tracks or whole DJ sets - with Shazam.

Every audio file is sampled at regular intervals: a short segment is cut out with FFmpeg and sent to Shazam
(shazamio). Detections of the same track are merged, the approximate transition times are estimated and the
chronological tracklist is saved as CSV. The CSV can be used directly as input of create_playlist.py.
Run without arguments (or with -h/--help) for usage.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Iterable, Optional

# --- Paths (same convention as the other scripts of this project) ---
if getattr(sys, "frozen", False):
    BASEDIR = os.path.dirname(sys.executable)  # PyInstaller bundle
else:
    BASEDIR = os.path.dirname(os.path.abspath(__file__))
PLAYLISTS_DIR = os.path.join(BASEDIR, "playlists")

# Extensions picked up when a folder is given (files named explicitly are always tried; FFmpeg decides).
AUDIO_EXTENSIONS = (".mp3", ".flac", ".wav", ".mpeg", ".mpg", ".mp2", ".m4a", ".ogg")

DEFAULT_SEGMENT = 60.0  # seconds of the file that belong to one query (--interval defaults to the same)
SHAZAM_WINDOW = 12.0  # ... of which shazamio analyses only this much from the middle (Shazam finds nothing in 15 s or more)
MIN_WINDOW = 5.0  # a (last) segment shorter than this is not worth a query
GAP_MIN_SAMPLES = 3  # that many unrecognized samples in a row are reported as "unrecognized section"
ERROR_WAITS = (5, 15)  # seconds to wait before the 2nd / 3rd attempt of a query after a network or server error
RATE_LIMIT_WAITS = (30, 60, 120)  # ... and after "too many requests" (HTTP 429): Shazam throttles
MAX_DELAY = 60.0  # the pause between two queries grows to at most this many seconds when Shazam throttles
THROTTLE_STEP = 2.0  # ... in steps of this many seconds
DEFAULT_DELAY = 17.0  # seconds between the starts of two queries
MAX_CONSECUTIVE_ERRORS = 5  # abort a file after that many failed queries in a row
HEADER = ["Position", "Start", "Title", "Artist", "Album", "Hits", "Source", "Tidal ID", "Spotify ID"]


# =====================================================================================
# Data
# =====================================================================================
@dataclass
class Hit:
    """A track as Shazam names it."""

    key: str  # Shazam's ID of the track - equal keys are the same track
    title: str
    artist: str
    album: str

    def same_song(self, other: "Hit") -> bool:
        """Shazam gives one song several keys (single / album / remix releases), so equal keys are not required:
        the same artist and the same title without its '(Radio Edit)' / '[... Remix]' / '- Mix' parts also count."""
        return self.key == other.key or (_song_id(self) == _song_id(other) and _song_id(self)[0] != "")


def _song_id(hit: Hit) -> tuple[str, str]:
    def plain(text: str) -> str:
        return re.sub(r"[\W_]+", "", text.casefold())

    title = re.sub(r"\s*[\(\[].*?[\)\]]", "", hit.title).split(" - ")[0]
    return plain(title) or plain(hit.title), plain(hit.artist)


@dataclass
class Sample:
    """One query: the segment [start, end] (seconds) of the file and what Shazam found in it."""

    start: float
    end: float
    hit: Optional[Hit]


@dataclass
class Run:
    """All detections of one track that follow each other: it is audible from first_start to last_end."""

    hit: Hit
    first_start: float
    last_end: float
    hits: int
    seen: dict = field(default_factory=dict)  # key -> [number of detections, Hit] (a song can have several keys)

    def matches(self, hit: Hit) -> bool:
        return any(seen_hit.same_song(hit) for _, seen_hit in self.seen.values())

    def add(self, hit: Hit, count: int = 1) -> None:
        self.seen.setdefault(hit.key, [0, hit])[0] += count
        self.hit = max(self.seen.values(), key=lambda v: v[0])[1]  # the version heard most often (first one on a tie)


@dataclass
class Entry:
    """One CSV row of a file: a track (hit is set) or an unrecognized section (hit is None)."""

    start: float
    hit: Optional[Hit]
    hits: int = 0


# =====================================================================================
# Pure logic (no I/O)
# =====================================================================================
def plan_windows(duration: float, segment: float, interval: float) -> list[tuple[float, float]]:
    """(start, length) of every segment to query: one every `interval` seconds, `segment` seconds long.
    Segments overlap if interval < segment. A too short rest at the end is skipped."""
    windows: list[tuple[float, float]] = []
    t = 0.0
    while t < duration:
        length = min(segment, duration - t)
        if length < MIN_WINDOW and windows:
            break
        windows.append((t, length))
        t += interval
    return windows


def hit_from_shazam(result: dict) -> Optional[Hit]:
    """Shazam's answer -> Hit (None if nothing was recognized)."""
    track = (result or {}).get("track")
    if not track or not track.get("title"):
        return None
    album = ""
    for section in track.get("sections") or []:
        for item in section.get("metadata") or []:
            if str(item.get("title", "")).casefold() == "album":
                album = str(item.get("text", ""))
    title, artist = str(track["title"]), str(track.get("subtitle") or "")
    return Hit(key=str(track.get("key") or f"{artist}|{title}"), title=title, artist=artist, album=album)


def merge_samples(samples: list[Sample], min_hits: int = 1) -> list[Run]:
    """Merges the detections of the same song into runs (unrecognized samples in between do not split a run).
    Runs with fewer than min_hits detections are dropped as probable false detections; the runs next to a
    dropped one are merged if they are the same track."""
    runs: list[Run] = []
    for s in samples:
        if s.hit is None:
            continue
        if runs and runs[-1].matches(s.hit):
            runs[-1].last_end = s.end
            runs[-1].hits += 1
            runs[-1].add(s.hit)
        else:
            run = Run(s.hit, s.start, s.end, 1)
            run.add(s.hit)
            runs.append(run)
    if min_hits > 1:
        kept: list[Run] = []
        for r in (r for r in runs if r.hits >= min_hits):
            if kept and any(kept[-1].matches(h) for _, h in r.seen.values()):
                kept[-1].last_end = r.last_end
                kept[-1].hits += r.hits
                for key, (count, hit) in r.seen.items():
                    kept[-1].add(hit, count)
            else:
                kept.append(r)
        runs = kept
    return runs


def build_entries(samples: list[Sample], runs: list[Run], interval: float, gaps: bool = True) -> list[Entry]:
    """Chronological entries of one file with the estimated start (= transition into the track) of each.

    A track A that is followed by B was last heard in the segment ending at A.last_end, B was first heard in the
    segment starting at B.first_start; the transition lies in between - the middle is taken. The first track
    starts at 0 (a long unrecognized beginning is reported as its own section instead)."""
    if not runs:
        return [Entry(0.0, None)]

    def missed(lo: float, hi: float) -> int:  # queries that started in [lo, hi) and found no track of the runs
        return sum(1 for s in samples if lo <= s.start < hi)

    entries: list[Entry] = []
    lead = missed(0.0, runs[0].first_start)
    if gaps and lead >= GAP_MIN_SAMPLES:
        entries.append(Entry(0.0, None))
        entries.append(Entry(runs[0].first_start, runs[0].hit, runs[0].hits))
    else:
        entries.append(Entry(0.0, runs[0].hit, runs[0].hits))
    for prev, run in zip(runs, runs[1:]):
        floor = entries[-1].start
        if gaps and missed(prev.last_end, run.first_start) >= GAP_MIN_SAMPLES:
            entries.append(Entry(max(prev.last_end, floor), None))
            entries.append(Entry(max(run.first_start, prev.last_end), run.hit, run.hits))
        else:
            entries.append(Entry(max((prev.last_end + run.first_start) / 2, floor), run.hit, run.hits))
    tail_start = runs[-1].last_end
    if gaps and missed(tail_start, float("inf")) >= GAP_MIN_SAMPLES:
        entries.append(Entry(tail_start, None))
    return entries


def format_time(seconds: float) -> str:
    total = int(round(seconds))
    return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"


def natural_key(path: str):
    """'Track 2.mp3' sorts before 'Track 10.mp3'."""
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", os.path.basename(path))]


# =====================================================================================
# FFmpeg
# =====================================================================================
def find_ffmpeg(explicit: Optional[str]) -> str:
    """--ffmpeg, then ffmpeg on the PATH, then the binary of the optional 'imageio-ffmpeg' package."""
    if explicit:
        if shutil.which(explicit) or os.path.isfile(explicit):
            return explicit
        sys.exit(f"❌ FFmpeg not found: {explicit}")
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    sys.exit(
        "❌ FFmpeg is needed but was not found.\n"
        "   Install it (Linux: sudo apt install ffmpeg | macOS: brew install ffmpeg | Windows: winget install ffmpeg)\n"
        "   or simply run: pip install imageio-ffmpeg   (or give the program with --ffmpeg PATH)."
    )


def _ffmpeg_stderr(ffmpeg: str, *args: str) -> str:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    return result.stderr


def _hms(match: re.Match) -> float:
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


def audio_duration(ffmpeg: str, path: str) -> float:
    """Length of the file in seconds (read from the header; decoded once if the header has none)."""
    out = _ffmpeg_stderr(ffmpeg, "-i", path)
    if "Invalid data found" in out or "No such file" in out or "Permission denied" in out:
        raise RuntimeError(out.strip().splitlines()[-1] if out.strip() else "cannot read the file")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if match:
        return _hms(match)
    out = _ffmpeg_stderr(ffmpeg, "-i", path, "-vn", "-f", "null", "-")  # no duration in the header
    times = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if not times:
        raise RuntimeError("no audio found in the file")
    return _hms(re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", ":".join(times[-1])))


def extract_segment(ffmpeg: str, path: str, start: float, length: float, out_path: str) -> None:
    """Cuts [start, start+length] out of the file as mono 16 kHz WAV (what Shazam works with)."""
    if os.path.exists(out_path):
        os.remove(out_path)
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
         "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out_path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    if result.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) <= 44:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "no audio in this segment"
        raise RuntimeError(f"FFmpeg: {detail}")


# =====================================================================================
# Input files
# =====================================================================================
def collect_files(inputs: list[str], recursive: bool) -> list[str]:
    """Files named explicitly stay in the given order; the audio files of a folder are added sorted by name."""
    files: list[str] = []
    for item in inputs:
        if os.path.isdir(item):
            found: list[str] = []
            for root, dirs, names in os.walk(item):
                found += [os.path.join(root, n) for n in names if n.lower().endswith(AUDIO_EXTENSIONS)]
                if not recursive:
                    break
            if not found:
                print(f"⚠️ No audio files ({', '.join(AUDIO_EXTENSIONS)}) in folder: {item}")
            files += sorted(found, key=lambda p: (os.path.dirname(p), natural_key(p)))
        elif os.path.isfile(item):
            files.append(item)
        else:
            print(f"⚠️ Not found: {item}")
    unique = list(dict.fromkeys(os.path.abspath(f) for f in files))
    return unique


def default_output(inputs: list[str]) -> str:
    if len(inputs) == 1:
        base = os.path.basename(os.path.abspath(inputs[0]))
        name = base if os.path.isdir(inputs[0]) else os.path.splitext(base)[0]
        return os.path.join(PLAYLISTS_DIR, f"{name}_tracklist.csv")
    return os.path.join(PLAYLISTS_DIR, "tracklist.csv")


def confirm(question: str) -> bool:
    try:
        return input(f"{question} (y/n): ").strip().lower() in ("y", "yes", "j", "ja")
    except EOFError:
        print("\nℹ️ No interactive input available.")
        return False
    except KeyboardInterrupt:
        print("\n⏹️ Cancelled.")
        return False


# =====================================================================================
# Shazam
# =====================================================================================
class ScanAborted(Exception):
    """Shazam cannot be used any more for the current file (too many failures in a row)."""


class Pacing:
    """The time between the starts of two queries. `delay` starts as asked (--delay) and grows by THROTTLE_STEP seconds
    every time Shazam throttles the requests (at most MAX_DELAY, or --delay if that is larger)."""

    def __init__(self, delay: float):
        self.delay = delay
        self.limit = max(MAX_DELAY, delay)

    def slow_down(self) -> None:
        self.delay = min(self.delay + THROTTLE_STEP, self.limit)


def is_rate_limit(exc: Exception) -> bool:
    return any(c.__name__ == "RateLimited" for c in type(exc).__mro__) or "rate limit" in str(exc).lower()


async def recognize(shazam, wav_path: str, pacing: Optional[Pacing] = None) -> Optional[Hit]:
    """One Shazam query. Errors are retried after a pause (a long one if Shazam throttles us, and the pause between
    the queries grows then); raises the last error if all attempts fail."""
    attempt = 0
    while True:
        try:
            return hit_from_shazam(await shazam.recognize(wav_path))
        except Exception as exc:  # network trouble, rate limit, server error
            limited = is_rate_limit(exc)
            waits = RATE_LIMIT_WAITS if limited else ERROR_WAITS
            if attempt >= len(waits):
                raise
            wait = waits[attempt]
            attempt += 1
            if limited:
                if pacing:
                    pacing.slow_down()
                    print(f"      ⏳ Shazam is throttling the requests - waiting {wait} s, "
                          f"then at most one query every {pacing.delay:g} s.")
                else:
                    print(f"      ⏳ Shazam is throttling the requests - waiting {wait} s...")
            else:
                print(f"      ⏳ Shazam query failed ({exc}) - retrying in {wait} s...")
            await asyncio.sleep(wait)


async def scan_file(shazam, ffmpeg: str, path: str, tmp_dir: str, segment: float, interval: float,
                    pacing: Pacing, samples: list[Sample]) -> None:
    """Queries Shazam along the file. Results are appended to `samples` as they come in, so that they are
    still there if the scan is interrupted."""
    duration = await asyncio.to_thread(audio_duration, ffmpeg, path)
    windows = plan_windows(duration, segment, interval)
    window_len = min(segment, SHAZAM_WINDOW)
    cutting = (f"the file is cut into segments of {segment:g} s" if interval == segment
               else f"every {interval:g} s a segment of {segment:g} s is cut out")
    seconds = len(windows) * max(pacing.delay, 2)  # a query itself takes about 2 s
    print(f"   {format_time(duration)} long: {len(windows)} queries - {cutting}, the {window_len:g} s from the middle of "
          f"each go to Shazam, at most one query every {pacing.delay:g} s -> about {format_time(seconds)} "
          f"(more if Shazam throttles)")
    wav = os.path.join(tmp_dir, "segment.wav")
    failures = 0
    for n, (start, length) in enumerate(windows, 1):
        began = time.monotonic()
        # shazamio takes the middle SHAZAM_WINDOW seconds of what it gets: cut exactly these
        window = min(length, SHAZAM_WINDOW)
        start += (length - window) / 2
        length = window
        prefix = f"   [{n}/{len(windows)}] {format_time(start)}-{format_time(start + length)}"
        try:
            await asyncio.to_thread(extract_segment, ffmpeg, path, start, length, wav)
            hit = await recognize(shazam, wav, pacing)
            failures = 0
        except Exception as exc:
            failures += 1
            print(f"{prefix}  ⚠️ skipped: {exc}")
            if failures >= MAX_CONSECUTIVE_ERRORS:
                raise ScanAborted(f"{failures} queries failed in a row") from exc
            continue
        samples.append(Sample(start, start + length, hit))
        print(f"{prefix}  ✅ {hit.title} – {hit.artist}" if hit else f"{prefix}  ·  no match")
        rest = pacing.delay - (time.monotonic() - began)  # the pause counts from the start of the query
        if rest > 0 and n < len(windows):
            await asyncio.sleep(rest)


def make_shazam():
    """Shazam client. shazamio's own client repeats a throttled request up to 20 times with pauses of up to a
    minute - silently, so that a throttled run looks frozen. Here a throttled request (HTTP 429) fails at once and
    recognize() handles it visibly; server errors (5xx) are still retried a few times."""
    from shazamio import Shazam  # imported late: --help must work without it

    try:
        from aiohttp_retry import ExponentialRetry
        from shazamio.client import HTTPClient

        client = HTTPClient(retry_options=ExponentialRetry(attempts=3, max_timeout=10, statuses={500, 502, 503, 504}))
        return Shazam(http_client=client), client
    except ImportError:  # other shazamio version: its default client
        return Shazam(), None


async def scan_all(files: list[str], ffmpeg: str, args: argparse.Namespace,
                   results: dict[str, list[Sample]], failed: list[str]) -> None:
    shazam, client = make_shazam()
    pacing = Pacing(args.delay)
    try:
        with tempfile.TemporaryDirectory(prefix="tracklist_") as tmp_dir:
            for i, path in enumerate(files, 1):
                print(f"\n🎵 [{i}/{len(files)}] {os.path.basename(path)}")
                results[path] = []
                try:
                    await scan_file(shazam, ffmpeg, path, tmp_dir, args.segment, args.interval, pacing, results[path])
                except (ScanAborted, RuntimeError) as exc:
                    print(f"   ❌ {exc} - continuing with the next file." if i < len(files) else f"   ❌ {exc}")
                    failed.append(path)
    finally:
        for closable in (shazam, client):  # an injected client is not closed by Shazam.close()
            close = getattr(closable, "close", None)
            if close:
                try:
                    await close()
                except Exception:
                    pass


# =====================================================================================
# CSV
# =====================================================================================
def build_rows(files: list[str], results: dict[str, list[Sample]], min_hits: int, interval: float,
               gaps: bool, failed: Iterable[str] = ()) -> list[list[str]]:
    rows: list[list[str]] = []
    position = 0
    for path in files:
        samples = results.get(path)
        if samples is None:  # never started (interrupted before)
            continue
        entries = build_entries(samples, merge_samples(samples, min_hits), interval, gaps)
        source = os.path.basename(path)
        for e in entries:
            if e.hit is None:
                if len(entries) > 1:
                    label = "*unrecognized section"
                else:  # nothing at all: either Shazam knows nothing or the file could not be processed
                    label = "*not processed" if path in failed and not samples else "*not recognized"
                rows.append(["", format_time(e.start), label, "", "", "", source, "", ""])
            else:
                position += 1
                rows.append([str(position), format_time(e.start), e.hit.title, e.hit.artist, e.hit.album,
                             str(e.hits), source, "", ""])
    return rows


def write_csv(path: str, rows: list[list[str]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:  # BOM: Excel recognizes UTF-8
        writer = csv.writer(f)
        writer.writerow(HEADER)
        writer.writerows(rows)
    os.replace(tmp, path)


# =====================================================================================
# CLI
# =====================================================================================
DURATION = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(s|sec|m|min|h)?\s*$", re.IGNORECASE)


def time_arg(value: str) -> float:
    """'75', '75s', '1.25m', '1,25 min', '2h' -> seconds (a number without unit means seconds)."""
    match = DURATION.match(value)
    if not match:
        raise argparse.ArgumentTypeError(f"'{value}' is not a duration - use e.g. 30, 45s, 1.25m or 1,25min")
    unit = (match.group(2) or "s").lower()
    return float(match.group(1).replace(",", ".")) * {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600}[unit]


def positive_time_arg(value: str) -> float:
    seconds = time_arg(value)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return seconds


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audio_to_tracklist.py",
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Create a tracklist (CSV) from audio files with Shazam - single tracks as well as whole DJ sets.\n"
            "Supported: mp3, flac, wav, mpeg (also mpg, mp2, m4a, ogg). Needs FFmpeg and the package shazamio."
        ),
        epilog=(
            "How it works:\n"
            "  The file is cut into segments of --segment length (default 60 s, so a 2 hour set gives 121 segments).\n"
            "  From the middle of each segment 12 s are cut out with FFmpeg and sent to Shazam: that is all Shazam\n"
            "  (shazamio) analyses of a segment, a longer --segment does not make the window longer. The program\n"
            "  prints the number of queries and the expected duration before it starts.\n"
            "  --interval changes the distance between the segments (default: the same as --segment). --delay is\n"
            "  something else: the time between the starts of two queries, in real time (to be nice to the service).\n"
            "  Detections of the same track are merged, the transition between two tracks is estimated from\n"
            "  the last detection of the one and the first detection of the next one (so it is accurate to roughly\n"
            "  the length of --segment). Times can be given as 30, 45s, 1.25m or 1,25min.\n"
            "  If Shazam throttles the requests (HTTP 429) the program waits, tells you so, and pauses longer between\n"
            "  the queries from then on (+2 s each time).\n"
            "  Fewer queries (a larger --segment) mean less throttling and a shorter run, but less accurate transitions.\n"
            "  A whole file is one track if Shazam recognizes it as one; a set gives one row per track.\n"
            "\n"
            "CSV (default: playlists/<name>_tracklist.csv):\n"
            "  Position, Start (h:mm:ss, estimated start of the track in the file), Title, Artist, Album, Hits (number of\n"
            "  detections - the more, the surer), Source (file) and empty 'Tidal ID' / 'Spotify ID' columns.\n"
            "  Parts that were not recognized are listed as '*unrecognized section' / '*not recognized' rows.\n"
            "  create_playlist.py ignores rows whose title starts with '*' and searches the IDs of the other tracks:\n"
            "    python create_playlist.py DJSet_tracklist.csv -o \"My Set\"\n"
            "\n"
            "Examples:\n"
            "  python audio_to_tracklist.py set.mp3                          tracklist of a DJ set -> playlists/set_tracklist.csv\n"
            "  python audio_to_tracklist.py a.flac b.wav c.mp3 -o mix.csv    several files, one CSV (one row per recognized track)\n"
            "  python audio_to_tracklist.py ~/Music/Sets                     all audio files of a folder (-r: with subfolders)\n"
            "  python audio_to_tracklist.py set.mp3 --min-hits 2             ignore tracks that were recognized only once\n"
            "  python audio_to_tracklist.py set.mp3 --segment 1.25m          a long set: one query per 1 min 15 s of audio\n"
            "  python audio_to_tracklist.py set.mp3 --segment 45s --delay 20s   one query per 45 s, one every 20 s (real time)\n"
        ),
    )
    parser.add_argument("inputs", nargs="*", metavar="INPUT", help="audio file(s) and/or folder(s)")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="CSV file to write (default: playlists/<name>_tracklist.csv)")
    parser.add_argument("-r", "--recursive", action="store_true", help="also search the subfolders of a given folder")
    parser.add_argument("--segment", type=positive_time_arg, default=DEFAULT_SEGMENT, metavar="TIME",
                        help="the file is cut into segments of this length, one Shazam query per segment, e.g. 30, 45s, "
                             f"1.25m (a number alone means seconds; default: {DEFAULT_SEGMENT:g} s). Shazam gets the "
                             f"{SHAZAM_WINDOW:g} s from the middle of each segment. A larger value means fewer queries and "
                             "less throttling by Shazam, but less accurate transitions")
    parser.add_argument("--interval", type=positive_time_arg, default=None, metavar="TIME",
                        help="distance between the starts of two segments (default: the same as --segment, i.e. no gaps and "
                             "no overlap; smaller = more queries)")
    parser.add_argument("--min-hits", type=int, default=1, metavar="N",
                        help="drop tracks recognized fewer than N times (false detections in mixes; default: 1)")
    parser.add_argument("--delay", type=time_arg, default=DEFAULT_DELAY, metavar="TIME",
                        help="real-time pause between the starts of two Shazam queries, to be nice to the service (default: "
                             f"{DEFAULT_DELAY:g} s; when Shazam throttles it grows by {THROTTLE_STEP:g} s each time)")
    parser.add_argument("--no-gaps", action="store_true",
                        help="do not list '*unrecognized section' rows for longer parts without a result")
    parser.add_argument("--ffmpeg", metavar="PATH", help="FFmpeg program (default: ffmpeg from the PATH, else imageio-ffmpeg)")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # never crash on consoles that cannot show the emojis
    except AttributeError:
        pass
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        parser.print_help()
        return 1
    args = parser.parse_args(argv)
    if not args.inputs:
        parser.error("give at least one audio file or folder")
    if args.min_hits < 1:
        parser.error("--min-hits must be at least 1")
    if args.interval is None:
        args.interval = args.segment

    files = collect_files(args.inputs, args.recursive)
    if not files:
        sys.exit("❌ No audio files to process.")
    ffmpeg = find_ffmpeg(args.ffmpeg)
    try:
        import shazamio  # noqa: F401
    except ImportError:
        sys.exit("❌ The package shazamio is missing. Install it with: pip install shazamio")

    out_path = os.path.abspath(args.output or default_output(args.inputs))
    if os.path.exists(out_path) and not confirm(f"⚠️ {out_path} already exists. Overwrite it?"):
        sys.exit("ℹ️ Nothing done. Choose another file with -o.")

    print(f"🎧 {len(files)} audio file(s) -> {out_path}")
    results: dict[str, list[Sample]] = {}
    failed: list[str] = []
    exit_code = 0
    try:
        asyncio.run(scan_all(files, ffmpeg, args, results, failed))
    except KeyboardInterrupt:
        print("\n⏹️ Interrupted - saving what was found so far...")
        exit_code = 130

    rows = build_rows(files, results, args.min_hits, args.interval, not args.no_gaps, failed)
    if not rows:
        print("❌ Nothing to save.")
        return exit_code or 1
    write_csv(out_path, rows)

    print("\n📋 Tracklist:")
    for row in rows:
        position, start, title, artist, _album, hits, source, _t, _s = row
        shown = f"{position or '-':>3}  {start}  {title}" + (f" – {artist}" if artist else "")
        print(shown + (f"  ({hits}x)" if hits else "") + (f"  [{source}]" if len(files) > 1 else ""))
    recognized = sum(1 for r in rows if r[0])
    print(f"\n💾 {recognized} track(s) saved in: {out_path}")
    if failed:
        print(f"⚠️ {len(failed)} file(s) could not be processed completely: " + ", ".join(os.path.basename(f) for f in failed))
        exit_code = exit_code or 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
