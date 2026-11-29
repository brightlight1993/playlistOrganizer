import csv
import sys
import os
import pickle
import tidalapi
import re
import shutil
from difflib import SequenceMatcher
from datetime import datetime

# --- TIDAL Auth ---
SESSION_FILE = "tidal_session.pkl"

# Placeholder; will be updated after fetching playlist name
OUTPUT_CSV = "tidal_playlist_export.csv"


# --- Camelot Conversion & Key Compatibility ---
camelot_map = {
    # Major
    "C": "8B", "B#": "8B",
    "C#": "3B", "Db": "3B", "C♯": "3B", "D♭": "3B",
    "D": "10B",
    "D#": "5B", "Eb": "5B", "D♯": "5B", "E♭": "5B",
    "E": "12B", "Fb": "12B",
    "F": "7B", "E#": "7B",
    "F#": "2B", "Gb": "2B", "F♯": "2B", "G♭": "2B",
    "G": "9B",
    "G#": "4B", "Ab": "4B", "G♯": "4B", "A♭": "4B",
    "A": "11B",
    "A#": "6B", "Bb": "6B", "A♯": "6B", "B♭": "6B",
    "B": "1B", "Cb": "1B",
    # Minor
    "Am": "8A",
    "A#m": "3A", "Bbm": "3A", "A♯m": "3A", "B♭m": "3A",
    "Bm": "10A",
    "Cm": "5A",
    "C#m": "12A", "Dbm": "12A", "C♯m": "12A", "D♭m": "12A",
    "Dm": "7A",
    "D#m": "2A", "Ebm": "2A", "D♯m": "2A", "E♭m": "2A",
    "Em": "9A",
    "Fm": "4A",
    "F#m": "11A", "Gbm": "11A", "F♯m": "11A", "G♭m": "11A",
    "Gm": "6A",
    "G#m": "1A", "Abm": "1A", "G♯m": "1A", "A♭m": "1A"
}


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

# Reverse mapping
camelot_to_key = {}
for key, camelot in camelot_map.items():
    if camelot not in camelot_to_key:
        camelot_to_key[camelot] = key

def key_to_camelot(key):
    return camelot_map.get(key.strip(), None)

def compatible_keys(camelot_key):
    if not re.match(r"^(\d{1,2})(A|B)$", camelot_key):
        return []
    hour = int(camelot_key[:-1])
    mode = camelot_key[-1]
    return [f"{(hour - 1) % 12 or 12}{mode}", f"{camelot_key}", f"{(hour + 1) % 12 or 12}{mode}"]


# Use 'playlists' subdirectory
if getattr(sys, 'frozen', False):
    # If running as a PyInstaller bundle
    BASEDIR = os.path.dirname(sys.executable)
else:
    BASEDIR = os.path.dirname(os.path.abspath(__file__))

PLAYLISTS_DIR = os.path.join(BASEDIR, "playlists")
os.makedirs(PLAYLISTS_DIR, exist_ok=True)

# CLI arg handling
if len(sys.argv) < 2:
    print("Usage: python sort_and_upload.py <csv_file>")
    sys.exit(1)

no_sort = "--no-sort" in sys.argv
if no_sort:
    sys.argv.remove("--no-sort")

input_csv = os.path.join(PLAYLISTS_DIR, sys.argv[1])
base_name = os.path.splitext(os.path.basename(input_csv))[0]
output_csv = os.path.join(PLAYLISTS_DIR, f"{base_name}_annotated.csv")

# Load CSV
with open(input_csv, newline='', encoding='utf-8') as f:
    reader = list(csv.DictReader(f))
    fieldnames = reader[0].keys()

    if no_sort:
        print("ℹ️ Skipping sorting, using original order.")
        sorted_rows = reader
        annotated_rows = reader
    else:
        # Sort based on BPM and Camelot
        sorted_rows = sorted(reader, key=lambda row: (
            int(row["BPM"]) if row["BPM"].isdigit() else 0,
            key_to_camelot(row["Key"]) or ""
        ))

        # Annotate with transition suggestions
        annotated_rows = []
        i = 0
        while i < len(sorted_rows):
            row = sorted_rows[i]
            annotated_rows.append(row)

            if i + 1 < len(sorted_rows):
                k1 = key_to_camelot(sorted_rows[i]["Key"])
                k2 = key_to_camelot(sorted_rows[i + 1]["Key"])
                if k1 and k2 and k2 not in compatible_keys(k1):
                    options = compatible_keys(k1)
                    fallback = camelot_to_key.get(options[1], "?")

                    # Try swapping next 1-3 songs
                    fixed = False
                    for offset in range(2, min(5, len(sorted_rows) - i)):
                        alt_row = sorted_rows[i + offset]
                        alt_key = key_to_camelot(alt_row["Key"])
                        if alt_key and alt_key in compatible_keys(k1):
                            sorted_rows[i + 1], sorted_rows[i + offset] = sorted_rows[i + offset], sorted_rows[i + 1]
                            fixed = True
                            break

                    if not fixed:
                        annotated_rows.append({field: "" for field in fieldnames} | {
                            "Title": f"***  Key mismatch: {sorted_rows[i]['Key']} → {sorted_rows[i+1]['Key']} – try transition via {options[1]} ({fallback})"
                        })

            i += 1

# check if output CSV already exists and if is equal to the annotated rows
if os.path.exists(output_csv):
    with open(output_csv, newline='', encoding='utf-8') as f:
        existing_rows = list(csv.DictReader(f))
        if existing_rows == annotated_rows:
            print("ℹ️ No changes detected, skipping output.")
            sys.exit(0)

# Save output
with open(output_csv, mode='w', newline='', encoding='utf-8') as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(annotated_rows)

print(f"✅ Annotated CSV created: {output_csv}")

# Optional upload to TIDAL
confirm = input("🔁 Create new TIDAL playlist with this CSV? (y/n): ").strip().lower()

session = load_or_create_session()

if confirm == 'y':
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    playlist_name = f"{os.path.splitext(os.path.basename(input_csv))[0]}_sorted_{timestamp}"
    new_playlist = session.user.create_playlist(playlist_name, "Auto-sorted by BPM and Key")
    print(f"📀 Created new playlist: {playlist_name}")

    total_tracks = sum(
        1 for row in sorted_rows
        if row.get("Track ID") and row.get("Track ID", "").isdigit() and not row.get("Title", "").lstrip().startswith("*")
    )
    added = 0
    for row in sorted_rows:
        if not row.get("Track ID") or row.get("Title", "").lstrip().startswith("*"):
            continue
        if not row.get("Track ID", "").isdigit():
            continue
        try:
            track_id = int(row["Track ID"])
            new_playlist.add([track_id])
            added += 1
            percent = (added / total_tracks) * 100
            # Get terminal width (default to 80 if not available)
            width = shutil.get_terminal_size((80, 20)).columns -1
            left = f"✅ Added: {row['Title']}"
            right = f"{percent:.1f}%"
            print(f"{left}{right.rjust(width - len(left))}")
        except Exception as e:
            print(f"❌ Failed to add {row['Title']}: {e}")
    print(f"🎧 Finished populating playlist: {playlist_name}")
else:
    print("ℹ️ Skipped playlist creation.")
