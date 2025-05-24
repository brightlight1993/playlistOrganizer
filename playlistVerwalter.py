import tidalapi
import os
import pickle
import csv
import sys
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from difflib import SequenceMatcher
import time
import random
import re

# --- CLI ARGUMENT HANDLING ---
if len(sys.argv) < 2 or not re.search(r"[a-f0-9\-]{36}", sys.argv[1]):
    print("❌ Please provide a valid TIDAL playlist link or ID as argument.")
    print("Usage: python script.py https://tidal.com/browse/playlist/<playlist-id>")
    sys.exit(1)

# Extract playlist ID from argument
playlist_input = sys.argv[1]
match = re.search(r"([a-f0-9\-]{36})", playlist_input)
TIDAL_PLAYLIST_ID = match.group(1)

# --- TIDAL Auth ---
SESSION_FILE = "tidal_session.pkl"

# Placeholder; will be updated after fetching playlist name
OUTPUT_CSV = "tidal_playlist_export.csv"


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


def get_silent_chrome_driver():
    chrome_options = Options()
    chrome_options.add_experimental_option("excludeSwitches", ["enable-logging"])
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--start-maximized")
    service = Service()
    return webdriver.Chrome(service=service, options=chrome_options)


def accept_cookies(driver):
    try:
        accept_button = WebDriverWait(driver, 12).until(
            EC.element_to_be_clickable((
                By.XPATH,
                "//button[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'accept') or contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'agree')]"
            ))
        )
        accept_button.click()
        print("🍪 Cookie banner automatically accepted.")
    except (NoSuchElementException, TimeoutException):
        print("✅ No cookie banner detected.")
    except Exception as e:
        print(f"⚠️ Could not click cookie banner: {e}")


def extract_best_match_bpm_key(driver, title, artist):
    try:
        cards = WebDriverWait(driver, 15).until(
            EC.presence_of_all_elements_located((By.CLASS_NAME, "bg-card"))
        )
        best_card = None
        best_score = 0

        for card in cards:
            try:
                link = card.find_element(By.TAG_NAME, "a")
                href = link.get_attribute("href")
                if not href or "/@" not in href:
                    continue

                found_artist = card.find_element(By.XPATH, ".//p[contains(@class, 'uppercase')]").text.strip()
                found_title = card.find_element(By.XPATH, ".//p[contains(@class, 'text-lg')]").text.strip()

                artist_ratio = SequenceMatcher(None, artist.lower(), found_artist.lower()).ratio()
                title_ratio = SequenceMatcher(None, title.lower(), found_title.lower()).ratio()
                combined_score = (artist_ratio + title_ratio) / 2

                if combined_score > best_score:
                    best_score = combined_score
                    best_card = card
            except Exception:
                continue

        if not best_card or best_score < 0.5:
            print(f"⚠️ No good match found (best score: {best_score:.2f})")
            return input("🎚️ BPM (manual): "), input("🎼 Key (manual): ")

        bpm = best_card.find_element(By.XPATH, ".//span[.='BPM']/following-sibling::span").text.strip()
        key = best_card.find_element(By.XPATH, ".//span[.='Key']/following-sibling::span").text.strip()
        print(f"✅ Match found (score: {best_score:.2f}): {found_title} – {found_artist}")
        return bpm, key

    except Exception as e:
        print(f"⚠️ Unexpected error in extraction: {e}")
        return input("🎚️ BPM (manual): "), input("🎼 Key (manual): ")


def search_song_on_songbpm(driver, title, artist):
    query = f"{title} {artist}"
    print(f"🔍 Searching: {query}")

    driver.execute_script("window.scrollTo(0, 0);")

    search_input = WebDriverWait(driver, 15).until(
        EC.element_to_be_clickable((By.NAME, "query"))
    )
    search_input.clear()
    search_input.send_keys(query)
    search_input.send_keys(Keys.RETURN)

    time.sleep(2)
    bpm, key = extract_best_match_bpm_key(driver, title, artist)

    print(f"✅ Found → BPM: {bpm}, Key: {key}")
    wait_time = random.uniform(8, 20)
    print(f"⏳ Waiting {wait_time:.1f} seconds before next search...")
    time.sleep(wait_time)
    return bpm, key


# Main Execution
session = load_or_create_session()
playlist = session.playlist(TIDAL_PLAYLIST_ID)
print(f"Loaded playlist: {playlist.name}")
OUTPUT_CSV = f"{playlist.name.replace(' ', '_')}.csv"

# Browser setup
driver = get_silent_chrome_driver()
driver.get("https://songbpm.com")
accept_cookies(driver)

# Collect and write data
with open(OUTPUT_CSV, mode="w", newline='', encoding="utf-8") as file:
    writer = csv.writer(file)
    writer.writerow(["Title", "Artist", "Album", "BPM", "Key", "Track ID"])

    for track in playlist.tracks():
        track_id = track.id
        title = track.name
        artist_names = [artist.name for artist in track.artists]
        artist = ", ".join(artist_names)
        album = track.album.name
        print(f"Processing track: {title} by {artist}")

        if not artist_names or not title or not album:
            print(f"Skipping track '{title}' due to missing metadata.")
            continue

        bpm, key = search_song_on_songbpm(driver, title, artist)
        writer.writerow([title, artist, album, bpm, key, track_id])
        print(f"Added to CSV: {title} by {artist} | BPM: {bpm}, Key: {key}")

driver.quit()
print(f"CSV file successfully created: {OUTPUT_CSV}")

# # Optional: Sorting & creating new playlist
# do_sort = input("🔁 Create sorted TIDAL playlist? (y/n): ").strip().lower()
# if do_sort == 'y':
#     with open(OUTPUT_CSV, newline='', encoding="utf-8") as infile:
#         reader = csv.DictReader(infile)
#         sorted_tracks = sorted(reader, key=lambda row: (
#             int(row["BPM"]) if row["BPM"].isdigit() else 0,
#             row["Key"] or ""
#         ))

#     sorted_name = playlist.name + "_sorted"
#     new_playlist = session.user.create_playlist(sorted_name, "Sorted by BPM and Key")

#     for row in sorted_tracks:
#         search_query = f"{row['Title']} {row['Artist']}"
#         search_results = session.search("tracks", search_query)
#         if search_results.tracks:
#             best_match = search_results.tracks[0]
#             new_playlist.add([best_match.id])
#             print(f"🎶 Added: {row['Title']} by {row['Artist']}")
#         else:
#             print(f"❌ Not found on TIDAL: {search_query}")
#     print(f"✅ Created new sorted playlist: {sorted_name}")
# else:
#     print("ℹ️ Skipped creating sorted playlist.")
