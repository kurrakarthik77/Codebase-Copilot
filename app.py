import os
import re
import sys
import uuid
import zipfile
import tempfile
import sqlite3
import secrets
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, Optional
from functools import wraps
from contextlib import contextmanager
from urllib.parse import urlparse, parse_qs

import requests
from flask import Flask, render_template, request, jsonify, send_file, Response, session, redirect, url_for, flash, g
from werkzeug.security import generate_password_hash, check_password_hash

from agents.repository_agent import RepositoryAgent
from agents.code_understanding_agent import CodeUnderstandingAgent
from agents.bug_detection_agent import BugDetectionAgent
from agents.code_review_agent import CodeReviewAgent
from agents.documentation_agent import DocumentationAgent
from agents.improvement_agent import ImprovementAgent
import supabase_store

app = Flask(__name__)

# In-memory storage for analysis results and file directories
ANALYSIS_CACHE: Dict[str, Dict[str, Any]] = {}
ANALYSIS_DIRS: Dict[str, str] = {}
ANALYSIS_OWNERS: Dict[str, Any] = {}

MAX_ZIP_SIZE_BYTES = int(os.getenv("MAX_REPO_ZIP_MB", "250")) * 1024 * 1024  # configurable; default 250 MB
MAX_FILES_EXTRACTED = int(os.getenv("MAX_FILES_EXTRACTED", "2000"))

BASE_DIR = Path(__file__).resolve().parent
SAMPLE_REPO_DIR = BASE_DIR / "sample_repo"


def _load_local_env() -> None:
    """Load key=value pairs from .env when running locally."""
    env_file = BASE_DIR / ".env"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_local_env()


def _resolve_secret_key() -> str:
    """Return a stable session secret across restarts and serverless instances."""
    explicit = os.getenv("SECRET_KEY", "").strip()
    if explicit:
        return explicit
    seed = f"{os.getenv('SUPABASE_URL', '')}:{os.getenv('SUPABASE_KEY', '')}"
    if seed != ":":
        return hashlib.sha256(f"codebase-copilot-session:{seed}".encode("utf-8")).hexdigest()
    return secrets.token_hex(32)


MIN_PASSWORD_LENGTH = 8

