#!/usr/bin/env python3
"""Create a playlist from a CSV file in TIDAL and/or Spotify.

Missing "Tidal ID" / "Spotify ID" cells are filled by searching the service for
title + artist. The IDs found are written back into the CSV, so every track is
searched only once. Run without arguments (or with -h/--help) for usage.
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import pickle
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Callable, Optional

import browseropener  # opens the login links in the browser (also under WSL)

# --- Paths (same convention as the other scripts of this project) ---
if getattr(sys, "frozen", False):
    BASEDIR = os.path.dirname(sys.executable)  # PyInstaller bundle
else:
    BASEDIR = os.path.dirname(os.path.abspath(__file__))

PLAYLISTS_DIR = os.path.join(BASEDIR, "playlists")
TIDAL_SESSION_FILE = os.path.join(BASEDIR, "tidal_session.pkl")  # shared with tidalconnector.py
# --- CSV column names (compared case-insensitively, ignoring spaces/punctuation/"(unit)") ---
TIDAL_ID_KEYS = ("tidalid",)
SPOTIFY_ID_KEYS = ("spotifyid",)
LEGACY_ID_KEYS = ("trackid",)  # old format: Track ID == Tidal ID
TITLE_KEYS = ("title", "titel", "trackname", "songtitle", "songtitel", "song", "track")
ARTIST_KEYS = ("artist", "artists", "interpret", "interpreten", "kuenstler", "künstler")
DURATION_KEYS = ("duration", "dauer", "length", "laenge", "länge")

# --- Matching ---
SEARCH_LIMIT = 10  # candidates requested per search
MIN_ARTIST_SCORE = 0.5  # the artist must at least roughly match
DEFAULT_MIN_SCORE = 0.8  # default for --min-score (title similarity)
DUPLICATE_TITLE_SCORE = 0.6  # two rows with the same ID but less similar titles are reported as suspicious
# error values pasted from a spreadsheet (German and English Excel): such rows are no tracks
SPREADSHEET_ERROR = re.compile(r"^#(N/A|NV|REF!?|BEZUG!?|NAME\??|VALUE!?|WERT!?|DIV/0!?|NULL!?|NUM!?|ZAHL!?)$", re.IGNORECASE)
MAX_CONSECUTIVE_ERRORS = 5  # abort the search phase after that many failed searches in a row
MAX_RATE_LIMIT_WAIT = 60  # seconds; if Spotify asks for a longer pause the search fails instead of hanging
ARTIST_SPLIT = re.compile(
    r"\s*(?:,|;|/|&|\+|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b|\bx\b|\band\b|\bund\b)\s*", re.IGNORECASE
)


# =====================================================================================
# CSV handling
# =====================================================================================
@dataclass
class CsvFile:
    header: list[str]
    rows: list[list[str]]
    delimiter: str = ","
    encoding: str = "utf-8"
    newline: str = "\n"


def read_csv(path: str) -> CsvFile:
    """Read a CSV as plain lists (keeps every column, even unknown/duplicate ones)."""
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1252")  # "CSV" saved by a German Excel
            encoding = "cp1252"
        except UnicodeDecodeError:
            sys.exit(f"❌ Cannot decode {path} (expected UTF-8 or Windows-1252).")

    lines = text.splitlines()
    if not lines or not lines[0].strip():
        sys.exit(f"❌ {path} is empty or has no header line.")
    # Excel with German locale uses ';', the others ',' (or tab): take the one splitting the header best
    delimiter = max(",;\t", key=lambda d: len(next(csv.reader([lines[0]], delimiter=d))))

    records = [r for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if r]
    header, rows = records[0], records[1:]
    for row in rows:
        row.extend([""] * (len(header) - len(row)))
    return CsvFile(header, rows, delimiter, encoding, "\r\n" if "\r\n" in text else "\n")


def write_csv(path: str, data: CsvFile) -> None:
    """Write via a temp file so an interrupted run can never leave a half-written CSV."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding=data.encoding, newline="") as f:
            writer = csv.writer(f, delimiter=data.delimiter, lineterminator=data.newline)
            writer.writerow(data.header)
            writer.writerows(data.rows)
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o777)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def header_key(name: str) -> str:
    """'Dauer (s)' -> 'dauer', 'TIDAL ID' -> 'tidalid'"""
    return re.sub(r"[\W_]+", "", re.sub(r"\(.*?\)", "", name).casefold())


def find_column(header: list[str], keys: tuple[str, ...]) -> Optional[int]:
    normalized = [header_key(h) for h in header]
    for key in keys:  # earlier keys win
        if key in normalized:
            return normalized.index(key)
    return None


def ensure_id_columns(data: CsvFile) -> tuple[int, int, bool]:
    """Make sure 'Tidal ID' and 'Spotify ID' exist. Returns (tidal_idx, spotify_idx, format_changed).

    Old format: "Track ID" is renamed to "Tidal ID"; "Spotify ID" is added behind it.
    """
    changed = False
    tidal = find_column(data.header, TIDAL_ID_KEYS)
    if tidal is None:
        changed = True
        tidal = find_column(data.header, LEGACY_ID_KEYS)
        if tidal is not None:
            data.header[tidal] = "Tidal ID"
        else:
            data.header.append("Tidal ID")
            tidal = len(data.header) - 1
            for row in data.rows:
                row.extend([""] * (len(data.header) - len(row)))

    spotify = find_column(data.header, SPOTIFY_ID_KEYS)
    if spotify is None:
        changed = True
        spotify = tidal + 1
        data.header.insert(spotify, "Spotify ID")
        for row in data.rows:
            row.insert(spotify, "")
    return tidal, spotify, changed


