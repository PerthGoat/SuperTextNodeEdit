# helper functions for SuperText for common tasks
# helps with tests!
import os
import re
from urllib.parse import quote, unquote


def encode_filename(name):
    """Reversible, portable filename component; plain legacy names stay plain."""
    # Prefix only encoded names so legacy percent sequences are unambiguous.
    if (re.fullmatch(r'[A-Za-z0-9 _.-]+', name or '')
            and not name.endswith((' ', '.')) and name not in ('.', '..')
            and name.casefold() not in ('.attachments', '.supertext-archive')
            and not re.match(r'(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name)):
        return name
    encoded = '~st~' + quote(name, safe='')
    # quote always considers dots safe, even with safe=''.
    return encoded.replace('.', '%2E') if encoded.endswith('.') else encoded


def decode_filename(name):
    if name.startswith('~st~'):
        decoded = unquote(name[4:])
        if encode_filename(decoded) == name:
            return decoded
    return name

def RenamePathToPath(src, dst):
    """Keep the existing exception contract even with Python optimizations."""
    source = os.path.normcase(os.path.abspath(src))
    destination = os.path.normcase(os.path.abspath(dst))
    if not os.path.exists(src) or not os.path.isdir(os.path.dirname(os.path.abspath(dst))):
        raise AssertionError('The source or destination folder is missing')
    if os.path.commonpath([source, destination]) == source:
        raise AssertionError('A node cannot be moved inside itself')
    return os.path.normpath(dst)


def move_note(source: str, destination: str) -> None:
    """Move a note and its companion folder together within a notebook."""
    old_file, new_file = source + '.rtf', destination + '.rtf'
    if not os.path.isfile(old_file) or not os.path.isdir(source):
        raise FileNotFoundError(f'Missing note or companion folder for {source}')
    if os.path.lexists(destination) or os.path.lexists(new_file):
        raise FileExistsError(f'A node already exists at {destination}')

    # A rename fails cleanly on a locked folder. Falling back to a recursive
    # copy here can leave a partial subtree at the destination.
    os.rename(old_file, new_file)
    try:
        os.rename(source, destination)
    except OSError as exc:
        try:
            if os.path.lexists(old_file):
                raise FileExistsError(old_file)
            os.rename(new_file, old_file)
        except OSError as rollback:
            raise OSError(f'{exc}. Could not move {new_file} back to {old_file}: {rollback}') from rollback
        raise