app.config.update(
    SECRET_KEY=_resolve_secret_key(),
    DATABASE=os.getenv("DATABASE_PATH") or str(BASE_DIR / "instance" / "codebase_copilot.sqlite3"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SEND_FILE_MAX_AGE_DEFAULT=86400,
)


@app.after_request
def add_static_cache_headers(response: Response) -> Response:
    """Cache static assets in browsers to speed up page loads and refreshes."""
    if request.path.startswith("/static/") and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    return response


def get_db() -> sqlite3.Connection:
    """Open a row-oriented connection to the configured SQLite database."""
    database_path = Path(app.config["DATABASE"])
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(database_path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def db_connection():
    connection = get_db()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db() -> None:
    """Create account and private analysis-history tables if needed."""
    if supabase_store.is_configured():
        return
    with db_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS analysis_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                analysis_id TEXT NOT NULL,
                repo_name TEXT NOT NULL,
                repo_url TEXT NOT NULL,
                analyzed_at TEXT NOT NULL,
                stats_json TEXT NOT NULL,
                UNIQUE(user_id, analysis_id)
            );
            CREATE INDEX IF NOT EXISTS idx_analysis_history_user_date
                ON analysis_history(user_id, analyzed_at DESC);
            """
        )
        existing_history_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(analysis_history)")
        }
        if "result_json" not in existing_history_columns:
            connection.execute("ALTER TABLE analysis_history ADD COLUMN result_json TEXT")
        if "repo_dir" not in existing_history_columns:
            connection.execute("ALTER TABLE analysis_history ADD COLUMN repo_dir TEXT")


def csrf_token() -> str:
    """Return a session-bound token used to protect state-changing requests."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.context_processor
def inject_template_security_context():
    return {"csrf_token": csrf_token, "current_user": g.get("user")}


@app.before_request
def load_logged_in_user():
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        if supabase_store.is_configured():
            if not session.get("sb_access_token"):
                session.clear()
                return
            cached_user = session.get("sb_user")
            if isinstance(cached_user, dict) and cached_user.get("id") == user_id:
                g.user = cached_user
                return
            profile = supabase_store.get_profile(str(user_id), session)
            if profile:
                session["sb_user"] = profile
                g.user = profile
            else:
                session.clear()
            return
        with db_connection() as connection:
            g.user = connection.execute(
                "SELECT id, full_name, email, username FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if g.user is None:
            session.clear()


@app.before_request
def protect_state_changes():
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if request.path.startswith("/api/") and g.user is None:
        return None
    supplied_token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected_token = session.get("_csrf_token", "")
    if not expected_token or not supplied_token or not hmac.compare_digest(expected_token, supplied_token):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Your session token is missing or expired. Refresh the page and try again."}), 400
        return "Invalid or missing form security token. Refresh the page and try again.", 400
    return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Please log in to access this resource."}), 401
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


def analysis_is_owned(analysis_id: str) -> bool:
    if not g.user:
        return False
    owner_id = ANALYSIS_OWNERS.get(analysis_id)
    if owner_id == g.user["id"]:
        return True
    if supabase_store.is_configured():
        row = supabase_store.get_analysis_by_analysis_id(str(g.user["id"]), analysis_id, session)
        if not row:
            return False
        ANALYSIS_OWNERS[analysis_id] = g.user["id"]
        if analysis_id not in ANALYSIS_CACHE and row.get("result_json"):
            try:
                ANALYSIS_CACHE[analysis_id] = json.loads(row["result_json"])
            except (json.JSONDecodeError, TypeError):
                pass
        return True
    with db_connection() as connection:
        return connection.execute(
            "SELECT 1 FROM analysis_history WHERE analysis_id = ? AND user_id = ?",
            (analysis_id, g.user["id"]),
        ).fetchone() is not None


def save_analysis_history(analysis_id: str, repo_name: str, repo_url: str, results: Dict[str, Any]) -> None:
    repo_stats = results.get("repository_analysis", {})
    metadata = results.get("github_metadata", {})
    stats = {
        "total_files": repo_stats.get("total_files", 0),
        "total_folders": repo_stats.get("total_folders", 0),
        "total_lines": repo_stats.get("total_code_lines", 0),
        "stars": metadata.get("stars"),
        "forks": metadata.get("forks"),
        "open_issues": metadata.get("open_issues"),
        "primary_language": metadata.get("primary_language"),
        "detected_languages": metadata.get("languages"),
        "default_branch": metadata.get("default_branch"),
        "description": metadata.get("description"),
        "owner": metadata.get("owner"),
        "total_commits": metadata.get("total_commits"),
        "created_at": metadata.get("created_at"),
        "updated_at": metadata.get("updated_at"),
        "analysis_status": "completed",
    }
    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    analyzed_at = datetime.now(timezone.utc).isoformat()
    stats_json = json.dumps(stats)
    result_json = json.dumps(results)
    if supabase_store.is_configured():
        supabase_store.save_analysis_history(
            str(g.user["id"]),
            analysis_id,
            repo_name,
            repo_url,
            analyzed_at,
            stats_json,
            result_json,
            repo_dir,
            session,
        )
        return
    with db_connection() as connection:
        connection.execute(
            """
            INSERT INTO analysis_history
                (user_id, analysis_id, repo_name, repo_url, analyzed_at, stats_json, result_json, repo_dir)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, analysis_id) DO UPDATE SET
                repo_name=excluded.repo_name, repo_url=excluded.repo_url,
                analyzed_at=excluded.analyzed_at, stats_json=excluded.stats_json,
                result_json=excluded.result_json, repo_dir=excluded.repo_dir
            """,
            (
                g.user["id"],
                analysis_id,
                repo_name,
                repo_url,
                analyzed_at,
                stats_json,
                result_json,
                repo_dir,
            ),
        )


init_db()


def load_persisted_analysis_cache() -> None:
    """Restore saved analysis payloads and ownership after a Flask restart."""
    if supabase_store.is_configured():
        return
    with db_connection() as connection:
        rows = connection.execute(
            "SELECT user_id, analysis_id, result_json, repo_dir FROM analysis_history "
            "WHERE result_json IS NOT NULL"
        ).fetchall()
    for row in rows:
        try:
            results = json.loads(row["result_json"])
            ANALYSIS_OWNERS[row["analysis_id"]] = row["user_id"]
            ANALYSIS_CACHE[row["analysis_id"]] = results
            if row["repo_dir"] and os.path.isdir(row["repo_dir"]):
                ANALYSIS_DIRS[row["analysis_id"]] = row["repo_dir"]
        except (json.JSONDecodeError, TypeError):
            continue


load_persisted_analysis_cache()

def parse_github_url(url: str) -> Optional[Dict[str, str]]:
    """
    Validate and extract owner and repo from a GitHub URL or shorthand.
    Supports:
      - https://github.com/owner/repo
      - https://github.com/owner/repo.git
      - github.com/owner/repo
      - owner/repo
    """
    clean = url.strip()
    if clean.endswith(".git"):
        clean = clean[:-4]

    # Pattern for https://github.com/owner/repo or github.com/owner/repo
    pattern = r'^(?:https?:\/\/)?(?:www\.)?github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)(?:\/.*)?$'
    match = re.match(pattern, clean)
    if match:
        return {"owner": match.group(1), "repo": match.group(2)}

    # Shorthand: owner/repo
    shorthand_pattern = r'^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)$'
    match_short = re.match(shorthand_pattern, clean)
    if match_short:
        return {"owner": match_short.group(1), "repo": match_short.group(2)}

    return None


def fetch_github_metadata(owner: str, repo: str) -> Dict[str, Any]:
    """Fetch public repository metadata; unavailable optional fields remain null."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Codebase-Copilot-Static-Analyzer/1.0",
    }
    response = requests.get(
        f"https://api.github.com/repos/{owner}/{repo}",
        headers=headers,
        timeout=15,
    )
    if response.status_code == 404:
        raise ValueError(f"Repository `{owner}/{repo}` not found or is private. Please verify the URL.")
    if response.status_code == 403:
        raise ValueError("GitHub API rate limit reached. Please try again later.")
    response.raise_for_status()
    repository = response.json()

    languages = None
    try:
        languages_response = requests.get(
            repository["languages_url"], headers=headers, timeout=15
        )
        if languages_response.ok:
            languages = languages_response.json()
    except requests.exceptions.RequestException:
        pass

    total_commits = None
    try:
        commits_response = requests.get(
            f"https://api.github.com/repos/{owner}/{repo}/commits",
            params={"per_page": 1},
            headers=headers,
            timeout=15,
        )
        if commits_response.ok:
            if not commits_response.json():
                total_commits = 0
            else:
                last_link = next(
                    (part for part in commits_response.headers.get("Link", "").split(",")
                     if 'rel="last"' in part),
                    None,
                )
                if last_link:
                    page_url = last_link.split(";", 1)[0].strip().strip("<>")
                    page = parse_qs(urlparse(page_url).query).get("page", [None])[0]
                    if page and page.isdigit():
                        total_commits = int(page)
                else:
                    total_commits = 1
    except requests.exceptions.RequestException:
        pass

    return {
        "name": repository.get("name"),
        "owner": (repository.get("owner") or {}).get("login"),
        "url": repository.get("html_url"),
        "description": repository.get("description"),
        "primary_language": repository.get("language"),
        "languages": languages,
        "stars": repository.get("stargazers_count"),
        "forks": repository.get("forks_count"),
        "open_issues": repository.get("open_issues_count"),
        "default_branch": repository.get("default_branch"),
        "updated_at": repository.get("updated_at"),
        "created_at": repository.get("created_at"),
        "total_commits": total_commits,
    }


def download_github_repo(owner: str, repo: str) -> str:
    """
    Safely download and extract public GitHub repository zip archive.
    Enforces size limits and prevents Zip Slip directory traversal.
    """
    headers = {
        "User-Agent": "Codebase-Copilot-Static-Analyzer/1.0",
        "Accept": "application/vnd.github.v3+json"
    }

    # Try default branches: main, then master
    branches_to_try = ["main", "master"]
    zip_resp = None
    last_status = None

    for branch in branches_to_try:
        url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
        try:
            resp = requests.get(url, headers=headers, stream=True, timeout=15)
            last_status = resp.status_code
            if resp.status_code == 200:
                zip_resp = resp
                break
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Network error connecting to GitHub: {str(e)}")

    # Fallback to GitHub API zipball if direct branches failed
    if not zip_resp:
        api_url = f"https://api.github.com/repos/{owner}/{repo}/zipball"
        try:
            resp = requests.get(api_url, headers=headers, stream=True, timeout=15)
            last_status = resp.status_code
            if resp.status_code == 200:
                zip_resp = resp
        except requests.exceptions.RequestException:
            pass

    if not zip_resp:
        if last_status == 404:
            raise ValueError(f"Repository `{owner}/{repo}` not found or is private. Please verify the URL.")
        elif last_status == 403:
            raise ValueError(f"GitHub access limit reached (HTTP 403). Try analyzing our built-in sample repository.")
        else:
            raise ValueError(f"Could not download repository `{owner}/{repo}` (HTTP {last_status}).")

    # Download with size limit check
    temp_zip = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    downloaded_size = 0
    try:
        for chunk in zip_resp.iter_content(chunk_size=65536):
            if chunk:
                downloaded_size += len(chunk)
                if downloaded_size > MAX_ZIP_SIZE_BYTES:
                    raise ValueError(f"Repository archive exceeds the configured {MAX_ZIP_SIZE_BYTES // (1024*1024)} MB limit. Increase MAX_REPO_ZIP_MB if needed.")
                temp_zip.write(chunk)
        temp_zip.close()

        # Safe extraction directory
        extract_dir = tempfile.mkdtemp(prefix=f"copilot_{owner}_{repo}_")

        with zipfile.ZipFile(temp_zip.name, 'r') as z:
            # Check for zip bomb / member count
            members = z.namelist()
            if len(members) > MAX_FILES_EXTRACTED * 4:
                # Bound archive metadata/extraction work while allowing larger repositories
                members = members[:MAX_FILES_EXTRACTED * 4]

            for member in members:
                # Prevent Zip Slip directory traversal
                member_path = Path(os.path.abspath(os.path.join(extract_dir, member)))
                if os.path.commonpath([os.path.abspath(extract_dir), str(member_path)]) != os.path.abspath(extract_dir):
                    continue  # Skip unsafe path traversal
                z.extract(member, extract_dir)

        # Locate root directory inside extracted zip (GitHub zips have a single root folder)
        entries = [os.path.join(extract_dir, d) for d in os.listdir(extract_dir)]
        if len(entries) == 1 and os.path.isdir(entries[0]):
            target_repo_dir = entries[0]
        else:
            target_repo_dir = extract_dir

        return target_repo_dir

    finally:
        if os.path.exists(temp_zip.name):
            try:
                os.remove(temp_zip.name)
            except OSError:
                pass

def run_all_agents(repo_name: str, repo_path: str) -> Dict[str, Any]:
    """Execute all 6 agents sequentially and gather insights."""
    # 1. Repository Analysis Agent
    repo_agent = RepositoryAgent(max_files=MAX_FILES_EXTRACTED)
    repo_data = repo_agent.analyze(repo_path)

    # 2. Code Understanding Agent
    understanding_agent = CodeUnderstandingAgent()
    understanding_data = understanding_agent.analyze(repo_path, repo_data["files"])

    # 3. Bug Detection Agent
    bug_agent = BugDetectionAgent()
    bug_data = bug_agent.analyze(repo_path, repo_data["files"])

    # 4. Code Review Agent
    review_agent = CodeReviewAgent()
    review_data = review_agent.analyze(repo_path, repo_data["files"])

    # 5. Documentation Generation Agent
    doc_agent = DocumentationAgent()
    doc_data = doc_agent.generate(
        repo_name=repo_name,
        repo_data=repo_data,
        understanding_data=understanding_data,
        bug_data=bug_data,
        review_data=review_data
    )

    # 6. Code Improvement Agent
    improvement_agent = ImprovementAgent()
    improvement_data = improvement_agent.analyze(repo_path, repo_data["files"])

    return {
        "repo_name": repo_name,
        "repository_analysis": repo_data,
        "code_understanding": understanding_data,
        "bug_detection": bug_data,
        "code_review": review_data,
        "documentation": doc_data,
        "code_improvement": improvement_data
    }

# ----------------- FLASK ROUTES -----------------

@app.route("/")
def home():
    """Render home landing page."""
    return render_template("index.html")

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(url_for("dashboard"))
    errors = []
    values = {"full_name": "", "email": "", "username": ""}
    if request.method == "POST":
        values = {
            "full_name": request.form.get("full_name", "").strip(),
            "email": request.form.get("email", "").strip().lower(),
            "username": request.form.get("username", "").strip(),
        }
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        if not values["full_name"] or len(values["full_name"]) > 120:
            errors.append("Enter your full name (up to 120 characters).")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"]) or len(values["email"]) > 254:
            errors.append("Enter a valid email address.")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", values["username"]):
            errors.append("Username must be 3–30 characters using letters, numbers, or underscores.")
        if len(password) < MIN_PASSWORD_LENGTH or len(password) > 128:
            errors.append(f"Password must be between {MIN_PASSWORD_LENGTH} and 128 characters.")
        if password != confirm_password:
            errors.append("Passwords do not match.")

        if not errors:
            if supabase_store.is_configured():
                if supabase_store.resolve_login_email(values["username"]):
                    errors.append("This username is already taken.")
                else:
                    result = supabase_store.signup_user(
                        values["full_name"],
                        values["email"],
                        values["username"],
                        password,
                    )
                    if result.get("ok"):
                        if result.get("access_token"):
                            return _complete_supabase_login(result, values["email"], "")
                        flash("Account created! Please check your email to confirm, then log in.", "success")
                        return redirect(url_for("login"))
                    code = (result.get("code") or "").lower()
                    err_msg = result.get("error") or "Could not create account."
                    if "already" in err_msg.lower() or "exists" in code:
                        errors.append("An account with this email address already exists.")
                    elif "rate_limit" in code or "rate limit" in err_msg.lower():
                        errors.append(
                            "Supabase email rate limit reached (2 confirmation emails/hour on the default tier). "
                            "Please log in with your existing account, or disable 'Confirm email' in Supabase Dashboard -> Authentication -> Providers -> Email."
                        )
                    else:
                        errors.append(err_msg)
            else:
                password_hash = generate_password_hash(password, method="scrypt")
                try:
                    with db_connection() as connection:
                        connection.execute(
                            """
                            INSERT INTO users (full_name, email, username, password_hash, created_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                values["full_name"],
                                values["email"],
                                values["username"],
                                password_hash,
                                datetime.now(timezone.utc).isoformat(),
                            ),
                        )
                    flash("Your account is ready. Please log in.", "success")
                    return redirect(url_for("login"))
                except sqlite3.IntegrityError:
                    with db_connection() as connection:
                        email_exists = connection.execute(
                            "SELECT 1 FROM users WHERE email = ? COLLATE NOCASE",
                            (values["email"],),
                        ).fetchone()
                        username_exists = connection.execute(
                            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE",
                            (values["username"],),
                        ).fetchone()
                    if email_exists:
                        errors.append("An account with this email address already exists.")
                    if username_exists:
                        errors.append("This username is already taken.")
    return render_template("signup.html", errors=errors, values=values)

def _lookup_local_user(identifier: str, password: str) -> Optional[sqlite3.Row]:
    """Check if a legacy local SQLite user exists with matching credentials."""
    db_path = Path(app.config["DATABASE"])
    if not db_path.is_file():
        return None
    try:
        with db_connection() as connection:
            user = connection.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE OR username = ? COLLATE NOCASE",
                (identifier, identifier),
            ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            return user
    except sqlite3.Error:
        return None
    return None


def _complete_supabase_login(auth_res: Dict[str, Any], email: str, next_url: str):
    """Populate Flask session from a successful Supabase Auth response and redirect."""
    auth_user = auth_res.get("user") or {}
    user_id = auth_user.get("id")
    session.clear()
    session["user_id"] = user_id
    session["sb_access_token"] = auth_res.get("access_token")
    session["sb_refresh_token"] = auth_res.get("refresh_token")
    profile = supabase_store.get_profile(str(user_id), session) if user_id else None
    if not profile:
        meta = auth_user.get("user_metadata") or {}
        profile = {
            "id": user_id,
            "full_name": meta.get("full_name", ""),
            "email": auth_user.get("email", email),
            "username": meta.get("username", (email or "").split("@")[0]),
        }
    session["sb_user"] = profile
    csrf_token()
    if request.form.get("remember_me") == "on":
        session.permanent = True
    if next_url.startswith("/") and not next_url.startswith("//") and "\\" not in next_url:
        return redirect(next_url)
    return redirect(url_for("dashboard"))


@app.route("/login", methods=["GET", "POST"])
@app.route("/login/", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    error = None
    identifier = ""
    next_url = request.args.get("next", "")
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")
        if supabase_store.is_configured():
            email = identifier.lower() if "@" in identifier else supabase_store.resolve_login_email(identifier)
            auth_res = supabase_store.login_with_password(email, password) if email else {"ok": False, "code": ""}
            if auth_res.get("ok"):
                return _complete_supabase_login(auth_res, email or "", next_url)
            if (auth_res.get("code") or "").lower() == "email_not_confirmed":
                error = "Please confirm your email address before logging in (check your inbox)."
            else:
                # Fallback: migrate legacy local SQLite account into Supabase Auth on first login
                legacy_user = _lookup_local_user(identifier, password)
                if legacy_user:
                    migrated = supabase_store.signup_user(
                        legacy_user["full_name"],
                        legacy_user["email"],
                        legacy_user["username"],
                        password,
                    )
                    if migrated.get("ok"):
                        if migrated.get("access_token"):
                            return _complete_supabase_login(migrated, legacy_user["email"], next_url)
                        flash("Your account was migrated. Please check your email to confirm, then log in.", "success")
                        return redirect(url_for("login"))
                    retry_res = supabase_store.login_with_password(legacy_user["email"], password)
                    if retry_res.get("ok"):
                        return _complete_supabase_login(retry_res, legacy_user["email"], next_url)
                    if (retry_res.get("code") or "").lower() == "email_not_confirmed":
                        error = "Please confirm your email address before logging in (check your inbox)."
                    else:
                        error = "Email/username or password is incorrect."
                else:
                    error = "Email/username or password is incorrect."
        else:
            with db_connection() as connection:
                user = connection.execute(
                    "SELECT * FROM users WHERE email = ? COLLATE NOCASE OR username = ? COLLATE NOCASE",
                    (identifier, identifier),
                ).fetchone()
            if user and check_password_hash(user["password_hash"], password):
                session.clear()
                session["user_id"] = user["id"]
                csrf_token()
                if request.form.get("remember_me") == "on":
                    session.permanent = True
                if next_url.startswith("/") and not next_url.startswith("//") and "\\" not in next_url:
                    return redirect(next_url)
                return redirect(url_for("dashboard"))
            error = "Email/username or password is incorrect."
    return render_template("login.html", error=error, identifier=identifier, next_url=next_url)

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("home"))

@app.route("/dashboard")
@login_required
def dashboard():
    """Render the account dashboard or an individual repository analysis."""
    analysis_id = request.args.get("id")
    if analysis_id:
        if not analysis_is_owned(analysis_id):
            return redirect(url_for("dashboard"))
        return render_template("dashboard.html")
    if supabase_store.is_configured():
        rows, total_count = supabase_store.list_analysis_history_with_count(str(g.user["id"]), session, limit=20)
    else:
        with db_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, analysis_id, repo_name, repo_url, analyzed_at, stats_json
                FROM analysis_history WHERE user_id = ? ORDER BY analyzed_at DESC LIMIT 20
                """,
                (g.user["id"],),
            ).fetchall()
            total_count = connection.execute(
                "SELECT COUNT(*) AS count FROM analysis_history WHERE user_id = ?",
                (g.user["id"],),
            ).fetchone()["count"]
    history = []
    for row in rows:
        item = dict(row)
        item["stats"] = json.loads(item.pop("stats_json"))
        item["analyzed_at"] = datetime.fromisoformat(item["analyzed_at"]).astimezone().strftime("%b %d, %Y · %I:%M %p")
        item["available"] = supabase_store.is_configured() or ANALYSIS_OWNERS.get(item["analysis_id"]) == g.user["id"]
        history.append(item)
    return render_template("account_dashboard.html", history=history, total_count=total_count)


@app.route("/history")
@login_required
def repository_history():
    """Display a searchable, filterable repository-history page."""
    search = request.args.get("q", "").strip()
    language = request.args.get("language", "").strip()
    sort = request.args.get("sort", "newest")
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = 12

    if supabase_store.is_configured():
        rows = supabase_store.list_analysis_history(str(g.user["id"]), session)
    else:
        with db_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, analysis_id, repo_name, repo_url, analyzed_at, stats_json
                FROM analysis_history WHERE user_id = ? ORDER BY analyzed_at DESC
                """,
                (g.user["id"],),
            ).fetchall()

    history = []
    languages = set()
    for row in rows:
        item = dict(row)
        item["stats"] = json.loads(item.pop("stats_json"))
        primary_language = item["stats"].get("primary_language")
        if primary_language:
            languages.add(primary_language)
        item["_sort_at"] = item["analyzed_at"]
        item["analyzed_at"] = datetime.fromisoformat(item["analyzed_at"]).astimezone().strftime("%b %d, %Y · %I:%M %p")
        item["available"] = supabase_store.is_configured() or item["analysis_id"] in ANALYSIS_CACHE
        history.append(item)

    if search:
        needle = search.lower()
        history = [item for item in history if needle in item["repo_name"].lower()]
    if language:
        history = [
            item for item in history
            if item["stats"].get("primary_language") == language
        ]
    history.sort(
        key=lambda item: item["_sort_at"],
        reverse=(sort == "newest"),
    )
    total = len(history)
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, pages)
    offset = (page - 1) * per_page
    return render_template(
        "repository_history.html",
        history=history[offset:offset + per_page],
        total=total,
        languages=sorted(languages),
        search=search,
        language=language,
        sort=sort,
        page=page,
        pages=pages,
    )


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    errors = []
    success = None
    if request.method == "POST":
        action = request.form.get("action", "profile")
        if supabase_store.is_configured():
            if action == "password":
                current_password = request.form.get("current_password", "")
                new_password = request.form.get("new_password", "")
                confirm_password = request.form.get("confirm_password", "")
                verify = supabase_store.login_with_password(g.user["email"], current_password)
                if not verify.get("ok"):
                    errors.append("Your current password is incorrect.")
                elif len(new_password) < MIN_PASSWORD_LENGTH or len(new_password) > 128:
                    errors.append(f"New password must be between {MIN_PASSWORD_LENGTH} and 128 characters.")
                elif new_password != confirm_password:
                    errors.append("New passwords do not match.")
                else:
                    ok, err = supabase_store.update_auth_user(session, password=new_password)
                    if ok:
                        success = "Password changed successfully."
                    else:
                        errors.append(err or "Could not update password.")
            else:
                full_name = request.form.get("full_name", "").strip()
                email = request.form.get("email", "").strip().lower()
                username = request.form.get("username", "").strip()
                if not full_name or len(full_name) > 120:
                    errors.append("Enter a valid full name.")
                if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
                    errors.append("Enter a valid email address.")
                if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", username):
                    errors.append("Username must be 3–30 characters using letters, numbers, or underscores.")
                if not errors:
                    ok, err = supabase_store.update_profile(str(g.user["id"]), full_name, email, username, session)
                    if ok:
                        if email != g.user.get("email"):
                            supabase_store.update_auth_user(session, email=email)
                        success = "Profile updated successfully."
                    else:
                        errors.append(err or "Could not update profile.")
        else:
            with db_connection() as connection:
                if action == "password":
                    current_password = request.form.get("current_password", "")
                    new_password = request.form.get("new_password", "")
                    confirm_password = request.form.get("confirm_password", "")
                    user = connection.execute(
                        "SELECT password_hash FROM users WHERE id = ?", (g.user["id"],)
                    ).fetchone()
                    if not user or not check_password_hash(user["password_hash"], current_password):
                        errors.append("Your current password is incorrect.")
                    elif len(new_password) < 12 or len(new_password) > 128:
                        errors.append("New password must be between 12 and 128 characters.")
                    elif new_password != confirm_password:
                        errors.append("New passwords do not match.")
                    else:
                        connection.execute(
                            "UPDATE users SET password_hash = ? WHERE id = ?",
                            (generate_password_hash(new_password, method="scrypt"), g.user["id"]),
                        )
                        success = "Password changed successfully."
                else:
                    full_name = request.form.get("full_name", "").strip()
                    email = request.form.get("email", "").strip().lower()
                    username = request.form.get("username", "").strip()
                    if not full_name or len(full_name) > 120:
                        errors.append("Enter a valid full name.")
                    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
                        errors.append("Enter a valid email address.")
                    if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", username):
                        errors.append("Username must be 3–30 characters using letters, numbers, or underscores.")
                    if not errors:
                        try:
                            connection.execute(
                                "UPDATE users SET full_name = ?, email = ?, username = ? WHERE id = ?",
                                (full_name, email, username, g.user["id"]),
                            )
                            success = "Profile updated successfully."
                        except sqlite3.IntegrityError:
                            errors.append("That email address or username is already in use.")
    if supabase_store.is_configured():
        user = supabase_store.get_profile(str(g.user["id"]), session) or g.user
        session["sb_user"] = user
        total_count = supabase_store.count_analysis_history(str(g.user["id"]), session)
    else:
        with db_connection() as connection:
            user = connection.execute(
                "SELECT id, full_name, email, username, created_at FROM users WHERE id = ?",
                (g.user["id"],),
            ).fetchone()
            total_count = connection.execute(
                "SELECT COUNT(*) AS count FROM analysis_history WHERE user_id = ?",
                (g.user["id"],),
            ).fetchone()["count"]
    g.user = user
    return render_template("profile.html", user=user, total_count=total_count, errors=errors, success=success)

