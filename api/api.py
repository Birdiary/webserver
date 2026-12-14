from flask import Flask, render_template, request, jsonify, send_from_directory, send_file, abort

from pymongo import MongoClient
import json
from flask_uploads import configure_uploads, IMAGES, UploadSet, AUDIO, ALL
from scripts.classify_birds import classify
from scripts.moderate_content import nsfw_scores
from scripts.email_service import send_email, send_password_reset_email, send_email_verification_email, send_moderation_alert_email
from sys import modules
from os.path import basename, splitext
from datetime import datetime, timedelta, date
import random
import yaml
import json
import time
import subprocess
import uuid
import os, shutil
import cv2
from redis import Redis
from rq import Queue
from rq.job import Job
from rq.exceptions import NoSuchJobError

import requests
import csv 
import sentry_sdk
from sentry_sdk.integrations.flask import FlaskIntegration
import unicodedata
import secrets
import hashlib
import tempfile
import logging

# Sentry's default LoggingIntegration turns logger.error/exception calls into Sentry events.
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('birdiary')
import re
from bson.objectid import ObjectId
from werkzeug.security import generate_password_hash, check_password_hash
def remove_control_characters(s):
    return "".join(ch for ch in s if unicodedata.category(ch)[0]!="C")


def traces_sampler(sampling_context):
    # Examine provided context data (including parent decision, if any)
    # along with anything in the global namespace to compute the sample rate
    # or sampling decision for this transaction
    #print(sampling_context["wsgi_environ"], flush=True)

    if "static" in sampling_context["wsgi_environ"]["PATH_INFO"]:
        # These are important - take a big sample
        return 0.001
    elif ("environment" in  sampling_context["wsgi_environ"]["PATH_INFO"] or "movement" in sampling_context["wsgi_environ"]["PATH_INFO"]) and "POST" == sampling_context["wsgi_environ"]["REQUEST_METHOD"]:
        # These are less important or happen much more frequently - only take 1%
        #print("first: " + sampling_context["wsgi_environ"]["PATH_INFO"], flush=True)
        return 0.01
    elif "uploads" in sampling_context["wsgi_environ"]["PATH_INFO"]:
        # These are less important or happen much more frequently - only take 1%
        #print(sampling_context["wsgi_environ"]["PATH_INFO"], flush=True)
        return 0.01
    else:
        # Default sample rate
        return 0.5

sentry_sdk.init(
    dsn="https://f7dc32893aa54ef5b2b3df3a3067c5cb@o4504179650723840.ingest.sentry.io/4504179659898880",
    integrations=[
        FlaskIntegration(),
    ],

    # Set traces_sample_rate to 1.0 to capture 100%
    # of transactions for performance monitoring.
    # We recommend adjusting this value in production.
    traces_sampler=traces_sampler
)

MAX_MOVEMENT_REFERENCES = int(os.getenv('STATISTICS_MOVEMENT_LIMIT', '20'))
MAX_SPECIAL_BIRD_REFERENCES = int(os.getenv('STATISTICS_SPECIAL_BIRD_LIMIT', '20'))
MAX_VALIDATED_REFERENCES = int(os.getenv('STATISTICS_VALIDATED_LIMIT', '20'))
ENV_EXTREMES_LIMIT = int(os.getenv('STATISTICS_ENVIRONMENT_LIMIT', '5'))
try:
    RANGE_STATS_REFRESH_MATCH_LIMIT = max(int(os.getenv('RANGE_STATS_REFRESH_MATCH_LIMIT', '200')), 10)
except Exception:
    RANGE_STATS_REFRESH_MATCH_LIMIT = 200

try:
    STATISTICS_JOB_TIMEOUT_SECONDS = max(int(os.getenv('STATISTICS_JOB_TIMEOUT_SECONDS', '1200')), 180)
except Exception:
    STATISTICS_JOB_TIMEOUT_SECONDS = 600

try:
    STATISTICS_NIGHTLY_HOUR = max(0, min(23, int(os.getenv('STATISTICS_NIGHTLY_HOUR', '3'))))
except Exception:
    STATISTICS_NIGHTLY_HOUR = 3

try:
    RANGE_STATS_CACHE_MINUTES = max(int(os.getenv('RANGE_STATS_CACHE_MINUTES', '30')), 5)
except Exception:
    RANGE_STATS_CACHE_MINUTES = 30

# Known date ranges to pre-warm / keep fresh (station_id, from, to)
PREWARM_RANGES = [
    ("all", "2026-05-16", "2026-05-24"),
]

BIRDS_OF_INTEREST = [
    "Passer domesticus", "Parus major", "Cyanistes caeruleus", "Erithacus rubecula",
    "Turdus merula", "Fringilla coelebs", "Dendrocopos major", "Garrulus glandarius",
    "Pica pica", "Pyrrhula pyrrhula", "Emberiza citrinella", "Chloris chloris",
    "Picus viridis", "Coccothraustes coccothraustes", "Sitta europaea", "Vanellus vanellus",
    "Corvus cornix", "Aegithalos caudatus", "Sturnus vulgaris", "Carduelis carduelis",
    "Troglodytes troglodytes", "Phylloscopus collybita", "Psittacula krameri",
    "Phoenicurus ochruros", "Prunella modularis", "Phoenicurus phoenicurus",
    "Serinus serinus", "Emberiza citrinella"
]

HUMAN_VALIDATION_ALIASES = {
    "human": "human",
    "mensch": "human",
    "menshc": "human"
}


def normalize_validation_species(validation_payload):
    latin_name = validation_payload.get("latinName")
    if not isinstance(latin_name, str):
        return validation_payload

    normalized_key = latin_name.strip().lower()
    canonical = HUMAN_VALIDATION_ALIASES.get(normalized_key)
    if not canonical:
        return validation_payload

    normalized_payload = dict(validation_payload)
    normalized_payload["latinName"] = canonical
    if not normalized_payload.get("germanName"):
        normalized_payload["germanName"] = "Mensch"
    return normalized_payload


def insertMax(items, entry, key, limit=ENV_EXTREMES_LIMIT):
        if not entry or key not in entry:
                return items
        existing = items or []
        filtered = [candidate for candidate in existing if key in candidate]
        filtered.append(entry)
        filtered.sort(key=lambda candidate: candidate.get(key, float('-inf')))
        return filtered[-limit:]


def insertMin(items, entry, key, limit=ENV_EXTREMES_LIMIT):
        if not entry or key not in entry:
                return items
        existing = items or []
        filtered = [candidate for candidate in existing if key in candidate]
        filtered.append(entry)
        filtered.sort(key=lambda candidate: candidate.get(key, float('inf')))
        return filtered[:limit]


# Time-bucketed environment extremes: for each timeframe we keep the single
# warmest/coldest (temperature) and most humid/driest (humidity) reading, each
# with its date and (for the global doc) originating station.
ENV_EXTREME_BUCKETS = ("today", "week", "month", "all")


def empty_env_extremes():
        return {
                bucket: {"warmest": None, "coldest": None, "wettest": None, "driest": None}
                for bucket in ENV_EXTREME_BUCKETS
        }


def env_extreme_buckets(measurement_date, now):
        buckets = ["all"]
        parsed = parse_datetime_value(measurement_date)
        if parsed:
                try:
                        delta_days = (now.date() - parsed.date()).days
                except Exception:
                        delta_days = None
                if delta_days is not None and delta_days >= 0:
                        if delta_days == 0:
                                buckets.append("today")
                        if delta_days < 7:
                                buckets.append("week")
                        if delta_days < 30:
                                buckets.append("month")
        return buckets


RANGE_SPECIES_REF_LIMIT = min(MAX_MOVEMENT_REFERENCES, 6)


def add_species_to_bucket(bucket_dict, latin_name, german_name, ref, unique_station=False):
        entry = bucket_dict.setdefault(
                latin_name,
                {"latinName": latin_name, "germanName": german_name, "amount": 0, "movements": []}
        )
        entry["amount"] = entry["amount"] + 1
        if unique_station:
                entry["movements"] = append_recent_unique_station(entry.get("movements"), ref, RANGE_SPECIES_REF_LIMIT)
        else:
                entry["movements"] = append_recent(entry.get("movements"), ref, RANGE_SPECIES_REF_LIMIT)