def normalize_tidal_id(value: str) -> Optional[str]:
    """'' -> '', valid ID/URL -> ID, anything else -> None (invalid)."""
    value = value.strip()
    if not value:
        return ""
    if re.fullmatch(r"\d+(\.0+)?", value):  # '123' or '123.0' (Excel/pandas artefact)
        return value.split(".")[0]
    match = re.search(r"tidal\.com/(?:browse/)?track/(\d+)", value)
    return match.group(1) if match else None


def normalize_spotify_id(value: str) -> Optional[str]:
    value = value.strip()
    if not value:
        return ""
    if re.fullmatch(r"[A-Za-z0-9]{22}", value):
        return value
    match = re.search(r"(?:spotify:track:|open\.spotify\.com/(?:intl-[a-z]+/)?track/)([A-Za-z0-9]{22})", value)
    return match.group(1) if match else None


def parse_duration(value: str) -> Optional[float]:
    """'260' or '4:20' (also h:mm:ss) -> seconds"""
    value = value.strip()
    try:
        if ":" in value:
            seconds = 0.0
            for part in value.split(":"):
                seconds = seconds * 60 + float(part)
            return seconds
        return float(value.replace(",", ".")) if value else None
    except ValueError:
        return None


# =====================================================================================
# Matching
# =====================================================================================
@dataclass
class Candidate:
    id: str
    title: str
    full_title: str  # title incl. version, e.g. "Hot Stuff (Remastered)"
    artists: list[str]
    duration: Optional[float]  # seconds


@dataclass
class Match:
    cand: Candidate
    title_score: float
    artist_score: float
    rank: float


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s]", " ", text.casefold().replace("&", " and "))
    return " ".join(text.split())


def ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def core_title(title: str) -> str:
    """'Hey Mr. D.J. (Original Mix - Edit)' -> 'Hey Mr. D.J.'; 'Song - Remastered 2011' -> 'Song'"""
    core = re.sub(r"\s*[\(\[].*?[\)\]]", "", title)
    core = re.sub(r"\s+-\s+.*$", "", core)
    return core.strip() or title


def first_artist(artist: str) -> str:
    parts = [p for p in ARTIST_SPLIT.split(artist) if p.strip()]
    return parts[0] if parts else artist


def title_score(query: str, cand: Candidate) -> float:
    q, q_core = norm(query), norm(core_title(query))
    best = 0.0
    for text in {cand.title, cand.full_title}:
        # exact version beats "same song, other version"
        best = max(best, ratio(q, norm(text)), 0.9 * ratio(q_core, norm(core_title(text))))
    return best


def artist_score(query: str, cand_artists: list[str]) -> float:
    q_full = norm(query)
    if not q_full:
        return 1.0  # nothing to compare
    names = [norm(a) for a in cand_artists]
    joined = " ".join(names)
    per_artist = []
    for part in (norm(p) for p in ARTIST_SPLIT.split(query)):
        if not part:
            continue
        if f" {part} " in f" {joined} ":
            per_artist.append(1.0)
        else:
            per_artist.append(max((ratio(part, n) for n in names), default=0.0))
    best_part = sum(per_artist) / len(per_artist) if per_artist else 0.0
    return max(ratio(q_full, joined), best_part)


def duration_bonus(wanted: Optional[float], found: Optional[float]) -> float:
    """Tie-breaker only: prefer the version whose length is closest (0 .. 0.1)."""
    if wanted is None or found is None:
        return 0.0
    return 0.1 * max(0.0, 1.0 - abs(wanted - found) / 30.0)


def pick_best(cands: list[Candidate], title: str, artist: str, duration: Optional[float], min_score: float):
    """Returns (accepted_match_or_None, best_overall_or_None)."""
    scored = []
    for c in cands:
        t, a = title_score(title, c), artist_score(artist, c.artists)
        scored.append(Match(c, t, a, rank=0.7 * t + 0.3 * a + duration_bonus(duration, c.duration)))
    accepted = [m for m in scored if m.title_score >= min_score and m.artist_score >= MIN_ARTIST_SCORE]
    # max() keeps the first of equal ranks -> the service's own relevance order breaks ties
    return (
        max(accepted, key=lambda m: m.rank) if accepted else None,
        max(scored, key=lambda m: m.rank) if scored else None,
    )


# =====================================================================================
# Services
# =====================================================================================
class SearchAborted(Exception):
    """A service cannot be used any more (login/permission problems, too many failures).
    The message is shown to the user; the remaining services carry on."""


@dataclass
class ExistingPlaylist:
    ref: object  # whatever the service needs to overwrite it (TIDAL playlist object / Spotify playlist ID)
    url: str
    tracks: Optional[int]  # number of tracks, if known


def same_name(a: Optional[str], b: Optional[str]) -> bool:
    """Playlist names are equal if they match ignoring case and surrounding spaces."""
    return (a or "").strip().casefold() == (b or "").strip().casefold()


