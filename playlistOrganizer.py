import os
import pickle
import csv
import sys
import subprocess
import time
import random
import re
import shutil

# import functions from tidalconnector.py
from tidalconnector import load_or_create_session
from tidalconnector import fetch_tidal_playlist
from tidalconnector import search_song_on_tidal

from spotifyconnector import fetch_spotify_playlist

from songbpmconnector import init_songbpm
from songbpmconnector import close_songbpm
from songbpmconnector import search_song_on_songbpm

# Extract playlist ID from argument if provided, else prompt user
playlist_input = ""
service = ""

keep_running = True

while keep_running:
    playlist_name = ""
    playlist_input = ""  # Reset input for each iteration

    if len(sys.argv) > 1:
        # If an argument is provided, use it as the playlist input
        playlist_input = sys.argv[1].strip()
        keep_running = False  # Exit loop after processing argument
    else:
        while not playlist_input:
            print("\nPlease provide a TIDAL or Spotify playlist link 🔗 or type 'quit' to exit.")
            playlist_input = input("").strip()
            if "quit" in playlist_input.lower() or "exit" in playlist_input.lower() or "stop" in playlist_input.lower() :
                print("Exiting... Goodbye! 👋\n")
                keep_running = False 
                sys.exit(0)

    # tidal or spotify
    if "tidal.com" in playlist_input:
        service = "tidal"
    elif "spotify.com" in playlist_input:
        service = "spotify"
    else:
        print("❌ Unsupported service. Please provide a TIDAL or Spotify playlist link.")
        sys.exit(1)

    # Placeholder; will be updated after fetching playlist name
    OUTPUT_CSV = "tidal_playlist_export.csv"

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
    if getattr(sys, 'frozen', False):
        # If running as a PyInstaller bundle
        BASEDIR = os.path.dirname(sys.executable)
    else:
        BASEDIR = os.path.dirname(os.path.abspath(__file__))

    PLAYLISTS_DIR = os.path.join(BASEDIR, "playlists")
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
            #print(f"Processing track: {title} by {artist} [{percent:.1f}%]")
            width = shutil.get_terminal_size((80, 20)).columns
            left = f"Processing track: {title} by {artist}"
            right = f"{percent:.1f}%"
            print(f"{left}{right.rjust(width - len(left))}")
            
            if 0 == track_id:
                track_id = search_song_on_tidal( title, artist)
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

    width = shutil.get_terminal_size((80, 20)).columns
    left = "All tracks processed and written to CSV."
    right = "100%"
    print(f"{left}{right.rjust(width - len(left))}")
    print(f"CSV file successfully created: {OUTPUT_CSV}")

    # ask user if they want to upload the playlist to TIDAL
    confirm = input("🔁 Create new sorted TIDAL playlist with this CSV? (y/n): ").strip().lower()
    if confirm == 'y':
        #call sort_and_upload.py with f"{playlist_name.replace(' ', '_')}.csv"
        playlist_file_name = f"{playlist_name.replace(' ', '_')}.csv"
        print(f"📁 Playlist file: {playlist_file_name}")
        sort_and_upload_script = "sort_and_upload.py"
        #change to the directory where this script is located
        if getattr(sys, 'frozen', False):
            # If running as a PyInstaller bundle
            BASEDIR = os.path.dirname(sys.executable)
        else:
            BASEDIR = os.path.dirname(os.path.abspath(__file__))

        script_dir = BASEDIR
        sort_and_upload_exe = "sortAndUpload.exe"
        #check if sortAndUpload.exe exists in the same directory as this script
        if os.path.exists(sort_and_upload_exe):
            print(f"📥 Uploading playlist to TIDAL using executable: {sort_and_upload_exe}")
            subprocess.run(
                [sort_and_upload_exe, playlist_file_name],
                cwd=script_dir
            )
        # Check if sort_and_upload.py exists in the same directory as this script
        elif os.path.exists(sort_and_upload_script):
            print(f"📥 Uploading playlist to TIDAL using script: {sort_and_upload_script}")
            subprocess.run(
                ["python", sort_and_upload_script, playlist_file_name],
                cwd=script_dir
            )
        else:
            print("❌ sort_and_upload.py or sortAndUpload.exe not found in the current directory.")
            sys.exit(1)
    else:
        print("ℹ️ Playlist creation skipped. You can upload the CSV manually to TIDAL if desired. To do so use the command: sortAndUpload.exe {playlist_file_name}")
        
    # start again 
    # if keep_running:
    #     print("🔄 Restarting playlist creation process...")
    

    