def finalize_species_by_range(all_by_range):
        result = {}
        for bucket in ("today", "week", "month"):
                top = [{"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}]
                for species in all_by_range.get(bucket, {}):
                        if top[0]["amount"] < all_by_range[bucket][species]["amount"]:
                                top = insertMax(top, all_by_range[bucket][species], "amount")
                result[bucket] = list(filter(lambda i: i.get("amount", 0) != 0, top))
        return result


def update_env_extremes(extremes, entry, value_key, now):
        if not extremes or not entry or value_key not in entry:
                return
        value = entry.get(value_key)
        if value is None:
                return
        if value_key == "temperature":
                high_key, low_key = "warmest", "coldest"
        else:
                high_key, low_key = "wettest", "driest"
        for bucket in env_extreme_buckets(entry.get("date"), now):
                slot = extremes.get(bucket)
                if slot is None:
                        continue
                current_high = slot.get(high_key)
                if current_high is None or value > current_high.get(value_key, float('-inf')):
                        slot[high_key] = entry.copy()
                current_low = slot.get(low_key)
                if current_low is None or value < current_low.get(value_key, float('inf')):
                        slot[low_key] = entry.copy()

birdJSON = {}
    
#read csv file
with open("static/data/birdlist1.csv", encoding='utf-8') as csvf: 
    #load csv file data using csv library's dictionary reader
    csvReader = csv.DictReader(csvf) 

    #convert each csv row into python dict
    for row in csvReader: 
        #print(row, flush=True)
        #add this python dict to json array
        key = row['latinName']
        birdJSON[key] = row['germanName']

    

host= os.getenv('HOST', "localhost")
pwd = os.getenv('Mail_PWD', "ABC")

sensemapUser = os.getenv('opensensemap_User')
sensemapPwd = os.getenv('opensensemap_PWD')
API_KEY = os.getenv('API_KEY', "ABC")
PASSWORD_RESET_TOKEN_EXPIRATION_MINUTES = int(os.getenv('PASSWORD_RESET_TOKEN_EXPIRATION_MINUTES', '60'))
EMAIL_VERIFICATION_TOKEN_EXPIRATION_HOURS = int(os.getenv('EMAIL_VERIFICATION_TOKEN_EXPIRATION_HOURS', '24'))
ADMIN_EMAILS = set(
    email.strip().lower()
    for email in os.getenv('ADMIN_EMAILS', '').split(',')
    if email.strip()
)
NSFW_REVIEW_THRESHOLD = float(os.getenv('NSFW_REVIEW_THRESHOLD', '0.9'))
MODERATION_HIDDEN_STATUSES = ("pending_review", "rejected")


app = Flask(__name__)
redis = Redis(host='redis', port=6379)
q = Queue(connection=redis)
q_priority = Queue("priority", connection=redis)
q2 = Queue("image", connection=redis)
q3 = Queue("statistics", connection=redis)

NIGHTLY_STATS_JOB_ID = "nightly_statistics_rebuild"

def seed_nightly_statistics():
    """Schedule the next nightly full statistics rebuild if not already queued/scheduled."""
    try:
        from rq.job import Job
        try:
            existing = Job.fetch(NIGHTLY_STATS_JOB_ID, connection=redis)
            if existing.get_status() in ("queued", "scheduled", "started", "deferred"):
                return  # already scheduled
        except Exception:
            pass  # job does not exist yet

        now = datetime.utcnow()
        next_run = now.replace(hour=STATISTICS_NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)

        q3.enqueue_at(next_run, calculateStatistics,
                      job_id=NIGHTLY_STATS_JOB_ID,
                      job_timeout=STATISTICS_JOB_TIMEOUT_SECONDS)
        print(f"[nightly] Statistics rebuild scheduled for {next_run.isoformat()} UTC (hour={STATISTICS_NIGHTLY_HOUR})")
    except Exception as e:
        print(f"[nightly] Failed to seed nightly statistics: {e}")

# Not used for auth (sessions are DB tokens), but never ship a guessable default.
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.json.sort_keys = False  # keep insertion order in JSON responses (Flask >= 2.3)
app.config['UPLOADED_IMAGES_DEST'] = 'uploads/disk/images'
app.config['UPLOADED_AUDIOS_DEST'] = 'uploads/disk/audios'
app.config['UPLOADED_VIDEOS_DEST'] = 'uploads/disk/videos'
app.config['MONGODB_SETTINGS'] = {
    'db': 'your_database',
    'host': 'mongodb',
    'port': 27017
}

SECURE_KEY = os.getenv('AES_KEY', "ABC")
SECURE_IV = os.getenv('AES_IV', 'ABC')
from Crypto.Cipher import AES
import base64

def decrypt(enc,key,iv):
    key = bytes.fromhex(key)
    iv = bytes.fromhex(iv)
    enc = base64.b64decode(enc)
    cipher = AES.new(key, AES.MODE_CBC, iv)
    return cipher.decrypt(enc)

client = MongoClient('mongodb',27017)
db = client.birdiary_database

stations= db.stations
users = db.users
sessions = db.sessions
password_resets = db.password_resets
email_verifications = db.email_verifications
statistics_range = db.statistics_range

password_resets.create_index("token", unique=True, background=True)
password_resets.create_index("expires_at", expireAfterSeconds=0, background=True)
email_verifications.create_index("token", unique=True, background=True)
email_verifications.create_index("expires_at", expireAfterSeconds=0, background=True)
statistics_range.create_index([("station_id", 1), ("from", 1), ("to", 1)], unique=True, background=True)

SESSION_DURATION_HOURS = int(os.getenv('SESSION_DURATION_HOURS', '24'))
ALLOWED_STATION_SOFTWARE = {"birdiary", "duisbird"}
ADMIN_STATION_SEARCH_LIMIT = int(os.getenv('ADMIN_STATION_SEARCH_LIMIT', '25'))
EMAIL_REGEX = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def is_valid_email_address(value):
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    if not candidate:
        return False
    return bool(EMAIL_REGEX.match(candidate))


def sanitize_user(user):
    created_at = user.get("createdAt")
    if isinstance(created_at, datetime):
        created_at_value = created_at.isoformat()
    else:
        created_at_value = created_at
    return {
        "id": str(user["_id"]),
        "email": user.get("email"),
        "name": user.get("name", ""),
        "emailVerified": bool(user.get("emailVerified", False)),
        "isAdmin": is_admin_user(user),
        "createdAt": created_at_value
    }


def to_json_safe(value):
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [to_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: to_json_safe(item) for key, item in value.items()}
    return value


def create_session_token(user_id):
    token = secrets.token_hex(32)
    expires_at = datetime.utcnow() + timedelta(hours=SESSION_DURATION_HOURS)
    sessions.insert_one({
        "token": token,
        "user_id": str(user_id),
        "expires_at": expires_at
    })
    return token


def get_authorization_token():
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        return None
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


def get_authenticated_user(include_password=False):
    token = get_authorization_token()
    if not token:
        return None
    session = sessions.find_one({"token": token})
    if not session:
        return None
    expires_at = session.get("expires_at")
    if expires_at and expires_at < datetime.utcnow():
        sessions.delete_one({"_id": session["_id"]})
        return None
    try:
        user = users.find_one({"_id": ObjectId(session["user_id"])})
    except Exception:
        return None
    if not user:
        return None
    user = ensure_admin_flag(user)
    if not include_password:
        user = dict(user)
        user.pop("passwordHash", None)
    return user


def is_station_owner(station, user):
    if not station or not user:
        return False
    return station.get("ownerId") == str(user.get("_id"))


def ensure_station_key(station):
    if not station:
        return None
    existing_key = station.get("key")
    if existing_key:
        return existing_key
    new_key = secrets.token_hex(16)
    stations.update_one({"station_id": station.get("station_id")}, {"$set": {"key": new_key}})
    station["key"] = new_key
    return new_key


def is_admin_email(email):
    if not email:
        return False
    return email.strip().lower() in ADMIN_EMAILS


def is_admin_user(user):
    if not user:
        return False
    if user.get("isAdmin"):
        return True
    return is_admin_email(user.get("email"))


def can_view_flagged_movements(station, user, apikey):
    station_key = ensure_station_key(station) if station else None
    return bool(
        API_KEY == apikey
        or (station_key and station_key == apikey)
        or is_station_owner(station, user)
        or is_admin_user(user)
    )


def moderation_visibility_filter(station, user, apikey):
    if can_view_flagged_movements(station, user, apikey):
        return {}
    return {"moderation.status": {"$nin": list(MODERATION_HIDDEN_STATUSES)}}


def is_movement_hidden(movement):
    return (movement.get("moderation") or {}).get("status") in MODERATION_HIDDEN_STATUSES


def require_admin_user():
    user = get_authenticated_user()
    if not user:
        abort(401, description="Not authorized")
    if not is_admin_user(user):
        abort(403, description="Admin privileges required")
    return user


def get_station_owner_summary(owner_id):
    if not owner_id:
        return None
    try:
        owner_object_id = ObjectId(owner_id)
    except Exception:
        return None
    owner_doc = users.find_one({"_id": owner_object_id})
    if not owner_doc:
        return None
    return {
        "id": str(owner_doc["_id"]),
        "email": owner_doc.get("email"),
        "name": owner_doc.get("name", "")
    }

def auto_assign_stations_by_email(user):
    if not user:
        return 0
    user_email = (user.get("email") or "").strip().lower()
    if not user_email:
        return 0
    user_id = str(user["_id"])
    unassigned_stations = stations.find({
        "$or": [
            {"ownerId": {"$exists": False}},
            {"ownerId": None},
            {"ownerId": ""}
        ]
    })
    assigned_count = 0
    for station in unassigned_stations:
        mail_addresses = station.get("mail", {}).get("adresses", [])
        normalized_addresses = [addr.strip().lower() for addr in mail_addresses if addr]
        if user_email in normalized_addresses:
            stations.update_one(
                {"station_id": station["station_id"]},
                {"$set": {"ownerId": user_id}}
            )
            assigned_count += 1
    return assigned_count


def build_password_reset_link(token):
    base_host = str(host or "http://localhost").rstrip("/")
    return f"{base_host}/view/reset-password?token={token}"


def get_valid_password_reset_entry(token):
    if not token:
        return None
    entry = password_resets.find_one({"token": token})
    if not entry or entry.get("used"):
        return None
    expires_at = entry.get("expires_at")
    if expires_at and expires_at < datetime.utcnow():
        return None
    return entry


def build_email_verification_link(token):
    base_host = str(host or "http://localhost").rstrip("/")
    return f"{base_host}/view/verify-email?token={token}"


def issue_email_verification(user):
    if not user:
        return None
    email = (user.get("email") or "").strip()
    if not email:
        return None
    user_id = str(user["_id"])
    email_verifications.delete_many({"user_id": user_id})
    token = secrets.token_hex(32)
    expires_at = datetime.utcnow() + timedelta(hours=EMAIL_VERIFICATION_TOKEN_EXPIRATION_HOURS)
    email_verifications.insert_one({
        "token": token,
        "user_id": user_id,
        "email": email,
        "createdAt": datetime.utcnow(),
        "expires_at": expires_at,
        "used": False
    })
    verification_link = build_email_verification_link(token)
    try:
        send_email_verification_email(email, verification_link, token, pwd, user.get("name"))
    except Exception as exc:
        print(f"Failed to send verification email to {email}: {exc}", flush=True)
    return token


def get_valid_email_verification_entry(token):
    if not token:
        return None
    entry = email_verifications.find_one({"token": token})
    if not entry or entry.get("used"):
        return None
    expires_at = entry.get("expires_at")
    if expires_at and expires_at < datetime.utcnow():
        return None
    return entry


def ensure_email_verified_flag(user):
    if not user:
        return None
    if "emailVerified" in user:
        user["emailVerified"] = bool(user.get("emailVerified"))
    return user


def ensure_admin_flag(user):
    if not user:
        return None
    email = (user.get("email") or "").strip().lower()
    should_be_admin = is_admin_email(email)
    current_admin = bool(user.get("isAdmin"))
    if should_be_admin != current_admin and user.get("_id"):
        users.update_one({"_id": user["_id"]}, {"$set": {"isAdmin": should_be_admin}})
        user["isAdmin"] = should_be_admin
    return user


def delete_user_account(user_doc):
    if not user_doc or not user_doc.get("_id"):
        return 0
    user_id = user_doc["_id"]
    user_id_str = str(user_id)
    stations_result = stations.update_many({"ownerId": user_id_str}, {"$set": {"ownerId": None}})
    sessions.delete_many({"user_id": user_id_str})
    password_resets.delete_many({"user_id": user_id_str})
    email_verifications.delete_many({"user_id": user_id_str})
    users.delete_one({"_id": user_id})
    return stations_result.modified_count if stations_result else 0


imagesSet = UploadSet('images', IMAGES)
audios = UploadSet('audios', AUDIO)
videos = UploadSet('videos', ALL)
configure_uploads(app, (imagesSet, audios, videos))


def insert(list, n):

    index = len(list)
    # Searching for the position
    for i in range(len(list)):
      if list[i]['date'] < n['date']:
        index = i
        break
 
    # Inserting n in the list
    if index == len(list):
      list = list[:index] + [n]
    else:
      list = list[:index] + [n] + list[index:]
    return list


def append_recent(entries, item, limit):
    if not item:
        return entries or []
    target = entries[:] if entries else []
    target.insert(0, item)
    if len(target) > limit:
        del target[limit:]
    return target


def append_recent_unique_station(entries, item, limit):
    """Ensure global highlight lists show movements from distinct stations."""
    if not item:
        return entries or []
    station_id = item.get("station_id")
    if not station_id:
        return append_recent(entries, item, limit)
    target = entries[:] if entries else []
    target = [entry for entry in target if entry.get("station_id") != station_id]
    target.insert(0, item)
    if len(target) > limit:
        del target[limit:]
    return target


def build_movement_reference(movement, station_id, station_name=None, include_score=False):
    reference = {
        "mov_id": movement.get("mov_id"),
        "station_id": station_id,
        "video": movement.get("video"),
        "start_date": movement.get("start_date", "")
    }
    if include_score:
        detections = movement.get("detections")
        score = None
        if detections and len(detections) > 0:
            score = detections[0].get("score")
        if score is not None:
            reference["score"] = score
    if station_name:
        reference["station_name"] = station_name
    return reference


def parse_datetime_value(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    candidate = str(value).strip()
    if not candidate:
        return None

    variants = []
    variants.append(candidate)
    variants.append(candidate.replace("Z", "+00:00"))
    variants.append(candidate.replace("T", " "))
    variants.append(candidate.replace("T", " ").split(".")[0])
    variants.append(candidate.split(".")[0])
    if len(candidate) >= 10:
        variants.append(candidate[:10])

    seen = set()
    for variant in variants:
        if not variant or variant in seen:
            continue
        seen.add(variant)
        try:
            parsed = datetime.fromisoformat(variant)
            return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
        except Exception:
            pass

    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"]:
        try:
            return datetime.strptime(candidate.replace("T", " ").split(".")[0], fmt)
        except Exception:
            pass
    return None


def parse_bool_value(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    return default


def serialize_datetime_value(value):
    parsed = parse_datetime_value(value)
    if parsed:
        return parsed.isoformat()
    return value


def extract_day(value):
    parsed = parse_datetime_value(value)
    if parsed:
        return parsed.strftime('%Y-%m-%d')
    candidate = str(value or '').strip()
    if len(candidate) >= 10:
        return candidate[:10]
    return None


def create_statistics_payload(station_id, name):
    payload = dict()
    payload["station_id"] = station_id
    payload["name"] = name
    payload["numberOfMovements"] = 0
    payload["perDay"] = dict()
    payload["maxDay"] = [{"sum": 0}, {"sum": 0}, {"sum": 0}, {"sum": 0}, {"sum": 0}]
    payload["maxTemp"] = []
    payload["minTemp"] = []
    payload["maxHum"] = []
    payload["minHum"] = []
    payload["envExtremes"] = empty_env_extremes()
    payload["specialBirds"] = dict()
    payload["sumEnvironment"] = 0
    payload["sumTemperature"] = 0
    payload["sumHumidity"] = 0
    payload["maxSpecies"] = [{"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}]
    payload["maxSpeciesByRange"] = {"today": [], "week": [], "month": []}
    payload["allByRange"] = {"today": dict(), "week": dict(), "month": dict()}
    payload["maxValidatedBirds"] = [{"sum": 0}, {"sum": 0}, {"sum": 0}, {"sum": 0}, {"sum": 0}]
    payload["all"] = dict()
    payload["numberOfDetections"] = 0
    payload["numberOfValidatedBirds"] = 0
    payload["validatedBirds"] = dict()
    payload["createdAt"] = datetime.utcnow()
    return payload


def get_statistics_range_cache_entry(station_id, from_date, to_date):
    return statistics_range.find_one(
        {"station_id": station_id, "from": from_date, "to": to_date},
        {'_id': False}
    )


def is_statistics_range_cache_fresh(cached):
    if not cached:
        return False
    created_at = parse_datetime_value(cached.get("createdAt"))
    if not created_at:
        return False
    cache_age_minutes = (datetime.now() - created_at).total_seconds() / 60
    return cache_age_minutes < RANGE_STATS_CACHE_MINUTES


def is_prewarm_range(station_id, from_date, to_date):
    return (station_id, from_date, to_date) in PREWARM_RANGES




def _is_job_active(job_id):
    """Return True if a job with this ID is already queued or executing."""
    try:
        job = Job.fetch(job_id, connection=redis)
        return job.get_status() in ("queued", "started", "deferred", "scheduled")
    except NoSuchJobError:
        return False


def enqueue_statistics_range_refresh(station_id, from_date, to_date):
    job_id = f"stats_range_{station_id}_{from_date}_{to_date}"
    if _is_job_active(job_id):
        return
    q3.enqueue(
        refreshStatisticsAndRangeCache,
        station_id,
        from_date,
        to_date,
        job_id=job_id,
        job_timeout=STATISTICS_JOB_TIMEOUT_SECONDS
    )


def build_statistics_range_response(station_id, from_date, to_date, cached=None, cache_status="pending", message=None):
    if cached:
        payload = dict(cached)
    else:
        payload = {
            "station_id": station_id,
            "from": from_date,
            "to": to_date,
            "lastSync": None,
            "cacheStatus": cache_status,
            "message": message,
        }
        return payload

    payload["lastSync"] = payload.get("createdAt")
    payload["lastSync"] = serialize_datetime_value(payload.get("lastSync"))
    payload["createdAt"] = serialize_datetime_value(payload.get("createdAt"))
    payload["lastFullUpdate"] = serialize_datetime_value(payload.get("lastFullUpdate"))
    payload["lastRealtimeUpdate"] = serialize_datetime_value(payload.get("lastRealtimeUpdate"))
    payload["cacheStatus"] = cache_status
    if message:
        payload["message"] = message
    return payload


def enqueue_matching_range_cache_refreshes(station_id, event_date):
    event_day = extract_day(event_date)
    if not event_day:
        return 0

    try:
        matching_ranges = statistics_range.find(
            {
                "station_id": {"$in": [station_id, "all"]},
                "from": {"$lte": event_day},
                "to": {"$gte": event_day}
            },
            {'_id': False, 'station_id': True, 'from': True, 'to': True}
        ).limit(RANGE_STATS_REFRESH_MATCH_LIMIT)
    except Exception:
        return 0

    queued = 0
    for entry in matching_ranges:
        sid = entry.get("station_id")
        from_date = entry.get("from")
        to_date = entry.get("to")
        if not sid or not from_date or not to_date:
            continue
        enqueue_statistics_range_refresh(sid, from_date, to_date)
        queued = queued + 1
    return queued


def apply_daytime_statistics_delta(station_id, movement_delta=0, detection_delta=0, validated_delta=0):
    increments = {}
    if movement_delta:
        increments["numberOfMovements"] = movement_delta
    if detection_delta:
        increments["numberOfDetections"] = detection_delta
    if validated_delta:
        increments["numberOfValidatedBirds"] = validated_delta

    if not increments:
        return

    now = datetime.utcnow()
    for sid in (station_id, "all"):
        update_doc = {"$set": {"createdAt": now, "lastRealtimeUpdate": now}}
        if increments:
            update_doc["$inc"] = dict(increments)
        db["statistics"].update_one({"station_id": sid}, update_doc)


def apply_daytime_movement_statistics(station_id, movement_id, movement_date, has_detection):
    movement_collection = db["movements_" + station_id]
    marker = movement_collection.update_one(
        {"mov_id": movement_id, "statisticsCoreApplied": {"$ne": True}},
        {'$set': {"statisticsCoreApplied": True}}
    )
    if marker.modified_count == 0:
        return

    apply_daytime_statistics_delta(
        station_id,
        movement_delta=1,
        detection_delta=1 if has_detection else 0
    )
    enqueue_matching_range_cache_refreshes(station_id, movement_date)


def finalize_statistics_payload(statistics):
    for day in statistics["perDay"]:
        if statistics["maxDay"][0]["sum"] < statistics["perDay"][day]["sum"]:
            objectToInsert = dict()
            objectToInsert = statistics["perDay"][day]
            objectToInsert["day"] = day
            statistics["maxDay"] = insertMax(statistics["maxDay"], objectToInsert, "sum")

    for item in statistics["maxDay"]:
        maxSpeciesOnDay = [{"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}, {"amount": 0}]
        for species in item:
            if species != "sum" and species != "day" and maxSpeciesOnDay[0]["amount"] < item[species]["amount"]:
                objectToInsert = dict()
                objectToInsert = item[species]
                maxSpeciesOnDay = insertMax(maxSpeciesOnDay, objectToInsert, "amount")
        maxSpeciesOnDayfiltered = list(filter(lambda i: i['amount'] != 0, maxSpeciesOnDay))
        if len(maxSpeciesOnDayfiltered) > 0:
            item["mostBirds"] = maxSpeciesOnDayfiltered

    for species in statistics["all"]:
        if species != "sum" and statistics["maxSpecies"][0]["amount"] < statistics["all"][species]["amount"]:
            objectToInsert = dict()
            objectToInsert = statistics["all"][species]
            statistics["maxSpecies"] = insertMax(statistics["maxSpecies"], objectToInsert, "amount")
    statistics["maxSpecies"] = list(filter(lambda i: i['amount'] != 0, statistics["maxSpecies"]))

    for species in statistics["validatedBirds"]:
        if statistics["maxValidatedBirds"][0]["sum"] < statistics["validatedBirds"][species]["sum"]:
            objectToInsert = dict()
            objectToInsert = statistics["validatedBirds"][species]
            objectToInsert["latinName"] = species
            germanName = ""
            try:
                germanName = birdJSON[species]
            except Exception:
                germanName = ""
            objectToInsert["germanName"] = germanName
            statistics["maxValidatedBirds"] = insertMax(statistics["maxValidatedBirds"], objectToInsert, "sum")
    statistics["maxValidatedBirds"] = list(filter(lambda i: i['sum'] != 0, statistics["maxValidatedBirds"]))

    specialBirds = []
    for key in statistics['specialBirds']:
        specialBirds.append(statistics['specialBirds'][key])
    statistics['specialBirds'] = specialBirds

    per_day_total = len(statistics["perDay"])
    validated_total = len(statistics["validatedBirds"])

    if statistics["sumEnvironment"] > 0:
        statistics["averageTemp"] = statistics["sumTemperature"] / statistics["sumEnvironment"]
        statistics["averageHum"] = statistics["sumHumidity"] / statistics["sumEnvironment"]

    statistics["maxSpeciesByRange"] = finalize_species_by_range(statistics.get("allByRange", {}))
    statistics.pop("allByRange", None)

    statistics["perDay"] = per_day_total
    statistics["validatedBirds"] = validated_total
    return statistics
 

def enqueueable(func):
    #This function is a decorator that takes in a function and checks whether it is defined in the main module or imported from another module. If the function is defined in the main module, it updates its module name to the name of the script file. 
    # This is done to ensure that the function can be properly pickled and added to a task queue for asynchronous execution.
    if func.__module__ == "__main__":
        func.__module__, _ = splitext(basename(modules["__main__"].__file__))
    return func

@enqueueable
def refreshStatisticsAndRangeCache(station_id, from_date, to_date):
    return computeStatisticsRange(station_id, from_date, to_date, is_nightly=False)

@enqueueable
def deleteImage(id):
    if not is_valid_station_id(id):
        return
    for path in pi_image_paths(id):
        safe_remove_file(path)

def safe_remove_file(path):
    """Remove a file, tolerating a missing file / other OS errors. Returns True if a file was actually removed."""
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        print("Failed to remove {}: {}".format(path, e), flush=True)
        return False

@enqueueable
def removeMovementFiles(movement):
    videofile = movement.get("video")
    if videofile and videofile != "pending":
        safe_remove_file("./uploads/disk/videos/" + os.path.basename(videofile))
    audiofile = movement.get("audio")
    if audiofile and audiofile != "pending":
        safe_remove_file("./uploads/disk/audios/" + os.path.basename(audiofile))

@enqueueable
def cleanupUploads(dry_run=False, min_age_hours=24):
    """Housekeeping sweep, run on an RQ worker (heavy: full DB + fs scan). Two parts:
    1. Drop per-station collections (movements_/environments_/feed_) whose station no longer
       exists in the stations collection, first removing their video/audio files from disk.
    2. Delete video/audio files that are no longer referenced by any remaining movement."""
    video_dir = app.config['UPLOADED_VIDEOS_DEST']
    audio_dir = app.config['UPLOADED_AUDIOS_DEST']
    min_age_seconds = max(0.0, float(min_age_hours)) * 3600
    now = time.time()

    # --- Part 1: collections whose station no longer exists ---
    existing_station_ids = set(
        s["station_id"] for s in stations.find({}, {"station_id": True, "_id": False})
    )
    collection_prefixes = (("movements_", "movements"), ("environments_", "environments"), ("feed_", "feed"))
    orphan_collections = {"movements": [], "environments": [], "feed": []}
    for col in db.list_collection_names():
        for prefix, key in collection_prefixes:
            if col.startswith(prefix):
                station_id = col[len(prefix):]
                if station_id and station_id not in existing_station_ids:
                    orphan_collections[key].append(col)
                break

    # How many documents each station-less movements collection holds. This is the proof of how
    # much real data a drop would destroy: empty / tiny collections are leftover test cruft,
    # collections with many docs are deleted stations that still carry observation data.
    orphan_movement_doc_counts = {
        col: db[col].count_documents({}) for col in orphan_collections["movements"]
    }
    total_orphan_movement_docs = sum(orphan_movement_doc_counts.values())

    # Remove files referenced by movements in station-less collections (no age gate: the station
    # is gone, so nothing here is an in-flight upload).
    orphan_collection_files_deleted = 0
    for col in orphan_collections["movements"]:
        for movement in db[col].find({}, {"video": True, "audio": True, "_id": False}):
            video = movement.get("video")
            if video and video != "pending" and not dry_run:
                if safe_remove_file(os.path.join(video_dir, os.path.basename(video))):
                    orphan_collection_files_deleted += 1
            audio = movement.get("audio")
            if audio and audio != "pending" and not dry_run:
                if safe_remove_file(os.path.join(audio_dir, os.path.basename(audio))):
                    orphan_collection_files_deleted += 1

    dropped_collections = []
    if not dry_run:
        for key in ("movements", "environments", "feed"):
            for col in orphan_collections[key]:
                db[col].drop()
                dropped_collections.append(col)

    # --- Part 2: files not referenced by any remaining movement ---
    # Station-less movements collections are treated as already gone, so their files are not
    # counted as referenced (they were handled above / will be dropped).
    orphan_movement_cols = set(orphan_collections["movements"])
    referenced_videos = set()
    referenced_audios = set()
    for col in db.list_collection_names():
        if not col.startswith("movements_") or col in orphan_movement_cols:
            continue
        for movement in db[col].find({}, {"video": True, "audio": True, "_id": False}):
            video = movement.get("video")
            if video and video != "pending":
                referenced_videos.add(os.path.basename(video))
            audio = movement.get("audio")
            if audio and audio != "pending":
                referenced_audios.add(os.path.basename(audio))

    def find_orphans(directory, referenced):
        orphans = []
        if not os.path.isdir(directory):
            return orphans
        for fname in os.listdir(directory):
            full = os.path.join(directory, fname)
            if not os.path.isfile(full):
                continue
            if fname in referenced:
                continue
            try:
                if now - os.path.getmtime(full) < min_age_seconds:
                    continue  # too new — likely an in-flight upload
            except OSError:
                continue
            orphans.append(fname)
        return orphans

    orphan_videos = find_orphans(video_dir, referenced_videos)
    orphan_audios = find_orphans(audio_dir, referenced_audios)

    deleted_videos = []
    deleted_audios = []
    if not dry_run:
        for fname in orphan_videos:
            if safe_remove_file(os.path.join(video_dir, fname)):
                deleted_videos.append(fname)
        for fname in orphan_audios:
            if safe_remove_file(os.path.join(audio_dir, fname)):
                deleted_audios.append(fname)

    return {
        "dryRun": bool(dry_run),
        "minAgeHours": min_age_hours,
        "orphanCollections": {
            "count": sum(len(v) for v in orphan_collections.values()),
            "movements": orphan_collections["movements"],
            "environments": orphan_collections["environments"],
            "feed": orphan_collections["feed"],
            # documents that would be destroyed, per station-less movements collection (sorted desc)
            "movementDocCounts": dict(sorted(
                orphan_movement_doc_counts.items(), key=lambda kv: kv[1], reverse=True
            )),
            "totalMovementDocs": total_orphan_movement_docs,
            "filesDeleted": orphan_collection_files_deleted,
            # in a dry run nothing is dropped; this lists only collections ACTUALLY dropped.
            "dropped": dropped_collections,
        },
        "referenced": {"videos": len(referenced_videos), "audios": len(referenced_audios)},
        "orphaned": {"videos": len(orphan_videos), "audios": len(orphan_audios)},
        "deleted": {"videos": len(deleted_videos), "audios": len(deleted_audios)},
        "orphanedVideos": orphan_videos,
        "orphanedAudios": orphan_audios,
    }


DELETE_MOVEMENT_RETRY_MINUTES = 2
DELETE_MOVEMENT_MAX_RETRIES = 15  # ~30 minutes before giving up and deleting the pending movement anyway

@enqueueable
def deleteMovement(movement_id, station_id, retries=0):
    movement = db["movements_"+station_id].find_one({"mov_id": movement_id}, {'_id' : False})
    if movement is None:
        return
    if movement.get("video") == "pending" and retries < DELETE_MOVEMENT_MAX_RETRIES:
        # videoAnalysis hasn't written the real video file back to this document yet. Deleting
        # now would either skip the file it's about to save (orphaning it on disk, since the
        # "pending" guard in removeMovementFiles won't touch it) or race with videoAnalysis's
        # own update_one on this document. Push the delete back until processing has caught up.
        q.enqueue_in(timedelta(minutes=DELETE_MOVEMENT_RETRY_MINUTES), deleteMovement, movement_id, station_id, retries + 1)
        return
    removeMovementFiles(movement)
    db["movements_" + station_id].delete_many({"mov_id": movement_id})
    station = stations.find_one({"station_id":station_id}, {'_id' : False} )
    if station is None:
        return
    if station.get("type") == "exhibit":
        lastMovement = station.get("lastMovement")
        if lastMovement and lastMovement.get("mov_id") == movement["mov_id"]:
                statistics = db["statistics"].find_one({"station_id": "all"}, {'_id' : False})
                bird = random.choice(statistics["specialBirds"])
                newLastMovement = random.choice(bird["movements"])
                stations.update_one({"station_id":station_id}, {'$set': {"lastMovement" : newLastMovement}})
                    

    

# Station ids are server-generated UUIDs; anything else must never reach a file path.
STATION_ID_PATTERN = re.compile(r'^[A-Za-z0-9-]{1,64}$')
MODIFY_IMAGE_MAX_ATTEMPTS = 3


def is_valid_station_id(station_id):
    return bool(station_id) and STATION_ID_PATTERN.match(station_id) is not None


def pi_image_paths(id):
    return ('./uploads/raspberry-pi-os' + id + 'draft.img',
            './uploads/raspberry-pi-os' + id + '.img')


def build_wpa_network_block(ssid, password):
    """Return a wpa_supplicant network block.

    Real credentials are written as hex SSID + precomputed PSK (what wpa_passphrase
    does), so quotes or other special characters cannot break the config file.
    Empty values fall back to editable placeholders, as before.
    """
    if ssid and password:
        psk = hashlib.pbkdf2_hmac('sha1', password.encode(), ssid.encode(), 4096, 32).hex()
        ssid_line = '\tssid={}'.format(ssid.encode().hex())
        psk_line = '\tpsk={}'.format(psk)
    else:
        ssid_line = '\tssid="{}"'.format(ssid or "YourSSID")
        psk_line = '\tpsk="{}"'.format(password or "YourPassword")
    return '\n'.join(['\n', 'network={', ssid_line, psk_line, '\tkey_mgmt=WPA-PSK', '}'])


def run_command(args):
    """Run a command without a shell; raises CalledProcessError with output on failure."""
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True).stdout.strip()


@enqueueable
def modify_image(id, credentials, rotation, time, i):
    if not is_valid_station_id(id):
        logger.error("modify_image: refusing invalid station id %r", id)
        return
    try:
        rotation = int(rotation)
    except (TypeError, ValueError):
        rotation = 180
    try:
        time_delta = int(time)
    except (TypeError, ValueError):
        time_delta = 2

    SSID = remove_control_characters(decrypt(credentials["SSID"], SECURE_KEY, SECURE_IV).decode().strip())
    password = remove_control_characters(decrypt(credentials["password"], SECURE_KEY, SECURE_IV).decode().strip())
    config = build_wpa_network_block(SSID, password)

    original_image_path = './uploads/pi.img'
    copy_image_path, finished_image_path = pi_image_paths(id)

    # Own mount point and a free loop device per job, so parallel jobs do not collide.
    mount_dir = tempfile.mkdtemp(prefix='rpi-')
    loop_device = None
    mounted = False
    try:
        shutil.copyfile(original_image_path, copy_image_path)
        loop_device = run_command(['losetup', '--find', '--show', '--partscan', copy_image_path])
        run_command(['mount', loop_device + 'p2', mount_dir])
        mounted = True

        config_path = os.path.join(mount_dir, 'home/pi/station/config.yaml')
        with open(config_path) as file:
            doc = yaml.safe_load(file)
        doc['station']['boxId'] = id
        doc['station']['cameraRotation'] = rotation
        doc['station']['environmentTimeDeltaInMinutes'] = time_delta
        with open(config_path, 'w') as file:
            yaml.dump(doc, file)

        with open(os.path.join(mount_dir, 'etc/wpa_supplicant/wpa_supplicant.conf'), 'a+') as wifi:
            wifi.write(config)

        run_command(['umount', mount_dir])
        mounted = False
        run_command(['losetup', '-d', loop_device])
        loop_device = None
        # Atomic rename: /api/imageStatus never sees a half-written image.
        os.replace(copy_image_path, finished_image_path)
        q.enqueue_in(timedelta(minutes=60), deleteImage, id)
    except (subprocess.CalledProcessError, OSError) as e:
        output = getattr(e, 'output', '')
        logger.error("modify_image attempt %d/%d for %s failed: %s %s",
                     i + 1, MODIFY_IMAGE_MAX_ATTEMPTS, id, e, output or '')
        if i + 1 < MODIFY_IMAGE_MAX_ATTEMPTS:
            q2.enqueue(modify_image, id, credentials, rotation, time_delta, i + 1)
        else:
            logger.exception("modify_image gave up for %s", id)
    finally:
        if mounted:
            try:
                run_command(['umount', mount_dir])
            except subprocess.CalledProcessError as e:
                logger.warning("modify_image: umount %s failed: %s", mount_dir, e.output)
        if loop_device:
            try:
                run_command(['losetup', '-d', loop_device])
            except subprocess.CalledProcessError as e:
                logger.warning("modify_image: losetup -d %s failed: %s", loop_device, e.output)
        try:
            os.rmdir(mount_dir)
        except OSError:
            pass
        safe_remove_file(copy_image_path)

@enqueueable
def calculateStatistics():

    stationsList = list(stations.find(
        {"type": {"$nin": ["test", "exhibit"]}},
        {
            '_id': False,
            'station_id': True,
            'name': True,
            'lastMovement': True,
            'lastEnvironment': True,
            'lastFeedStatus': True
        }
    ))

    statisticsALL = create_statistics_payload("all", "all")
    compute_now = datetime.utcnow()

    for station in stationsList:
        station_id = station["station_id"]
        statistics = create_statistics_payload(station_id, station["name"])

        movement_count = 0
        movements_cursor = db["movements_" + station_id].find(
            {},
            {
                '_id': False,
                'mov_id': True,
                'video': True,
                'start_date': True,
                'detections': True,
                'validation': True,
            }
        ).sort("start_date", -1)

        for movement in movements_cursor:
            movement_count = movement_count + 1
            detection = True
            if "detections" in movement and len(movement["detections"])  >0:
                if movement["detections"][0]["latinName"] == "None":
                    if len(movement["detections"]) < 2:
                        detection = False
                    else:
                        movement["detections"][0] = movement["detections"][1]
            else:
                detection = False

            if "validation" in movement:
                statistics["numberOfValidatedBirds"] = statistics["numberOfValidatedBirds"] + 1
                statisticsALL["numberOfValidatedBirds"] = statisticsALL["numberOfValidatedBirds"] + 1
                max_validation = {"amount" : 0} 
                for key in movement["validation"]["summary"]:
                    if movement["validation"]["summary"][key]["amount"] > max_validation["amount"]:
                        max_validation = movement["validation"]["summary"][key]
                if max_validation["latinName"] != 'None':
                    latin_name = max_validation["latinName"]
                    station_validation_ref = build_movement_reference(movement, station_id)
                    global_validation_ref = build_movement_reference(movement, station_id, station.get("name"))

                    station_validation_entry = statistics["validatedBirds"].setdefault(latin_name, {"sum": 0, "movements": []})
                    station_validation_entry["sum"] = station_validation_entry["sum"] + 1
                    station_validation_entry["movements"] = append_recent(
                        station_validation_entry.get("movements"),
                        station_validation_ref,
                        MAX_VALIDATED_REFERENCES
                    )

                    global_validation_entry = statisticsALL["validatedBirds"].setdefault(latin_name, {"sum": 0, "movements": []})
                    global_validation_entry["sum"] = global_validation_entry["sum"] + 1
                    global_validation_entry["movements"] = append_recent_unique_station(
                        global_validation_entry.get("movements"),
                        global_validation_ref,
                        MAX_VALIDATED_REFERENCES
                    )

            if detection == True:   
                statistics["numberOfDetections"] = statistics["numberOfDetections"] + 1         
                statisticsALL["numberOfDetections"] = statisticsALL["numberOfDetections"] + 1                 
                latinName = movement["detections"][0]["latinName"]
                germanName = movement["detections"][0]["germanName"]
                day = movement["start_date"].split()[0]
                detection_score = movement["detections"][0].get("score", 0)

                if day in statistics["perDay"]:
                    statistics["perDay"][day]["sum"] = statistics["perDay"][day]["sum"] +1
                    if latinName in statistics["perDay"][day]:
                        statistics["perDay"][day][latinName]["amount"] = statistics["perDay"][day][latinName]["amount"] + 1
                    else:
                        statistics["perDay"][day][latinName] = {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}    
                else:
                    statistics["perDay"][day] = {latinName : {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}}
                    statistics["perDay"][day]["sum"] = 1

                if day in statisticsALL["perDay"]:
                    statisticsALL["perDay"][day]["sum"] = statisticsALL["perDay"][day]["sum"] +1
                    if latinName in statisticsALL["perDay"][day]:
                        statisticsALL["perDay"][day][latinName]["amount"] = statisticsALL["perDay"][day][latinName]["amount"] + 1
                    else:
                        statisticsALL["perDay"][day][latinName] = {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}    
                else:
                    statisticsALL["perDay"][day] = {latinName : {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}}
                    statisticsALL["perDay"][day]["sum"] = 1

                station_day_entry = statistics["perDay"][day][latinName]
                station_day_entry["movements"] = append_recent(
                    station_day_entry.get("movements"),
                    build_movement_reference(movement, station_id, include_score=True),
                    MAX_MOVEMENT_REFERENCES
                )

                global_day_entry = statisticsALL["perDay"][day][latinName]
                global_day_entry["movements"] = append_recent_unique_station(
                    global_day_entry.get("movements"),
                    build_movement_reference(movement, station_id, station.get("name"), include_score=True),
                    MAX_MOVEMENT_REFERENCES
                )

                if latinName in statistics["all"]:
                    statistics["all"][latinName]["amount"] = statistics["all"][latinName]["amount"] +1
                else:
                    statistics["all"][latinName] = {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}

                if latinName in statisticsALL["all"]:
                    statisticsALL["all"][latinName]["amount"] = statisticsALL["all"][latinName]["amount"] +1
                else:
                    statisticsALL["all"][latinName] = {"latinName": latinName, "germanName" : germanName, "amount": 1, "movements":[]}

                station_species_entry = statistics["all"][latinName]
                station_species_entry["movements"] = append_recent(
                    station_species_entry.get("movements"),
                    build_movement_reference(movement, station_id, include_score=True),
                    MAX_MOVEMENT_REFERENCES
                )

                global_species_entry = statisticsALL["all"][latinName]
                global_species_entry["movements"] = append_recent_unique_station(
                    global_species_entry.get("movements"),
                    build_movement_reference(movement, station_id, station.get("name"), include_score=True),
                    MAX_MOVEMENT_REFERENCES
                )

                # Time-bucketed species rankings (today / this week / this month).
                for movement_bucket in env_extreme_buckets(movement["start_date"], compute_now):
                    if movement_bucket == "all":
                        continue
                    add_species_to_bucket(
                        statistics["allByRange"][movement_bucket], latinName, germanName,
                        build_movement_reference(movement, station_id, include_score=True)
                    )
                    add_species_to_bucket(
                        statisticsALL["allByRange"][movement_bucket], latinName, germanName,
                        build_movement_reference(movement, station_id, station.get("name"), include_score=True),
                        unique_station=True
                    )

                if latinName in BIRDS_OF_INTEREST and detection_score > 0.8:
                    station_special_entry = statistics["specialBirds"].setdefault(
                        latinName,
                        {"latinName": latinName, "germanName": germanName, "movements": []}
                    )
                    station_special_entry["movements"] = append_recent(
                        station_special_entry.get("movements"),
                        build_movement_reference(movement, station_id, include_score=True),
                        MAX_SPECIAL_BIRD_REFERENCES
                    )

                    global_special_entry = statisticsALL["specialBirds"].setdefault(
                        latinName,
                        {"latinName": latinName, "germanName": germanName, "movements": []}
                    )
                    global_special_entry["movements"] = append_recent_unique_station(
                        global_special_entry.get("movements"),
                        build_movement_reference(movement, station_id, station.get("name"), include_score=True),
                        MAX_SPECIAL_BIRD_REFERENCES
                    )

        statistics["numberOfMovements"] = movement_count
        statisticsALL["numberOfMovements"] = statisticsALL["numberOfMovements"] + movement_count

        environment_cursor = db["environments_" + station_id].find(
            {},
            {'_id': False, 'measurements': True}
        ).sort("month", -1)

        for month_doc in environment_cursor:
            for env in month_doc.get("measurements", []):
                temperature = None
                humidity = None
                measurement_date = env.get("date", "")

                try:
                    temperature = float(env.get("temperature", 0))
                except Exception:
                    temperature = None

                try:
                    humidity = float(env.get("humidity", 0))
                except Exception:
                    humidity = None

                if temperature is not None and -20 < temperature < 60:
                    statistics["sumTemperature"] = statistics["sumTemperature"] + temperature
                    statisticsALL["sumTemperature"] = statisticsALL["sumTemperature"] + temperature

                if humidity is not None and -1 < humidity < 101:
                    statistics["sumEnvironment"] = statistics["sumEnvironment"] + 1
                    statistics["sumHumidity"] = statistics["sumHumidity"] + humidity
                    statisticsALL["sumEnvironment"] = statisticsALL["sumEnvironment"] + 1
                    statisticsALL["sumHumidity"] = statisticsALL["sumHumidity"] + humidity

                if temperature is not None and -20 < temperature < 60:
                    station_temp_entry = {"temperature": temperature, "date": measurement_date}
                    statistics["maxTemp"] = insertMax(statistics["maxTemp"], station_temp_entry.copy(), "temperature")
                    statistics["minTemp"] = insertMin(statistics["minTemp"], station_temp_entry.copy(), "temperature")
                    update_env_extremes(statistics["envExtremes"], station_temp_entry, "temperature", compute_now)

                    global_temp_entry = station_temp_entry.copy()
                    global_temp_entry["station_id"] = station_id
                    global_temp_entry["station_name"] = station["name"]
                    statisticsALL["maxTemp"] = insertMax(statisticsALL["maxTemp"], global_temp_entry.copy(), "temperature")
                    statisticsALL["minTemp"] = insertMin(statisticsALL["minTemp"], global_temp_entry.copy(), "temperature")
                    update_env_extremes(statisticsALL["envExtremes"], global_temp_entry, "temperature", compute_now)
                elif temperature is not None and -30 < temperature < 60:
                    station_temp_entry = {"temperature": temperature, "date": measurement_date}
                    statistics["minTemp"] = insertMin(statistics["minTemp"], station_temp_entry.copy(), "temperature")
                    global_temp_entry = station_temp_entry.copy()
                    global_temp_entry["station_id"] = station_id
                    global_temp_entry["station_name"] = station["name"]
                    statisticsALL["minTemp"] = insertMin(statisticsALL["minTemp"], global_temp_entry.copy(), "temperature")

                if humidity is not None and -0.1 < humidity < 100.1:
                    station_hum_entry = {"humidity": humidity, "date": measurement_date}
                    statistics["maxHum"] = insertMax(statistics["maxHum"], station_hum_entry.copy(), "humidity")
                    statistics["minHum"] = insertMin(statistics["minHum"], station_hum_entry.copy(), "humidity")
                    update_env_extremes(statistics["envExtremes"], station_hum_entry, "humidity", compute_now)

                    global_hum_entry = station_hum_entry.copy()
                    global_hum_entry["station_id"] = station_id
                    global_hum_entry["station_name"] = station["name"]
                    statisticsALL["maxHum"] = insertMax(statisticsALL["maxHum"], global_hum_entry.copy(), "humidity")
                    statisticsALL["minHum"] = insertMin(statisticsALL["minHum"], global_hum_entry.copy(), "humidity")
                    update_env_extremes(statisticsALL["envExtremes"], global_hum_entry, "humidity", compute_now)

        for day in statistics["perDay"]:
                if statistics["maxDay"][0]["sum"] < statistics["perDay"][day]["sum"]:
                    objectToInsert = dict()
                    objectToInsert = statistics["perDay"][day]
                    objectToInsert["day"] = day
                    statistics["maxDay"] = insertMax(statistics["maxDay"], objectToInsert, "sum")

        for item in statistics["maxDay"]:
            maxSpeciesOnDay = [{"amount" :0},{"amount" :0},{"amount" :0},{"amount" :0},{"amount" :0}]
            for species in item:
                if species != "sum" and species != "day" and maxSpeciesOnDay[0]["amount"]< item[species]["amount"]:
                    objectToInsert = dict()
                    objectToInsert = item[species]
                    maxSpeciesOnDay = insertMax(maxSpeciesOnDay, objectToInsert, "amount")
            maxSpeciesOnDayfiltered = list(filter(lambda i: i['amount'] != 0, maxSpeciesOnDay))
                    
            if len(maxSpeciesOnDayfiltered) > 0:
                item["mostBirds"] = maxSpeciesOnDayfiltered

        for species in statistics["all"]:
                if species != "sum" and statistics["maxSpecies"][0]["amount"] < statistics["all"][species]["amount"]:
                    objectToInsert = dict()
                    objectToInsert = statistics["all"][species]
                    statistics["maxSpecies"] = insertMax(statistics["maxSpecies"], objectToInsert, "amount")
        statistics["maxSpecies"] = list(filter(lambda i: i['amount'] != 0, statistics["maxSpecies"]))

        for species in statistics["validatedBirds"]:
                if statistics["maxValidatedBirds"][0]["sum"] < statistics["validatedBirds"][species]["sum"]:
                    objectToInsert = dict()
                    objectToInsert = statistics["validatedBirds"][species]
                    objectToInsert["latinName"] = species
                    germanName = ""
                    germanName = birdJSON.get(species, "")
                    objectToInsert["germanName"] = germanName
                    statistics["maxValidatedBirds"] = insertMax(statistics["maxValidatedBirds"], objectToInsert, "sum")
        statistics["maxValidatedBirds"] = list(filter(lambda i: i['sum'] != 0, statistics["maxValidatedBirds"]))

        specialBirds=[]
        for key in statistics['specialBirds']:
            specialBirds.append(statistics['specialBirds'][key])

        statistics['specialBirds'] = specialBirds


        if statistics["sumEnvironment"] > 0:
            statistics["averageTemp"] = statistics["sumTemperature"] / statistics["sumEnvironment"]
            statistics["averageHum"] = statistics["sumHumidity"] / statistics["sumEnvironment"]

        statistics["maxSpeciesByRange"] = finalize_species_by_range(statistics["allByRange"])
        del statistics["allByRange"]

        #Remove perDay and validated Birds statistic to keep object small and they are not necessary for the current view
        statistics["perDay"] = len(statistics["perDay"])
        statistics["lastFullUpdate"] = datetime.utcnow()

        result = db["statistics"].replace_one({"station_id": station_id},statistics, True)


    for day in statisticsALL["perDay"]:
            if statisticsALL["maxDay"][0]["sum"] < statisticsALL["perDay"][day]["sum"]:
                objectToInsert = dict()
                objectToInsert = statisticsALL["perDay"][day]
                objectToInsert["day"] = day
                statisticsALL["maxDay"] = insertMax(statisticsALL["maxDay"], objectToInsert, "sum")

    for item in statisticsALL["maxDay"]:
        maxSpeciesOnDay = [{"amount" :0},{"amount" :0},{"amount" :0},{"amount" :0},{"amount" :0}]
        for species in item:
            if species != "sum" and species != "day" and maxSpeciesOnDay[0]["amount"]< item[species]["amount"]:
                objectToInsert = dict()
                objectToInsert = item[species]
                maxSpeciesOnDay = insertMax(maxSpeciesOnDay, objectToInsert, "amount")
        maxSpeciesOnDayfiltered = list(filter(lambda i: i['amount'] != 0, maxSpeciesOnDay))
                
        if len(maxSpeciesOnDayfiltered) > 0:
            item["mostBirds"] = maxSpeciesOnDayfiltered

    for species in statisticsALL["all"]:
            if species != "sum" and statisticsALL["maxSpecies"][0]["amount"] < statisticsALL["all"][species]["amount"]:
                objectToInsert = dict()
                objectToInsert = statisticsALL["all"][species]
                statisticsALL["maxSpecies"] = insertMax(statisticsALL["maxSpecies"], objectToInsert, "amount")
    statisticsALL["maxSpecies"] = list(filter(lambda i: i['amount'] != 0, statisticsALL["maxSpecies"]))

    for species in statisticsALL["validatedBirds"]:
            if statisticsALL["maxValidatedBirds"][0]["sum"] < statisticsALL["validatedBirds"][species]["sum"]:
                objectToInsert = dict()
                objectToInsert = statisticsALL["validatedBirds"][species]
                objectToInsert["latinName"] = species
                germanName = ""
                germanName = birdJSON.get(species, "")
                objectToInsert["germanName"] = germanName
                statisticsALL["maxValidatedBirds"] = insertMax(statisticsALL["maxValidatedBirds"], objectToInsert, "sum")
    
    statisticsALL["maxValidatedBirds"] = list(filter(lambda i: i['sum'] != 0, statisticsALL["maxValidatedBirds"]))

    specialBirds = []
    for key in statisticsALL['specialBirds']:
            specialBirds.append(statisticsALL['specialBirds'][key])
            
    
    statisticsALL['specialBirds'] = specialBirds
    #Remove perDay and validated Birds statisitc to keep object small and they are not necessary for the current view
    statisticsALL['perDay'] = len(statisticsALL["perDay"])
    statisticsALL['validatedBirds'] = len(statisticsALL["validatedBirds"])


    if statisticsALL["sumEnvironment"] > 0:
        statisticsALL["averageTemp"] = statisticsALL["sumTemperature"] / statisticsALL["sumEnvironment"]
        statisticsALL["averageHum"] = statisticsALL["sumHumidity"] / statisticsALL["sumEnvironment"]
    
    # --- Active station counts ---
    now_for_active = datetime.now()
    active_thresholds = {
        "month": now_for_active - timedelta(days=30),
        "3months": now_for_active - timedelta(days=90),
    }
    activeStations_month = 0
    activeStations_3months = 0
    for _station in stationsList:
        _last_dates = []
        _lm = _station.get("lastMovement")
        if _lm and _lm.get("start_date"):
            try:
                _last_dates.append(datetime.fromisoformat(str(_lm["start_date"]).split(".")[0].replace("T", " ")))
            except Exception:
                pass
        _le = _station.get("lastEnvironment")
        if _le and _le.get("date"):
            try:
                _last_dates.append(datetime.fromisoformat(str(_le["date"]).split(".")[0].replace("T", " ")))
            except Exception:
                pass
        _lf = _station.get("lastFeedStatus")
        if _lf and _lf.get("date"):
            try:
                _last_dates.append(datetime.fromisoformat(str(_lf["date"]).split(".")[0].replace("T", " ")))
            except Exception:
                pass
        if not _last_dates:
            continue
        _last_activity = max(_last_dates)
        if _last_activity >= active_thresholds["month"]:
            activeStations_month += 1
        if _last_activity >= active_thresholds["3months"]:
            activeStations_3months += 1
    statisticsALL["activeStations_month"] = activeStations_month
    statisticsALL["activeStations_3months"] = activeStations_3months
    statisticsALL["activeStations_total"] = len(stationsList)
    # --- End active station counts ---

    statisticsALL["maxSpeciesByRange"] = finalize_species_by_range(statisticsALL["allByRange"])
    del statisticsALL["allByRange"]

    statisticsALL["createdAt"] = datetime.utcnow()
    statisticsALL["lastFullUpdate"] = datetime.utcnow()
    db["statistics"].replace_one({"station_id": "all"}, statisticsALL, True)
    # Rebuild pre-warmed range caches in the same statistics job
    for _pw_sid, _pw_from, _pw_to in PREWARM_RANGES:
        computeStatisticsRange(_pw_sid, _pw_from, _pw_to, is_nightly=True)
    # Re-schedule the next nightly run
    seed_nightly_statistics()

def remux_h264_to_mp4(src_path, dst_path):
    """Wrap a raw H.264 stream in an MP4 container without re-encoding.

    Replaces `MP4Box -add` (gpac is no longer packaged in Debian). Like MP4Box,
    ffmpeg falls back to 25 fps when the stream carries no timing info.
    """
    subprocess.check_output(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", src_path,
         "-c:v", "copy", "-movflags", "+faststart", dst_path],
        stderr=subprocess.STDOUT)

@enqueueable
#The function first checks if the file extension is ".h264" and converts the file to ".mp4" format (remux via ffmpeg) if so. 
# It then reads the video using OpenCV, extracts frames from the video, and calls a classify function to classify the image and detect any birds present in it. 
# It then processes the detected birds to create a list of dictionaries, where each dictionary contains the details of each bird. It then updates the database with the movement and counts the number of each bird seen for a given day. 
# It also sends an email to the provided email addresses with the details of the detected birds.  
def videoAnalysis(filename, movement_id, station_id, movement, frames=None):
    if  os.path.splitext(filename)[1] != ".mp4":
        if os.path.splitext(filename)[1] == ".avi":
           command = "ffmpeg -i {} -an -c:v libx264 -pix_fmt yuv420p {}.mp4".format("./uploads/disk/videos/" + filename, "./uploads/disk/videos/" + os.path.splitext(filename)[0])
        else:
           command = None

        src_path = "./uploads/disk/videos/" + filename
        dst_path = "./uploads/disk/videos/" + os.path.splitext(filename)[0] + ".mp4"
        command2 = "rm ./uploads/disk/videos/" + filename
        try:
            if command:
                output = subprocess.check_output(command, stderr=subprocess.STDOUT, shell=True)
            else:
                remux_h264_to_mp4(src_path, dst_path)
            output2 = subprocess.check_output(command2, stderr=subprocess.STDOUT, shell=True)
            filename = os.path.splitext(filename)[0] +".mp4"
        except subprocess.CalledProcessError as e:
            print('FAIL:\ncmd:{}\noutput:{}'.format(e.cmd, e.output))

    cap = cv2.VideoCapture('uploads/disk/videos/' + filename)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    station_doc = stations.find_one({"station_id":station_id})
    station = station_doc or {}
    station_exists = station_doc is not None
    if not station_exists:
        print(f"videoAnalysis: station {station_id} not found")
    #print(total_frames)
    result=[]
    frames_for_moderation = []
    if frames:
        frame_numbers = sorted({fno for fno in frames if 0 <= fno < total_frames})
    else:
        target_frames = 30
        if total_frames <= target_frames:
            frame_numbers = range(total_frames)
        else:
            frame_numbers = sorted({round(i * (total_frames - 1) / (target_frames - 1)) for i in range(target_frames)})
    for fno in frame_numbers:
        cap.set(cv2.CAP_PROP_POS_FRAMES, fno)
        _, image = cap.read()
        result.append(classify(image))
        frames_for_moderation.append(image)
        # read next frame
    output = {}
    for i in range(len(result)): 
        for key in result[i]:
            if key in output:
                if result[i][key] > output[key]:
                    output[key]=result[i][key]
            elif key!= "None":
                threshold = station.get("advancedSettings", {}).get("detectionThreshold", 0.3)
                if result[i][key] > threshold:
                    output[key]=result[i][key]
    #print(output)
    output2 = {k: v for k, v in output.items()}
    marklist = sorted(output2.items(), key=lambda x:x[1], reverse=True)
    output3 = dict(marklist)
    birds = []
    for key, value in output3.items():
        germanName = ""
        germanName = birdJSON.get(key, "")
        birds.append({"latinName":key, "germanName": germanName, "score" : value})
    #print(birds)

    try:
        moderation_scores = nsfw_scores(frames_for_moderation)
    except Exception as e:
        print(f"NSFW moderation failed: {e}", flush=True)
        moderation_scores = []
    max_nsfw_score = max(moderation_scores) if moderation_scores else 0.0
    is_flagged = max_nsfw_score >= NSFW_REVIEW_THRESHOLD

    newMovement= dict()

    newMovement["detections"] = birds
    newMovement["video"] = str(host)+ "/api/uploads/videos/" + filename
    newMovement["moderation"] = {
        "status": "pending_review" if is_flagged else "clear",
        "nsfwScore": max_nsfw_score,
        "flaggedAt": datetime.utcnow() if is_flagged else None,
        "reviewedAt": None,
        "reviewedBy": None,
        "reportedBy": None,
    }

    count = station.get("count", {})
    newCount = dict(count)


    if len(birds) > 0:
        today = movement["start_date"].split()[0]
        yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        #print(today)
        latinName=birds[0]['latinName']
        germanName=birds[0]["germanName"]
        
        if today in count:
            newCount[today] = count[today]
        if yesterday in count:
            newCount[yesterday] = count[yesterday]

        if today in newCount:
            existName = False
            newCount[today]["sum"] = newCount[today]["sum"] + 1
            for i, det in enumerate(newCount[today]["birds"]):
                if det["latinName"] == latinName:
                    existName = True
                    newCount[today]["birds"][i]["amount"] = newCount[today]["birds"][i]["amount"] + 1
            if existName == False:
                newCount[today]["birds"].append({"latinName": latinName, "germanName" : germanName, "amount": 1})
        else:
            newCount[today] = {"sum": 1, "birds": [{"latinName": latinName, "germanName" : germanName, "amount": 1}]}
        try:
            if station.get("mail", {}).get("notifcation"):
                    print(send_email)
                    #send_email(station["mail"]["adresses"][0], filename, str(host)+ "/api/uploads/videos/" + filename, birds, pwd, str(host) +"/view/station/" +station_id )
        except Exception:
                logger.exception("notification mail failed")

    if is_flagged and ADMIN_EMAILS:
        try:
            review_url = f"{host}/view/admin/moderation"
            send_moderation_alert_email(
                list(ADMIN_EMAILS), station_id, movement_id, max_nsfw_score,
                newMovement["video"], review_url, pwd
            )
        except Exception as e:
            print(f"moderation alert email failed: {e}", flush=True)

    db["movements_"+station_id].update_one({"mov_id": movement_id}, {'$set': newMovement})
    completeMovement = db["movements_"+station_id].find_one({"mov_id": movement_id}, {'_id' : False})
    if station_exists:
        stations.update_one({"station_id":station_id}, {'$set': {"count":newCount, "lastMovement" : completeMovement}})
    else:
        print(f"videoAnalysis: skipping station update for {station_id} (not found)")

    has_detection = len(birds) > 0 and birds[0].get("latinName") != "None"
    apply_daytime_movement_statistics(station_id, movement_id, movement.get("start_date"), has_detection)

    return birds

def create_video(files, output_video_path):
    
    result_array = []
    with open("uploads/disk/images/input.txt", "w") as file:
        for index, filename in enumerate(files, start=1):
            file.write(f"file '{filename}'\n")
    #image_array = cv2.imread('uploads/disk/images/' + files[0])
    #height, width, layers = image_array.shape

    #fourcc = cv2.VideoWriter_fourcc(*"H264")  # Use MP4V codec for mp4 format
    #video = cv2.VideoWriter(output_video_path, fourcc, 1, (width, height))

    #for file in files:
    #    print(file, flush=True)
    #    image = cv2.imread('uploads/disk/images/' + file)
    #    for _ in range(5):  # 3 seconds at 30 frames per second
    #        video.write(image)
    #cv2.destroyAllWindows()
    #video.release()
    # FFmpeg command to create video from image filenames
    ffmpeg_command = [
        "ffmpeg",
        "-f", "concat",
        "-i", "uploads/disk/images/input.txt",
        "-r", "0.33",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        output_video_path
    ]

    # Run FFmpeg command
    subprocess.run(ffmpeg_command)



@enqueueable
#The function first checks if the file extension is ".h264" and converts the file to ".mp4" format (remux via ffmpeg) if so. 
# It then reads the video using OpenCV, extracts frames from the video, and calls a classify function to classify the image and detect any birds present in it. 
# It then processes the detected birds to create a list of dictionaries, where each dictionary contains the details of each bird. It then updates the database with the movement and counts the number of each bird seen for a given day. 
# It also sends an email to the provided email addresses with the details of the detected birds.  
def videoAnalysisImage(filenames, movement_id, station_id, movement):
    station = stations.find_one({"station_id":station_id})
    #print(total_frames)
    result=[]
    frames_for_moderation = []
    for files in filenames:
        image_array = cv2.imread('uploads/disk/images/' + files)
        result.append(classify(image_array))
        frames_for_moderation.append(image_array)
        # read next frame
    output = {}
    for i in range(len(result)): 
        for key in result[i]:
            if key in output:
                if result[i][key] > output[key]:
                    output[key]=result[i][key]
            elif key!= "None":
                threshold = 0.3
                threshold = (station.get("advancedSettings") or {}).get("detectionThreshold", 0.3)
                if result[i][key] > threshold:
                    output[key]=result[i][key]
    #print(output)
    output2 = {k: v for k, v in output.items()}
    marklist = sorted(output2.items(), key=lambda x:x[1], reverse=True)
    output3 = dict(marklist)
    birds = []
    for key, value in output3.items():
        germanName = ""
        germanName = birdJSON.get(key, "")
        birds.append({"latinName":key, "germanName": germanName, "score" : value})
    #print(birds)

    try:
        moderation_scores = nsfw_scores(frames_for_moderation)
    except Exception as e:
        print(f"NSFW moderation failed: {e}", flush=True)
        moderation_scores = []
    max_nsfw_score = max(moderation_scores) if moderation_scores else 0.0
    is_flagged = max_nsfw_score >= NSFW_REVIEW_THRESHOLD

    newMovement= dict()

    newMovement["detections"] = birds
    newMovement["moderation"] = {
        "status": "pending_review" if is_flagged else "clear",
        "nsfwScore": max_nsfw_score,
        "flaggedAt": datetime.utcnow() if is_flagged else None,
        "reviewedAt": None,
        "reviewedBy": None,
        "reportedBy": None,
    }


    videofile= "uploads/disk/videos/" + station_id + movement_id + ".mp4"
    create_video(filenames, videofile)

    newMovement["video"] = str(host)+ "/api/"+ "uploads/videos/" + station_id + movement_id + ".mp4"


    station = stations.find_one({"station_id":station_id})
    count = {}
    if "count" in station: 
        count = station["count"]


    if len(birds) > 0:
        today = movement["start_date"].split()[0]
        #print(today)
        latinName=birds[0]['latinName']
        germanName=birds[0]["germanName"]
            
        if today in count:
            existName = False
            count[today]["sum"] = count[today]["sum"] + 1
            for i, det in enumerate(count[today]["birds"]):
                if det["latinName"] == latinName:
                    existName = True
                    count[today]["birds"][i]["amount"] = count[today]["birds"][i]["amount"] + 1
            if existName == False:
                count[today]["birds"].append({"latinName": latinName, "germanName" : germanName, "amount": 1})
        else:
            count[today] = {"sum": 1, "birds": [{"latinName": latinName, "germanName" : germanName, "amount": 1}]}
        try:
            if station["mail"]["notifcation"]:
                    print(send_email)
                    #send_email(station["mail"]["adresses"][0], videofile, str(host)+ "/api/uploads/videos/" + videofile, birds, pwd, str(host) +"/view/station/" +station_id )
        except Exception:
                logger.exception("notification mail failed")

    if is_flagged and ADMIN_EMAILS:
        try:
            review_url = f"{host}/view/admin/moderation"
            send_moderation_alert_email(
                list(ADMIN_EMAILS), station_id, movement_id, max_nsfw_score,
                newMovement["video"], review_url, pwd
            )
        except Exception as e:
            print(f"moderation alert email failed: {e}", flush=True)

    db["movements_"+station_id].update_one({"mov_id": movement_id}, {'$set': newMovement})
    completeMovement = db["movements_"+station_id].find_one({"mov_id": movement_id}, {'_id' : False})
    stations.update_one({"station_id":station_id}, {'$set': {"count":count, "lastMovement" : completeMovement}})

    has_detection = len(birds) > 0 and birds[0].get("latinName") != "None"
    apply_daytime_movement_statistics(station_id, movement_id, movement.get("start_date"), has_detection)

    return birds


@enqueueable
def saveEnvironment(body, env_id, station_id):
    #The purpose of the function is to save environment data for a particular station. The function takes in three arguments: body, env_id, and station_id.
    #The body argument is a dictionary containing environment data that needs to be saved. The env_id argument is a unique identifier for the environment data. The station_id argument is the unique identifier for the station where the environment data is being saved.
    
    environmentClass = dict()
    for name,value in body.items():
        environmentClass[name]= value
    
    environmentClass["env_id"] = env_id
    month = environmentClass["date"][:7]

    collection = db["environments_" + station_id]
    existing = collection.find_one({"month": month}, {"_id": 1})

    if not existing:
        environmentMonth = {
            "station_id": station_id,
            "month": month,
            "list_id": str(uuid.uuid4()),
            "measurements": [environmentClass]
        }
        collection.insert_one(environmentMonth)
    else:
        collection.update_one(
            {"_id": existing["_id"]},
            {
                "$push": {
                    "measurements": {
                        "$each": [environmentClass],
                        "$position": 0
                    }
                }
            }
        )
    db["stations"].update_one({"station_id":station_id}, {'$set': {"lastEnvironment":environmentClass}})
    # Send Temperature and Humidity to openSenseMap if sensebox id is defined for the station
    # print(station.sensebox_id, flush=True)
    station = stations.find_one({"station_id":station_id})
    try:
        if station.sensebox_id not in ['', None]:
            headersSendSensorValue = {'content-type': 'application/json'}
            sensemapURL = 'https://api.opensensemap.org/boxes/' + station.sensebox_id
            sensors = requests.get(sensemapURL).json()['sensors'] # get sensors of the sensebox
            urlSensorValueSensebox = sensemapURL + '/data'
            dataValue = []
            if 'temperature' in body:
                if body['temperature'] != -50.0:
                    id = [m for m in sensors if m['title'] in ['Temperature']][0]['_id']
                    dataValue.append({'sensor': id, 'value': body['temperature']})
            if 'humidity' in body:
                if body['humidity'] != 1.0:
                    id = [m for m in sensors if m['title'] in ['Humidity']][0]['_id']
                    dataValue.append({'sensor': id, 'value': body['humidity']})
            requestSensorValueSensebox = requests.post(urlSensorValueSensebox, json=dataValue, headers=headersSendSensorValue)
    except KeyError:
        print('Station has no sensebox_id')
    except Exception:
        logger.exception("Failed to forward environment data to openSenseMap")

    enqueue_matching_range_cache_refreshes(station_id, environmentClass.get("date"))

    return(env_id)

@enqueueable
def saveFeed(body, feed_id, station_id):
    feedClass = dict()
    for name,value in body.items():
        feedClass[name]= value

    feedClass["feed_id"] = feed_id
    month = feedClass["date"][:7]

    collection = db["feed_" + station_id]
    existing = collection.find_one({"month": month}, {"_id": 1})

    if not existing:
        feedMonth = {
            "station_id": station_id,
            "month": month,
            "list_id": str(uuid.uuid4()),
            "measurements": [feedClass]
        }
        collection.insert_one(feedMonth)
    else:
        collection.update_one(
            {"_id": existing["_id"]},
            {
                "$push": {
                    "measurements": {
                        "$each": [feedClass],
                        "$position": 0
                    }
                }
            }
        )
    db["stations"].update_one({"station_id":station_id}, {'$set': {"lastFeedStatus":feedClass}})
    enqueue_matching_range_cache_refreshes(station_id, feedClass.get("date"))
    return(feed_id)


@enqueueable
def saveValidation(validation, movement_id, station_id):
    movement = db["movements_" + station_id].find_one({"mov_id": movement_id}, {'_id': False})
    if not movement:
        print(f"validation skipped; movement {movement_id} for station {station_id} missing", flush=True)
        return None

    validation_payload = normalize_validation_species(dict(validation))
    latinName = validation_payload.get("latinName")
    if not latinName:
        print(f"validation skipped; latinName missing for movement {movement_id}", flush=True)
        return None

    validation_payload.setdefault("timestamp", str(datetime.now()))

    existing_validation = movement.get("validation") or {}
    validations = list(existing_validation.get("validations", []))
    summary = dict(existing_validation.get("summary", {}))

    validations.append(validation_payload)
    summary_entry = summary.get(latinName)
    if summary_entry:
        summary_entry["amount"] = summary_entry.get("amount", 0) + 1
    else:
        summary[latinName] = {"latinName": latinName, "amount": 1}

    newValidation = {"validations": validations, "summary": summary}
    db["movements_" + station_id].update_one({"mov_id": movement_id}, {'$set': {"validation": newValidation}})

    if existing_validation:
        return newValidation

    statistics = db["statistics"].find_one({"station_id": station_id}, {'_id': False})
    if not statistics:
        print(f"statistics missing for station {station_id}; validation stored without aggregates", flush=True)
        return newValidation

    validatedBirds = dict(statistics.get("validatedBirds") or {})
    species_entry = validatedBirds.get(latinName)
    movement_meta = {
        "mov_id": movement.get("mov_id"),
        "station_id": station_id,
        "video": movement.get("video"),
        "start_date": movement.get("start_date")
    }

    if species_entry:
        species_entry["sum"] = species_entry.get("sum", 0) + 1
        movements_log = species_entry.setdefault("movements", [])
        if len(movements_log) < 20:
            movements_log.append(movement_meta)
    else:
        validatedBirds[latinName] = {"sum": 1, "movements": [movement_meta]}

    number_validated = statistics.get("numberOfValidatedBirds", 0) + 1

    top_species = []
    for species, data in validatedBirds.items():
        entry_sum = data.get("sum", 0)
        if entry_sum <= 0:
            continue
        top_species.append({
            "latinName": species,
            "germanName": birdJSON.get(species, ""),
            "sum": entry_sum
        })
    top_species.sort(key=lambda item: item["sum"], reverse=True)
    top_species = top_species[:5]

    update_doc = {
        "numberOfValidatedBirds": number_validated,
        "validatedBirds": validatedBirds,
        "maxValidatedBirds": top_species
    }

    db["statistics"].update_one({"station_id": station_id}, {'$set': update_doc})

    apply_daytime_statistics_delta(station_id, validated_delta=1)
    enqueue_matching_range_cache_refreshes(station_id, movement.get("start_date"))

    return newValidation




@app.route('/api/image', methods=['POST'])
def image():
    if request.method=="POST":
        data = request.files['image']
        #print (data)
        filename = imagesSet.save(data)
        result = classify('uploads/disk/images/' + filename)

        return jsonify(
            result=result
    )

@app.route('/api/video', methods=['Get', 'POST'])
def video():
    if request.method=="POST":
        data = request.files['video']
        #print (data, flush=True)
        filename = videos.save(data)
        try:
            if os.path.splitext(filename)[1].lower() != ".mp4":
                remux_h264_to_mp4("./uploads/disk/videos/" + filename,
                                  "./uploads/disk/videos/" + os.path.splitext(filename)[0] + ".mp4")
        except subprocess.CalledProcessError as e:
             print('FAIL:\ncmd:{}\noutput:{}'.format(e.cmd, e.output))
        cap = cv2.VideoCapture('uploads/disk/videos/' + os.path.splitext(filename)[0] +".mp4")
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        #print(total_frames)
        result=[]
        images = 0
        for fno in range(0, total_frames, 20):
            cap.set(cv2.CAP_PROP_POS_FRAMES, fno)
            _, image = cap.read()
            images +=1
            result.append(classify(image))
	        # read next frame
        output = {}
        for i in range(len(result)): 
            for key in result[i]:
                if key in output:
                    output[key]+=result[i][key]
                else:
                    output[key]=result[i][key]
        #print(output)
        output2 = {k: v / images for k, v in output.items()}
        marklist = sorted(output2.items(), key=lambda x:x[1], reverse=True)
        birds = dict(marklist)
        #print(birds)
                
        return jsonify(
            result= birds
        )
    return render_template('./index.html')

@app.route('/api/audio', methods=['POST'])
def audio():
    if request.method=="POST":
        # this line goes to the console/terminal in flask dev server
        data = request.files['audio']
        #print (data)
        # this line prints out the form to the browser
        #return jsonify(data)
        filename = audios.save(data)
        return filename
    return render_template('./index.html')


@app.route('/api/station', methods=['GET', 'POST'])
def add_station():
    if request.method=="POST":
        body = request.get_json()
        id = str(uuid.uuid4())

        type = body['type'] # One of observer, test or exhibit
        if type not in ["observer", "test", "exhibit"]:
            return "type must be one of observer, test or exhibit", 400
        advancedSettings = dict()
        if type in ["exhibit", "test"] and "advancedSettings" not in body:
                return "exhibit or test station must have advancedSettings property", 400
        if "advancedSettings" in body:
            advancedSettings = body['advancedSettings']
            if type == "exhibit" and "numberVisualExamples" not in advancedSettings:
                return "exhibit station must have property numberVisualExamples in advancedSettings property", 400

        sationSoftware = 'birdiary'
        software_value = body.get('software')
        if software_value:
            normalized_software = software_value.lower()
            if normalized_software not in ALLOWED_STATION_SOFTWARE:
                return "software must be one of birdiary or duisbird", 400
            sationSoftware = normalized_software
        location = dict()
        location['lat'] = body['location']['lat']
        location['lng']= body['location']['lng']
        current_user = get_authenticated_user()
        owner_id = None
        owner_email = None
        if current_user:
            owner_id = str(current_user["_id"])
            owner_email = (current_user.get("email") or "").strip()
            if not is_valid_email_address(owner_email):
                return "authenticated user must have a valid email address", 400

        mail_payload = body.get('mail')
        if not mail_payload and not owner_email:
            return "mail payload with at least one address is required", 400

        normalized_addresses = []
        mail_notifications = True
        if mail_payload:
            raw_addresses = mail_payload.get('adresses', [])
            if not isinstance(raw_addresses, list):
                return "mail.adresses must be a list", 400
            for addr in raw_addresses:
                if isinstance(addr, str):
                    trimmed = addr.strip()
                    if trimmed:
                        if not is_valid_email_address(trimmed):
                            return f"invalid mail address: {trimmed}", 400
                        normalized_addresses.append(trimmed)
            mail_notifications = bool(mail_payload.get("notifications", True))

        mail = dict()
        mail["notifications"] = mail_notifications
        if owner_email:
            mail["adresses"] = [owner_email]
        else:
            if not normalized_addresses:
                return "at least one mail address is required", 400
            mail["adresses"] = normalized_addresses
        createSensebox = False # body['createSensebox']
        sensebox_id = ''
        name = body["name"]
        key = secrets.token_hex(16)
        if createSensebox:
            # login to opensensemap account to get token
            loginUrl = 'https://api.opensensemap.org/users/sign-in'
            credentials = {'email': sensemapUser, 'password': sensemapPwd}
            login = requests.post(url=loginUrl, json=credentials)
            response = login.json()
            print(response, flush=True)

            # create sensebox with sensors for temperature and humidity
            # TODO: make modular, i.e. allow to choose which sensors are added to box
            if login.status_code == 200:
                header = {'content-type': 'application/json', 'Authorization': 'Bearer ' + response['token']}
                urlOpensensemap = 'https://api.opensensemap.org/boxes/'
                sensors = [{'title': 'Temperature', 'unit': '°C', 'sensorType': 'DHT22'}, {'title': 'Humidity', 'unit': '%', 'sensorType': 'DHT22'}]
                data = {'name': name, 'exposure': 'outdoor', 'grouptag': 'Birdiary', 'location': [location.lng, location.lat], 'sensors': sensors} 
                sensemapRequest = requests.post(urlOpensensemap, json=data, headers=header)

                # if sensebox was created successfully add sensebox id
                if sensemapRequest.status_code == 201:
                    sensebox_id = sensemapRequest.json()['data']['_id']

        #print(mail)
        count = dict()
        description = (body.get('description') or '').strip()
        station_payload = {"station_id": id, "location":location, "name":body['name'], "mail":mail, "count": count, "sensebox_id":sensebox_id, "type": type, "advancedSettings": advancedSettings, "key":key, "stationSoftware": sationSoftware, "description": description, "logbook": []}
        if owner_id:
            station_payload["ownerId"] = owner_id
        # Add object to movie and save
        station = stations.insert_one(station_payload)
        movementsCollection = db["movements_"+ id]
        movementsCollection.create_index( [( "start_date", -1 )] )
        environmentCollection = db["environments_"+ id]
        environmentCollection.create_index( [( "month", -1 )] )
        feedCollection = db["feed_"+ id]
        feedCollection.create_index( [( "month", -1 )] )

        return {"id": id, "key": key}, 201
    station = list(stations.find(
        {"type": {"$ne": "test"}},
        {
            '_id': False,
            'mail': False,
            'count': False,
            'key': False,
            'logbook': False,
            'lastMovement._id': False,
            'lastEnvironment._id': False,
            'lastFeedStatus._id': False
        }
    ))
    return  jsonify(to_json_safe(station)), 200


@app.route('/api/station/<station_id>', methods=['GET', 'PUT', 'DELETE'])
def station(station_id: str):
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if station is None:
        return "not found", 404
    if request.method=="GET":
        movement_limit_raw = request.args.get('movements')
        movement_offset_raw = request.args.get('movementsOffset')
        if movement_offset_raw is None:
            movement_offset_raw = request.args.get('movements_offset', 0)
        movement_limit = 0
        movement_offset = 0
        try:
            if movement_limit_raw:
                movement_limit = max(int(movement_limit_raw), 0)
        except Exception:
            movement_limit = 0
        try:
            if movement_offset_raw:
                movement_offset = max(int(movement_offset_raw), 0)
        except Exception:
            movement_offset = 0
        apikey= request.args.get("apikey")
        station_statistics_doc = db["statistics"].find_one(
            {"station_id": station_id},
            {'_id': False, 'specialBirds': True, 'createdAt': True}
        )
        station_key = ensure_station_key(station)
        auth_user = get_authenticated_user()
        has_api_access = API_KEY == apikey or station_key == apikey
        is_owner = is_station_owner(station, auth_user)
        is_admin = is_admin_user(auth_user)
        response_station = dict(station)
        if not is_owner and not is_admin:
            response_station.pop("logbook", None)
        if not has_api_access and not is_owner and not is_admin:
            response_station.pop("mail", None)
            response_station.pop("key", None)
        movements_collection = db["movements_" + station_id]
        visibility_filter = {} if (has_api_access or is_owner or is_admin) else {"moderation.status": {"$nin": list(MODERATION_HIDDEN_STATUSES)}}
        movements_cursor = movements_collection.find(visibility_filter, {'_id' : False}).sort("start_date",-1)
        if movement_offset > 0:
            movements_cursor = movements_cursor.skip(movement_offset)
        if movement_limit > 0:
            movements_cursor = movements_cursor.limit(movement_limit)
        movements = list(movements_cursor)
        movements_meta = None
        if movement_limit > 0 or movement_offset > 0:
            total_movements = movements_collection.count_documents(visibility_filter)
            movements_meta = {
                "limit": movement_limit,
                "offset": movement_offset,
                "returned": len(movements),
                "total": total_movements,
                "hasMore": (movement_offset + len(movements)) < total_movements
            }
        if station["type"] == "exhibit":
            statistics = db["statistics"].find_one({"station_id": "all"}, {'_id' : False})
            start = 0
            if len(movements) == 0 and "lastMovement" in station:
               movements.append(station["lastMovement"])   
               start = 1     
            for i in range(start, station["advancedSettings"]["numberVisualExamples"]):
                bird = random.choice(statistics["specialBirds"])
                movement = random.choice(bird["movements"])
                movements.append(movement)       
        if movements_meta:
            response_station["movementsMeta"] = movements_meta
        response_station["measurements"] = dict()
        response_station["measurements"]["movements"] = movements
        if station_statistics_doc:
            response_station["statisticsSummary"] = {
                "specialBirds": station_statistics_doc.get("specialBirds") or [],
                "updatedAt": station_statistics_doc.get("createdAt")
            }
        envWanted = request.args.get('environment')
        if envWanted:
            environment= db["environments_"+station_id].find({}, {'_id' : False}).sort("month",-1)
            environment = list(environment)
            #print(environment, flush=True)
            environments = []
            for months in environment:
                environments= environments + months["measurements"]
            response_station["measurements"]["environment"] = environments
        return jsonify(response_station), 200
    if request.method=="PUT":
        apikey= request.args.get("apikey")
        body = request.get_json()
        station_key = ensure_station_key(station)
        user = get_authenticated_user()
        if API_KEY != apikey and station_key != apikey and not is_station_owner(station, user) and not is_admin_user(user):
            return "Not authorized", 401
        software_value = body.get("stationSoftware")
        if software_value:
            normalized_software = software_value.lower()
            if normalized_software not in ALLOWED_STATION_SOFTWARE:
                return "stationSoftware must be one of birdiary or duisbird", 400
            body["stationSoftware"] = normalized_software
        # logbook entries are managed exclusively via the dedicated /logbook endpoints,
        # so a generic station update can't silently wipe the owner's entry history.
        body.pop("logbook", None)
        if "description" in body:
            body["description"] = (body.get("description") or "").strip()
        result= stations.update_one({"station_id":station_id}, {'$set': body})
        return jsonify(result.modified_count), 200
    if request.method=="DELETE":
        apikey= request.args.get("apikey")
        station_key = ensure_station_key(station)
        user = get_authenticated_user()
        if API_KEY != apikey and station_key != apikey and not is_station_owner(station, user) and not is_admin_user(user):
            return "Not authorized", 401
        stations.delete_one({"station_id": station_id})
        # Always remove the station's underlying files and drop its collections so nothing stays servable.
        movements = list(db["movements_" + station_id].find({}))
        for movement in movements:
            q.enqueue(removeMovementFiles, movement)
        db["movements_" + station_id].drop()
        db["environments_" + station_id].drop()
        db["feed_" + station_id].drop()
        return jsonify(str(station_id)), 200


def _require_station_owner_or_admin(station_id):
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if station is None:
        abort(404, description="not found")
    user = get_authenticated_user()
    if not is_station_owner(station, user) and not is_admin_user(user):
        abort(401, description="Not authorized")
    return station, user


@app.route('/api/station/<station_id>/logbook', methods=['POST'])
def add_station_logbook_entry(station_id):
    station, user = _require_station_owner_or_admin(station_id)
    body = request.get_json() or {}
    text = (body.get('text') or '').strip()
    if not text:
        return "text is required", 400
    entry = {
        "id": str(uuid.uuid4()),
        "text": text,
        "createdAt": datetime.utcnow().isoformat() + "Z",
        "authorId": str(user["_id"]),
        "authorEmail": user.get("email")
    }
    stations.update_one({"station_id": station_id}, {'$push': {"logbook": entry}})
    return jsonify(entry), 201


@app.route('/api/station/<station_id>/logbook/<entry_id>', methods=['DELETE'])
def delete_station_logbook_entry(station_id, entry_id):
    _require_station_owner_or_admin(station_id)
    stations.update_one({"station_id": station_id}, {'$pull': {"logbook": {"id": entry_id}}})
    return jsonify(entry_id), 200


@app.route('/api/updateStations')
def updateStations():
    stationList = list(stations.find({}, {'_id' : False, "mail":False} ))
    print(len(stationList), flush=True)
    for station in stationList:
        newCount = dict()
        update =False
        for date in station["count"]:
            #print(date, flush=True)
            if("birds" not in station["count"][date]):
                update= True
                newCount[date] = dict()
                #print(date, flush=True) 
                newCount[date]["birds"] = station["count"][date]
                newCount[date]["sum"] = 0
                for detections in station["count"][date]:
                        newCount[date]["sum"] =  detections["amount"] + newCount[date]["sum"]  
        if update:
            db["stations"].update_one({"station_id":station["station_id"]}, {'$set': {"count":newCount}})
    return "ok", 200

@app.route('/api/environment/<station_id>', methods=['POST'])
def add_environment(station_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    content_type = request.headers.get('Content-Type')

    body = request.get_json()
    if 'date' not in body:
        return "environment has no date", 400
    
    env_id = str(uuid.uuid4())
    job = q.enqueue(saveEnvironment, body,env_id,station_id)

    return jsonify(id = env_id), 200

@app.route('/api/environment/<station_id>', methods=['GET'])
def get_environment(station_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    months = request.args.get('months', default="all")
    environment= db["environments_"+station_id].find({}, {'_id' : False}).sort("month",-1)
    environment = list(environment)
        #print(environment, flush=True)
    environments = []
    try:
        months = int(months)
    except (TypeError, ValueError):
        months = "all"
    if months=="all":
        for months in environment:
                environments= environments + months["measurements"]
    else:
        months = min(months,len(environment))
        for month in range(0,months):
            environments = environments + environment[month]["measurements"]

    return jsonify(environments), 200

@app.route('/api/movement/<station_id>', methods=['POST'])
def add_movement(station_id: str):
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if station is None:
        return "Station not found", 404
    content_type = request.headers.get('Content-Type')
    print(content_type, flush=True)
    ##TODO: Count Birds in image and Crop images to bird onyl 

    body = request.form['json']
    body = json.loads(body)

    if 'start_date' not in body:
        return "movement has no start_date", 400
    
    movementsClass = dict()
    mov_id = str(uuid.uuid4())
    movementsClass["station_id"] =station_id
    movementsClass["mov_id"] = mov_id
    movementsClass["start_date"] = body['start_date']
    movementsClass["end_date"] = body['end_date']
    movementsClass["weight"] = body['weight']
    movementsClass["detections"] = []
    movementsClass["moderation"] = {
        "status": "clear",
        "nsfwScore": None,
        "flaggedAt": None,
        "reviewedAt": None,
        "reviewedBy": None,
        "reportedBy": None,
    }
    name = "audio_" +str(datetime.now()).replace(" ", "") + "."
    audio = request.files[body['audio']]
    filename = audios.save(audio, name = name)
    movementsClass["audio"] = str(host)+ "/api/uploads/audios/" + filename
    video = request.files[body['video']]
    filename = videos.save(video)
    movementsClass["video"] = "pending"
    

    environmentClass = dict()
    for name,value in body['environment'].items():
        environmentClass[name]= value
    env_id = str(uuid.uuid4())
    environmentClass["env_id"] = env_id

    movementsClass["environment"] = environmentClass
    movementsClass["createdAt"] = datetime.utcnow()
    
    
    db["movements_"+station_id].insert_one(movementsClass)
    frames = body.get('frames')
    job = q_priority.enqueue(videoAnalysis, filename, mov_id, station_id, movementsClass, frames)
    if station["type"] in ["test", "exhibit"]:
        try:
            deleteMinutes = station["advancedSettings"]["deleteMinutes"]
            job = q.enqueue_in(timedelta(minutes=deleteMinutes), deleteMovement, mov_id, station_id)
        except KeyError:
            logger.warning("Station %s has no advancedSettings.deleteMinutes", station_id)
        except Exception:
            logger.exception("Failed to schedule deleteMovement for %s", mov_id)


    #print(movementList)

    return jsonify(id = mov_id), 200



@app.route('/api/movement/image/<station_id>', methods=['POST'])
def add_movement_image(station_id: str):
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if station is None:
        return "Station not found", 404
    content_type = request.headers.get('Content-Type')
    print(content_type, flush=True)
    ##TODO: Count Birds in image and Crop images to bird onyl 

    body = request.form['json']
    body = json.loads(body)

    if 'start_date' not in body:
        return "movement has no start_date", 400
    
    movementsClass = dict()
    mov_id = str(uuid.uuid4())
    movementsClass["station_id"] =station_id
    movementsClass["mov_id"] = mov_id
    movementsClass["start_date"] = body['start_date']
    movementsClass["end_date"] = body['end_date']
    movementsClass["weight"] = body['weight']
    movementsClass["detections"] = []
    movementsClass["moderation"] = {
        "status": "clear",
        "nsfwScore": None,
        "flaggedAt": None,
        "reviewedAt": None,
        "reviewedBy": None,
        "reportedBy": None,
    }
    name = "audio_" +str(datetime.now()).replace(" ", "") + "."
    audio = request.files[body['audio']]
    filename = audios.save(audio, name = name)
    movementsClass["audio"] = str(host)+ "/api/uploads/audios/" + filename
    filenames = []
    for img in body['images']:
        image = request.files[img]
        filename = imagesSet.save(image)
        filenames.append(filename)
    movementsClass["video"] = "pending"
    

    environmentClass = dict()
    for name,value in body['environment'].items():
        environmentClass[name]= value
    env_id = str(uuid.uuid4())
    environmentClass["env_id"] = env_id

    movementsClass["environment"] = environmentClass
    movementsClass["createdAt"] = datetime.utcnow()
    
    
    db["movements_"+station_id].insert_one(movementsClass)
    job = q_priority.enqueue(videoAnalysisImage, filenames, mov_id, station_id, movementsClass)
    if station["type"] in ["test", "exhibit"]:
        try: 
            deleteMinutes = station["advancedSettings"]["deleteMinutes"]
            job = q_priority.enqueue_in(timedelta(minutes=deleteMinutes), deleteMovement, mov_id, station_id)
        except KeyError:
            logger.warning("Station %s has no advancedSettings.deleteMinutes", station_id)
        except Exception:
            logger.exception("Failed to schedule deleteMovement for %s", mov_id)


    #print(movementList)

    return jsonify(id = mov_id), 200
@app.route('/api/movement/<station_id>/<movement_id>', methods=['GET', 'DELETE'])
def handle_movement(station_id: str, movement_id: str):
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if station is None:
        return "Station not found", 404
    if request.method=="DELETE":
        apikey= request.args.get("apikey")
        station_key = ensure_station_key(station) if station else None
        user = get_authenticated_user()
        if API_KEY != apikey and (not station or station_key != apikey) and not is_station_owner(station, user) and not is_admin_user(user):
            return "Not authorized", 401
        movements = list(db["movements_" + station_id].find({"mov_id": movement_id}))
        video_audio_only = request.args.get("videoAudioOnly", "false").lower() == "true"
        if video_audio_only:
            # Delete only the video/audio files and references. The movement document itself
            # (detections, validation, start_date, ...) is kept so it still counts in
            # statistics - it just has nothing left to show as a video/audio preview.
            for movement in movements:
                q.enqueue(removeMovementFiles, movement)
            db["movements_" + station_id].update_many({"mov_id": movement_id}, {"$unset": {"video": "", "audio": ""}})
        else:
            # Default: delete everything - always remove the underlying video/audio files
            # so nothing stays servable after the movement is gone.
            for movement in movements:
                q.enqueue(removeMovementFiles, movement)
            db["movements_" + station_id].delete_many({"mov_id": movement_id})
        return jsonify(str(station_id)), 200

    movement = db["movements_" + station_id].find({"mov_id": movement_id}, {'_id' : False})
    movements = list(movement)
    if not movements:
        return "not found", 404
    movement = movements[0]
    if is_movement_hidden(movement):
        apikey = request.args.get("apikey")
        user = get_authenticated_user()
        if not can_view_flagged_movements(station, user, apikey):
            return "not found", 404
    return jsonify(movement)

@app.route('/api/movement/<station_id>', methods=['GET'])
def search_Movements(station_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    species = request.args.get('species')
    validation = request.args.get('validation')
    date = request.args.get('date')
    numberOfMovements = request.args.get('movements')
    offset_raw = request.args.get('offset', 0)
    days_raw = request.args.get('days')
    from_raw = request.args.get('from')
    to_raw = request.args.get('to')
    undetected_raw = request.args.get('undetected')
    detection_first_raw = request.args.get('detection_first')
    has_validation_raw = request.args.get('has_validation')
    validated_birds_raw = request.args.get('validated_birds')
    apikey = request.args.get('apikey')

    query = {}
    conditions = []
    print(species, flush=True)

    station = stations.find_one({"station_id": station_id}, {'_id': False})
    auth_user = get_authenticated_user()
    visibility_filter = moderation_visibility_filter(station, auth_user, apikey)
    if visibility_filter:
        conditions.append(visibility_filter)

    # Validation filter
    if has_validation_raw and has_validation_raw.lower() in ['true', '1', 'yes']:
        conditions.append({"validation": {"$exists": True}})

    # Validated as an actual bird: at least one validation that is not "None" (no bird) or "human"
    if validated_birds_raw and validated_birds_raw.lower() in ['true', '1', 'yes']:
        conditions.append({"validation.validations": {"$elemMatch": {"latinName": {"$nin": ["None", "human"]}}}})

    # Validation species filter
    if validation:
        validation = validation.replace("_", " ")
        conditions.append({"validation.validations": {"$elemMatch": {"latinName": validation}}})

    # Species filter
    if undetected_raw and undetected_raw.lower() in ['true', '1', 'yes']:
        # Filter for undetected birds (detections[0].latinName == "None")
        if detection_first_raw and detection_first_raw.lower() in ['true', '1', 'yes']:
            conditions.append({"detections.0.latinName": "None"})
        else:
            conditions.append({"detections": {"$elemMatch": {"latinName": {"$in": ["None"]}}}})
    elif species:
        species = species.replace("_", " ")
        print(species, flush=True)
        if detection_first_raw and detection_first_raw.lower() in ['true', '1', 'yes']:
            # Only match if first detection has this species
            conditions.append({"detections.0.latinName": species})
        else:
            # Match any detection in the array
            conditions.append({"detections": {"$elemMatch": {"latinName": {"$in": [species]}}}})

    range_start = None
    range_end_exclusive = None

    if from_raw or to_raw:
        if from_raw:
            try:
                from_day = datetime.strptime(from_raw.split()[0], '%Y-%m-%d').date()
                range_start = from_day.strftime('%Y-%m-%d')
            except Exception:
                return "from must be YYYY-MM-DD", 400
        if to_raw:
            try:
                to_day = datetime.strptime(to_raw.split()[0], '%Y-%m-%d').date()
                range_end_exclusive = (to_day + timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception:
                return "to must be YYYY-MM-DD", 400
        if range_start and range_end_exclusive and range_start >= range_end_exclusive:
            return "from must be <= to", 400
    elif days_raw:
        try:
            days = int(days_raw)
            if days <= 0:
                return "days must be > 0", 400
            today = datetime.utcnow().date()
            from_day = today - timedelta(days=days - 1)
            to_day = today
            range_start = from_day.strftime('%Y-%m-%d')
            range_end_exclusive = (to_day + timedelta(days=1)).strftime('%Y-%m-%d')
        except Exception:
            return "days must be an integer", 400
    elif date:
        try:
            date_value = date.split()[0]
            date_object = datetime.strptime(date_value, '%Y-%m-%d').date()
            range_start = date_object.strftime('%Y-%m-%d')
            range_end_exclusive = (date_object + timedelta(days=1)).strftime('%Y-%m-%d')
        except Exception:
            return "date must be YYYY-MM-DD", 400

    if range_start or range_end_exclusive:
        date_query = {}
        if range_start:
            date_query["$gte"] = range_start
        if range_end_exclusive:
            date_query["$lt"] = range_end_exclusive
        conditions.append({"start_date": date_query})

    if len(conditions) == 1:
        query = conditions[0]
    elif len(conditions) > 1:
        query = {"$and": conditions}

    try:
        movement_limit = int(numberOfMovements) if numberOfMovements else 0
    except Exception:
        return "movements must be an integer", 400
    movement_limit = max(movement_limit, 0)

    try:
        movement_offset = int(offset_raw) if offset_raw else 0
    except Exception:
        return "offset must be an integer", 400
    movement_offset = max(movement_offset, 0)

    cursor = db["movements_" + station_id].find(query, {'_id' : False}).sort("start_date",-1)
    if movement_offset > 0:
        cursor = cursor.skip(movement_offset)
    if movement_limit > 0:
        cursor = cursor.limit(movement_limit)

    movements = list(cursor)
    return jsonify(movements), 200

@app.route('/api/movement/<station_id>/<movement_id>/report', methods=['POST'])
def report_movement(station_id: str, movement_id: str):
    movement_docs = list(db["movements_" + station_id].find({"mov_id": movement_id}, {'_id': False}))
    if not movement_docs:
        return "not found", 404
    movement = movement_docs[0]
    current_status = (movement.get("moderation") or {}).get("status")
    if current_status in MODERATION_HIDDEN_STATUSES:
        return jsonify({"message": "Already flagged.", "status": current_status}), 200

    user = get_authenticated_user()
    reporter = user.get("email") if user else "anonymous"
    now = datetime.utcnow()
    db["movements_" + station_id].update_one(
        {"mov_id": movement_id},
        {'$set': {
            "moderation.status": "pending_review",
            "moderation.flaggedAt": now,
            "moderation.reportedBy": reporter,
        }}
    )
    if ADMIN_EMAILS:
        try:
            review_url = f"{host}/view/admin/moderation"
            send_moderation_alert_email(
                list(ADMIN_EMAILS), station_id, movement_id,
                (movement.get("moderation") or {}).get("nsfwScore") or 0.0,
                movement.get("video"), review_url, pwd
            )
        except Exception as e:
            print(f"moderation report email failed: {e}", flush=True)
    return jsonify({"message": "Reported for review.", "status": "pending_review"}), 200

@app.route('/api/uploads/images/<filename>')
def getImages(filename):
    return send_from_directory(app.config['UPLOADED_IMAGES_DEST'], filename)

@app.route('/api/uploads/audios/<filename>')
def getAudios(filename):
    return send_from_directory(app.config['UPLOADED_AUDIOS_DEST'], filename)

@app.route('/api/uploads/videos/<filename>')
def getVideos(filename):
    return send_from_directory(app.config['UPLOADED_VIDEOS_DEST'], filename)

@app.route('/api/cleanup/uploads', methods=['GET'])
def cleanup_uploads():
    """Queue a background housekeeping sweep. It (1) drops per-station collections
    (movements_/environments_/feed_) whose station no longer exists, removing their files first,
    and (2) deletes video/audio files no longer referenced by any remaining movement.

    The scan over every movements_* collection + the uploads directory is too heavy for the
    request cycle (it would exceed gunicorn's worker timeout and 502), so it runs on an RQ worker.
    Returns a jobId immediately; poll /api/cleanup/uploads/status/<jobId> for the result.

    Guarded by API_KEY (?apikey=) or an authenticated admin user.
    Query params:
      - dryRun=true    only report what would be deleted, delete nothing
      - minAgeHours=N  only touch files older than N hours (default 24) to avoid
                       deleting files of in-flight uploads whose movement is still "pending"
    """
    apikey = request.args.get("apikey")
    user = get_authenticated_user()
    if API_KEY != apikey and not is_admin_user(user):
        return "Not authorized", 401

    dry_run = request.args.get("dryRun", "").lower() in ["true", "1", "yes"]
    try:
        min_age_hours = float(request.args.get("minAgeHours", 24))
    except (TypeError, ValueError):
        return "minAgeHours must be a number", 400

    job = q.enqueue(cleanupUploads, dry_run, min_age_hours,
                    job_timeout=STATISTICS_JOB_TIMEOUT_SECONDS, result_ttl=3600)
    return jsonify({
        "jobId": job.id,
        "status": "queued",
        "dryRun": dry_run,
        "minAgeHours": min_age_hours,
        "statusUrl": "/api/cleanup/uploads/status/" + job.id,
    }), 202


@app.route('/api/cleanup/uploads/status/<job_id>', methods=['GET'])
def cleanup_uploads_status(job_id):
    """Fetch the status/result of a cleanup job queued via /api/cleanup/uploads."""
    apikey = request.args.get("apikey")
    user = get_authenticated_user()
    if API_KEY != apikey and not is_admin_user(user):
        return "Not authorized", 401
    try:
        job = Job.fetch(job_id, connection=redis)
    except NoSuchJobError:
        return jsonify({"jobId": job_id, "status": "not_found"}), 404

    status = job.get_status()
    payload = {"jobId": job.id, "status": status}
    if job.is_finished:
        payload["result"] = job.result
    elif job.is_failed:
        payload["error"] = (job.exc_info or "job failed")[-1000:]
    return jsonify(payload), 200

@app.route('/api/count')
def count():

    station=  stations.find({"type": {  "$ne": "test" }},{"count":1})
    counts= list(station)
    count = {}
    for countObjects in counts:
        try:
            countObjects = dict(countObjects["count"])
            for date  in countObjects:
                for detections in countObjects[date]["birds"]: 
                    latinName = detections["latinName"]
                    germanName = detections["germanName"]
                    if date in count:
                        existName = False
                        for i, det in enumerate(count[date]["birds"]):
                            if det["latinName"] == latinName:
                                existName = True
                                count[date]["birds"][i]["amount"] = count[date]["birds"][i]["amount"] + detections["amount"]
                        if existName == False:
                            count[date]["birds"].append({"latinName": latinName, "germanName" : germanName, "amount": detections["amount"]})
                    else:
                        count[date]= {"birds": [{"latinName": latinName, "germanName" : germanName, "amount": detections["amount"]}]}
        except Exception:
           logger.exception("Failed to build count")
    return count

@app.route('/api/movement', methods=['GET'])
def getMovement():
    collections = db.list_collection_names()
    movementCollections= []
    fallbackCollections = []
    for col in collections:
        if col.find('movements') != -1:
            count = db[col].count_documents({})
            if count > 30:
                movementCollections.append(col)
            elif count > 0:
                fallbackCollections.append(col)
    if not movementCollections:
        movementCollections = fallbackCollections
    if not movementCollections:
        return jsonify({}), 404
    randomCollection = random.choice(movementCollections)
    print(randomCollection, flush=True)
    movement = db[randomCollection].aggregate([
        {"$match": {"moderation.status": {"$nin": list(MODERATION_HIDDEN_STATUSES)}}},
        {"$sample": {"size": 1}}
    ])
    movemntList = list(movement)
    print(movemntList, flush=True)
    if not movemntList:
        return jsonify({}), 404
    movement = movemntList[0]
    movement.pop("_id")

    return jsonify(movement)

@app.route('/api/validate/<station_id>/<movement_id>', methods=['PUT'])
def addValidation(station_id: str, movement_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    body = request.get_json()
    validation= body["validation"]
    movement = db["movements_"+station_id].find({"mov_id": movement_id}, {'_id' : False})
    movementList = list(movement)
    if len(movementList) == 0:
        return "Not Found", 404
    job=q_priority.enqueue(saveValidation, validation, movement_id, station_id)
    return "ok", 200

@app.route('/api/statistics/<station_id>', methods=['GET'])
def getStatistics(station_id: str):
    statistics = db["statistics"].find({"station_id": station_id}, {'_id' : False})
    statistics = list(statistics)[0]
    return jsonify(to_json_safe(statistics))


@enqueueable
def computeStatisticsRange(station_id: str, from_date: str, to_date: str, is_nightly: bool = False):
    """Background job: compute range statistics and persist to statistics_range collection."""
    try:
        from_dt = datetime.strptime(from_date, '%Y-%m-%d')
        to_dt = datetime.strptime(to_date, '%Y-%m-%d')
        to_date_exclusive = (to_dt + timedelta(days=1)).strftime('%Y-%m-%d')
    except ValueError:
        return None

    if station_id == "all":
        station_filter = {"type": {"$nin": ["test", "exhibit"]}}
        statistics = create_statistics_payload("all", "all")
        use_unique_references = True
    else:
        station_filter = {"station_id": station_id, "type": {"$nin": ["test", "exhibit"]}}
        station_doc = stations.find_one(station_filter, {'_id': False, 'mail': False, 'key': False})
        if not station_doc:
            return None
        statistics = create_statistics_payload(station_id, station_doc.get("name", station_id))
        use_unique_references = False

    station_docs = list(stations.find(station_filter, {'_id': False, 'station_id': True, 'name': True}))
    active_station_ids = set()
    from_month = from_date[:7]
    to_month = to_date[:7]
    to_dt_inclusive = to_dt + timedelta(days=1) - timedelta(seconds=1)

    for station in station_docs:
        sid = station["station_id"]
        station_name = station.get("name")

        movements_cursor = []
        has_movements_in_range = False
        try:
            movements_cursor = db["movements_" + sid].find(
                {"start_date": {"$gte": from_date, "$lt": to_date_exclusive}},
                {
                    '_id': False,
                    'mov_id': True,
                    'video': True,
                    'start_date': True,
                    'detections': True,
                    'validation': True,
                }
            ).sort("start_date", -1)
        except Exception:
            movements_cursor = []

        environment_months = []
        try:
            environment_months = list(db["environments_" + sid].find(
                {"month": {"$gte": from_month, "$lte": to_month}},
                {'_id': False, 'measurements': True}
            ).sort("month", -1))
        except Exception:
            environment_months = []
        environments = []
        for month_doc in environment_months:
            for measurement in month_doc.get("measurements", []):
                measurement_dt = parse_datetime_value(measurement.get("date"))
                if measurement_dt and from_dt <= measurement_dt <= to_dt_inclusive:
                    environments.append(measurement)

        feed_months = []
        try:
            feed_months = list(db["feed_" + sid].find(
                {"month": {"$gte": from_month, "$lte": to_month}},
                {'_id': False, 'measurements': True}
            ).sort("month", -1))
        except Exception:
            feed_months = []
        has_feed_in_range = False
        for month_doc in feed_months:
            for measurement in month_doc.get("measurements", []):
                measurement_dt = parse_datetime_value(measurement.get("date"))
                if measurement_dt and from_dt <= measurement_dt <= to_dt_inclusive:
                    has_feed_in_range = True
                    break
            if has_feed_in_range:
                break

        if environments or has_feed_in_range:
            active_station_ids.add(sid)

        for movement in movements_cursor:
            has_movements_in_range = True
            statistics["numberOfMovements"] = statistics["numberOfMovements"] + 1
            detection = True
            if "detections" in movement and len(movement["detections"]) > 0:
                if movement["detections"][0]["latinName"] == "None":
                    if len(movement["detections"]) < 2:
                        detection = False
                    else:
                        movement["detections"][0] = movement["detections"][1]
            else:
                detection = False

            if "validation" in movement:
                statistics["numberOfValidatedBirds"] = statistics["numberOfValidatedBirds"] + 1
                max_validation = {"amount": 0}
                for key in movement["validation"].get("summary", {}):
                    if movement["validation"]["summary"][key]["amount"] > max_validation["amount"]:
                        max_validation = movement["validation"]["summary"][key]
                if max_validation.get("latinName") and max_validation["latinName"] != 'None':
                    latin_name = max_validation["latinName"]
                    validation_ref = build_movement_reference(
                        movement,
                        sid,
                        station_name if use_unique_references else None
                    )
                    validation_entry = statistics["validatedBirds"].setdefault(latin_name, {"sum": 0, "movements": []})
                    validation_entry["sum"] = validation_entry["sum"] + 1
                    if use_unique_references:
                        validation_entry["movements"] = append_recent_unique_station(
                            validation_entry.get("movements"),
                            validation_ref,
                            MAX_VALIDATED_REFERENCES
                        )
                    else:
                        validation_entry["movements"] = append_recent(
                            validation_entry.get("movements"),
                            validation_ref,
                            MAX_VALIDATED_REFERENCES
                        )

            if detection == True:
                statistics["numberOfDetections"] = statistics["numberOfDetections"] + 1
                latinName = movement["detections"][0]["latinName"]
                germanName = movement["detections"][0]["germanName"]
                day = movement["start_date"].split()[0]
                detection_score = movement["detections"][0].get("score", 0)

                if day in statistics["perDay"]:
                    statistics["perDay"][day]["sum"] = statistics["perDay"][day]["sum"] + 1
                    if latinName in statistics["perDay"][day]:
                        statistics["perDay"][day][latinName]["amount"] = statistics["perDay"][day][latinName]["amount"] + 1
                    else:
                        statistics["perDay"][day][latinName] = {"latinName": latinName, "germanName": germanName, "amount": 1, "movements": []}
                else:
                    statistics["perDay"][day] = {latinName: {"latinName": latinName, "germanName": germanName, "amount": 1, "movements": []}}
                    statistics["perDay"][day]["sum"] = 1

                day_entry = statistics["perDay"][day][latinName]
                day_ref = build_movement_reference(
                    movement,
                    sid,
                    station_name if use_unique_references else None,
                    include_score=True
                )
                if use_unique_references:
                    day_entry["movements"] = append_recent_unique_station(day_entry.get("movements"), day_ref, MAX_MOVEMENT_REFERENCES)
                else:
                    day_entry["movements"] = append_recent(day_entry.get("movements"), day_ref, MAX_MOVEMENT_REFERENCES)

                if latinName in statistics["all"]:
                    statistics["all"][latinName]["amount"] = statistics["all"][latinName]["amount"] + 1
                else:
                    statistics["all"][latinName] = {"latinName": latinName, "germanName": germanName, "amount": 1, "movements": []}

                species_entry = statistics["all"][latinName]
                species_ref = build_movement_reference(
                    movement,
                    sid,
                    station_name if use_unique_references else None,
                    include_score=True
                )
                if use_unique_references:
                    species_entry["movements"] = append_recent_unique_station(species_entry.get("movements"), species_ref, MAX_MOVEMENT_REFERENCES)
                else:
                    species_entry["movements"] = append_recent(species_entry.get("movements"), species_ref, MAX_MOVEMENT_REFERENCES)

                if latinName in BIRDS_OF_INTEREST and detection_score > 0.8:
                    special_entry = statistics["specialBirds"].setdefault(
                        latinName,
                        {"latinName": latinName, "germanName": germanName, "movements": []}
                    )
                    special_ref = build_movement_reference(
                        movement,
                        sid,
                        station_name if use_unique_references else None,
                        include_score=True
                    )
                    if use_unique_references:
                        special_entry["movements"] = append_recent_unique_station(special_entry.get("movements"), special_ref, MAX_SPECIAL_BIRD_REFERENCES)
                    else:
                        special_entry["movements"] = append_recent(special_entry.get("movements"), special_ref, MAX_SPECIAL_BIRD_REFERENCES)

        if has_movements_in_range:
            active_station_ids.add(sid)

        for env in environments:
            temperature = None
            humidity = None
            measurement_date = env.get("date", "")

            try:
                temperature = float(env.get("temperature", 0))
            except Exception:
                temperature = None

            try:
                humidity = float(env.get("humidity", 0))
            except Exception:
                humidity = None

            if temperature is not None and -20 < temperature < 60:
                statistics["sumTemperature"] = statistics["sumTemperature"] + temperature

            if humidity is not None and -1 < humidity < 101:
                statistics["sumEnvironment"] = statistics["sumEnvironment"] + 1
                statistics["sumHumidity"] = statistics["sumHumidity"] + humidity

            if temperature is not None and -20 < temperature < 60:
                temp_entry = {"temperature": temperature, "date": measurement_date}
                if use_unique_references:
                    temp_entry["station_id"] = sid
                    temp_entry["station_name"] = station_name
                statistics["maxTemp"] = insertMax(statistics["maxTemp"], temp_entry.copy(), "temperature")
                statistics["minTemp"] = insertMin(statistics["minTemp"], temp_entry.copy(), "temperature")
            elif temperature is not None and -30 < temperature < 60:
                temp_entry = {"temperature": temperature, "date": measurement_date}
                if use_unique_references:
                    temp_entry["station_id"] = sid
                    temp_entry["station_name"] = station_name
                statistics["minTemp"] = insertMin(statistics["minTemp"], temp_entry.copy(), "temperature")

            if humidity is not None and -0.1 < humidity < 100.1:
                hum_entry = {"humidity": humidity, "date": measurement_date}
                if use_unique_references:
                    hum_entry["station_id"] = sid
                    hum_entry["station_name"] = station_name
                statistics["maxHum"] = insertMax(statistics["maxHum"], hum_entry.copy(), "humidity")
                statistics["minHum"] = insertMin(statistics["minHum"], hum_entry.copy(), "humidity")

    statistics["from"] = from_date
    statistics["to"] = to_date
    statistics["activeStations"] = len(active_station_ids)
    statistics = finalize_statistics_payload(statistics)
    _now = datetime.utcnow()
    statistics["createdAt"] = _now
    if is_nightly:
        statistics["lastFullUpdate"] = _now
    else:
        statistics["lastRealtimeUpdate"] = _now
    statistics_range.replace_one(
        {"station_id": station_id, "from": from_date, "to": to_date},
        statistics,
        upsert=True
    )
    return statistics


@app.route('/api/statistics/<station_id>/range', methods=['GET'])
def getStatisticsRange(station_id: str):
    from_date = request.args.get('from', '').strip()
    to_date = request.args.get('to', '').strip()
    if not from_date or not to_date:
        return jsonify({"error": "Missing 'from' or 'to' query parameter (YYYY-MM-DD)"}), 400
    try:
        from_dt = datetime.strptime(from_date, '%Y-%m-%d')
        to_dt = datetime.strptime(to_date, '%Y-%m-%d')
    except ValueError:
        return jsonify({"error": "Invalid date format. Use YYYY-MM-DD"}), 400
    if from_dt > to_dt:
        return jsonify({"error": "'from' must be on or before 'to'"}), 400

    if station_id != "all":
        station_doc = stations.find_one({"station_id": station_id, "type": {"$nin": ["test", "exhibit"]}}, {'_id': False, 'station_id': True})
        if not station_doc:
            return jsonify({"error": "Station not found"}), 404

    force_refresh = request.args.get('refresh', '').lower() in ('1', 'true')

    cached = get_statistics_range_cache_entry(station_id, from_date, to_date)

    if force_refresh:
        enqueue_statistics_range_refresh(station_id, from_date, to_date)
        if cached:
            return jsonify(build_statistics_range_response(
                station_id,
                from_date,
                to_date,
                cached=cached,
                cache_status="refreshing",
                message="Range cache refresh queued."
            ))
        return jsonify(build_statistics_range_response(
            station_id,
            from_date,
            to_date,
            cache_status="pending",
            message="No cached data yet. Range cache refresh queued."
        )), 202

    if cached:
        if is_statistics_range_cache_fresh(cached):
            return jsonify(build_statistics_range_response(
                station_id,
                from_date,
                to_date,
                cached=cached,
                cache_status="ready"
            ))

        enqueue_statistics_range_refresh(station_id, from_date, to_date)
        return jsonify(build_statistics_range_response(
            station_id,
            from_date,
            to_date,
            cached=cached,
            cache_status="stale",
            message="Showing cached range statistics while a refresh is running."
        ))

    enqueue_statistics_range_refresh(station_id, from_date, to_date)
    return jsonify(build_statistics_range_response(
        station_id,
        from_date,
        to_date,
        cache_status="pending",
        message="No cached data yet. Range cache refresh queued."
    )), 202


@app.route('/api/statistics/<station_id>/range/refresh', methods=['POST'])
def refreshStatisticsRange(station_id: str):
    """Manually enqueue a background refresh of a range stats cache entry."""
    from_date = request.args.get('from', '').strip()
    to_date = request.args.get('to', '').strip()
    if not from_date or not to_date:
        return jsonify({"error": "Missing 'from' or 'to'"}), 400
    try:
        from_dt = datetime.strptime(from_date, '%Y-%m-%d')
        to_dt = datetime.strptime(to_date, '%Y-%m-%d')
    except ValueError:
        return jsonify({"error": "Invalid date format. Use YYYY-MM-DD"}), 400
    if from_dt > to_dt:
        return jsonify({"error": "'from' must be on or before 'to'"}), 400
    if station_id != "all":
        station_doc = stations.find_one({"station_id": station_id, "type": {"$nin": ["test", "exhibit"]}}, {'_id': False, 'station_id': True})
        if not station_doc:
            return jsonify({"error": "Station not found"}), 404
    enqueue_statistics_range_refresh(station_id, from_date, to_date)
    cached = get_statistics_range_cache_entry(station_id, from_date, to_date)
    response_payload = build_statistics_range_response(
        station_id,
        from_date,
        to_date,
        cached=cached,
        cache_status="refreshing" if cached else "pending",
        message="Range cache refresh queued."
    )
    return jsonify(response_payload), 202



@app.route('/api/statistics', methods=['GET'])
def runStatistics():
    force = parse_bool_value(request.args.get('force'), default=False)
    job_id = "stats_calculate_all"
    if not force and _is_job_active(job_id):
        return jsonify({"status": "already-running", "jobId": job_id}), 202
    q3.enqueue(
        calculateStatistics,
        job_id=job_id,
        job_timeout=STATISTICS_JOB_TIMEOUT_SECONDS
    )
    return jsonify({"status": "queued", "jobId": job_id}), 202


@app.route('/api/image/<id>', methods=['GET', 'POST'])
def get_image(id):
    if not is_valid_station_id(id):
        return "Invalid station id", 400
    if request.method=="POST":
        if stations.find_one({"station_id": id}, {'_id': True}) is None:
            return "Station not found", 404
        body = request.get_json(silent=True) or {}
        wlanCredentials = body.get('wlanCredentials')
        if not isinstance(wlanCredentials, dict) or 'SSID' not in wlanCredentials or 'password' not in wlanCredentials:
            return "wlanCredentials with SSID and password required", 400
        rotation = body.get('rotation', 180)
        time = body.get("time", 2)
        job = q2.enqueue(modify_image, id, wlanCredentials, rotation, time, 0)
        return jsonify({"status": "queued", "jobId": job.get_id()}), 201
    else:
        path = pi_image_paths(id)[1]
        if not os.path.exists(path):
            print("Path of the file is Invalid")
            return "Image not found", 404
        return send_file(path, as_attachment=True, download_name='birdiary-pi.img')##

@app.route('/api/image', methods=['GET'])
def get_dafault_image():
    path = './uploads/pi.img'
    if not os.path.exists(path):
        print("Path of the file is Invalid")
        return "Image not found", 404
    return send_file(path, as_attachment=True, download_name='birdiary-pi.img')

@app.route('/api/imageStatus/<id>', methods=['GET'])
def get_imageStatus(id):
    if not is_valid_station_id(id):
        return "Invalid station id", 400
    path = pi_image_paths(id)[1]
    if not os.path.exists(path) or os.path.getsize(path) < 5905580032:
        print("Path of the file is Invalid")
        return "Image not found", 404
    return "Image ready", 200


@app.route('/api/feed/<station_id>', methods=['POST'])
def add_feed(station_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    content_type = request.headers.get('Content-Type')

    body = request.get_json()
    if 'date' not in body:
        return "environment has no date", 400

    feed_id = str(uuid.uuid4())
    job = q.enqueue(saveFeed, body,feed_id,station_id)

    return jsonify(id = feed_id), 200

@app.route('/api/feed/<station_id>', methods=['GET'])
def get_feed(station_id: str):
    if stations.find_one({"station_id": station_id}, {'_id': False}) is None:
        return "Station not found", 404
    feed= db["feed_"+station_id].find({}, {'_id' : False}).sort("month",-1)
    feed = list(feed)
    print(feed, flush=True)
    feeds = []
    for months in feed:
            feeds= feeds + months["measurements"]
    return jsonify(feeds), 200


@app.route('/api/register', methods=['POST'])
def register_user():
    body = request.get_json() or {}
    email = body.get('email', '').strip().lower()
    password = body.get('password')
    name = body.get('name', '').strip()
    if not email or not password:
        return jsonify({"message": "Email and password are required."}), 400
    if len(password) < 8:
        return jsonify({"message": "Password must be at least 8 characters long."}), 400
    if users.find_one({"email": email}):
        return jsonify({"message": "User already exists."}), 400
    user_doc = {
        "email": email,
        "name": name,
        "passwordHash": generate_password_hash(password),
        "createdAt": datetime.utcnow(),
        "emailVerified": False,
        "isAdmin": is_admin_email(email)
    }
    result = users.insert_one(user_doc)
    user_doc["_id"] = result.inserted_id
    auto_assign_stations_by_email(user_doc)
    issue_email_verification(user_doc)
    response_payload = {
        "message": "Registrierung erfolgreich. Du kannst dich direkt anmelden und die E-Mail spaeter bestaetigen.",
        "requiresVerification": False,
        "verificationEmailSent": True,
        "user": sanitize_user(user_doc)
    }
    return jsonify(response_payload), 201


@app.route('/api/verify-email', methods=['POST'])
def verify_email():
    body = request.get_json() or {}
    token = (body.get('token') or '').strip()
    if not token:
        return jsonify({"message": "token is required."}), 400
    entry = get_valid_email_verification_entry(token)
    if not entry:
        return jsonify({"message": "Invalid or expired token."}), 400
    user_id = entry.get("user_id")
    try:
        object_id = ObjectId(user_id)
    except Exception:
        return jsonify({"message": "Invalid or expired token."}), 400
    users.update_one({"_id": object_id}, {'$set': {"emailVerified": True, "verifiedAt": datetime.utcnow()}})
    email_verifications.update_one({"_id": entry["_id"]}, {'$set': {"used": True, "usedAt": datetime.utcnow()}})
    sessions.delete_many({"user_id": user_id})
    token_value = create_session_token(object_id)
    user = users.find_one({"_id": object_id})
    return jsonify({"message": "Email verified", "token": token_value, "user": sanitize_user(user)}), 200


@app.route('/api/verify-email/resend', methods=['POST'])
def resend_verification_email():
    body = request.get_json() or {}
    email = (body.get('email') or '').strip().lower()
    if not email:
        return jsonify({"message": "Email is required."}), 400
    user = users.find_one({"email": email})
    generic_response = {"message": "If the account exists and is unverified, a new verification email has been sent."}
    if not user or user.get("emailVerified"):
        return jsonify(generic_response), 200
    issue_email_verification(user)
    return jsonify(generic_response), 200


@app.route('/api/login', methods=['POST'])
def login_user():
    body = request.get_json() or {}
    email = body.get('email', '').strip().lower()
    password = body.get('password')
    if not email or not password:
        return jsonify({"message": "Email and password are required."}), 400
    user = users.find_one({"email": email})
    if not user or not check_password_hash(user.get("passwordHash", ""), password):
        return jsonify({"message": "Invalid email or password."}), 401
    legacy_user_without_flag = "emailVerified" not in user
    if legacy_user_without_flag:
        auto_assign_stations_by_email(user)
        try:
            issue_email_verification(user)
        except Exception as exc:
            print(f"Failed to send verification email to legacy user {email}: {exc}", flush=True)
        users.update_one({"_id": user["_id"]}, {
            "$set": {
                "emailVerified": False,
                "emailVerificationMigratedAt": datetime.utcnow()
            }
        })
        user["emailVerified"] = False
    user = ensure_email_verified_flag(user)
    user = ensure_admin_flag(user)
    verification_pending = not user.get("emailVerified")
    sessions.delete_many({"user_id": str(user["_id"])})
    token = create_session_token(user["_id"])
    response_payload = {
        "token": token,
        "user": sanitize_user(user),
        "emailVerificationPending": verification_pending
    }
    if verification_pending:
        response_payload["message"] = "Du kannst dich anmelden, die E-Mail-Bestaetigung bleibt jedoch optional."
    return jsonify(response_payload), 200


@app.route('/api/logout', methods=['POST'])
def logout_user():
    token = get_authorization_token()
    if token:
        sessions.delete_one({"token": token})
    return jsonify({"message": "Logged out"}), 200


@app.route('/api/me', methods=['GET', 'DELETE'])
def handle_current_user():
    user = get_authenticated_user()
    if not user:
        return "Not authorized", 401
    if request.method == 'GET':
        return jsonify(sanitize_user(user)), 200
    orphaned = delete_user_account(user)
    return jsonify({"message": "Account deleted.", "orphanedStations": orphaned}), 200


@app.route('/api/reset-password', methods=['POST'])
def reset_password():
    user = get_authenticated_user(include_password=True)
    if not user:
        return "Not authorized", 401
    body = request.get_json() or {}
    current_password = body.get('currentPassword')
    new_password = body.get('newPassword')
    if not current_password or not new_password:
        return jsonify({"message": "Both currentPassword and newPassword are required."}), 400
    if len(new_password) < 8:
        return jsonify({"message": "New password must be at least 8 characters long."}), 400
    if not check_password_hash(user.get("passwordHash", ""), current_password):
        return jsonify({"message": "Current password is incorrect."}), 400
    users.update_one({"_id": user["_id"]}, {'$set': {"passwordHash": generate_password_hash(new_password)}})
    sessions.delete_many({"user_id": str(user["_id"])})
    token = create_session_token(user["_id"])
    return jsonify({"message": "Password updated", "token": token}), 200


@app.route('/api/reset-password/request', methods=['POST'])
def request_password_reset():
    body = request.get_json() or {}
    email = (body.get('email') or '').strip().lower()
    if not email:
        return jsonify({"message": "Email is required."}), 400
    generic_response = {"message": "If an account exists for that email, you will receive reset instructions shortly."}
    user = users.find_one({"email": email})
    if not user:
        return jsonify(generic_response), 200
    user = ensure_email_verified_flag(user)
    if not user.get("emailVerified"):
        issue_email_verification(user)
        return jsonify({
            "message": "Please verify your email before resetting your password. We've just re-sent the verification email.",
            "requiresVerification": True,
            "verificationEmailSent": True
        }), 400
    user_id_str = str(user["_id"])
    password_resets.delete_many({"user_id": user_id_str})
    token = secrets.token_hex(32)
    expires_at = datetime.utcnow() + timedelta(minutes=PASSWORD_RESET_TOKEN_EXPIRATION_MINUTES)
    password_resets.insert_one({
        "token": token,
        "user_id": user_id_str,
        "expires_at": expires_at,
        "createdAt": datetime.utcnow(),
        "used": False
    })
    reset_link = build_password_reset_link(token)
    try:
        user_name = (user.get("name") or "").strip()
        send_password_reset_email(user["email"], reset_link, token, pwd, user_name)
    except Exception as exc:
        print(f"Failed to send password reset email for {email}: {exc}", flush=True)
    return jsonify(generic_response), 200


@app.route('/api/reset-password/confirm', methods=['POST'])
def confirm_password_reset():
    body = request.get_json() or {}
    token = (body.get('token') or '').strip()
    new_password = body.get('newPassword')
    if not token or not new_password:
        return jsonify({"message": "token and newPassword are required."}), 400
    if len(new_password) < 8:
        return jsonify({"message": "New password must be at least 8 characters long."}), 400
    reset_entry = get_valid_password_reset_entry(token)
    if not reset_entry:
        return jsonify({"message": "Invalid or expired token."}), 400
    user_id = reset_entry.get("user_id")
    try:
        object_id = ObjectId(user_id)
    except Exception:
        return jsonify({"message": "Invalid or expired token."}), 400
    users.update_one({"_id": object_id}, {'$set': {"passwordHash": generate_password_hash(new_password)}})
    sessions.delete_many({"user_id": user_id})
    password_resets.update_one({"_id": reset_entry["_id"]}, {'$set': {"used": True, "usedAt": datetime.utcnow()}})
    token_value = create_session_token(object_id)
    return jsonify({"message": "Password updated", "token": token_value}), 200


@app.route('/api/my-stations', methods=['GET'])
def get_my_stations():
    user = get_authenticated_user()
    if not user:
        return "Not authorized", 401
    admin_user = is_admin_user(user)
    sanitized_user = sanitize_user(user)
    verification_pending = not sanitized_user.get("emailVerified", True)
    movement_limit_raw = request.args.get('movements', default=0)
    movement_offset_raw = request.args.get('movementsOffset', default=0)
    station_id_query = (request.args.get('stationId') or '').strip()
    station_name_query = (request.args.get('name') or '').strip()
    search_limit_raw = request.args.get('searchLimit')
    try:
        movement_limit = max(int(movement_limit_raw), 0)
    except Exception:
        movement_limit = 0
    try:
        movement_offset = max(int(movement_offset_raw), 0)
    except Exception:
        movement_offset = 0
    if not admin_user:
        station_id_query = ''
        station_name_query = ''
    owner_id = str(user["_id"])
    projection = {'_id': False}
    if admin_user and station_id_query:
        station_doc = stations.find_one({"station_id": station_id_query}, projection)
        owned_stations = [station_doc] if station_doc else []
    else:
        station_filter = {}
        if admin_user:
            if station_name_query:
                try:
                    station_filter["name"] = {"$regex": re.escape(station_name_query), "$options": "i"}
                except re.error:
                    return jsonify({"message": "Invalid station name search."}), 400
            else:
                station_filter["ownerId"] = owner_id
        else:
            station_filter["ownerId"] = owner_id
        cursor = stations.find(station_filter, projection)
        if admin_user and station_name_query:
            search_limit = ADMIN_STATION_SEARCH_LIMIT
            if search_limit_raw is not None:
                try:
                    requested_limit = int(search_limit_raw)
                    search_limit = max(1, min(requested_limit, ADMIN_STATION_SEARCH_LIMIT))
                except Exception:
                    search_limit = ADMIN_STATION_SEARCH_LIMIT
            cursor = cursor.limit(search_limit)
        owned_stations = list(cursor)
    for station in owned_stations:
        owner_summary = get_station_owner_summary(station.get("ownerId"))
        if owner_summary:
            station["owner"] = owner_summary
        station["currentUserEmailVerified"] = not verification_pending
        station["canResendVerificationEmail"] = verification_pending
        if verification_pending:
            station["verificationMessage"] = "Deine E-Mail ist noch nicht bestaetigt. Du kannst die Bestaetigungsmail erneut senden."
    if movement_limit > 0:
        for station in owned_stations:
            collection_name = "movements_" + station["station_id"]
            movements_collection = db[collection_name]
            movements_cursor = movements_collection.find({}, {'_id': False}).sort("start_date", -1)
            if movement_offset > 0:
                movements_cursor = movements_cursor.skip(movement_offset)
            if movement_limit > 0:
                movements_cursor = movements_cursor.limit(movement_limit)
            station_movements = list(movements_cursor)
            station["movements"] = station_movements
            total_movements = movements_collection.count_documents({})
            station["movementsMeta"] = {
                "limit": movement_limit,
                "offset": movement_offset,
                "returned": len(station_movements),
                "total": total_movements,
                "hasMore": (movement_offset + len(station_movements)) < total_movements
            }
    return jsonify(owned_stations), 200


@app.route('/api/admin/users', methods=['GET'])
def admin_list_users():
    require_admin_user()
    user_docs = list(users.find({}))
    response = []
    for doc in user_docs:
        ensure_admin_flag(doc)
        sanitized = sanitize_user(doc)
        sanitized["stationCount"] = stations.count_documents({"ownerId": str(doc["_id"])})
        response.append(sanitized)
    response.sort(key=lambda entry: entry.get("createdAt") or "", reverse=True)
    return jsonify(response), 200


@app.route('/api/admin/users/<user_id>/password', methods=['PUT'])
def admin_set_user_password(user_id):
    require_admin_user()
    body = request.get_json() or {}
    new_password = (body.get('newPassword') or '').strip()
    if len(new_password) < 8:
        return jsonify({"message": "New password must be at least 8 characters long."}), 400
    try:
        target_user_id = ObjectId(user_id)
    except Exception:
        return jsonify({"message": "Invalid userId."}), 400
    user_doc = users.find_one({"_id": target_user_id})
    if not user_doc:
        return jsonify({"message": "User not found."}), 404
    users.update_one({"_id": target_user_id}, {'$set': {"passwordHash": generate_password_hash(new_password)}})
    sessions.delete_many({"user_id": str(target_user_id)})
    return jsonify({"message": "Password updated."}), 200


@app.route('/api/admin/users/<user_id>', methods=['DELETE'])
def admin_delete_user(user_id):
    require_admin_user()
    try:
        target_user_id = ObjectId(user_id)
    except Exception:
        return jsonify({"message": "Invalid userId."}), 400
    user_doc = users.find_one({"_id": target_user_id})
    if not user_doc:
        return jsonify({"message": "User not found."}), 404
    orphaned = delete_user_account(user_doc)
    return jsonify({
        "message": "User deleted.",
        "orphanedStations": orphaned
    }), 200


@app.route('/api/admin/stations/<station_id>/owner', methods=['PUT'])
def admin_assign_station_owner(station_id):
    require_admin_user()
    body = request.get_json() or {}
    user_id_raw = (body.get('userId') or '').strip()
    email_raw = (body.get('email') or '').strip().lower()
    if not user_id_raw and not email_raw:
        return jsonify({"message": "userId or email is required."}), 400
    target_user = None
    if user_id_raw:
        try:
            target_user_id = ObjectId(user_id_raw)
        except Exception:
            return jsonify({"message": "Invalid userId."}), 400
        target_user = users.find_one({"_id": target_user_id})
    else:
        target_user = users.find_one({"email": email_raw})
    if not target_user:
        return jsonify({"message": "User not found."}), 404
    station = stations.find_one({"station_id": station_id}, {'_id': False})
    if not station:
        return jsonify({"message": "Station not found."}), 404
    stations.update_one({"station_id": station_id}, {'$set': {"ownerId": str(target_user["_id"])}})
    updated_station = stations.find_one({"station_id": station_id}, {'_id': False})
    return jsonify({"message": "Station owner updated.", "station": updated_station}), 200


@app.route('/api/admin/moderation', methods=['GET'])
def admin_list_moderation_queue():
    require_admin_user()
    pending = []
    for col in db.list_collection_names():
        if not col.startswith("movements_"):
            continue
        station_id = col[len("movements_"):]
        for movement in db[col].find({"moderation.status": "pending_review"}, {'_id': False}):
            movement["station_id"] = movement.get("station_id") or station_id
            pending.append(movement)
    pending.sort(key=lambda m: (m.get("moderation") or {}).get("flaggedAt") or datetime.min, reverse=True)
    return jsonify(pending), 200


@app.route('/api/admin/moderation/<station_id>/<movement_id>', methods=['POST'])
def admin_review_movement(station_id: str, movement_id: str):
    admin_user = require_admin_user()
    body = request.get_json() or {}
    decision = (body.get('decision') or '').strip().lower()
    if decision not in ('approved', 'rejected'):
        return jsonify({"message": "decision must be 'approved' or 'rejected'."}), 400
    new_status = "clear" if decision == "approved" else "rejected"
    result = db["movements_" + station_id].update_one(
        {"mov_id": movement_id},
        {'$set': {
            "moderation.status": new_status,
            "moderation.reviewedAt": datetime.utcnow(),
            "moderation.reviewedBy": str(admin_user["_id"]),
        }}
    )
    if result.matched_count == 0:
        return jsonify({"message": "Movement not found."}), 404
    updated = db["movements_" + station_id].find_one({"mov_id": movement_id}, {'_id': False})
    return jsonify({"message": "Reviewed.", "movement": updated}), 200

seed_nightly_statistics()

if __name__==('__main__'):
    app.run(host="0.0.0.0", debug=False)
