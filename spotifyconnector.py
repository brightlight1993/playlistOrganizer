# spotifyconnector.py
import csv
import os
import re
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials

# Make sure these are set in your environment
SPOTIPY_CLIENT_ID = os.getenv("SPOTIPY_CLIENT_ID")
SPOTIPY_CLIENT_SECRET = os.getenv("SPOTIPY_CLIENT_SECRET")

# sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials())

def fetch_spotify_playlist(playlist_url):
    # match = re.search(r"playlist/([a-zA-Z0-9]+)", playlist_url)
    # if not match:
    #     print("❌ Invalid Spotify playlist URL.")
    #     return

    # playlist_id = match.group(1)
    # playlist = sp.playlist(playlist_id)
    # name = playlist["name"]
    # print(f"🎧 Loaded Spotify playlist: {name}")

    # tracks_data = []
    # for item in playlist["tracks"]["items"]:
    #     track = item["track"]
    #     title = track["name"]
    #     artist = ", ".join([a["name"] for a in track["artists"]])
    #     album = track["album"]["name"]
    #     tracks_data.append({
    #         "title": title,
    #         "artist": artist,
    #         "album": album,
    #         "bpm": "",
    #         "key": "",
    #         "track_id": "0"  # Placeholder ID
    #     })

    # return {
    #     "playlist_name": name,
    #     "tracks": tracks_data
    # }
    
    #returning a dummy playlist for now
    return {
        "playlist_name": "Dummy Playlist",
        "tracks": [
            {
                "title": "Song 1",
                "artist": "Artist 1",
                "album": "Album 1",
                "bpm": "",
                "key": "",
                "track_id": "0"
            },
            {
                "title": "Song 2",
                "artist": "Artist 2",
                "album": "Album 2",
                "bpm": "",
                "key": "",
                "track_id": "1"
            }
        ]
    }