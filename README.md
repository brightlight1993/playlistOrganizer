# playlistOrganizer
This is a little python tool to organize your playlists. Currently supporting TIDAL.

## Currently doing: 
This tool can download your playlists from TIDAL or Spotify. Afterwards the playlists can be sorted by bpm and key.
It can also upload the sorted playlists to TIDAL.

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

