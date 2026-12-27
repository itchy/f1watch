import json
import os
from datetime import datetime, timezone

import boto3
import requests

from f1watch.api.lambda_handler import find_next_session
from f1watch.scrapers.drivers import get_drivers
from f1watch.scrapers.schedule import get_f1_schedule
from f1watch.scrapers.teams import get_teams

# The CloudWatch metric filter in infra/alerts.tf matches this text.
SUCCESS_MARKER = "SCRAPE_PUBLISH_OK"


def _target_bucket() -> str:
    bucket = os.environ.get("DATA_BUCKET")
    if not bucket:
        raise ValueError("DATA_BUCKET is required")
    return bucket


def _write_json_to_s3(s3_client, bucket: str, key: str, payload) -> None:
    body = json.dumps(payload, indent=4) + "\n"
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=body.encode("utf-8"),
        ContentType="application/json",
    )


def _publish_year(s3_client, bucket: str, year: int, schedule) -> dict:
    data = {
        "drivers": get_drivers(year),
        "teams": get_teams(year),
        "schedule": schedule,
    }
    # A page layout change can parse as "no rows"; never overwrite good data with that.
    empty = [name for name, rows in data.items() if not rows]
    if empty:
        raise RuntimeError(f"Scrape for {year} returned no rows for: {', '.join(empty)}")

    for name, rows in data.items():
        _write_json_to_s3(s3_client, bucket, f"{year}_{name}.json", rows)
    return {name: len(rows) for name, rows in data.items()}


def _next_season_schedule(year: int):
    """Return the schedule, or None while Formula1.com has not published it."""
    try:
        return get_f1_schedule(year) or None
    except requests.exceptions.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return None
        raise


def run_scrape_publish(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    bucket = _target_bucket()
    s3_client = boto3.client("s3")
    pinned_year = os.environ.get("F1_YEAR")
    year = int(pinned_year) if pinned_year else now.year

    schedule = get_f1_schedule(year)
    counts = {str(year): _publish_year(s3_client, bucket, year, schedule)}

    # Once the season is over, look for next season's calendar.
    if not pinned_year and find_next_session(schedule, now) is None:
        next_schedule = _next_season_schedule(year + 1)
        if next_schedule is None:
            print(f"{year + 1} calendar is not published yet")
        else:
            counts[str(year + 1)] = _publish_year(s3_client, bucket, year + 1, next_schedule)

    return {"bucket": bucket, "counts": counts}


def lambda_handler(event, context):
    # Let exceptions propagate so Lambda records the run as failed.
    result = run_scrape_publish()
    print(f"{SUCCESS_MARKER} {json.dumps(result)}")
    return result
