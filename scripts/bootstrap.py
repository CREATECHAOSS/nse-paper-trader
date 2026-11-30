"""Stage the reproducible private inputs, downloading public archives if needed."""

import argparse
import concurrent.futures
import io
import json
import shutil
import sys
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[1]
SYMBOLS = ('NIFTYBEES', 'JUNIORBEES', 'GOLDBEES', 'BANKBEES', 'MOM100')
CHECKS = ('20191007', '20191218', '20191219', '20191220', '20191223', '20200305',
          '20200318', '20200323', '20200827', '20200909', '20201106', '20210326',
          '20210812', '20220429', '20240604', '20241101', '20250318', '20251024',
          '20251128', '20251219', '20261023', '20261127', '20261130')
INDEX_NAMES = {'nifty50': 'NIFTY 50'}


def save(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_bytes(data)
    temp.replace(path)


def chart_valid(chart, symbol):
    return (chart['meta']['symbol'] == f'{symbol}.NS' and len(chart['timestamp']) > 2000
            and pd.to_datetime(chart['timestamp'][-1], unit='s').date().isoformat() >= '2026-11-27')


def fetch_chart(symbol, data):
    target = data / f'{symbol}.json'
    if target.is_file() and chart_valid(json.loads(target.read_bytes()), symbol):
        return symbol
    suffix = f'/v8/finance/chart/{symbol}.NS?period1=0&period2=1796083200&interval=1d'
    errors = []
    for host in ('query2.finance.yahoo.com', 'query1.finance.yahoo.com'):
        try:
            headers = {'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json, */*'}
            with urlopen(Request('https://' + host + suffix, headers=headers), timeout=20) as response:
                chart = json.load(response)['chart']['result'][0]
            if not chart_valid(chart, symbol):
                raise ValueError('insufficient historical chart')
            save(target, json.dumps(chart, separators=(',', ':')).encode())
            return symbol
        except (OSError, ValueError, KeyError, TypeError) as error:
            errors.append(f'{host} {type(error).__name__} {error}')
    raise RuntimeError(f'{symbol}: ' + ' | '.join(errors))


def fetch_correction(day, data):
    target = data / f'NSE_{day}.csv'
    if target.is_file():
        return day
    date = pd.Timestamp(day)
    root = 'https://archives.nseindia.com/content'
    if day < '20240708':
        month = date.strftime('%b').upper()
        url = f'{root}/historical/EQUITIES/{date.year}/{month}/cm{date:%d}{month}{date.year}bhav.csv.zip'
    else:
        url = f'{root}/cm/BhavCopy_NSE_CM_0_0_0_{day}_F_0000.csv.zip'
    response = requests.get(url, timeout=14)
    response.raise_for_status()
    with ZipFile(io.BytesIO(response.content)) as archive:
        frame = pd.read_csv(archive.open(archive.namelist()[0]), low_memory=False)
    cols = (['SYMBOL', 'SERIES', 'OPEN', 'CLOSE', 'TOTTRDQTY'] if 'SYMBOL' in frame else
            ['TckrSymb', 'SctySrs', 'OpnPric', 'ClsPric', 'TtlTradgVol'])
    frame = frame.loc[frame[cols[0]].isin(SYMBOLS[:4]), cols]
    if len(frame) != 4:
        raise ValueError(f'{day}: incomplete correction sample')
    save(target, frame.to_csv(index=False).encode())
    return day


def fetch_index(key, name, index):
    target = index / f'{key}_tri.csv'
    if target.is_file():
        return key
    url = 'https://www.niftyindices.com/BackPage/getTotalReturnIndexString'
    headers = {'User-Agent': 'Mozilla/5.0', 'X-Requested-With': 'XMLHttpRequest',
               'Referer': 'https://www.niftyindices.com/reports/historical-data',
               'Origin': 'https://www.niftyindices.com', 'Content-Type': 'application/json; charset=UTF-8'}
    payload = {'name': name, 'startDate': '01-Jan-1999', 'endDate': '30-Nov-2026', 'indexName': name}
    response = requests.post(url, json={'cinfo': str(payload)}, headers=headers, timeout=35)
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, str):
        payload = json.loads(payload)
    frame = pd.DataFrame(payload)
    frame = pd.DataFrame({'date': pd.to_datetime(frame['Date'], format='mixed'),
                          'tri': pd.to_numeric(frame['TotalReturnsIndex'], errors='raise')})
    frame = frame.dropna().drop_duplicates('date').sort_values('date')
    frame = frame.loc[frame.date.le(pd.Timestamp('2026-11-30'))]
    if len(frame) < 6000:
        raise ValueError(f'{name}: incomplete official index history')
    save(target, frame.to_csv(index=False).encode())
    return key


def bootstrap(target, local_history, offline):
    static = ROOT / 'research'
    previous = local_history if local_history and local_history.is_dir() else None
    if static.is_dir():
        shutil.copytree(static, target, dirs_exist_ok=True)
    data = target / 'data'
    index = target / 'factors' / 'data'
    data.mkdir(parents=True, exist_ok=True)
    index.mkdir(parents=True, exist_ok=True)
    if previous:
        for name in [*(f'{symbol}.json' for symbol in SYMBOLS), *(f'NSE_{day}.csv' for day in CHECKS)]:
            source = previous / 'data' / name
            if source.is_file():
                shutil.copy2(source, data / name)
        for key in INDEX_NAMES:
            source = previous / 'factors' / 'data' / f'{key}_tri.csv'
            if source.is_file():
                shutil.copy2(source, index / source.name)
    if offline:
        missing = [symbol for symbol in SYMBOLS if not (data / f'{symbol}.json').is_file()]
        if missing:
            raise RuntimeError('Offline cache missing ' + ', '.join(missing))
        print(f'Using local research inputs for {len(SYMBOLS)} ETFs')
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [pool.submit(fetch_chart, symbol, data) for symbol in SYMBOLS]
        jobs += [pool.submit(fetch_correction, day, data) for day in CHECKS]
        jobs += [pool.submit(fetch_index, key, name, index) for key, name in INDEX_NAMES.items()]
        for job in concurrent.futures.as_completed(jobs):
            job.result()
    print(f'Historical inputs ready for {len(SYMBOLS)} ETFs and {len(INDEX_NAMES)} indices')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output', type=Path, default=ROOT / '.runtime' / 'research')
    cli.add_argument('--local-history', type=Path, default=ROOT.parent / 'research')
    cli.add_argument('--offline', action='store_true')
    args = cli.parse_args()
    try:
        bootstrap(args.output, args.local_history, args.offline)
    except Exception as error:
        print(f'Input bootstrap failed: {error}', file=sys.stderr)
        sys.exit(1)
