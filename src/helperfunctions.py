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
    normalize_src : str = os.path.normpath(src)
    normalize_dst : str = os.path.normpath(dst)
    
    # basic exist checks
    assert os.path.exists(normalize_src)

    dst_parent = os.path.dirname(normalize_dst)
    assert os.path.exists(dst_parent)

    # now check if src path is being renamed to a lower level of itself

    path_elements_src = normalize_src.split(os.path.sep)
    path_elements_dst = normalize_dst.split(os.path.sep)

    while len(path_elements_src) > 0 and len(path_elements_dst) > 0:
        curfold_src = path_elements_src[0]
        curfold_dst = path_elements_dst[0]
        
        if curfold_src == curfold_dst:
            path_elements_src = path_elements_src[1:]
            path_elements_dst = path_elements_dst[1:]
        else:
            break

    assert len(path_elements_src) != 0

    return normalize_dst