class Service:
    def search(self, query: str) -> list[Candidate]:
        raise NotImplementedError

    def get_track(self, track_id: str) -> Optional[Candidate]:
        """The track with this ID, or None if the ID does not exist."""
        raise NotImplementedError

    def find_playlists(self, name: str) -> list[ExistingPlaylist]:
        """The user's own playlists with this name."""
        raise NotImplementedError

    def create_playlist(self, name: str, description: str, ids: list[str]) -> str:
        """Creates the playlist, returns its URL."""
        raise NotImplementedError

    def overwrite_playlist(self, existing: ExistingPlaylist, ids: list[str]) -> str:
        """Replaces the contents of an existing playlist (the playlist itself and its URL stay), returns its URL."""
        raise NotImplementedError


class TidalService(Service):
    def __init__(self):
        import tidalapi  # imported lazily: --help must work without logging in

        self.tidalapi = tidalapi
        self.session = self._login()

    def _login(self):
        session = self.tidalapi.Session()
        if os.path.exists(TIDAL_SESSION_FILE):
            try:
                with open(TIDAL_SESSION_FILE, "rb") as f:
                    saved = pickle.load(f)
                if saved.check_login():
                    print("✅ Reused saved TIDAL session.")
                    return saved
            except Exception as exc:
                print(f"⚠️ Could not reuse TIDAL session: {exc}")
        print("🔑 Logging into TIDAL...")
        session.login_oauth_simple(fn_print=browseropener.print_and_open)  # prints the link and opens the browser
        with open(TIDAL_SESSION_FILE, "wb") as f:
            pickle.dump(session, f)
        print("✅ Session saved.")
        return session

    def _retry(self, request):
        """Runs a request, waiting and retrying (twice) when TIDAL's rate limit is hit."""
        for attempt in range(3):
            try:
                return request()
            except self.tidalapi.exceptions.TooManyRequests:
                if attempt == 2:
                    raise
                print("⏳ TIDAL rate limit hit, waiting 10 seconds...")
                time.sleep(10)

    @staticmethod
    def _candidate(t) -> Candidate:
        return Candidate(
            id=str(t.id),
            title=t.name,
            full_title=getattr(t, "full_name", None) or t.name,
            artists=[a.name for a in t.artists],
            duration=t.duration,
        )

    def search(self, query: str) -> list[Candidate]:
        result = self._retry(lambda: self.session.search(query, models=[self.tidalapi.media.Track], limit=SEARCH_LIMIT))
        return [self._candidate(t) for t in result.get("tracks", [])]

    def get_track(self, track_id: str) -> Optional[Candidate]:
        try:
            return self._candidate(self._retry(lambda: self.session.track(int(track_id))))
        except self.tidalapi.exceptions.ObjectNotFound:
            return None

    def find_playlists(self, name: str) -> list[ExistingPlaylist]:
        user_playlist = self.tidalapi.playlist.UserPlaylist  # only playlists of the user can be changed
        return [
            ExistingPlaylist(p, f"https://tidal.com/playlist/{p.id}", getattr(p, "num_tracks", None))
            for p in self.session.user.playlists()
            if isinstance(p, user_playlist) and same_name(p.name, name)
        ]

    @staticmethod
    def _add_tracks(playlist, ids: list[str]) -> None:
        added = 0
        for i in range(0, len(ids), 100):  # TIDAL adds at most 100 items per request
            added += len(playlist.add(ids[i : i + 100]))
        if added < len(ids):
            print(f"⚠️ TIDAL skipped {len(ids) - added} track(s) (unavailable, unknown ID or duplicate).")

    def create_playlist(self, name: str, description: str, ids: list[str]) -> str:
        playlist = self.session.user.create_playlist(name, description)
        self._add_tracks(playlist, ids)
        return f"https://tidal.com/playlist/{playlist.id}"

    def overwrite_playlist(self, existing: ExistingPlaylist, ids: list[str]) -> str:
        playlist = existing.ref
        if not playlist.clear():
            raise RuntimeError(f"could not empty the existing playlist (it may be partly emptied now): {existing.url}")
        try:
            self._add_tracks(playlist, ids)
        except Exception as exc:  # the old tracks are already gone
            raise RuntimeError(
                f"the existing playlist was emptied, but adding the new tracks failed: {exc}\n"
                f"   Run again to fill it: {existing.url}"
            ) from exc
        return existing.url


