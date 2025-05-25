# spotifyconnector.py
import os
import re
import spotipy
from spotipy.oauth2 import SpotifyOAuth
import base64

id = b'c3BvdGlmeS1pZC1iYXNlNjQ='
var = b'c3BvdGlmeS1zZWNyZXQtYmFzZTY0'

def fetch_spotify_playlist(playlist_url):
    sp = spotipy.Spotify(auth_manager=SpotifyOAuth(
        client_id=base64.b64decode(id).decode('utf-8'),
        client_secret=base64.b64decode(var).decode('utf-8'),
        redirect_uri="http://127.0.0.1:8888/callback",
        show_dialog=True,
        scope="playlist-read-private playlist-read-collaborative"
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
