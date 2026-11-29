# playlistOrganizer
This is a little python tool to organize your playlists. Currently supporting TIDAL.

## Currently doing: 
This tool can download your playlists from TIDAL or Spotify. Afterwards the playlists can be sorted by bpm and key.
It can also upload the sorted playlists to TIDAL, `create_playlist.py` creates playlists from a CSV in TIDAL and/or Spotify, and `audio_to_tracklist.py` makes a tracklist CSV from audio files with Shazam.

## create_playlist.py: create a playlist from a CSV in TIDAL and/or Spotify
Creates a playlist from a CSV file (in the `playlists` folder or any path) in TIDAL (default) and/or Spotify.

`python create_playlist.py DinasParty.csv -o "Dina 46"`  
`python create_playlist.py DinasParty.csv -o "Dina 46" --spotify` (TIDAL and Spotify)  
`python create_playlist.py DinasParty.csv -o "Dina 46" --no-tidal` (Spotify only, implies `--spotify`)  
`python create_playlist.py -h` (all options; also printed when started without parameters)

- **CSV columns:** `Title`/`Titel` and `Artist`/`Interpret` are needed, `Duration`/`Dauer` is optional (helps to pick the right version). 
  All other columns are kept untouched and ignored.
- **IDs:** Empty `Tidal ID` / `Spotify ID` cells are filled by searching the service. The IDs found are written back into the CSV,
  so every track is searched only once. Use `--search-only` to just look up the IDs and review the CSV before creating anything.
- **Existing IDs are checked:** IDs already in the CSV are looked up and compared with title/artist (IDs from a spreadsheet are sometimes shifted or wrong).
  IDs that belong to other tracks are listed, and you are asked whether to forget them and search the tracks again (`-y` does not answer this).
  `--no-verify-ids` skips the check (faster). If two rows have the same ID but different titles, a warning is shown.
- **Error rows:** Rows with a spreadsheet error value (`#NV`, `#N/A`, `#REF!` ...) as title or artist are skipped.
- **Old CSVs:** If a CSV has no `Tidal ID` / `Spotify ID` columns, its old `Track ID` column is treated as `Tidal ID`
  and the result is saved as `<name>_converted.csv` (the original is not modified).
  Note: `sort_and_upload.py` still expects the old `Track ID` column.
- **Matching:** A track is accepted if the title similarity is at least `--min-score` (default 0.8) and the artist roughly matches.
  Tracks without an accepted match are listed and left out.
- **Existing playlists:** If you already have a playlist with the name given by `-o` in TIDAL / Spotify, you are asked per service whether to overwrite it.
  Overwriting replaces the tracks; the playlist and its link stay. Answering `n` leaves it unchanged. `-y` does not answer this question.
  Only your own playlists are considered (names are compared ignoring case); if several have the name, only the first is overwritten.
- **Logins:**
  - TIDAL: the first run opens the browser login, the session is saved in `tidal_session.pkl`.
  - Spotify: you need your own app at https://developer.spotify.com/dashboard (type Web API) with the Redirect URI
    `http://127.0.0.1:8888`. Since February 2026 the owner of a Development Mode app needs an active Spotify Premium subscription.
    The first run asks for the app's Client ID / Client Secret (saved in `spotify_credentials.json`) and opens the browser login (saved in `.cache`).
  - Links are opened in the browser automatically (also under WSL, see `browseropener.py`), and are printed as a fallback.
  - `--reset-tidal` / `--reset-spotify` forget the saved logins (Spotify: also the app credentials).
  - None of these files is part of git.
- **Spotify API:** Playlists are created with `POST /me/playlists` and `/playlists/{id}/items` (the endpoints Spotify has kept for Development Mode apps).

## audio_to_tracklist.py: create a tracklist (CSV) from audio files with Shazam
Recognizes the tracks in one or more audio files (mp3, flac, wav, mpeg; also mpg, mp2, m4a, ogg) - single tracks as well as whole DJ sets -
and saves a chronological tracklist as CSV. The CSV can be used directly as input of `create_playlist.py`.

