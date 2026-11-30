"""Refresh local paper-trading inputs from NSE's public end-of-day archives."""

from __future__ import annotations

import argparse
import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile


IST = timezone(timedelta(hours=5, minutes=30), "IST")
FIRST_OFFICIAL_DATE = date(2026, 1, 1)
FINAL_FILE_CHECK_TIME = time(18, 0)
ARCHIVE_HOSTS = ("archives.nseindia.com", "nsearchives.nseindia.com")
CALENDAR_URL = "https://www.nseindia.in/api/holiday-master?type=trading&year={}"
CALENDAR_CIRCULAR = "https://archives.nseindia.com/content/circulars/CMTR71775.pdf"
INDEX_HOST = "https://www.niftyindices.com"
TRI_URL = f"{INDEX_HOST}/BackPage/getTotalReturnIndexString"
TRI_REPORT = f"{INDEX_HOST}/reports/historical-data"
TIMEOUT_SECONDS = 15
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}

ISINS = {
    "NIFTYBEES": "INF204KB14I2",
    "JUNIORBEES": "INF732E01045",
    "GOLDBEES": "INF204KB17I5",
    "BANKBEES": "INF204KB15I9",
    "MOM100": "INF247L01023",
    "MID150BEES": "INF204KB1V68",
}
OPTIONAL_SYMBOLS = {"MID150BEES"}
REQUIRED_SYMBOLS = ISINS.keys() - OPTIONAL_SYMBOLS
PRICE_FIELDS = {"open": "OpnPric", "high": "HghPric", "low": "LwPric", "close": "ClsPric"}
BAR_FIELDS = ("date", "symbol", *PRICE_FIELDS, "volume", "source_url")
TRI_FIELDS = ("date", "close", "source_url")

# NSE/CMTR/71775, as amended by NSE/CMTR/72260 for the Maharashtra elections.
HOLIDAYS_2026 = {
    date.fromisoformat(value) for value in (
        "2026-01-15", "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31",
        "2026-04-03", "2026-04-14", "2026-05-01", "2026-05-28", "2026-06-26",
        "2026-09-14", "2026-10-02", "2026-10-20", "2026-11-10", "2026-11-24",
        "2026-12-25",
    )
}
# Union Budget (NSE/CMTR/72349) and Muhurat trading (NSE/CMTR/71775).
SPECIAL_SESSIONS = {date(2026, 2, 1), date(2026, 11, 8)}


def dates_between(start: date, end: date):
    for offset in range((end - start).days + 1):
        yield start + timedelta(days=offset)


def archive_url(host: str, day: date) -> str:
    return f"https://{host}/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def get_contents(url: str, *, headers: dict | None = None, body: bytes | None = None) -> bytes:
    request = Request(url, data=body, headers=HEADERS | (headers or {}))
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def checked_prices(row: dict) -> dict[str, str]:
    prices = {key: Decimal(row[key]) for key in PRICE_FIELDS}
    if any(not value.is_finite() or value <= 0 for value in prices.values()):
        raise ValueError("nonpositive or nonfinite OHLC")
    if prices["low"] > min(prices["open"], prices["close"]) or prices["high"] < max(
        prices["open"], prices["close"]
    ):
        raise ValueError("open or close lies outside daily high/low")
    return {key: str(value) for key, value in prices.items()}


def extract_bars(payload: bytes, day: date, url: str) -> dict[str, dict]:
    with ZipFile(io.BytesIO(payload)) as archive:
        member_name = Path(url).name.removesuffix(".zip")
        with io.TextIOWrapper(archive.open(member_name), encoding="utf-8-sig", newline="") as raw:
            reader = csv.DictReader(raw)
            archive_columns = {
                "TradDt", "BizDt", "Sgmt", "ISIN", "TckrSymb", "SctySrs", "TtlTradgVol",
                *PRICE_FIELDS.values(),
            }
            if not archive_columns.issubset(reader.fieldnames or ()):
                raise ValueError("invalid NSE cash bhavcopy columns")
            bars = {}
            invalid_optional = set()
            iso_day = day.isoformat()
            for record in reader:
                symbol = record["TckrSymb"]
                if symbol not in ISINS or record["SctySrs"] != "EQ":
                    continue
                try:
                    if record["TradDt"] != iso_day or record["BizDt"] != iso_day:
                        raise ValueError(f"trade/business date mismatch for {symbol}")
                    if record["Sgmt"] != "CM" or record["ISIN"] != ISINS[symbol] or symbol in bars:
                        raise ValueError(f"segment, identity or duplicate error for {symbol}")
                    volume = int(record["TtlTradgVol"])
                    if volume <= 0:
                        raise ValueError(f"no reported volume for {symbol}")
                    bars[symbol] = {
                        "date": iso_day, "symbol": symbol,
                        **checked_prices({key: record[column] for key, column in PRICE_FIELDS.items()}),
                        "volume": volume, "source_url": url,
                    }
                except (ValueError, TypeError, InvalidOperation):
                    if symbol in REQUIRED_SYMBOLS:
                        raise
                    invalid_optional.add(symbol)
            for symbol in invalid_optional:
                bars.pop(symbol, None)
    missing = REQUIRED_SYMBOLS - bars.keys()
    if missing:
        raise ValueError(f"required EQ bars missing: {', '.join(sorted(missing))}")
    return bars


