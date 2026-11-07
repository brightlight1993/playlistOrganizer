# spotifyconnector.py
import getpass
import json
import os
import re
import sys

import spotipy
from spotipy.oauth2 import SpotifyOAuth

import browseropener

# The credentials of the Spotify app (Client ID / Client Secret) are not part of the source code:
# they are asked for once and kept in a git-ignored file next to this script.
if getattr(sys, "frozen", False):
    BASEDIR = os.path.dirname(sys.executable)  # PyInstaller bundle
else:
    BASEDIR = os.path.dirname(os.path.abspath(__file__))

CREDENTIALS_FILE = os.path.join(BASEDIR, "spotify_credentials.json")  # Client ID + Secret of the Spotify app
TOKEN_CACHE_FILE = os.path.join(BASEDIR, ".cache")  # the saved Spotify login (spotipy's token cache)
REDIRECT_URI = "http://127.0.0.1:8888"  # must be registered exactly like this in the Spotify app


class SpotifyCredentialsError(Exception):
    pass


def _remove(path):
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False


def save_credentials(client_id, client_secret):
    fd = os.open(CREDENTIALS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # owner only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"client_id": client_id, "client_secret": client_secret}, f, indent=2)
    os.chmod(CREDENTIALS_FILE, 0o600)


def load_credentials():
    """Returns (client_id, client_secret). Asks for them and saves them if they are not saved yet."""
    if os.path.exists(CREDENTIALS_FILE):
        try:
            with open(CREDENTIALS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            client_id, client_secret = data["client_id"].strip(), data["client_secret"].strip()
            if client_id and client_secret:
                return client_id, client_secret
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        print(f"⚠️ {CREDENTIALS_FILE} is unreadable - please enter the Spotify credentials again.")

    if not sys.stdin.isatty():
        raise SpotifyCredentialsError(
            "No Spotify app credentials saved. Run the script once in a terminal to enter them."
        )
    print("🔑 No Spotify app credentials saved yet.")
    print("   1. Open https://developer.spotify.com/dashboard with your Spotify Premium account and create an app (Web API).")
    print(f"   2. Add this Redirect URI to the app, exactly like this: {REDIRECT_URI}")
    print("   3. Copy the app's Client ID and Client Secret and enter them here.")
    client_id = input("   Client ID: ").strip().strip("'\"").strip()
    client_secret = getpass.getpass("   Client Secret (input is hidden): ").strip().strip("'\"").strip()
    if not client_id or not client_secret:
        raise SpotifyCredentialsError("Client ID and Client Secret must not be empty.")
    save_credentials(client_id, client_secret)
    print(f"💾 Saved in {CREDENTIALS_FILE} (readable by you only, not part of git).")
    # a saved login belongs to the previous app and would not work with the new one
    if _remove(TOKEN_CACHE_FILE):
        print("ℹ️ The old saved Spotify login was removed - you will log in again.")
    return client_id, client_secret


def reset_credentials():
    """Forgets the saved app credentials and the saved login. Returns the list of removed files."""
    return [path for path in (CREDENTIALS_FILE, TOKEN_CACHE_FILE) if _remove(path)]


def create_auth_manager(scope, show_dialog=False):
    browseropener.install()  # spotipy opens the login page via webbrowser, which finds no browser under WSL
    client_id, client_secret = load_credentials()
    return SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=REDIRECT_URI,
        scope=scope,
        show_dialog=show_dialog,
        cache_path=TOKEN_CACHE_FILE,
    )


def fetch_spotify_playlist(playlist_url):
    sp = spotipy.Spotify(auth_manager=create_auth_manager(
        scope="playlist-read-private playlist-read-collaborative",
        show_dialog=True
    ))

    match = re.search(r"playlist/([a-zA-Z0-9]+)", playlist_url)
    if not match:
        print("❌ Invalid Spotify playlist URL.")
        return

    playlist_id = match.group(1)
    playlist = sp.playlist(playlist_id)
    name = playlist["name"]
    tracks = playlist["tracks"]["items"]

    formatted_tracks = []
    for item in tracks:
        track = item["track"]
        if not track: continue
        title = track["name"]
        artist = ", ".join([a["name"] for a in track["artists"]])
        album = track["album"]["name"]
        formatted_tracks.append({
            "Title": title,
            "Artist": artist,
            "Album": album,
            "BPM": "",
            "Key": "",
            "Id": 0  # Placeholder
        })

    return {
        "playlist_name": name,
        "tracks": formatted_tracks
    }
