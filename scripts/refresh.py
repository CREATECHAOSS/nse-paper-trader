"""Refresh the public snapshot, retaining the last verified output during an outage."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
PUBLIC = ROOT / 'data' / 'dashboard.json'
START = '2026-11-30'


def run(script, *arguments):
    command = [sys.executable, str(ROOT / 'scripts' / script), *map(str, arguments)]
    subprocess.run(command, cwd=ROOT, check=True)


def read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None


def write(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False),
                         encoding='utf-8')
    temporary.replace(path)


def verify(bundle):
    if bundle['version'] != 1 or len(bundle['models']) < 30:
        raise ValueError('Snapshot must contain the full model family')
    ids = [model['id'] for model in bundle['models']]
    if len(ids) != len(set(ids)) or bundle['defaultModel'] not in ids:
        raise ValueError('Invalid paper model registry')
    start = bundle['paperStart']
    as_of = bundle['market']['session']
    if start != START or as_of < start:
        raise ValueError('Invalid paper session range')
    capitals = set(map(str, bundle['capitals']))
    for model in bundle['models']:
        if not all(model.get('guide', {}).get(key) for key in ('rule', 'upside', 'risk')):
            raise ValueError(f'Missing strategy guide for {model["id"]}')
        if model['kind'] == 'benchmark':
            continue
        if set(model.get('accounts', {})) != capitals:
            raise ValueError(f'Missing paper balance for {model["id"]}')
        for account in model['accounts'].values():
            if any(not start < trade['date'] <= as_of for trade in account.get('trades', [])):
                raise ValueError(f'Paper fill outside the confirmed window for {model["id"]}')


def deployable_equal(a, b):
    def stable(value):
        copy = {key: item for key, item in value.items() if key not in ('generatedAt', 'updatedAt', 'market')}
        copy['market'] = {key: item for key, item in value['market'].items() if key != 'checkedAt'}
        return copy
    return a is not None and stable(a) == stable(b)


def refresh(until):
    old = read(PUBLIC)
    output = RUNTIME / 'dashboard.candidate.json'
    try:
        seed = RUNTIME / 'research'
        market = RUNTIME / 'market'
        run('private_seed.py', 'hydrate', seed)
        run('bootstrap.py', '--output', seed)
        arguments = ['--start', START, '--output', market]
        if until:
            arguments.extend(['--end', until])
        run('fetch_nse.py', *arguments)
        run('make_dashboard.py', '--research-root', ROOT / 'research', '--seed-root', seed,
            '--market-dir', market, '--output', output)
        snapshot = read(output)
        verify(snapshot)
        if old and snapshot['market']['session'] < old['market']['session']:
            raise ValueError('Refusing to roll back a previously confirmed market session')
    except (OSError, KeyError, subprocess.CalledProcessError, ValueError, TypeError) as error:
        if old is None:
            raise
        print(f'Refresh did not pass validation: {error}', file=sys.stderr)
        snapshot = old
        snapshot['market']['status'] = 'stale'
        snapshot['market']['detail'] = 'The refresh could not be verified. The last confirmed book is shown. No unverified fills were added.'
        write(PUBLIC, snapshot)
        return
    if not deployable_equal(old, snapshot):
        write(PUBLIC, snapshot)
    print(f'Validated paper snapshot through {snapshot["market"]["session"]}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--until', help='Replay only through this date in Asia/Kolkata')
    args = cli.parse_args()
    refresh(args.until)