@app.route("/history/<int:history_id>/open")
@login_required
def open_history(history_id: int):
    if supabase_store.is_configured():
        row = supabase_store.get_analysis_by_history_id(str(g.user["id"]), history_id, session)
        if row is None:
            return redirect(url_for("dashboard"))
        if row.get("result_json"):
            try:
                ANALYSIS_CACHE[row["analysis_id"]] = json.loads(row["result_json"])
                ANALYSIS_OWNERS[row["analysis_id"]] = g.user["id"]
                return redirect(url_for("dashboard", id=row["analysis_id"]))
            except (json.JSONDecodeError, TypeError):
                pass
        if not row.get("repo_url"):
            return redirect(url_for("home", sample="1"))
        return redirect(url_for("home", analyze=row["repo_url"]))
    with db_connection() as connection:
        row = connection.execute(
            "SELECT analysis_id, repo_url FROM analysis_history WHERE id = ? AND user_id = ?",
            (history_id, g.user["id"]),
        ).fetchone()
    if row is None:
        return redirect(url_for("dashboard"))
    if ANALYSIS_OWNERS.get(row["analysis_id"]) == g.user["id"]:
        return redirect(url_for("dashboard", id=row["analysis_id"]))
    if not row["repo_url"]:
        return redirect(url_for("home", sample="1"))
    return redirect(url_for("home", analyze=row["repo_url"]))