`python audio_to_tracklist.py set.mp3` (-> `playlists/set_tracklist.csv`)  
`python audio_to_tracklist.py a.flac b.wav c.mp3 -o mix.csv` (several files, one CSV)  
`python audio_to_tracklist.py ~/Music/Sets` (all audio files of a folder, `-r` includes subfolders)  
`python audio_to_tracklist.py set.mp3 --segment 45s --delay 20s` (one query per 45 s of audio, one query every 20 s in real time)  
`python audio_to_tracklist.py -h` (all options; also printed when started without parameters)

- **How it works:** The file is cut into segments of `--segment` length (default 60 seconds). From the middle of each segment 12 seconds
  are cut out with FFmpeg and sent to Shazam (via [shazamio](https://github.com/shazamio/ShazamIO)): Shazam analyses only 12 seconds of
  what it gets (a longer window finds nothing), so a longer `--segment` does not make the analysed part longer - it only means fewer queries.
  The log shows the analysed range of every query (e.g. `0:00:16-0:00:28` for the first 45 s segment). Detections of the same track are
  merged, and the transition between two tracks is estimated from the last detection of the one and the first detection of the next (accurate
  to roughly the length of the segment). Shazam often names one song with several versions (single, album, remix): the same artist with the
  same title (ignoring `(...)`, `[...]` and `- ...` additions) counts as the same song, and the version heard most often is listed.
- **How often Shazam is asked:** One query per segment, so a two hour set needs 241 queries with 30 s segments, 161 with 45 s, 121 with 60 s and 97 with
  1.25 min. Times are given in seconds or with a unit: `--segment 90`, `--segment 45s`, `--segment 1.25m` (also `1,25min`, `2h`). Fewer queries
  mean less throttling by Shazam and a shorter run, but less accurate transitions. `--interval` (default: the same as `--segment`) changes the
  distance between the segments if you want gaps or overlaps. Do not mix up `--segment`/`--interval` with `--delay`: they decide *how many*
  queries there are, `--delay` (default 17 s) is the real-time time between the starts of two queries. The program prints the number of
  queries and the expected duration before it starts (161 queries every 20 s: about 54 minutes).
- **Throttling:** If Shazam answers with "too many requests", the program says so, waits (30 s, then 60 s, then 120 s) and queries less often
  from then on (the time between two queries grows by 2 s each time, up to 60 s) instead of failing. Use a larger `--segment` to need fewer queries.
- **CSV:** `Position, Start` (estimated start of the track in the file), `Title, Artist, Album, Hits` (number of detections, the more the surer),
  `Source` (file) and empty `Tidal ID` / `Spotify ID` columns. Parts without a result are listed as `*unrecognized section` / `*not recognized`
  rows, which `create_playlist.py` ignores. Then: `python create_playlist.py set_tracklist.csv -o "My Set"`.
- **Noisy mixes:** Shazam sometimes names the wrong track while two tracks are mixed. `--min-hits 2` drops tracks that were recognized only once.
- **Needs:** `pip install -r requirements.txt` (shazamio and imageio-ffmpeg). Without a system FFmpeg the program of `imageio-ffmpeg` is used;
  `--ffmpeg PATH` selects another one. Ctrl-C saves what was recognized so far.

## EXECUTABLES for Windows
Recommended is to use an venv to build or execute python scripts.  
`python -m venv venv`  
`source venv/Scripts/activate`  

First you need to install the requirements:  
`pip freeze > requirements.txt`
`pip install -r requirements.txt`  


Then you can build the executables with PyInstaller. Make sure you have PyInstaller installed:

Build an executable in windows from playlistOrganizer.py...   
`pyinstaller --onefile --icon=icon.ico playlistOrganizer.py --distpath dist`   

Build executable sortAndUpload.exe from sort_and_upload.py...   
`pyinstaller --onefile --icon=icon.ico sort_and_upload.py --distpath dist --name sortAndUpload`