class SpotifyService(Service):
    # read scopes are the ones spotifyconnector.py asks for -> the shared token cache stays valid for both
    SCOPE = "playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public"

    def __init__(self):
        import requests
        import spotipy  # imported lazily: --help must work without logging in
        from urllib3.util.retry import Retry

        import spotifyconnector  # app credentials (asked for once, then saved) and token cache location

        self.spotipy = spotipy
        logging.getLogger("spotipy.client").setLevel(logging.CRITICAL)  # errors are reported by this script instead
        auth = spotifyconnector.create_auth_manager(self.SCOPE)
        # spotipy's default session sleeps for as long as Spotify's "Retry-After" says (could be hours, silently).
        # This session retries only server errors; search() handles 429 with a bounded, visible wait.
        session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            max_retries=Retry(
                total=3,
                connect=None,
                read=False,
                status=3,
                backoff_factor=0.3,
                allowed_methods=frozenset(["GET", "POST", "PUT", "DELETE"]),
                status_forcelist=(500, 502, 503, 504),
                respect_retry_after_header=False,
            )
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        self.sp = spotipy.Spotify(auth_manager=auth, requests_session=session)
        self._login(auth)

    @staticmethod
    def _login(auth) -> None:
        """Log in right away and say so. Otherwise spotipy waits silently for the browser at the first request."""
        if auth.validate_token(auth.cache_handler.get_cached_token()) is None:
            print("🔑 Spotify login required (no saved login that may create playlists).")
            print("   Your browser should open now. If not, open this URL in your browser:")  # spotipy opens it (see browseropener)
            print(f"   {auth.get_authorize_url()}")
            print("   Waiting for the login in the browser - Ctrl-C to abort.")
            print("   Browser shows an error instead of the login?")
            print(f"    - 'redirect_uri: Not matching configuration': add exactly  {auth.redirect_uri}  as Redirect URI in the")
            print("      settings of your app (https://developer.spotify.com/dashboard), save, then run the command again.")
            print("    - 'INVALID_CLIENT': wrong Client ID/Secret - abort and run with --reset-spotify.")
        auth.get_access_token(as_dict=False)
        print("✅ Spotify login OK.")

    def _call(self, request):
        """Runs a Spotify request. Access problems abort the service, rate limits are waited out (bounded)."""
        for attempt in range(3):
            try:
                return request()
            except self.spotipy.SpotifyException as exc:
                if exc.http_status in (401, 403):  # login/permission/app restriction: retrying cannot help
                    detail = str(exc.msg).split("\n", 1)[-1].strip()  # msg is "<url>:\n <Spotify's text>"
                    raise SearchAborted(
                        f"❌ Spotify denied access (HTTP {exc.http_status}): {detail}\n"
                        "   Spotify decides this per app (the client ID in spotifyconnector.py), so retrying does not help.\n"
                        "   Check the app at https://developer.spotify.com/dashboard (owner's Premium status, User Management)."
                    ) from exc
                if exc.http_status != 429 or attempt == 2:
                    raise
                try:
                    wait = int((exc.headers or {}).get("Retry-After", 5)) + 1
                except (TypeError, ValueError):
                    wait = 6
                if wait > MAX_RATE_LIMIT_WAIT:
                    raise RuntimeError(f"Spotify rate limit - Spotify asks to wait {wait} seconds") from exc
                print(f"⏳ Spotify rate limit hit, waiting {wait} seconds...")
                time.sleep(wait)

    @staticmethod
    def _candidate(i) -> Candidate:
        return Candidate(
            id=i["id"],
            title=i["name"],
            full_title=i["name"],
            artists=[a["name"] for a in i["artists"]],
            duration=i["duration_ms"] / 1000,
        )

    def search(self, query: str) -> list[Candidate]:
        items = self._call(lambda: self.sp.search(q=query, type="track", limit=SEARCH_LIMIT))["tracks"]["items"]
        return [self._candidate(i) for i in items if i]

    def get_track(self, track_id: str) -> Optional[Candidate]:
        try:
            item = self._call(lambda: self.sp.track(track_id))
        except self.spotipy.SpotifyException as exc:
            if exc.http_status in (400, 404):  # unknown / malformed ID
                return None
            raise
        return self._candidate(item) if item else None

    def create_playlist(self, name: str, description: str, ids: list[str]) -> str:
        # Since Feb 2026 Spotify has removed POST /users/{id}/playlists (answers 403 for Development Mode apps);
        # POST /me/playlists creates the playlist for the logged-in user.
        playlist = self.sp.current_user_playlist_create(name, public=False, description=description)
        url = (playlist.get("external_urls") or {}).get("spotify") or f"https://open.spotify.com/playlist/{playlist['id']}"
        self._write_items(playlist["id"], ids, url, replace=False)
        return url

    def _write_items(self, playlist_id: str, ids: list[str], url: str, replace: bool) -> None:
        """Writes the tracks in blocks of 100 (Spotify's maximum). With replace=True the first block replaces
        the previous contents of the playlist."""
        path = f"playlists/{playlist_id}/items"
        written = 0
        try:
            for i in range(0, len(ids), 100):
                uris = [f"spotify:track:{track_id}" for track_id in ids[i : i + 100]]
                # body as documented: {"uris": [...]}; PUT replaces the contents, POST appends
                if replace and i == 0:
                    self.sp._put(path, payload={"uris": uris})
                else:
                    self.sp._post(path, payload={"uris": uris})
                written += len(uris)
        except Exception as exc:
            if replace and written == 0:
                raise RuntimeError(f"the existing playlist was not changed: {exc}") from exc
            if replace:
                raise RuntimeError(
                    f"the existing playlist is only partly overwritten - writing failed after {written} of {len(ids)}: {exc}\n"
                    f"   Run again to retry: {url}"
                ) from exc
            # the (partly filled) playlist exists now - say so, otherwise a second run would create a duplicate
            raise RuntimeError(
                f"it exists but is incomplete - adding the tracks failed after {written} of {len(ids)}: {exc}\n"
                f"   Delete the incomplete playlist in Spotify before running again: {url}"
            ) from exc

    def find_playlists(self, name: str) -> list[ExistingPlaylist]:
        me = self.sp.current_user().get("id")
        found: list[ExistingPlaylist] = []
        offset = 0
        while True:
            page = self.sp.current_user_playlists(limit=50, offset=offset)
            for pl in page.get("items") or []:
                owner = ((pl or {}).get("owner") or {}).get("id")
                if not pl or (owner and me and owner != me) or not same_name(pl.get("name"), name):
                    continue  # followed playlists of other users cannot be overwritten
                counts = pl.get("items") if isinstance(pl.get("items"), dict) else pl.get("tracks")  # renamed in 2026
                total = counts.get("total") if isinstance(counts, dict) else None
                found.append(ExistingPlaylist(pl["id"], (pl.get("external_urls") or {}).get("spotify")
                                              or f"https://open.spotify.com/playlist/{pl['id']}", total))
            if not page.get("next"):
                return found
            offset += 50

    def overwrite_playlist(self, existing: ExistingPlaylist, ids: list[str]) -> str:
        self._write_items(str(existing.ref), ids, existing.url, replace=True)
        return existing.url