@app.route("/history/<int:history_id>/delete", methods=["POST"])
@login_required
def delete_history(history_id: int):
    if supabase_store.is_configured():
        deleted = supabase_store.delete_analysis_by_history_id(str(g.user["id"]), history_id, session)
        if not deleted:
            return jsonify({"error": "Saved repository not found."}), 404
        analysis_id = deleted["analysis_id"]
        ANALYSIS_CACHE.pop(analysis_id, None)
        ANALYSIS_DIRS.pop(analysis_id, None)
        ANALYSIS_OWNERS.pop(analysis_id, None)
        flash("Repository removed from your analysis history.", "success")
        return redirect(url_for("dashboard"))
    with db_connection() as connection:
        row = connection.execute(
            "SELECT analysis_id FROM analysis_history WHERE id = ? AND user_id = ?",
            (history_id, g.user["id"]),
        ).fetchone()
        result = connection.execute(
            "DELETE FROM analysis_history WHERE id = ? AND user_id = ?",
            (history_id, g.user["id"]),
        )
    if row:
        analysis_id = row["analysis_id"]
        ANALYSIS_CACHE.pop(analysis_id, None)
        ANALYSIS_DIRS.pop(analysis_id, None)
        ANALYSIS_OWNERS.pop(analysis_id, None)
    if result.rowcount == 0:
        return jsonify({"error": "Saved repository not found."}), 404
    flash("Repository removed from your analysis history.", "success")
    return redirect(url_for("dashboard"))

