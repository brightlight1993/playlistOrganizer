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

def get_silent_chrome_driver():
    chrome_options = Options()
    chrome_options.add_experimental_option("excludeSwitches", ["enable-logging"])
    chrome_options.add_argument("--disable-logging")
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--start-maximized")
    service = Service()
    return webdriver.Chrome(service=service, options=chrome_options)

driver = None

def init_songbpm():
    global driver
    try:
        driver = get_silent_chrome_driver()
        driver.get("https://songbpm.com/")
        print("🌐 Opening SongBPM...")
        time.sleep(4)
        accept_cookies(driver)
        return True
    except Exception as e:
        print(f"⚠️ Failed to initialize SongBPM: {e}")
        driver = None
        return False

def close_songbpm():
    global driver
    if driver:
        print("🔒 Closing SongBPM...")
        driver.quit()
        driver = None

def search_song_on_songbpm(title, artist):
    global driver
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
    bpm, key = extract_best_match_bpm_key(title, artist)

    print(f"✅ Found → BPM: {bpm}, Key: {key}")

    return bpm, key

def extract_best_match_bpm_key(title, artist):
    global driver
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
            print(f"⚠️ No good match found (best score: {best_score:.2f})", flush=True)
            bpm = input("🎚️ BPM (manual): ")
            key = input("🎼 Key (manual): ")
            return bpm, key

        bpm = best_card.find_element(By.XPATH, ".//span[.='BPM']/following-sibling::span").text.strip()
        key = best_card.find_element(By.XPATH, ".//span[.='Key']/following-sibling::span").text.strip()
        print(f"✅ Match found (score: {best_score:.2f}): {found_title} – {found_artist}")
        return bpm, key

    except Exception as e:
        print(f"⚠️ Unexpected error in extraction: {e}", flush=True)
        bpm = input("🎚️ BPM (manual): ")
        key = input("🎼 Key (manual): ")
        return bpm, key