def lookup(service: Service, title: str, artist: str, duration: Optional[float], min_score: float):
    """Search a service for a track. Returns (accepted_match_or_None, closest_rejected_or_None)."""
    queries = [f"{title} {artist}".strip()]
    simplified = f"{core_title(title)} {first_artist(artist)}".strip()  # drops "(feat. ..)", "(Radio Edit)"
    if simplified != queries[0]:
        queries.append(simplified)
    closest = None
    for query in queries:
        accepted, best = pick_best(service.search(query), title, artist, duration, min_score)
        if accepted:
            return accepted, None
        if best and (closest is None or best.rank > closest.rank):
            closest = best
    return None, closest


# =====================================================================================
# Workflow
# =====================================================================================
@dataclass
class Track:
    number: int  # CSV row number (1 = first data row)
    row: list[str]
    title: str
    artist: str
    duration: Optional[float]

    @property
    def label(self) -> str:
        return f"{self.title} – {self.artist}" if self.artist else self.title


@dataclass
class Target:
    label: str
    factory: Callable[[], Service]
    id_idx: int
    normalize: Callable[[str], Optional[str]]
    service: Optional[Service] = None

    def get(self) -> Service:
        if self.service is None:
            try:
                self.service = self.factory()
            except SearchAborted:
                raise
            except Exception as exc:  # login / credentials problems: report them, do not crash
                raise SearchAborted(
                    f"❌ {self.label}: could not log in / set up: {exc}\n"
                    f"   (To start over with new credentials run with --reset-{self.label.lower()}.)"
                ) from exc
        return self.service


def prepare_ids(target: Target, tracks: list[Track]) -> None:
    """Normalize IDs already in the CSV (URLs -> IDs); warn about unusable values."""
    for t in tracks:
        raw = t.row[target.id_idx]
        normalized = target.normalize(raw)
        if normalized is None:
            print(f"⚠️ Row {t.number} ({t.label}): '{raw}' is not a valid {target.label} ID – ignored.")
        elif normalized != raw:
            t.row[target.id_idx] = normalized


def verify_ids(target: Target, tracks: list[Track], min_score: float) -> None:
    """Check the IDs already in the CSV against title/artist (IDs from a spreadsheet are sometimes shifted or wrong).
    Offers to forget the IDs that belong to other tracks, so that they are searched again."""
    todo = [t for t in tracks if t.row[target.id_idx].strip() and t.title]
    if not todo:
        return
    service = target.get()
    print(f"\n🔎 Checking {len(todo)} {target.label} ID(s) already in the CSV against title/artist...")
    wrong: list[Track] = []
    failures = 0
    for t in todo:
        track_id = t.row[target.id_idx].strip()
        try:
            cand = service.get_track(track_id)
            failures = 0
        except SearchAborted:
            raise
        except Exception as exc:
            failures += 1
            print(f"⚠️ Row {t.number} ({t.label}): could not check {target.label} ID {track_id}: {exc}")
            if failures >= MAX_CONSECUTIVE_ERRORS:
                raise SearchAborted(f"❌ {target.label}: {failures} checks failed in a row.")
            continue
        if cand is None:
            print(f"❌ Row {t.number} ({t.label}): {target.label} ID {track_id} does not exist.")
            wrong.append(t)
            continue
        t_score, a_score = title_score(t.title, cand), artist_score(t.artist, cand.artists)
        if t_score < min_score or a_score < MIN_ARTIST_SCORE:
            found = f"{cand.full_title} – {', '.join(cand.artists)}"
            print(f"❌ Row {t.number} ({t.label}): {target.label} ID {track_id} is '{found}' (title {t_score:.2f}, artist {a_score:.2f})")
            wrong.append(t)
    if not wrong:
        print(f"✅ The {target.label} IDs match the tracks.")
        return
    print(f"⚠️ {len(wrong)} of {len(todo)} {target.label} ID(s) do not belong to the track in the CSV.")
    # not answered by -y: it would replace IDs somebody may have chosen on purpose
    if confirm("🔁 Forget these IDs and search the tracks again?", eof_hint="the IDs were left as they are."):
        for t in wrong:
            t.row[target.id_idx] = ""
    else:
        print(f"ℹ️ IDs kept - the {target.label} playlist will contain what these IDs stand for.")


