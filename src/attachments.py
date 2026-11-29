"""Lazy attachment payloads and atomic writes shared by note storage."""
import hashlib
import getpass
import os
from pathlib import Path
import re
import tempfile
import subprocess


def allow_current_user(directory):
    """Let a medium-integrity editor open exports from an elevated process.

    Python 3.13's private temp-directory ACL may grant only the elevated owner
    (Administrators), rather than the same user's normal Explorer token.
    """
    if os.name == 'nt':
        domain = os.environ.get('USERDOMAIN')
        user = getpass.getuser()
        account = f'{domain}\\{user}' if domain else user
        subprocess.run(['icacls', str(directory), '/grant', account + ':(OI)(CI)F'],
                       check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


LARGE_ATTACHMENT = 1024 * 1024
BLOB_NAME = re.compile(r'[0-9a-f]{64}\.bin\Z')


def atomic_write(path, data):
    """Never truncate the user's previous note if a write fails."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.supertext-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Attachment(dict):
    """Keep legacy inline hex or a companion blob lazy until it is needed."""
    def __init__(self, filename, data=None, hex_data=None, reference=None, owner=None):
        super().__init__(filename=filename)
        self.payload = data
        self.hex_data = hex_data
        self.reference = reference
        self.owner = owner

    def blob_path(self):
        reference = self.reference
        if not self.owner or not self.owner.path or not reference or not BLOB_NAME.fullmatch(reference):
            raise ValueError('Invalid attachment reference')
        return Path(self.owner.path[:-4]) / '.attachments' / reference

    def __getitem__(self, key):
        if key == 'data':
            if self.reference:
                return self.blob_path().read_bytes()
            if self.payload is None:
                self.payload = bytes.fromhex(self.hex_data or '')
                self.hex_data = None
            return self.payload
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        if key == 'data':
            self.payload = bytes(value)
            self.hex_data = self.reference = None
        else:
            super().__setitem__(key, value)

    def rtf_data(self, use_reference=False):
        if use_reference and self.owner and self.owner.path:
            if self.reference:
                if not self.blob_path().is_file():
                    raise OSError(f'Missing attachment: {self["filename"]}')
                return 'supertextfileref', self.reference
            size = len(self.payload) if self.payload is not None else len(self.hex_data or '') // 2
            if size >= LARGE_ATTACHMENT:
                data = self['data']
                reference = hashlib.sha256(data).hexdigest() + '.bin'
                folder = Path(self.owner.path[:-4]) / '.attachments'
                folder.mkdir(parents=True, exist_ok=True)
                destination = folder / reference
                if not destination.exists():
                    atomic_write(destination, data)
                self.reference = reference
                self.payload = self.hex_data = None
                return 'supertextfileref', reference
        return 'supertextdata', self.hex_data if self.hex_data is not None else self['data'].hex()
