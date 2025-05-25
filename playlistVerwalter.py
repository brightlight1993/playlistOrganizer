import os
import pickle
import csv
import sys
import time
import random
import re

# import functions from tidalconnector.py
from tidalconnector import load_or_create_session
from tidalconnector import fetch_tidal_playlist
from tidalconnector import search_song_on_tidal

from spotifyconnector import fetch_spotify_playlist

from songbpmconnector import init_songbpm
from songbpmconnector import close_songbpm
from songbpmconnector import search_song_on_songbpm

# --- CLI ARGUMENT HANDLING ---
if len(sys.argv) < 2 or not re.search(r"[a-f0-9\-]{36}", sys.argv[1]):
    print("❌ Please provide a valid TIDAL playlist link or ID as argument.")
    print("Usage: python script.py https://tidal.com/browse/playlist/<playlist-id>")
    sys.exit(1)

# Extract playlist ID from argument
playlist_input = sys.argv[1]
service = ""
# tidal or spotify
if "tidal.com" in playlist_input:
    service = "tidal"
elif "spotify.com" in playlist_input:
    service = "spotify"
else:
    print("❌ Unsupported service. Please provide a TIDAL or Spotify playlist link.")
    sys.exit(1)

match = re.search(r"([a-f0-9\-]{36})", playlist_input)
TIDAL_PLAYLIST_ID = match.group(1)


# Placeholder; will be updated after fetching playlist name
OUTPUT_CSV = "tidal_playlist_export.csv"

# Main Execution
#session = load_or_create_session()
#playlist = session.playlist(TIDAL_PLAYLIST_ID)

# playlist json  
# tracks_data.append({
#     "Title": title,
#     "Artist": artist,
#     "Album": album,
#     "BPM": "",
#     "Key": "",
#     "Id": track_id
# })
playlist = []
playlist_name = ""

if service == "tidal":
    playlist = fetch_tidal_playlist(playlist_input)
    playlist_name = playlist.get("playlist_name", "TIDAL Playlist")
elif service == "spotify":
    playlist = fetch_spotify_playlist(playlist_input)
    playlist_name = playlist.get("playlist_name", "Spotify Playlist")
if not playlist:
    print("❌ Could not fetch playlist data.")
    sys.exit(1)

print(f"Loaded playlist: {playlist_name} with {len(playlist['tracks'])} tracks.")

songbpmIsOpen = False 

# Ensure 'playlists' directory exists
PLAYLISTS_DIR = "playlists"
os.makedirs(PLAYLISTS_DIR, exist_ok=True)

OUTPUT_CSV = os.path.join(PLAYLISTS_DIR, f"{playlist_name.replace(' ', '_')}.csv")

# Load existing track IDs if CSV already exists
existing_ids = set()
if os.path.exists(OUTPUT_CSV):
    with open(OUTPUT_CSV, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if "Track ID" in row and row["Track ID"].isdigit():
                existing_ids.add(int(row["Track ID"]))

# Open CSV in append mode if exists, else write header
file_exists = os.path.isfile(OUTPUT_CSV)
with open(OUTPUT_CSV, mode="a" if file_exists else "w", newline='', encoding="utf-8") as file:
    writer = csv.writer(file)
    if not file_exists:
        writer.writerow(["Title", "Artist", "Album", "BPM", "Key", "Track ID"])

    tracks = playlist["tracks"]
    total_tracks = len(tracks)

    for idx, track in enumerate(tracks, 1):
        title = track["Title"]
        artist = track["Artist"]
        album = track["Album"]
        track_id = track["Id"]

        # Print percentage of previous track, as long-running step follows
        if idx > 1:
            percent = ((idx - 1) / total_tracks) * 100
        else:
            percent = 0
        print(f"Processing track: {title} by {artist} [{percent:.1f}%]")
        
        if 0 == track_id:
            track_id = search_song_on_tidal( track["Title"], track["Artist"])
            if 0 == track_id:
                print(f"❌ Could not find track ID for {track['Title']} by {track['Artist']}. Skipping...")
                continue
            track["Id"] = track_id

        if track_id in existing_ids:
            print(f"⏭️  Skipping already processed: {track["Title"]} by {track["Artist"]} (ID: {track_id})")
            continue

        if not songbpmIsOpen:
            songbpmIsOpen = init_songbpm()
            if not songbpmIsOpen:
                print("❌ Could not initialize SongBPM. Exiting...")
                sys.exit(1)



        if not artist or not title or not album:
            print(f"Skipping track '{title}' due to missing metadata.")
            continue

        # exchange if bpm and key source is a different service like https://getsongbpm.com/api
        bpm, key = search_song_on_songbpm( title, artist)

        writer.writerow([title, artist, album, bpm, key, track_id])

        if idx < total_tracks:
            wait_time = random.uniform(8, 11)
            print(f"⏳ Waiting {wait_time:.1f} seconds before next search...")
            time.sleep(wait_time)

if songbpmIsOpen:
    print("🔒 Closing SongBPM...")
    close_songbpm()  # Close SongBPM connection

print("All tracks processed and written to CSV. [100.0%]")
print(f"CSV file successfully created: {OUTPUT_CSV}")

