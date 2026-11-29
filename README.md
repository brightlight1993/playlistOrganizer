# playlistOrganizer
This is a little python tool to organize your playlists. Currently supporting TIDAL.

## Currently doing: 
This tool can download your playlists from TIDAL or Spotify. Afterwards the playlists can be sorted by bpm and key.
It can also upload the sorted playlists to TIDAL, and `create_playlist.py` creates playlists from a CSV in TIDAL and/or Spotify.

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

