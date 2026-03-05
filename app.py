# School clubs backend — CSV only, no DB. Applications: local file or GCS bucket.
import csv
import io
import json
import os
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from flask import Flask, request, jsonify, Response
from flask_cors import CORS

app = Flask(__name__)
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
if not _cors_origins:
    _cors_origins = ["http://localhost:3000"]
CORS(app, origins=_cors_origins)

# Set GCS_APPLICATIONS_BUCKET in Cloud Run to store applications in a bucket (required there).
GCS_BUCKET = os.environ.get("GCS_APPLICATIONS_BUCKET", "").strip()

RATE_LIMIT_WINDOW = 60
RATE_LIMIT_GENERAL = 100
RATE_LIMIT_APPLY = 10
_rate_limit_store = defaultdict(list)

BASE = Path(__file__).resolve().parent
STUDENTS_PATH = BASE / "students.csv"
CLUBS_PATH = BASE / "clubs.csv"
APPLICATIONS_PATH = BASE / "applications.csv"
QUESTION_LABELS_PATH = BASE / "club_question_labels.csv"
APPLICATIONS_HEADER = "club_id,student_id,first_name,last_name,year,email,submitted_at,responses_json"
GCS_OBJECT_NAME = "applications.csv"

students = {}
clubs = {}
question_labels = {}  # (club_id, key) -> label for export CSV headers


def norm_key(key):
    return (key or "").replace("-", "_").strip().lower()