def fetch_day(day: date) -> tuple[date, dict[str, dict], str | None]:
    errors = []
    for host in ARCHIVE_HOSTS:
        url = archive_url(host, day)
        try:
            return day, extract_bars(get_contents(url), day, url), None
        except (OSError, ValueError, TypeError, KeyError, InvalidOperation, BadZipFile, csv.Error) as error:
            errors.append(f"{host}: {error}")
    return day, {}, "; ".join(errors)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def calendar_for_year(year: int, cache: dict) -> tuple[set[date] | None, str]:
    url = CALENDAR_URL.format(year)
    try:
        listed = json.loads(get_contents(url, headers={"Accept": "application/json"})).get("CM", [])
        holidays = {datetime.strptime(item["tradingDate"], "%d-%b-%Y").date() for item in listed}
        if len(holidays) < 5 or any(day.year != year for day in holidays):
            raise ValueError("calendar response has insufficient dates for the requested year")
        if year == 2026:
            holidays |= HOLIDAYS_2026
        cache[str(year)] = sorted(day.isoformat() for day in holidays)
        return holidays, url
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"NSE CM calendar {year}: {error}")

    if str(year) in cache:
        holidays = {date.fromisoformat(value) for value in cache[str(year)]}
        return holidays, f"{url} (cached)"
    if year == 2026:
        return HOLIDAYS_2026, f"{CALENDAR_CIRCULAR} (bundled, including the Maharashtra election amendment)"
    return None, url


def scheduled(day: date, holidays: set[date] | None) -> bool:
    return day in SPECIAL_SESSIONS or (day.weekday() < 5 and day not in (holidays or ()))


def read_bars(path: Path, available_through: date) -> dict[date, dict[str, dict]]:
    bars: dict[date, dict[str, dict]] = {}
    if not path.exists():
        return bars
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(BAR_FIELDS):
            raise ValueError(f"{path} has unexpected CSV columns")
        for row in reader:
            day = date.fromisoformat(row["date"])
            if day > available_through:
                continue
            symbol = row["symbol"]
            if (
                symbol not in ISINS or int(row["volume"]) <= 0
                or row["source_url"] not in {archive_url(host, day) for host in ARCHIVE_HOSTS}
                or symbol in bars.get(day, {})
            ):
                raise ValueError(f"invalid cached bar for {symbol} on {day}")
            checked_prices(row)
            bars.setdefault(day, {})[symbol] = row
    return bars


def read_benchmark(path: Path, available_through: date) -> dict[date, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle)
        if rows.fieldnames != list(TRI_FIELDS):
            raise ValueError(f"{path} has unexpected CSV columns")
        result = {}
        for row in rows:
            day = date.fromisoformat(row["date"])
            if day > available_through:
                continue
            level = Decimal(row["close"])
            if not level.is_finite() or level <= 0 or row["source_url"] != TRI_REPORT or day in result:
                raise ValueError(f"invalid cached index level on {day}")
            result[day] = row
    return result


def fetch_benchmark(start: date, end: date) -> dict[date, dict]:
    body = json.dumps({
        "cinfo": f"{{'name':'NIFTY 50','startDate':'{start:%d-%b-%Y}',"
                 f"'endDate':'{end:%d-%b-%Y}','indexName':'NIFTY 50'}}",
    }).encode()
    response = json.loads(get_contents(TRI_URL, body=body, headers={
        "Content-Type": "application/json; charset=UTF-8", "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest", "Origin": INDEX_HOST, "Referer": TRI_REPORT,
    }))
    if isinstance(response, dict):
        response = response["d"]
    if isinstance(response, str):
        response = json.loads(response)
    levels = {}
    for record in response:
        day = datetime.strptime(record["Date"], "%d %b %Y").date()
        value = Decimal(record["TotalReturnsIndex"].replace(",", ""))
        if (
            not start <= day <= end or day in levels or not value.is_finite() or value <= 0
            or record["Index Name"].casefold() != "nifty 50"
        ):
            raise ValueError(f"unexpected NIFTY 50 TRI response for {day}")
        levels[day] = {"date": day.isoformat(), "close": str(value), "source_url": TRI_REPORT}
    return levels


