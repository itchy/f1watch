import argparse
import json
import shutil
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


SESSION_ABR = {
    "Practice 1": "FP1",
    "Practice 2": "FP2",
    "Practice 3": "FP3",
    "Qualifying": "Q",
    "Sprint Qualifying": "SQ",
    "Sprint": "Sprint",
    "Race": "Grand Prix",
}

EVENT_NAME_MAP = {
    "Pre Season Testing 1": "Sakhir",
    "Pre Season Testing 2": "Sakhir",
    "Australia": "Melbourne",
    "China": "Shanghai",
    "Japan": "Suzuka",
    "Bahrain": "Bahrain",
    "Saudi Arabia": "Jeddah",
    "Emilia Romagna": "Imola",
    "Spain": "Madrid",
    "Canada": "Montreal",
    "Austria": "Spielberg",
    "Great Britain": "Silverstone",
    "Belgium": "Spa",
    "Hungarian": "Hungary",
    "Italy": "Monza",
    "United States": "Austin",
    "Sao Paulo": "Brazil",
    "S\u00e3o Paulo": "Brazil",
    "United Arab Emirates": "Abu Dhabi",
    "Barcelona Catalunya": "Barcelona Catalunya",
}

MONTH_TO_NUM = {
    "Jan": "01",
    "Feb": "02",
    "Mar": "03",
    "Apr": "04",
    "May": "05",
    "Jun": "06",
    "Jul": "07",
    "Aug": "08",
    "Sep": "09",
    "Oct": "10",
    "Nov": "11",
    "Dec": "12",
}


def _month_number(label: str) -> str | None:
    # Formula1.com mixes abbreviations such as "Sep" and "Sept".
    return MONTH_TO_NUM.get(label.strip()[:3].title())


def _http_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _find_session_list(soup: BeautifulSoup):
    for ul in soup.find_all("ul"):
        for row in ul.find_all("li"):
            spans = row.find_all("span")
            if len(spans) >= 8 and _month_number(spans[2].text):
                return ul
    return None


def session_abr(session_name: str) -> str:
    return SESSION_ABR.get(session_name, session_name)


def event_name(name: str) -> str:
    stripped = name.replace(" Grand Prix", "")
    return EVENT_NAME_MAP.get(stripped, stripped)


def get_f1_event_details(year: int, url: str, session: requests.Session | None = None):
    http = session or _http_session()
    event = event_name(url.split("/")[-1].replace("-", " ").title())
    response = http.get(f"https://www.formula1.com{url}", timeout=20)
    response.raise_for_status()

    soup = BeautifulSoup(response.content, "html.parser")
    ul = _find_session_list(soup)
    if not ul:
        raise ValueError(f"No session list found for event page: {url}")

    details = []
    for row in ul.find_all("li"):
        try:
            spans = row.find_all("span")
            if len(spans) < 8:
                continue
            day = spans[1].text
            month = _month_number(spans[2].text)
            if not month:
                continue
            session_name = ""
            if len(spans) > 6 and spans[6].text.strip():
                session_name = spans[6].text.strip()
            elif len(spans) > 4:
                session_name = spans[4].text.strip()

            time_text = spans[7].text.strip() if len(spans) > 7 else ""
            start = time_text.split(" - ")[0] if " - " in time_text else time_text
            details.append(
                {
                    "event": event,
                    "session": session_abr(session_name),
                    "start": f"{year}-{month}-{day}T{start}:00-00:00",
                }
            )
        except (IndexError, AttributeError) as e:
            print(f"Warning: skipping session row due to parse error: {e}")
    if not details:
        raise ValueError(f"No sessions parsed for event page: {url}")
    return details


def get_f1_schedule(year: int):
    events = []
    failed_events = []
    http = _http_session()

    response = http.get(f"https://www.formula1.com/en/racing/{year}", timeout=20)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")

    rows = soup.find_all("a", class_="group")
    for row in rows:
        href = row.get("href")
        if not href:
            continue
        try:
            events.extend(get_f1_event_details(year, href, session=http))
        except (requests.exceptions.RequestException, ValueError) as e:
            failed_events.append(f"{href}: {e}")

    if failed_events:
        raise RuntimeError("Schedule scrape incomplete: " + "; ".join(failed_events))

    return sorted(events, key=lambda e: e["start"])


def main():
    parser = argparse.ArgumentParser(description="Scrape F1 session schedule")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output-dir", default=".")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{args.year}_schedule.json"
    backup_file = output_file.with_suffix(".json.bak")

    if output_file.exists():
        shutil.copy2(output_file, backup_file)
        print(f"Backed up {output_file} to {backup_file}")

    try:
        data = get_f1_schedule(args.year)
        output_file.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")
        print(f"Wrote {output_file}")
    except Exception as e:
        print(f"Error: {e}")
        if backup_file.exists():
            shutil.copy2(backup_file, output_file)
            print(f"Restored {output_file} from backup")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
