"""Seekable, bounded XLSX preflight for the durable Sales Orders worker.

A temporary seekable spool is a disposable cache of PostgreSQL file chunks, not
the durable job source. Other ERP importers keep their established contracts.
"""
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from .rules import MAX_IMPORT_BYTES, OpeningValidationError


def checked_source(source):
    stream = BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    if not 0 < size <= MAX_IMPORT_BYTES:
        raise OpeningValidationError('Choose a non-empty XLSX workbook no larger than 50 MB.')
    try:
        with ZipFile(stream) as archive:
            entries = archive.infolist()
            names = {e.filename for e in entries}
            if len(entries) > 2048 or len(names) != len(entries):
                raise OpeningValidationError('Invalid or excessive workbook archive entries.')
            if 'xl/workbook.xml' not in names:
                raise OpeningValidationError('Upload file could not be read as an XLSX workbook.')
            if sum(e.file_size for e in entries) > 320 * 1024 * 1024:
                raise OpeningValidationError('Workbook exceeds the 320 MB expanded-size safety limit.')
            for entry in entries:
                name = entry.filename
                if entry.flag_bits & 1 or 'externalLinks/' in name or name.endswith('vbaProject.bin'):
                    raise OpeningValidationError('Encrypted workbooks, macros and external workbook links are not accepted.')
                if name == 'xl/sharedStrings.xml' and entry.file_size > 32 * 1024 * 1024:
                    raise OpeningValidationError('Workbook shared text exceeds the 32 MB resource limit. Remove unused long text and formatting.')
                if name == 'xl/styles.xml' and entry.file_size > 2 * 1024 * 1024:
                    raise OpeningValidationError('Workbook has excessive formatting. Use a clean Sales Orders template.')
                if name.lower().endswith(('.xml', '.rels')):
                    tail = b''
                    with archive.open(entry) as part:
                        while True:
                            chunk = part.read(65536)
                            if not chunk:
                                break
                            probe = tail + chunk.replace(b'\x00', b'').upper()
                            if b'<!DOCTYPE' in probe or b'<!ENTITY' in probe:
                                raise OpeningValidationError('XML DTD/entity declarations are not accepted.')
                            tail = probe[-32:]
    except (BadZipFile, OSError, EOFError) as exc:
        raise OpeningValidationError('Upload file could not be read as a complete XLSX workbook.') from exc
    stream.seek(0)
    return stream