def write_csv(path: Path, fields: tuple, rows) -> None:
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def refresh(start: date, requested_end: date, output: Path, *, now: datetime) -> dict:
    now = now.astimezone(IST)
    local_day = now.date()
    available_through = local_day if now.time() >= FINAL_FILE_CHECK_TIME else local_day - timedelta(days=1)
    end = min(requested_end, available_through)
    schedule_end = end + timedelta(days=40)
    output.mkdir(parents=True, exist_ok=True)

    calendar_path = output / "nse_calendar_cache.json"
    bar_path = output / "market_ohlcv.csv"
    benchmark_path = output / "benchmark_tri.csv"
    status_path = output / "market_status.json"
    holidays_cache = load_json(calendar_path)
    calendars = {year: calendar_for_year(year, holidays_cache) for year in range(start.year, schedule_end.year + 1)}

    def session(day: date) -> bool:
        return scheduled(day, calendars[day.year][0])

    bars = read_bars(bar_path, available_through)
    expected = [day for day in dates_between(start, end) if session(day) or day in bars]
    # Probe recent unannounced sessions without treating absent weekends as missing prices.
    recent_days = set(dates_between(max(start, end - timedelta(days=7)), end))
    to_fetch = sorted(
        day for day in set(expected).union(recent_days)
        if not REQUIRED_SYMBOLS.issubset(bars.get(day, {}))
        or (day in recent_days and not OPTIONAL_SYMBOLS.issubset(bars.get(day, {})))
    )
    errors = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for day, new_bars, error in executor.map(fetch_day, to_fetch):
            if new_bars:
                bars[day] = new_bars
            elif day in expected:
                errors[day.isoformat()] = error

    expected = [day for day in dates_between(start, end) if session(day) or day in bars]
    missing = [day for day in expected if not REQUIRED_SYMBOLS.issubset(bars.get(day, {}))]
    first_gap = min(missing, default=end + timedelta(days=1))
    last_complete = max((day for day in expected if day < first_gap), default=None)
    unknown_years = [year for year, (days, _) in calendars.items() if days is None]
    upcoming = []
    for day in dates_between((last_complete or end) + timedelta(days=1), schedule_end):
        if day.year in unknown_years:
            break
        if session(day) or day in bars:
            upcoming.append(day)

    levels = read_benchmark(benchmark_path, available_through)
    missing_benchmark = [day for day in expected if day not in levels]
    benchmark_error = None
    if missing_benchmark:
        try:
            levels.update(fetch_benchmark(missing_benchmark[0], end))
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as error:
            benchmark_error = str(error)
            print(f"NIFTY 50 TRI update failed: {benchmark_error}")
    missing_benchmark = [day for day in expected if day not in levels]

    write_csv(bar_path, BAR_FIELDS, (row for day in sorted(bars) for _, row in sorted(bars[day].items())))
    write_csv(benchmark_path, TRI_FIELDS, (levels[day] for day in sorted(levels)))
    write_json(calendar_path, holidays_cache)
    status = {
        "status": "fresh" if last_complete and not missing else "stale",
        "as_of": end.isoformat(), "checked_at": now.isoformat(timespec="seconds"),
        "start": start.isoformat(), "requested_end": requested_end.isoformat(),
        "last_session": last_complete.isoformat() if last_complete else None,
        "latest_cached_session": max(bars).isoformat() if bars else None,
        "expected_sessions": [day.isoformat() for day in expected],
        "missing_sessions": [day.isoformat() for day in missing],
        "missing_optional_sessions": [
            day.isoformat() for day in expected if day in bars and not OPTIONAL_SYMBOLS.issubset(bars[day])
        ],
        "upcoming_sessions": [day.isoformat() for day in upcoming],
        "calendar_sources": {str(year): source for year, (_, source) in calendars.items()},
        "calendar_unverified_years": unknown_years,
        "source": "NSE capital-market final UDiFF bhavcopy, EQ series",
        "errors": errors,
        "benchmark": {
            "source": "NSE Indices NIFTY 50 gross total-return index", "source_url": TRI_REPORT,
            "last_session": max(levels).isoformat() if levels else None,
            "missing_sessions": [day.isoformat() for day in missing_benchmark], "error": benchmark_error,
        },
    }
    write_json(status_path, status)
    print(f"NSE {status['status']}: last contiguous session {status['last_session']}; "
          f"{len(missing)} missing expected sessions; {len(to_fetch)} archives checked")
    for day in status["missing_sessions"][:10]:
        print(f"  {day}: {errors.get(day, 'incomplete cached bars')}")
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=FIRST_OFFICIAL_DATE)
    parser.add_argument("--end", type=date.fromisoformat, help="Last requested date, inclusive and capped at completed IST sessions.")
    parser.add_argument("--output", type=Path, required=True, help="Local directory for bars and refresh status.")
    parser.add_argument("--strict", action="store_true", help="Return a failure status when the price cache is stale.")
    arguments = parser.parse_args()
    now = datetime.now(IST)
    end = arguments.end or now.date()
    if arguments.start < FIRST_OFFICIAL_DATE or arguments.start > end:
        parser.error("--start must be on or after 2026-01-01 and no later than --end")
    status = refresh(arguments.start, end, arguments.output, now=now)
    return int(arguments.strict and status["status"] != "fresh")


if __name__ == "__main__":
    raise SystemExit(main())