@app.route("/api/analyze", methods=["POST"])
@login_required
def analyze():
    """Analyze a public GitHub repository."""
    data = request.get_json() or {}
    url = data.get("repo_url", "").strip()

    if not url:
        return jsonify({"error": "Please provide a valid GitHub repository URL."}), 400

    parsed = parse_github_url(url)
    if not parsed:
        return jsonify({
            "error": "Invalid GitHub repository URL format. Example: https://github.com/pallets/flask or owner/repo"
        }), 400

    owner = parsed["owner"]
    repo = parsed["repo"]
    repo_name = f"{owner}/{repo}"

    try:
        github_metadata = fetch_github_metadata(owner, repo)
        extracted_path = download_github_repo(owner, repo)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    except requests.exceptions.RequestException as e:
        return jsonify({"error": f"Could not retrieve repository information from GitHub: {str(e)}"}), 502
    except Exception as e:
        return jsonify({"error": f"An unexpected error occurred while fetching repo: {str(e)}"}), 500

    try:
        analysis_id = str(uuid.uuid4())
        results = run_all_agents(repo_name, extracted_path)
        results["github_metadata"] = github_metadata
        github_metadata["total_files"] = results["repository_analysis"]["total_files"]
        github_metadata["total_folders"] = results["repository_analysis"]["total_folders"]
        github_metadata["total_lines_of_code"] = results["repository_analysis"]["total_code_lines"]

        # Store in cache
        ANALYSIS_CACHE[analysis_id] = results
        ANALYSIS_DIRS[analysis_id] = extracted_path
        ANALYSIS_OWNERS[analysis_id] = g.user["id"]
        save_analysis_history(analysis_id, repo_name, github_metadata["url"] or f"https://github.com/{owner}/{repo}", results)

        return jsonify({
            "status": "success",
            "analysis_id": analysis_id,
            "data": results
        })
    except Exception as e:
        return jsonify({"error": f"Analysis execution failed: {str(e)}"}), 500

