import tidalapi
import os
import pickle
import csv
import sys
import re
from difflib import SequenceMatcher

# --- CLI ARGUMENT HANDLING ---
if len(sys.argv) < 2 or not os.path.isfile(sys.argv[1]):
    print("❌ Please provide a valid CSV filename as argument.")
    print("Usage: python sort_and_upload.py tidal_playlist_export_<name>.csv")
    sys.exit(1)

csv_file = sys.argv[1]
base_name = os.path.splitext(os.path.basename(csv_file))[0]
playlist_base = base_name.replace("tidal_playlist_export_", "")
sorted_name = playlist_base + "_sorted"

# --- TIDAL Auth ---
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

    print("🔑 No saved session found or session expired – logging in...")
    session.login_oauth_simple()
    with open(SESSION_FILE, "wb") as f:
        pickle.dump(session, f)
    print("✅ Session saved.")
    return session

# --- SORT & UPLOAD ---
do_sort = input("🔁 Create new sorted TIDAL playlist with this CSV? (y/n): ").strip().lower()
if do_sort != 'y':
    print("ℹ️ Skipped creating sorted playlist.")
    sys.exit(0)

session = load_or_create_session()

# Load and sort tracks
with open(csv_file, newline='', encoding="utf-8") as infile:
    reader = csv.DictReader(infile)
    sorted_tracks = sorted(reader, key=lambda row: (
        int(row["BPM"]) if row["BPM"].isdigit() else 0,
        row["Key"] or ""
    ))

# Create new playlist
new_playlist = session.user.create_playlist(sorted_name, "Sorted by BPM and Key")
print(f"📀 Created new playlist: {sorted_name}")

# Add tracks to the playlist
for row in sorted_tracks:
    track_id = row["Track ID"]
    if track_id:
        new_playlist.add([int(track_id)])
        print(f"🎶 Added: {row['Title']} by {row['Artist']}")
    else:
        print(f"❌ Not found on TIDAL: {row['Title']} by {row['Artist']} (Track ID: {track_id})")

print(f"✅ Finished uploading sorted playlist: {sorted_name}")