def load_students():
    global students
    students = {}
    with open(STUDENTS_PATH, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            sid = row["student_id"].strip()
            students[sid] = {
                "first_name": row["first_name"].strip(),
                "last_name": row["last_name"].strip(),
                "year": int(row["year"]),
            }


def load_clubs():
    global clubs
    clubs = {}
    with open(CLUBS_PATH, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cid = row["club_id"].strip()
            clubs[cid] = {
                "club_name": row["club_name"].strip(),
                "min_year": int(row["min_year"]),
                "max_year": int(row["max_year"]),
            }


def load_question_labels():
    global question_labels
    question_labels = {}
    if not QUESTION_LABELS_PATH.exists():
        return
    with open(QUESTION_LABELS_PATH, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cid = row["club_id"].strip()
            key = norm_key(row.get("response_key", ""))
            label = (row.get("question_label") or "").strip()
            if cid and key and label:
                question_labels[(cid, key)] = label


def _read_applications_content():
    if GCS_BUCKET:
        try:
            from google.cloud import storage
            client = storage.Client()
            bucket = client.bucket(GCS_BUCKET)
            blob = bucket.blob(GCS_OBJECT_NAME)
            if not blob.exists():
                return ""
            return blob.download_as_text(encoding="utf-8")
        except Exception:
            return ""
    if APPLICATIONS_PATH.exists():
        return APPLICATIONS_PATH.read_text(encoding="utf-8")
    return ""


def _write_applications_content(content: str):
    if GCS_BUCKET:
        from google.cloud import storage
        client = storage.Client()
        bucket = client.bucket(GCS_BUCKET)
        blob = bucket.blob(GCS_OBJECT_NAME)
        blob.upload_from_string(content, content_type="text/csv")
        return
    APPLICATIONS_PATH.write_text(content, encoding="utf-8")


def ensure_applications_file():
    content = _read_applications_content()
    if content.strip():
        return
    _write_applications_content(APPLICATIONS_HEADER + "\n")


def load_existing_applications():
    content = _read_applications_content()
    out = set()
    if not content.strip():
        return out
    for row in csv.DictReader(io.StringIO(content)):
        out.add((row.get("club_id", "").strip(), row.get("student_id", "").strip()))
    return out


def _rate_limit(max_per_window: int) -> bool:
    ip = request.remote_addr or "unknown"
    now = time.time()
    cutoff = now - RATE_LIMIT_WINDOW
    _rate_limit_store[ip] = [t for t in _rate_limit_store[ip] if t > cutoff]
    if len(_rate_limit_store[ip]) >= max_per_window:
        return False
    _rate_limit_store[ip].append(now)
    return True


@app.before_request
def check_rate_limit():
    if request.method == "OPTIONS":
        return None
    path = request.path or ""
    limit = RATE_LIMIT_APPLY if path.endswith("/apply") and request.method == "POST" else RATE_LIMIT_GENERAL
    if not _rate_limit(limit):
        return jsonify({"code": "RATE_LIMITED", "retry_after": RATE_LIMIT_WINDOW}), 429
    return None


@app.route("/")
@app.route("/api")
def api_info():
    return jsonify({
        "message": "Clubs API",
        "endpoints": {
            "GET /api/clubs": "List all clubs",
            "GET /api/students/<student_id>/applications": "List applications for a student",
            "POST /api/clubs/<club_id>/apply": "Submit application (body: student_id, responses)",
            "GET /api/applications/export": "Download applications CSV with question text as headers",
        },
    })


@app.route("/api/clubs", methods=["GET"])
def list_clubs():
    return jsonify([
        {"club_id": cid, "club_name": data["club_name"], "min_year": data["min_year"], "max_year": data["max_year"]}
        for cid, data in clubs.items()
    ])


@app.route("/api/clubs/<club_id>/questions", methods=["GET"])
def club_questions(club_id):
    club_id = club_id.strip()
    if club_id not in clubs:
        return jsonify({"code": "CLUB_NOT_FOUND"}), 404
    questions = [
        {"response_key": key, "question_label": label}
        for (cid, key), label in question_labels.items()
        if cid == club_id
    ]
    return jsonify({"club_id": club_id, "questions": questions})


@app.route("/api/students/<student_id>/applications", methods=["GET"])
def student_applications(student_id):
    student_id = (student_id or "").strip()
    if not student_id:
        return jsonify({"code": "INVALID_STUDENT_ID"}), 400
    ensure_applications_file()
    results = []
    content = _read_applications_content()
    if not content.strip():
        return jsonify(results)
    for row in csv.DictReader(io.StringIO(content)):
            if row.get("student_id", "").strip() != student_id:
                continue
            cid = row["club_id"].strip()
            try:
                responses = json.loads(row.get("responses_json") or "{}")
            except json.JSONDecodeError:
                responses = {}
            submitted_at = (row.get("submitted_at") or "").strip()
            if submitted_at and "Z" not in submitted_at and "+" not in submitted_at:
                submitted_at = submitted_at + "Z"  # ISO 8601
            club_name = clubs.get(cid, {}).get("club_name", cid) if cid else cid
            club_url = f"/clubs/{cid.replace('_', '-')}" if cid else None
            results.append({
                "club_id": cid,
                "club_name": club_name,
                "club_url": club_url,
                "student_id": student_id,
                "responses": responses,
                "submitted_at": submitted_at,
            })
    return jsonify(results)


@app.route("/api/clubs/<club_id>/apply", methods=["POST"])
def apply(club_id):
    club_id = club_id.strip()
    body = request.get_json(force=True, silent=True) or {}
    student_id = (body.get("student_id") or "").strip()
    responses = body.get("responses") or {}

    if not student_id:
        return jsonify({"code": "STUDENT_ID_NOT_FOUND"}), 404

    if student_id not in students:
        return jsonify({"code": "STUDENT_ID_NOT_FOUND"}), 404

    if club_id not in clubs:
        return jsonify({"code": "CLUB_NOT_FOUND"}), 404

    student = students[student_id]
    club = clubs[club_id]
    year = student["year"]
    if year < club["min_year"] or year > club["max_year"]:
        return jsonify({"code": "YEAR_NOT_ALLOWED"}), 403

    existing = load_existing_applications()
    if (club_id, student_id) in existing:
        return jsonify({"code": "ALREADY_APPLIED"}), 409

    email = f"{student_id}@student.amnuaysilpa.ac.th"
    submitted_at = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    responses_json = json.dumps(responses, ensure_ascii=False)

    ensure_applications_file()
    content = _read_applications_content()
    if not content.strip():
        content = APPLICATIONS_HEADER + "\n"
    buf = io.StringIO(content)
    rows = list(csv.reader(buf))
    new_row = [club_id, student_id, student["first_name"], student["last_name"], year, email, submitted_at, responses_json]
    rows.append(new_row)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerows(rows)
    _write_applications_content(out.getvalue())

    return jsonify({"code": "OK"})


@app.route("/api/applications/export", methods=["GET"])
def export_applications():
    # CSV with question labels as column headers (from club_question_labels.csv)
    ensure_applications_file()
    content = _read_applications_content()
    if not content.strip():
        return Response(
            "club_id,student_id,first_name,last_name,year,email,submitted_at\n",
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=applications_export.csv"},
        )
    fixed_cols = ["club_id", "student_id", "first_name", "last_name", "year", "email", "submitted_at"]
    rows_data = []
    response_headers_set = set()
    for row in csv.DictReader(io.StringIO(content)):
        club_id = row["club_id"].strip()
        try:
            responses = json.loads(row.get("responses_json") or "{}")
        except json.JSONDecodeError:
            responses = {}
        row_info = {
            "fixed": [row.get(c, "") for c in fixed_cols],
            "club_id": club_id,
            "responses": responses,
            "value_by_label": {},
        }
        for key, value in responses.items():
            label = question_labels.get((club_id, norm_key(key)), key)
            response_headers_set.add(label)
            row_info["value_by_label"][label] = value
        rows_data.append(row_info)
    response_columns = sorted(response_headers_set)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(fixed_cols + response_columns)
    for row_info in rows_data:
        w.writerow(
            row_info["fixed"] + [row_info["value_by_label"].get(col, "") for col in response_columns]
        )
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=applications_export.csv"},
    )


if __name__ == "__main__":
    load_students()
    load_clubs()
    load_question_labels()
    ensure_applications_file()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
