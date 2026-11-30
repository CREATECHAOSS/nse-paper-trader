"""Transfer a verified research seed through repository Action secrets."""

import argparse
import base64
import io
import json
import os
import re
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from bootstrap import CHECKS, INDEX_NAMES, SYMBOLS


CHUNK_SIZE = 42_000
MAX_CHUNKS = 12
PREFIX = 'PAPER_SEED_'
ALLOWED = re.compile(r'(data/[A-Z0-9]+\.json|data/NSE_\d{8}\.csv|factors/data/[a-z0-9_]+_tri\.csv)')


def pack(research):
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for symbol in SYMBOLS:
            raw = json.loads((research / 'data' / f'{symbol}.json').read_bytes())
            quote = raw['indicators']['quote'][0]
            compact = {
                'meta': {'symbol': raw['meta']['symbol']},
                'timestamp': raw['timestamp'],
                'indicators': {'quote': [{field: quote[field] for field in ('open', 'close', 'volume')}]},
            }
            archive.writestr(f'data/{symbol}.json', json.dumps(compact, separators=(',', ':')))
        for day in CHECKS:
            name = f'data/NSE_{day}.csv'
            archive.write(research / name, name)
        for index in INDEX_NAMES:
            name = f'factors/data/{index}_tri.csv'
            archive.write(research / name, name)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def upload(research, repository):
    content = pack(research)
    parts = [content[i:i + CHUNK_SIZE] for i in range(0, len(content), CHUNK_SIZE)]
    if len(parts) > MAX_CHUNKS:
        raise ValueError(f'Seed requires {len(parts)} secrets, maximum is {MAX_CHUNKS}')
    for i, part in enumerate(parts, 1):
        subprocess.run(['gh', 'secret', 'set', f'{PREFIX}{i:02d}', '--repo', repository],
                       input=part, text=True, check=True)
    subprocess.run(['gh', 'variable', 'set', 'PAPER_SEED_PARTS', '--body',
                    str(len(parts)), '--repo', repository], check=True)
    print(f'Installed the private, immutable seed in {len(parts)} Action secrets')


def hydrate(output):
    count = int(os.environ.get('PAPER_SEED_PARTS') or '0')
    if count == 0:
        print('No repository seed configured; bootstrap will download initial inputs')
        return
    if not 0 < count <= MAX_CHUNKS:
        raise ValueError('Invalid seed part count')
    parts = [os.environ.get(f'{PREFIX}{i:02d}') for i in range(1, count + 1)]
    if not all(parts):
        raise ValueError('Repository seed is incomplete')
    with ZipFile(io.BytesIO(base64.b64decode(''.join(parts), validate=True))) as archive:
        for item in archive.infolist():
            if not ALLOWED.fullmatch(item.filename):
                raise ValueError(f'Unexpected seed entry: {item.filename}')
            path = output / item.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.read(item))
    print(f'Historical input seed loaded from {count} Action secrets')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_subparsers(dest='mode', required=True)
    uploader = mode.add_parser('upload')
    uploader.add_argument('research', type=Path)
    uploader.add_argument('repository')
    reader = mode.add_parser('hydrate')
    reader.add_argument('output', type=Path)
    args = cli.parse_args()
    if args.mode == 'upload':
        upload(args.research, args.repository)
    else:
        hydrate(args.output)
