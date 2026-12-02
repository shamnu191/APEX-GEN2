"""Strict, locale-independent reads of code-owned presentation sources."""
from pathlib import Path


_APP = Path(__file__).resolve().parents[2]


class SourceTextError(ValueError):
    """A source could not be read; the diagnostic contains no source contents."""

    def __init__(self, source, detail):
        self.source = source
        super().__init__(f'{source}: {detail}')


def source_name(path, root=None):
    """Identify an application file without exposing the installation path."""
    path, root = Path(path), Path(root or _APP)
    try:
        return 'app/' + path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def read_source_text(path, root=None):
    """Accept UTF-8 with an optional BOM; never replace or discard bad bytes."""
    path = Path(path)
    try:
        return path.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError as error:
        raise SourceTextError(source_name(path, root),
                              f'Expected UTF-8 text (optional BOM); decoding failed at byte {error.start}.') from error
    except OSError as error:
        raise SourceTextError(source_name(path, root),
                              f'Application source could not be read (OS error {error.errno}).') from error