@app.route("/api/analyze-sample", methods=["POST"])
@login_required
def analyze_sample():
    """Analyze the built-in demo sample repository instantly without network requests."""
    try:
        sample_path = str(SAMPLE_REPO_DIR)
        repo_name = "demo-user/ecommerce-microservice"
        analysis_id = str(uuid.uuid4())

        results = run_all_agents(repo_name, sample_path)
        ANALYSIS_CACHE[analysis_id] = results
        ANALYSIS_DIRS[analysis_id] = sample_path
        ANALYSIS_OWNERS[analysis_id] = g.user["id"]
        save_analysis_history(
            analysis_id,
            repo_name,
            "",
            results,
        )

        return jsonify({
            "status": "success",
            "analysis_id": analysis_id,
            "data": results
        })
    except Exception as e:
        return jsonify({"error": f"Sample repository analysis failed: {str(e)}"}), 500

@app.route("/api/results/<analysis_id>", methods=["GET"])
@login_required
def get_results(analysis_id: str):
    """Retrieve cached analysis results."""
    if analysis_is_owned(analysis_id) and analysis_id in ANALYSIS_CACHE:
        return jsonify({"status": "success", "data": ANALYSIS_CACHE[analysis_id]})
    return jsonify({"error": f"No analysis found for ID: {analysis_id}"}), 404