def search_missing(target: Target, tracks: list[Track], min_score: float) -> None:
    """Fill the empty ID cells of one service by searching (modifies the rows in place)."""
    todo = [t for t in tracks if not t.row[target.id_idx].strip() and t.title]
    if not todo:
        return
    service = target.get()
    print(f"\n🔍 Searching {len(todo)} track(s) on {target.label}...")
    failures = 0
    for n, t in enumerate(todo, 1):
        prefix = f"[{n}/{len(todo)}] {target.label}"
        try:
            match, closest = lookup(service, t.title, t.artist, t.duration, min_score)
            failures = 0
        except SearchAborted:
            raise
        except Exception as exc:
            failures += 1
            print(f"{prefix} ⚠️ search failed for {t.label}: {exc}")
            if failures >= MAX_CONSECUTIVE_ERRORS:
                raise SearchAborted(f"❌ {target.label}: {failures} searches failed in a row.")
            continue
        if match:
            t.row[target.id_idx] = match.cand.id
            found = f"{match.cand.full_title} – {', '.join(match.cand.artists)}"
            print(f"{prefix} ✅ {t.label}  →  {match.cand.id}  ({found}; title {match.title_score:.2f}, artist {match.artist_score:.2f})")
        elif closest:
            found = f"{closest.cand.full_title} – {', '.join(closest.cand.artists)}"
            print(f"{prefix} ❌ {t.label}  (closest: {found}; title {closest.title_score:.2f}, artist {closest.artist_score:.2f})")
        else:
            print(f"{prefix} ❌ {t.label}  (no results)")


def collect_ids(target: Target, tracks: list[Track]) -> tuple[list[str], list[Track]]:
    """Returns (unique valid IDs in CSV order, tracks without a usable ID)."""
    ids, missing, seen = [], [], {}
    for t in tracks:
        track_id = target.normalize(t.row[target.id_idx])
        if not track_id:
            missing.append(t)
        elif track_id in seen:
            first = seen[track_id]
            twin = Candidate("", first.title, first.title, [first.artist], None)
            if first.title and t.title and title_score(t.title, twin) < DUPLICATE_TITLE_SCORE:
                print(
                    f"⚠️ Rows {first.number} ({first.label}) and {t.number} ({t.label}) have the same {target.label} ID "
                    f"{track_id} but look like different tracks - one of the two IDs is probably wrong."
                )
            else:
                print(f"ℹ️ Row {t.number} ({t.label}): duplicate {target.label} ID {track_id} – only added once.")
        else:
            seen[track_id] = t
            ids.append(track_id)
    return ids, missing


def confirm(question: str, eof_hint: str = "use --yes to skip the question.") -> bool:
    try:
        return input(f"{question} (y/n): ").strip().lower() in ("y", "yes", "j", "ja")
    except EOFError:
        print(f"\nℹ️ No interactive input available - {eof_hint}")
        return False


def resolve_input(arg: str) -> str:
    for candidate in (arg, os.path.join(PLAYLISTS_DIR, arg)):
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    sys.exit(f"❌ CSV file not found: {arg} (also looked in {PLAYLISTS_DIR})")


