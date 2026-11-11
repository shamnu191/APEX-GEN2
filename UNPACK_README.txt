APEX GEN2 0153 - SMALL DOWNLOAD / COMPLETE COMPACT DEVELOPMENT SOURCE

This is the same application as the working 0153 compact source. The download
is smaller because the source files are compressed together inside the ZIP.
No additional application files or features have been removed.

WINDOWS - ONE-TIME UNPACK

1. Use Extract All on the downloaded ZIP. Do not run files from inside the ZIP.
2. Open its APEX_GEN2 folder and double-click UNPACK_SOURCE.bat.
   It uses the Python already required by APEX and needs no internet connection.
   All 2,004 source files are restored directly into THIS SAME folder.
3. Keep your existing .env here, beside the restored RUN_APEX.bat.
   If this is a new folder without a virtual environment, run SETUP_APEX.bat
   once. Then start the application with RUN_APEX.bat as usual.

Python must be installed. If the batch file cannot find Python, run:
    python unpack_source.py
or use the full path of your installed Python interpreter.

The unpacker does not connect to a database, install dependencies, run
migrations, or change .env. It checks the compressed source checksum and every
restored file. Re-running it is safe when the source files are unchanged.
If different application source already exists in the target folder, it stops
before unpacking. Extract this ZIP into a fresh folder in that case.

After successful unpacking, these four packaging files are optional:
    UNPACK_SOURCE.bat
    UNPACK_README.txt
    unpack_source.py
    apex_source.tar.xz
The actual application then has the same normal source structure as before.

PRESERVED

Both independent workspace source trees, all 293 migration manifest entries,
active templates/static assets, official application tools, Excel/PDF code,
root launchers and setup guide, configuration examples and current tests.
Existing private .env files, virtual environments and database contents are
not part of this download.

PACKAGING VERIFICATION

All 2,004 restored files were compared byte-for-byte with the working compact
0153 ZIP, including all migration manifest checksums. Fresh extraction, repeat
extraction, existing-file conflict protection, checksum rejection and .env
preservation were tested with Python. The Windows batch wrapper was inspected
but was not executed on Windows here. Application/browser/database regression
tests were not rerun for this packaging-only change.
