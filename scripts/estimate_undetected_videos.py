"""
Estimate how many stored videos belong to movements where no bird was detected,
and how much disk space those videos take up.

Run this ON THE SERVER (it needs direct access to MongoDB and the uploads disk),
e.g. inside the running api container:

    docker exec -it api python scripts/estimate_undetected_videos.py

Or, from the repo root on the host, if you have a python env with pymongo:

    MONGO_HOST=localhost python scripts/estimate_undetected_videos.py

"no bird detected" is defined as either:
  - the movement's "detections" array is empty, or
  - detections[0].latinName == "None" (the classifier's top-1 guess was "no bird")
This is broader than the API's ?undetected=true filter, which only matches the
second case (see api/api.py search_Movements) - empty-detections movements slip
through that filter entirely, and in a quick sample they were the common case.
"""
import os
from urllib.parse import urlparse
from pymongo import MongoClient

MONGO_HOST = os.environ.get("MONGO_HOST", "mongodb")
MONGO_PORT = int(os.environ.get("MONGO_PORT", "27017"))
VIDEO_DIR = os.environ.get("VIDEO_DIR", "uploads/disk/videos")

NO_BIRD_QUERY = {
    "$or": [
        {"detections": {"$size": 0}},
        {"detections.0.latinName": "None"},
    ]
}


def video_filename(video_field):
    if not video_field or video_field == "pending":
        return None
    return os.path.basename(urlparse(video_field).path)


def main():
    client = MongoClient(MONGO_HOST, MONGO_PORT)
    db = client.birdiary_database

    total_movements = 0
    total_no_bird = 0
    found_bytes = 0
    found_count = 0
    missing_count = 0
    no_video_field_count = 0
    per_station = []

    for col_name in sorted(db.list_collection_names()):
        if not col_name.startswith("movements_"):
            continue
        col = db[col_name]
        station_total = col.count_documents({})
        total_movements += station_total

        station_no_bird = 0
        station_bytes = 0
        station_found = 0
        station_missing = 0
        station_no_video_field = 0

        cursor = col.find(NO_BIRD_QUERY, {"_id": False, "video": True})
        for movement in cursor:
            station_no_bird += 1
            fname = video_filename(movement.get("video"))
            if not fname:
                station_no_video_field += 1
                continue
            full_path = os.path.join(VIDEO_DIR, fname)
            try:
                station_bytes += os.path.getsize(full_path)
                station_found += 1
            except OSError:
                station_missing += 1

        total_no_bird += station_no_bird
        found_bytes += station_bytes
        found_count += station_found
        missing_count += station_missing
        no_video_field_count += station_no_video_field

        if station_no_bird:
            per_station.append((col_name, station_total, station_no_bird, station_bytes, station_found, station_missing))

    def human(num_bytes):
        for unit in ["B", "KB", "MB", "GB", "TB"]:
            if num_bytes < 1024:
                return f"{num_bytes:.1f}{unit}"
            num_bytes /= 1024
        return f"{num_bytes:.1f}PB"

    print(f"{'station':40s} {'total_mov':>10s} {'no_bird':>8s} {'on_disk':>8s} {'missing':>8s} {'bytes':>12s}")
    for col_name, station_total, station_no_bird, station_bytes, station_found, station_missing in per_station:
        print(f"{col_name:40s} {station_total:10d} {station_no_bird:8d} {station_found:8d} {station_missing:8d} {human(station_bytes):>12s}")

    print()
    print(f"Total movements across all stations:        {total_movements}")
    print(f"Movements with no bird detected:             {total_no_bird}")
    print(f"  - of which video file found on disk:       {found_count}")
    print(f"  - of which video file missing/deleted:     {missing_count}")
    print(f"  - of which movement has no video field:    {no_video_field_count}")
    print(f"Total size of those videos (found only):     {human(found_bytes)} ({found_bytes} bytes)")
    if found_count:
        print(f"Average size per video:                      {human(found_bytes / found_count)}")
        if total_no_bird:
            projected = found_bytes / found_count * total_no_bird
            print(f"Projected size if all {total_no_bird} had files: {human(projected)}")


if __name__ == "__main__":
    main()