def playlist_name_arg(value: str) -> str:
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError("the playlist name must not be empty")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="create_playlist.py",
        allow_abbrev=False,  # e.g. an old '--output' must not silently turn into '--outputPlaylistName'
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Create a playlist from a CSV file in TIDAL and/or Spotify (default: TIDAL only).\n"
            "Empty 'Tidal ID' / 'Spotify ID' cells are filled by searching the service for title + artist;\n"
            "the IDs found are stored in the CSV so that every track is searched only once."
        ),
        epilog=(
            "CSV format:\n"
            "  Needed columns   Title (or 'Titel') and Artist (or 'Interpret'), plus 'Tidal ID' / 'Spotify ID'.\n"
            "                   Optional 'Duration' / 'Dauer' (seconds or m:ss) helps to choose the right version.\n"
            "  Other columns    All other columns are kept untouched and ignored. Header names are\n"
            "                   case-insensitive; delimiter (, ; or tab) and encoding (UTF-8/ANSI) are detected.\n"
            "  Skipped rows     Rows whose title starts with '*' (notes added by sort_and_upload.py) and empty rows.\n"
            "  Old format       If the CSV has no 'Tidal ID' / 'Spotify ID' columns, its old 'Track ID' column is\n"
            "                   treated as 'Tidal ID', a 'Spotify ID' column is added and the result is saved as\n"
            "                   <name>_converted.csv. The original file is not modified.\n"
            "  Found IDs        Are written back into the CSV (in place, or into --csv-output).\n"
            "  Existing IDs     Are looked up and compared with title/artist (skip with --no-verify-ids). IDs of other\n"
            "                   tracks are listed; you are asked whether to forget and search them again (-y does not answer).\n"
            "  Error rows       Rows with a spreadsheet error value (#NV, #N/A, #REF! ...) as title/artist are skipped.\n"
            "\n"
            "Existing playlists:\n"
            "  If you already have a playlist with the name given by -o in TIDAL / Spotify, you are asked\n"
            "  whether to overwrite it (per service; -y does not answer this question). Overwriting replaces\n"
            "  the tracks, the playlist and its link stay. Answering n leaves it unchanged.\n"
            "\n"
            "Logins (saved next to the script, not part of git):\n"
            "  TIDAL            The first run shows a login link; the login is saved in tidal_session.pkl.\n"
            "  Spotify          The first run asks for the Client ID / Client Secret of your own Spotify app\n"
            "                   (https://developer.spotify.com/dashboard, Redirect URI http://127.0.0.1:8888)\n"
            "                   and opens the browser login. Saved in spotify_credentials.json and .cache.\n"
            "  Reset            --reset-tidal / --reset-spotify forget the saved login (Spotify: also the app\n"
            "                   credentials), so the next run asks again. Without a CSV file it only resets.\n"
            "\n"
            "Examples:\n"
            "  python create_playlist.py DinasParty.csv -o \"Dina 46\"                         TIDAL playlist 'Dina 46' from playlists/DinasParty.csv\n"
            "  python create_playlist.py DinasParty.csv -o \"Dina 46\" --spotify               TIDAL and Spotify\n"
            "  python create_playlist.py DinasParty.csv -o \"Dina 46\" --no-tidal              Spotify only (implies --spotify)\n"
            "  python create_playlist.py DinasParty.csv -o \"Dina 46\" -y                      no confirmation question\n"
            "  python create_playlist.py DinasParty.csv --search-only                        only look up the IDs, then review the CSV\n"
            "  python create_playlist.py --reset-spotify                                     forget the Spotify credentials/login, then exit\n"
        ),
    )
    parser.add_argument(
        "csv_file",
        nargs="?",
        help="CSV file: a path, or a file name inside the 'playlists' folder (optional only with --reset-tidal/--reset-spotify)",
    )
    parser.add_argument("-s", "--spotify", action="store_true", help="also create the playlist in Spotify (TIDAL is used by default)")
    parser.add_argument("--no-tidal", action="store_true", help="do not use TIDAL (no search, no playlist): Spotify only, implies --spotify")
    parser.add_argument(
        "-o",
        "--outputPlaylistName",
        dest="playlist_name",
        metavar="NAME",
        type=playlist_name_arg,
        help="REQUIRED (except with --search-only): name of the playlist to create in TIDAL and/or Spotify",
    )
    parser.add_argument("--csv-output", metavar="FILE", help="write the updated CSV to FILE instead of updating the input file")
    parser.add_argument("--search-only", action="store_true", help="only look up and store the IDs, do not create any playlist")
    parser.add_argument(
        "--min-score",
        type=float,
        default=DEFAULT_MIN_SCORE,
        metavar="0-1",
        help=f"minimum title similarity to accept a search result (default: {DEFAULT_MIN_SCORE}); "
        f"the artist must match at least {MIN_ARTIST_SCORE}",
    )
    parser.add_argument(
        "--no-verify-ids",
        dest="verify_ids",
        action="store_false",
        help="do not check the IDs already in the CSV against title/artist (faster; by default every ID is looked up)",
    )
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation before creating the playlist(s); an existing playlist is still only overwritten after asking")
    parser.add_argument("--reset-tidal", action="store_true", help="forget the saved TIDAL login; the next TIDAL use asks to log in again")
    parser.add_argument(
        "--reset-spotify",
        action="store_true",
        help="forget the saved Spotify app credentials (Client ID/Secret) and login; the next Spotify use asks for them again",
    )
    return parser