@app.route("/api/file-content", methods=["GET"])
@login_required
def get_file_content():
    """Retrieve raw file content for code inspection."""
    analysis_id = request.args.get("analysis_id")
    file_rel_path = request.args.get("path")

    if not analysis_id or not file_rel_path:
        return jsonify({"error": "Missing analysis_id or file path parameter"}), 400
    if not analysis_is_owned(analysis_id):
        return jsonify({"error": "Analysis not found or access is not permitted."}), 404

    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    if not repo_dir or not os.path.isdir(repo_dir):
        return jsonify({"error": "Repository files not found or expired"}), 404

    _, target_path = _safe_repo_file(analysis_id, file_rel_path)
    if target_path is None:
        return jsonify({"error": "File does not exist or access is not permitted"}), 404

    if not target_path.exists() or not target_path.is_file():
        return jsonify({"error": "File does not exist"}), 404

    try:
        with open(target_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return jsonify({
            "path": file_rel_path,
            "name": target_path.name,
            "content": content
        })
    except Exception as e:
        return jsonify({"error": f"Failed reading file: {str(e)}"}), 500

@app.route("/api/export-docs/<analysis_id>", methods=["GET"])
@login_required
def export_docs(analysis_id: str):
    """Download generated README.md."""
    if not analysis_is_owned(analysis_id) or analysis_id not in ANALYSIS_CACHE:
        return jsonify({"error": "Analysis not found"}), 404

    doc_data = ANALYSIS_CACHE[analysis_id].get("documentation", {})
    markdown_content = doc_data.get("readme_markdown", "# Project Documentation")
    repo_name = ANALYSIS_CACHE[analysis_id].get("repo_name", "repo").replace("/", "_")

    return Response(
        markdown_content,
        mimetype="text/markdown",
        headers={"Content-disposition": f"attachment; filename=README_{repo_name}.md"}
    )

@app.route("/api/export-json/<analysis_id>", methods=["GET"])
@login_required
def export_json(analysis_id: str):
    """Download full JSON report."""
    if not analysis_is_owned(analysis_id) or analysis_id not in ANALYSIS_CACHE:
        return jsonify({"error": "Analysis not found"}), 404

    return jsonify(ANALYSIS_CACHE[analysis_id])

@app.route("/api/history", methods=["GET"])
@login_required
def get_history():
    """Return only the current user's saved analysis history."""
    search = request.args.get("q", "").strip().lower()
    language = request.args.get("language", "").strip()
    sort = request.args.get("sort", "newest")
    limit = min(request.args.get("limit", 10, type=int), 100)
    if supabase_store.is_configured():
        rows = supabase_store.list_analysis_history(str(g.user["id"]), session)
    else:
        with db_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, analysis_id, repo_name, repo_url, analyzed_at, stats_json
                FROM analysis_history WHERE user_id = ?
                """,
                (g.user["id"],),
            ).fetchall()
    items = []
    for row in rows:
        stats = json.loads(row["stats_json"])
        if search and search not in row["repo_name"].lower():
            continue
        if language and stats.get("primary_language") != language:
            continue
        items.append({
            "id": row["analysis_id"],
            "history_id": row["id"],
            "repo_name": row["repo_name"],
            "repo_url": row["repo_url"],
            "analyzed_at": row["analyzed_at"],
            "stats": stats,
        })
    items.sort(
        key=lambda item: item["analyzed_at"],
        reverse=(sort != "oldest"),
    )
    return jsonify(items[:limit])

@app.route("/download-project", methods=["GET"])
def download_project_zip():
    """Download the complete project folder packaged as a zip file."""
    zip_path = BASE_DIR.parent / "codebase-copilot.zip"
    temporary_zip = None
    try:
        descriptor, temporary_zip = tempfile.mkstemp(
            prefix="codebase-copilot-", suffix=".zip", dir=str(zip_path.parent)
        )
        os.close(descriptor)
        database_path = Path(app.config["DATABASE"]).resolve()
        with zipfile.ZipFile(temporary_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            for root, directories, filenames in os.walk(BASE_DIR):
                current = Path(root)
                relative_directory = current.relative_to(BASE_DIR)
                if not relative_directory.parts:
                    directories[:] = [name for name in directories if name != "instance"]
                for filename in filenames:
                    file_path = current / filename
                    resolved_path = file_path.resolve()
                    if resolved_path == database_path or str(resolved_path) in {
                        str(database_path) + "-wal",
                        str(database_path) + "-shm",
                    }:
                        continue
                    if file_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                        continue
                    archive.write(file_path, file_path.relative_to(BASE_DIR).as_posix())
        os.replace(temporary_zip, zip_path)
        temporary_zip = None
    finally:
        if temporary_zip and os.path.exists(temporary_zip):
            os.remove(temporary_zip)
    
    return send_file(
        str(zip_path),
        mimetype="application/zip",
        as_attachment=True,
        download_name="codebase-copilot-project.zip"
    )

@app.route("/download-bundle", methods=["GET"])
def download_bundle_file():
    """Download the standalone self-extracting single Python file."""
    bundle_path = BASE_DIR / "codebase_copilot_bundle.py"
    if not bundle_path.exists():
        bundle_path = BASE_DIR.parent / "codebase_copilot_bundle.py"
    
    return send_file(
        str(bundle_path),
        mimetype="text/x-python",
        as_attachment=True,
        download_name="codebase_copilot_bundle.py"
    )

@app.route("/download-architecture", methods=["GET"])
def download_architecture_doc():
    """Download the full source code and architecture in a single markdown document."""
    doc_path = BASE_DIR / "COMPLETE_CODEBASE_ARCHITECTURE.md"
    if not doc_path.exists():
        doc_path = BASE_DIR.parent / "COMPLETE_CODEBASE_ARCHITECTURE.md"

    return send_file(
        str(doc_path),
        mimetype="text/markdown",
        as_attachment=True,
        download_name="COMPLETE_CODEBASE_ARCHITECTURE.md"
    )



def _safe_repo_file(analysis_id: str, rel_path: str):
    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    if not repo_dir or not os.path.isdir(repo_dir):
        return None, None
    root = Path(repo_dir).resolve()
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None, None
    if not target.is_file():
        return None, None
    return root, target


@app.route("/api/code-search", methods=["GET"])
@login_required
def code_search():
    """Search analyzed repository text without executing repository code."""
    analysis_id = request.args.get("analysis_id", "")
    query = request.args.get("q", "").strip()
    if not analysis_id or analysis_id not in ANALYSIS_CACHE:
        return jsonify({"error": "Analyze a repository first."}), 404
    if not analysis_is_owned(analysis_id):
        return jsonify({"error": "Analysis not found or access is not permitted."}), 404
    if len(query) < 2:
        return jsonify({"results": []})
    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    results = []
    allowed = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".cpp", ".h", ".css", ".html", ".json", ".md"}
    for path in Path(repo_dir).rglob("*"):
        if not path.is_file() or path.suffix.lower() not in allowed:
            continue
        if any(part in {".git", "node_modules", "venv", "__pycache__"} for part in path.parts):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if query.lower() in line.lower():
                results.append({"path": path.relative_to(repo_dir).as_posix(), "line": number, "text": line[:500]})
                if len(results) >= 100:
                    return jsonify({"results": results, "truncated": True})
    return jsonify({"results": results, "truncated": False})


@app.route("/api/context", methods=["POST"])
@login_required
def build_context():
    """Assemble source-backed context for an external LLM prompt."""
    data = request.get_json(silent=True) or {}
    analysis_id = data.get("analysis_id", "")
    if analysis_id not in ANALYSIS_CACHE:
        return jsonify({"error": "Analyze a repository first."}), 404
    if not analysis_is_owned(analysis_id):
        return jsonify({"error": "Analysis not found or access is not permitted."}), 404
    requested = data.get("paths") or []
    question = str(data.get("question", "")).strip()
    max_chars = max(2000, min(int(data.get("max_chars", 24000)), 100000))
    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    repo = ANALYSIS_CACHE[analysis_id]
    candidates = []
    if requested:
        candidates = [str(p) for p in requested[:30]]
    else:
        files = repo.get("repository_analysis", {}).get("files", [])
        candidates = [f.get("path") for f in files[:30] if f.get("path")]
    chunks, used, included_files = [], 0, []
    header = f"# Repository context: {repo.get('repo_name','repository')}\n# User question: {question or 'General codebase understanding'}\n"
    chunks.append(header); used += len(header)
    for rel in candidates:
        root, target = _safe_repo_file(analysis_id, rel)
        if not target:
            continue
        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        block = f"\n## File: {rel}\n```{target.suffix.lstrip('.')}\n{content}\n```\n"
        remaining = max_chars - used
        if remaining <= 300:
            break
        if len(block) > remaining:
            block = block[:remaining-40] + "\n... [truncated to context budget]\n```\n"
        chunks.append(block); used += len(block); included_files.append(rel)
    context = "".join(chunks)
    return jsonify({"context": context, "characters": len(context), "approx_tokens": len(context)//4,
                    "included_files": included_files,
                    "max_chars": max_chars})


@app.route("/api/repository-chat", methods=["POST"])
@login_required
def repository_chat():
    """Answer repository questions with OpenAI using verified repository context."""
    data = request.get_json(silent=True) or {}
    analysis_id = data.get("analysis_id", "")
    question = str(data.get("question", "")).strip()
    if analysis_id not in ANALYSIS_CACHE:
        return jsonify({"error": "Analyze a repository first."}), 404
    if not analysis_is_owned(analysis_id):
        return jsonify({"error": "Analysis not found or access is not permitted."}), 404
    if not question:
        return jsonify({"error": "Enter a question about the repository."}), 400
    repo = ANALYSIS_CACHE[analysis_id]
    understanding = repo.get("code_understanding", {})
    terms = [t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", question.lower())]
    evidence = []
    for f in understanding.get("files", []):
        text_blob = (f.get("path","") + " " + f.get("summary","") + " " +
                     " ".join(c.get("name","") for c in f.get("classes",[])) + " " +
                     " ".join(fn.get("name","") for fn in f.get("functions",[]))).lower()
        score = sum(1 for t in terms if t in text_blob)
        if score:
            evidence.append((score, f))
    evidence.sort(key=lambda x: x[0], reverse=True)
    matches = [{"file": f.get("path"), "summary": f.get("summary"),
                "classes": [c.get("name") for c in f.get("classes",[])],
                "functions": [fn.get("name") for fn in f.get("functions",[])]}
               for _, f in evidence[:6]]

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        return jsonify({
            "error": "OpenAI chat is not configured.",
            "answer": "Set the OPENAI_API_KEY environment variable on the server, restart Flask, and try again.",
            "evidence": matches,
        }), 503

    context_parts = [
        f"Repository: {repo.get('repo_name', 'Unknown repository')}",
        f"Question: {question}",
    ]
    metadata = repo.get("github_metadata", {})
    if metadata:
        context_parts.append(
            "Repository metadata: " + json.dumps({
                "owner": metadata.get("owner"),
                "description": metadata.get("description"),
                "primary_language": metadata.get("primary_language"),
                "languages": metadata.get("languages"),
                "stars": metadata.get("stars"),
                "forks": metadata.get("forks"),
                "open_issues": metadata.get("open_issues"),
                "default_branch": metadata.get("default_branch"),
            }, ensure_ascii=False)
        )

    repository_analysis = repo.get("repository_analysis", {})
    context_parts.append(
        "Repository analysis: " + json.dumps({
            "total_files": repository_analysis.get("total_files"),
            "total_folders": repository_analysis.get("total_folders"),
            "total_lines": repository_analysis.get("total_lines"),
            "total_code_lines": repository_analysis.get("total_code_lines"),
            "languages": repository_analysis.get("languages"),
        }, ensure_ascii=False)
    )

    ranked_files = evidence[:8] if evidence else [
        (0, f) for f in understanding.get("files", [])[:8]
    ]
    repo_dir = ANALYSIS_DIRS.get(analysis_id)
    total_source_chars = 0
    max_context_chars = int(os.getenv("OPENAI_CONTEXT_CHARS", "50000"))
    for _, file_info in ranked_files:
        if total_source_chars >= max_context_chars:
            break
        rel_path = file_info.get("path", "")
        summary = file_info.get("summary", "")
        classes = [item.get("name") for item in file_info.get("classes", [])]
        functions = [item.get("name") for item in file_info.get("functions", [])]
        block = f"\n## File: {rel_path}\nSummary: {summary}\nClasses: {', '.join(filter(None, classes))}\nFunctions: {', '.join(filter(None, functions))}\n"
        if repo_dir:
            _, target = _safe_repo_file(analysis_id, rel_path)
            if target and target.is_file():
                try:
                   source = target.read_text(encoding="utf-8", errors="replace")
                   remaining = max_context_chars - total_source_chars - len(block)
                   if remaining > 500:
                       block += "```" + target.suffix.lstrip(".") + "\n"
                       block += source[:remaining - 40]
                       block += "\n```\n"
                except OSError:
                   pass
        context_parts.append(block)
        total_source_chars += len(block)

    system_prompt = (
        "You are a repository expert. Answer only from the repository context supplied below. "
        "When discussing code, cite file names and symbols. If context is insufficient, say exactly "
        "that and ask for a narrower question. Do not invent files, behavior, APIs, or credentials."
    )
    messages = [{"role": "system", "content": system_prompt}]
    history = data.get("history", [])
    if isinstance(history, list):
        for item in history[-6:]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = str(item.get("content", "")).strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content[:4000]})
    messages.append({
        "role": "user",
        "content": "\n\n".join(context_parts),
    })

    api_url = os.getenv("OPENAI_API_URL", "https://api.openai.com/v1/chat/completions")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    try:
        response = requests.post(
            api_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": int(os.getenv("OPENAI_MAX_TOKENS", "1200")),
            },
            timeout=int(os.getenv("OPENAI_TIMEOUT_SECONDS", "60")),
        )
        if response.status_code == 401:
            return jsonify({"error": "OpenAI rejected the configured API key."}), 502
        if response.status_code == 429:
            return jsonify({"error": "OpenAI rate limit reached. Please try again shortly."}), 429
        if not response.ok:
            return jsonify({"error": f"OpenAI request failed (HTTP {response.status_code})."}), 502
        payload = response.json()
        answer = payload.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        if not answer:
            return jsonify({"error": "OpenAI returned an empty answer."}), 502
        return jsonify({
            "answer": answer,
            "evidence": matches,
            "notice": f"Answered using OpenAI ({model}) and repository-grounded context.",
        })
    except requests.exceptions.Timeout:
        return jsonify({"error": "OpenAI timed out. Please try again."}), 504
    except requests.exceptions.RequestException as exc:
        return jsonify({"error": f"Could not contact OpenAI: {exc}"}), 502


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"Codebase Copilot server starting on http://localhost:{port}")
    app.run(
        host="0.0.0.0",
        port=port,
        debug=os.getenv("FLASK_DEBUG", "").lower() in {"1", "true", "yes"},
    )
