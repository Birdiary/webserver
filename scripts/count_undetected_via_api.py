"""
Count movements with no bird detected, and estimate their total video storage,
using only the public HTTP API (no DB/SSH access needed).

"No bird detected" = either:
  - movement["detections"] is empty, or
  - movement["detections"][0]["latinName"] == "None"
(broader than the API's own ?undetected=true filter, which misses the empty-array case)

For each station we fetch the FULL movement list (GET /api/movement/<id>, no filters)
and count locally. Downloading every matching video to get an exact total size isn't
practical (could be many GB), so we instead HEAD-request a random sample of matching
videos to get an average size and project the total from that.

Usage:
    python scripts/count_undetected_via_api.py
    python scripts/count_undetected_via_api.py --base-url https://wiediversistmeingarten.org/api --sample-size 150
"""
import argparse
import random
import sys
import time
from urllib.parse import urlparse

import requests


def is_no_bird(movement):
    dets = movement.get("detections") or []
    if len(dets) == 0:
        return True
    return dets[0].get("latinName") == "None"


def video_filename(video_field):
    if not video_field or video_field == "pending":
        return None
    return urlparse(video_field).path.rsplit("/", 1)[-1]


def human(num_bytes):
    n = float(num_bytes)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}PB"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://wiediversistmeingarten.org/api")
    parser.add_argument("--sample-size", type=int, default=150, help="videos to HEAD-check for size estimate")
    parser.add_argument("--max-stations", type=int, default=0, help="limit number of stations (0 = all), for quick testing")
    parser.add_argument("--sleep", type=float, default=0.1, help="seconds to sleep between station requests")
    args = parser.parse_args()

    session = requests.Session()
    session.headers.update({"User-Agent": "birdiary-undetected-video-audit/1.0"})

    stations_resp = session.get(f"{args.base_url}/station", timeout=30)
    stations_resp.raise_for_status()
    station_ids = [s["station_id"] for s in stations_resp.json()]
    if args.max_stations:
        station_ids = station_ids[: args.max_stations]
    print(f"Found {len(station_ids)} stations", flush=True)

    total_movements = 0
    total_no_bird = 0
    no_bird_with_video = 0
    sample_urls = []  # reservoir sample of video URLs belonging to no-bird movements

    for idx, station_id in enumerate(station_ids, 1):
        try:
            r = session.get(f"{args.base_url}/movement/{station_id}", timeout=180)
            r.raise_for_status()
            movements = r.json()
        except Exception as e:
            print(f"[{idx}/{len(station_ids)}] {station_id}: ERROR {e}", file=sys.stderr, flush=True)
            continue

        station_total = len(movements)
        station_no_bird = 0
        for m in movements:
            total_movements += 1
            if is_no_bird(m):
                total_no_bird += 1
                station_no_bird += 1
                fname = video_filename(m.get("video"))
                if fname:
                    no_bird_with_video += 1
                    # reservoir sampling so the final sample is an unbiased pick
                    # across ALL stations, not just the first ones processed
                    if len(sample_urls) < args.sample_size:
                        sample_urls.append(m["video"])
                    else:
                        j = random.randint(0, no_bird_with_video - 1)
                        if j < args.sample_size:
                            sample_urls[j] = m["video"]

        print(f"[{idx}/{len(station_ids)}] {station_id}: total={station_total} no_bird={station_no_bird}", flush=True)
        if args.sleep:
            time.sleep(args.sleep)

    print(flush=True)
    print(f"Total movements across all stations:   {total_movements}", flush=True)
    print(f"Movements with no bird detected:        {total_no_bird}", flush=True)
    print(f"  - of which have a video reference:    {no_bird_with_video}", flush=True)

    if not sample_urls:
        print("No sample videos to size-check.", flush=True)
        return

    print(f"\nHEAD-checking {len(sample_urls)} sampled videos for size...", flush=True)
    sizes = []
    missing = 0
    for i, url in enumerate(sample_urls, 1):
        try:
            resp = session.head(url, timeout=30, allow_redirects=True)
            if resp.status_code == 200 and "Content-Length" in resp.headers:
                sizes.append(int(resp.headers["Content-Length"]))
            else:
                missing += 1
        except Exception:
            missing += 1
        if i % 25 == 0:
            print(f"  ...{i}/{len(sample_urls)}", flush=True)

    print(flush=True)
    print(f"Sampled videos found: {len(sizes)}  missing/failed: {missing}", flush=True)
    if sizes:
        avg = sum(sizes) / len(sizes)
        print(f"Average size per video: {human(avg)} ({avg:.0f} bytes)", flush=True)
        projected = avg * no_bird_with_video
        print(f"Projected total size for all {no_bird_with_video} no-bird videos: {human(projected)}", flush=True)


if __name__ == "__main__":
    main()