def reset_logins(args: argparse.Namespace) -> None:
    if args.reset_tidal:
        try:
            os.remove(TIDAL_SESSION_FILE)
            print(f"🗑️ TIDAL: saved login removed ({TIDAL_SESSION_FILE}). The next run asks you to log in again.")
        except FileNotFoundError:
            print("ℹ️ TIDAL: no saved login found.")
    if args.reset_spotify:
        import spotifyconnector

        removed = spotifyconnector.reset_credentials()
        if removed:
            print(f"🗑️ Spotify: removed {', '.join(removed)}. The next run asks for the app credentials and the login again.")
        else:
            print("ℹ️ Spotify: no saved credentials or login found.")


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
    resetting = args.reset_tidal or args.reset_spotify
    if not 0.0 <= args.min_score <= 1.0:
        parser.error("--min-score must be between 0 and 1")
    if args.no_tidal:
        args.spotify = True  # without TIDAL, Spotify is the only service left
    if args.csv_file is None:
        if not resetting:
            parser.error("the CSV file is required (only --reset-tidal / --reset-spotify work without it)")
    elif not args.search_only and not args.playlist_name:
        parser.error("the playlist name is required: -o/--outputPlaylistName NAME (only --search-only works without it)")

    if resetting:
        reset_logins(args)
        if args.csv_file is None:
            return 0  # reset only

    # --- Load CSV and bring it into the new format ---
    in_path = resolve_input(args.csv_file)
    data = read_csv(in_path)
    original_header = list(data.header)
    tidal_idx, spotify_idx, upgraded = ensure_id_columns(data)

    title_idx = find_column(data.header, TITLE_KEYS)
    artist_idx = find_column(data.header, ARTIST_KEYS)
    duration_idx = find_column(data.header, DURATION_KEYS)
    if title_idx is None:
        sys.exit(f"❌ No title column found (expected 'Title' or 'Titel'). Columns: {', '.join(original_header)}")
    if artist_idx is None:
        print("⚠️ No artist column found - matching will be based on the title only.")

    if args.csv_output:
        out_path = os.path.abspath(args.csv_output)
    elif upgraded:
        base, ext = os.path.splitext(in_path)
        out_path = f"{base}_converted{ext or '.csv'}"
        if os.path.exists(out_path):
            sys.exit(
                f"❌ {out_path} already exists. Use that file as input (it keeps the IDs found so far) "
                "or choose another name with --csv-output."
            )
    else:
        out_path = in_path
    if upgraded and out_path == in_path:
        sys.exit("❌ The input file uses the old format and must not be overwritten - choose another --csv-output name.")

    if upgraded:
        write_csv(out_path, data)
        print(f"📝 Input has no 'Tidal ID'/'Spotify ID' columns (old format) - saved in the new format as: {out_path}")
    saved_rows = [list(r) for r in data.rows]

    # --- Targets and tracks ---
    targets = []
    if not args.no_tidal:
        targets.append(Target("TIDAL", TidalService, tidal_idx, normalize_tidal_id))
    if args.spotify:
        targets.append(Target("Spotify", SpotifyService, spotify_idx, normalize_spotify_id))

    tracks: list[Track] = []
    for number, row in enumerate(data.rows, 1):
        title = row[title_idx].strip()
        if title.startswith("*"):
            continue
        has_id = any(row[t.id_idx].strip() for t in targets)  # an ID of an unused service does not count
        if not title and not has_id:
            continue
        artist = row[artist_idx].strip() if artist_idx is not None else ""
        error_cell = next((c for c in (title, artist) if SPREADSHEET_ERROR.match(c)), None)
        if error_cell:
            print(f"⚠️ Row {number}: '{error_cell}' is a spreadsheet error value, not a track - row skipped.")
            continue
        duration = parse_duration(row[duration_idx]) if duration_idx is not None else None
        tracks.append(Track(number, row, title, artist, duration))
    if not tracks:
        sys.exit("❌ The CSV contains no tracks.")

    print(f"📄 {len(tracks)} track(s) in {os.path.basename(in_path)}")

    # --- Fill missing IDs (progress is saved even if this is interrupted) ---
    exit_code = 0
    try:
        for target in list(targets):
            prepare_ids(target, tracks)
            try:
                if args.verify_ids:
                    verify_ids(target, tracks, args.min_score)
                search_missing(target, tracks, args.min_score)
            except SearchAborted as exc:
                # one unusable service (e.g. optional Spotify) must not stop the others
                print(exc)
                print(f"⚠️ Skipping {target.label}.")
                targets.remove(target)
                exit_code = 1
    except KeyboardInterrupt:
        print("\n⏹️ Interrupted - saving the IDs found so far...")
        exit_code = 130
    finally:
        if data.rows != saved_rows or (args.csv_output and not upgraded):
            write_csv(out_path, data)
            print(f"💾 IDs stored in: {out_path}")
    if exit_code == 130 or not targets:
        return exit_code or 1

    # --- Summary ---
    print("\n📊 Result:")
    collected = {}
    for target in targets:
        ids, missing = collect_ids(target, tracks)
        collected[target.label] = (ids, missing)
        print(f"   {target.label}: {len(ids)} track(s) found, {len(missing)} without ID")
    for target in targets:
        for t in collected[target.label][1]:
            print(f"   ❌ {target.label} missing – row {t.number}: {t.label}")

    if args.search_only:
        print("ℹ️ --search-only: no playlist created.")
        return exit_code

    # --- Create playlists ---
    name = args.playlist_name
    description = f"Created from {os.path.basename(in_path)} by create_playlist.py"
    to_create = [t for t in targets if collected[t.label][0]]
    for target in targets:
        if target not in to_create:
            print(f"⚠️ No {target.label} tracks - skipping {target.label}.")
    if not to_create:
        return 1
    services = " and ".join(t.label for t in to_create)
    if not args.yes and not confirm(f"🔁 Create playlist '{name}' in {services}?"):
        print("ℹ️ Skipped playlist creation. The IDs are stored in the CSV, run again to create the playlist.")
        return exit_code

    for target in to_create:
        ids = collected[target.label][0]
        try:
            service = target.get()
            existing = service.find_playlists(name)
            if existing:
                first = existing[0]
                known = f"{first.tracks} track(s), " if first.tracks is not None else ""
                print(f"⚠️ {target.label}: a playlist named '{name}' already exists ({known}{first.url}).")
                if len(existing) > 1:
                    print(f"   There are {len(existing)} playlists with this name - only the first one would be overwritten.")
                # -y does not answer this one: overwriting destroys the old contents
                if not confirm(f"🔁 Overwrite it with the {len(ids)} track(s) of the CSV?", eof_hint="nothing was overwritten."):
                    print(f"ℹ️ {target.label}: playlist left unchanged.")
                    continue
                url = service.overwrite_playlist(first, ids)
                print(f"🎧 {target.label}: playlist '{name}' overwritten with {len(ids)} track(s): {url}")
                continue
            url = service.create_playlist(name, description, ids)
            print(f"🎧 {target.label}: playlist '{name}' created with {len(ids)} track(s): {url}")
        except SearchAborted as exc:  # setup of the service failed (message is already complete)
            print(exc)
            exit_code = 1
        except Exception as exc:
            print(f"❌ {target.label}: could not create the playlist: {exc}")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
