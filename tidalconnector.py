# tidalconnector.py
import tidalapi
import browseropener
import os
import pickle
import csv
import re
from pprint import pprint

SESSION_FILE = "tidal_session.pkl"

def load_or_create_session():
    session = tidalapi.Session()
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "rb") as f:
                session = pickle.load(f)
            if session.check_login():
                print("✅ Reused saved TIDAL session.")
                return session
        except Exception as e:
            print(f"⚠️ Could not reuse session: {e}")
    print("🔑 Logging into TIDAL...")
    session.login_oauth_simple(fn_print=browseropener.print_and_open)  # prints the link and opens the browser
    with open(SESSION_FILE, "wb") as f:
        pickle.dump(session, f)
    print("✅ Session saved.")
    return session

def fetch_tidal_playlist(playlist_url):
    match = re.search(r"([a-f0-9\\-]{36})", playlist_url)
    if not match:
        print("❌ Invalid TIDAL playlist link.")
        return

    playlist_id = match.group(1)
    session = load_or_create_session()
    playlist = session.playlist(playlist_id)
    print(f"🎧 Loaded TIDAL playlist: {playlist.name}")
    tracks_data = []
    for track in playlist.tracks():
        title = track.name
        artist = ", ".join([a.name for a in track.artists])
        album = track.album.name
        track_id = track.id
        tracks_data.append({
            "Title": title,
            "Artist": artist,
            "Album": album,
            "BPM": "",
            "Key": "",
            "Id": track_id
        })

    return {
        "playlist_name": playlist.name,
        "tracks": tracks_data
    }

def search_song_on_tidal(title, artist):
    session = load_or_create_session()
    query = f"{title} {artist}"
    print(f"🔍 Searching: {query}")

    try:
        results = session.search(query)
        tracks = results.get("tracks", [])
        if isinstance(tracks, list) and tracks:
            best_match = tracks[0]
            print(f"✅ Match: {best_match.name} by {', '.join([a.name for a in best_match.artists])}")
            return best_match.id
        else:
            print("❌ No tracks found in results.")
            return 0
    except Exception as e:
        print(f"⚠️ Error during TIDAL search: {e}")
        return 0






session = load_or_create_session()