"""Restore the unchanged compact 0153 source; no database or network access."""
import hashlib
import io
import sys
import tarfile
from pathlib import Path, PurePosixPath


PAYLOAD = "apex_source.tar.xz"
PAYLOAD_SHA256 = "27eca06097959c88efdcfcbfbc1dd6a8ee000cf3a9e9290c16874fcb259bf068"
FILE_COUNT = 2004
SOURCE_BYTES = 26828292


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_source(root):
    payload = root / PAYLOAD
    if not payload.is_file():
        raise ValueError("Extract the entire download ZIP first; " + PAYLOAD + " is missing.")
    packed = payload.read_bytes()
    if digest(packed) != PAYLOAD_SHA256:
        raise ValueError("The compressed source checksum does not match. Download and extract the ZIP again.")
    records = {}
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:xz") as archive:
        members = archive.getmembers()
        if len(members) != FILE_COUNT or sum(m.size for m in members) != SOURCE_BYTES:
            raise ValueError("The source file count or total size does not match this package.")
        for member in members:
            path = PurePosixPath(member.name)
            if (not member.isfile() or path.is_absolute() or len(path.parts) < 2
                    or path.parts[0] != "APEX_GEN2" or ".." in path.parts
                    or "\\" in member.name or ":" in member.name):
                raise ValueError("Unexpected archive entry: " + member.name)
            relative = Path(*path.parts[1:])
            if relative in records:
                raise ValueError("Duplicate source path: " + str(relative))
            with archive.extractfile(member) as stream:
                contents = stream.read()
            if len(contents) != member.size:
                raise ValueError("Incomplete source file: " + str(relative))
            records[relative] = contents
    return records


def check_destination(root, records):
    conflicts = []
    for relative, contents in records.items():
        target = root / relative
        # Do not follow existing links into another directory.
        for node in [target, *target.parents]:
            if node == root:
                break
            if node.is_symlink():
                raise ValueError("A destination path is a link: " + str(relative))
            if node != target and node.exists() and not node.is_dir():
                raise ValueError("A destination parent is not a folder: " + str(relative))
        if target.exists() and (not target.is_file() or target.read_bytes() != contents):
            conflicts.append(str(relative))
    if conflicts:
        raise ValueError(
            "Existing source files differ from this package. Nothing was unpacked.\n"
            "Extract the download ZIP into a new folder instead.\n"
            "First conflicting files: " + ", ".join(conflicts[:5])
        )


def main():
    root = Path(__file__).resolve().parent
    print("Checking compressed APEX GEN2 0153 source...", flush=True)
    records = read_source(root)
    check_destination(root, records)
    created = 0
    for relative, contents in records.items():
        target = root / relative
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation protects existing files, including concurrent edits.
        with target.open("xb") as stream:
            stream.write(contents)
        created += 1
    for relative, contents in records.items():
        if digest((root / relative).read_bytes()) != digest(contents):
            raise ValueError("Extracted file verification failed: " + str(relative))
    print("Verified all {:,} source files; {:,} newly unpacked.".format(len(records), created))
    print("Application folder: " + str(root))
    print("Keep your existing .env in THIS folder, beside RUN_APEX.bat.")
    print("For a new folder, run SETUP_APEX.bat once, then RUN_APEX.bat.")
    print("No database was created, migrated, copied or reset.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("UNPACK STOPPED: " + str(exc), file=sys.stderr)
        sys.exit(1)
