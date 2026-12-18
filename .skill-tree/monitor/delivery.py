"""Build a new local monitor archive or verify a copy against the trusted checkout."""
import argparse
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
FILES = (
    'serve.py', 'access.py', 'activity.py', 'assignments.py', 'chats.py',
    'events.py', 'history.py', 'identity.py', 'sessions.py', 'snapshot.py',
    'updates.py', 'desktop.html', 'desktop.js', 'desktop.css', 'delivery.md',
)


def archive():
    # Fixed order, timestamps, modes and uncompressed bytes make copies comparable.
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as bundle:
        def add(name, data):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, data)

        add('__main__.py', b'from serve import main\nmain()\n')
        for name in FILES:
            add(name, (HERE/name).read_bytes())
        add('LICENSE', (HERE.parents[1]/'LICENSE').read_bytes())
    return buffer.getvalue()


def install(path, data):
    if path.parent.is_relative_to(HERE.parents[1]):
        raise ValueError('Choose a destination outside the source checkout.')
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.close()
            # Publish the complete file without replacing an existing entry.
            os.link(tmp.name, path)
        finally:
            os.unlink(tmp.name)


def verify(path, expected):
    # Never import, extract or parse a candidate. Bound the read even for a changing file.
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Verification requires a regular file.')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size != len(expected)
                or src.read(len(expected) + 1) != expected):
            raise ValueError('Archive differs from the trusted checkout. Do not start the copy.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true', help='Compare bytes without running the archive')
    parser.add_argument('file', type=Path, metavar='FILE.pyz')
    args = parser.parse_args()
    try:
        path = args.file.absolute()
        if path.suffix != '.pyz' or path.parent.resolve(strict=True) != path.parent:
            raise ValueError('Use a .pyz filename in an existing physical directory.')
        data = archive()
        if args.verify:
            verify(path, data)
        else:
            install(path, data)
    except FileExistsError:
        parser.error('Destination already exists. Choose a new filename.')
    except OSError:
        parser.error('Check source files, destination, local file permissions and hard link support.')
    except ValueError as error:
        parser.error(str(error))
    print('Verified' if args.verify else 'Created', 'SHA-256', sha256(data).hexdigest())


if __name__ == '__main__':
    main()
