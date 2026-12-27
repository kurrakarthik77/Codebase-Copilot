"""Supabase Auth and PostgREST persistence helpers for Codebase Copilot."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

_HTTP = requests.Session()
_HTTP.mount("https://", HTTPAdapter(pool_connections=10, pool_maxsize=10))
_HTTP.mount("http://", HTTPAdapter(pool_connections=10, pool_maxsize=10))


def is_configured() -> bool:
    """Return True when Supabase URL and publishable/anon key are configured."""
    return bool(os.getenv("SUPABASE_URL", "").strip() and os.getenv("SUPABASE_KEY", "").strip())


def _base_url() -> str:
    return os.getenv("SUPABASE_URL", "").strip().rstrip("/")


def _api_key() -> str:
    return os.getenv("SUPABASE_KEY", "").strip()


def _headers(access_token: Optional[str] = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    headers = {
        "apikey": _api_key(),
        "Content-Type": "application/json",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    else:
        headers["Authorization"] = f"Bearer {_api_key()}"
    if extra:
        headers.update(extra)
    return headers


def _extract_error(resp: requests.Response) -> Tuple[str, str]:
    try:
        payload = resp.json()
    except ValueError:
        return ("", resp.text or f"HTTP {resp.status_code}")
    code = str(payload.get("error_code") or payload.get("code") or payload.get("error") or "")
    msg = str(
        payload.get("msg")
        or payload.get("message")
        or payload.get("error_description")
        or payload.get("error")
        or resp.text
    )
    return (code, msg)


def resolve_login_email(identifier: str) -> Optional[str]:
    """Resolve a username or email to the registered email via RPC."""
    resp = _HTTP.post(
        f"{_base_url()}/rest/v1/rpc/resolve_login_email",
        headers=_headers(),
        json={"p_identifier": identifier},
        timeout=15,
    )
    if resp.status_code == 200:
        data = resp.json()
        return data if isinstance(data, str) and data else None
    return None


def signup_user(full_name: str, email: str, username: str, password: str) -> Dict[str, Any]:
    """Register a user in Supabase Auth with profile metadata."""
    resp = _HTTP.post(
        f"{_base_url()}/auth/v1/signup",
        headers=_headers(),
        json={
            "email": email,
            "password": password,
            "data": {"full_name": full_name, "username": username},
        },
        timeout=15,
    )
    if resp.status_code in (200, 201):
        data = resp.json()
        # Supabase returns an empty identities list for existing confirmed accounts
        # when email confirmation is enabled.
        user = data.get("user") or data
        identities = user.get("identities") if isinstance(user, dict) else None
        if isinstance(identities, list) and len(identities) == 0:
            return {"ok": False, "code": "user_already_exists", "error": "An account with this email address already exists."}
        return {
            "ok": True,
            "user": user,
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token"),
        }
    code, msg = _extract_error(resp)
    return {"ok": False, "code": code, "error": msg}


def login_with_password(email: str, password: str) -> Dict[str, Any]:
    """Authenticate a user with email and password via Supabase Auth."""
    resp = _HTTP.post(
        f"{_base_url()}/auth/v1/token?grant_type=password",
        headers=_headers(),
        json={"email": email, "password": password},
        timeout=15,
    )
    if resp.status_code == 200:
        data = resp.json()
        return {
            "ok": True,
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token"),
            "user": data.get("user") or {},
        }
    code, msg = _extract_error(resp)
    return {"ok": False, "code": code, "error": msg}


def refresh_session(refresh_token: str) -> Optional[Dict[str, Any]]:
    """Refresh an expired Supabase Auth access token."""
    if not refresh_token:
        return None
    resp = _HTTP.post(
        f"{_base_url()}/auth/v1/token?grant_type=refresh_token",
        headers=_headers(),
        json={"refresh_token": refresh_token},
        timeout=15,
    )
    if resp.status_code == 200:
        data = resp.json()
        return {
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token"),
            "user": data.get("user") or {},
        }
    return None


def _request_with_refresh(
    method: str,
    path: str,
    session_obj: Any,
    extra_headers: Optional[Dict[str, str]] = None,
    **kwargs: Any,
) -> requests.Response:
    token = session_obj.get("sb_access_token")
    resp = _HTTP.request(
        method,
        f"{_base_url()}{path}",
        headers=_headers(token, extra_headers),
        timeout=20,
        **kwargs,
    )
    if resp.status_code == 401 and session_obj.get("sb_refresh_token"):
        refreshed = refresh_session(session_obj.get("sb_refresh_token", ""))
        if refreshed and refreshed.get("access_token"):
            session_obj["sb_access_token"] = refreshed["access_token"]
            if refreshed.get("refresh_token"):
                session_obj["sb_refresh_token"] = refreshed["refresh_token"]
            resp = _HTTP.request(
                method,
                f"{_base_url()}{path}",
                headers=_headers(refreshed["access_token"], extra_headers),
                timeout=20,
                **kwargs,
            )
    return resp


def get_profile(user_id: str, session_obj: Any) -> Optional[Dict[str, Any]]:
    """Fetch the authenticated user's profile row."""
    resp = _request_with_refresh(
        "GET",
        "/rest/v1/profiles",
        session_obj,
        params={"id": f"eq.{user_id}", "select": "id,full_name,email,username,created_at"},
    )
    if resp.status_code == 200:
        rows = resp.json()
        return rows[0] if rows else None
    return None


def update_profile(user_id: str, full_name: str, email: str, username: str, session_obj: Any) -> Tuple[bool, Optional[str]]:
    """Update profile fields in public.profiles (and email in Auth if changed)."""
    resp = _request_with_refresh(
        "PATCH",
        "/rest/v1/profiles",
        session_obj,
        extra_headers={"Prefer": "return=representation"},
        params={"id": f"eq.{user_id}"},
        json={"full_name": full_name, "email": email, "username": username},
    )
    if resp.status_code not in (200, 204):
        code, msg = _extract_error(resp)
        if code == "23505" or "duplicate" in msg.lower() or "unique" in msg.lower():
            return False, "That email address or username is already in use."
        return False, msg
    return True, None


def update_auth_user(session_obj: Any, email: Optional[str] = None, password: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Update the authenticated user's email or password in Supabase Auth."""
    body: Dict[str, Any] = {}
    if email is not None:
        body["email"] = email
    if password is not None:
        body["password"] = password
    resp = _request_with_refresh("PUT", "/auth/v1/user", session_obj, json=body)
    if resp.status_code == 200:
        return True, None
    _, msg = _extract_error(resp)
    return False, msg


def save_analysis_history(
    user_id: str,
    analysis_id: str,
    repo_name: str,
    repo_url: str,
    analyzed_at: str,
    stats_json: str,
    result_json: str,
    repo_dir: Optional[str],
    session_obj: Any,
) -> None:
    """Upsert an analysis_history row for the authenticated user."""
    _request_with_refresh(
        "POST",
        "/rest/v1/analysis_history",
        session_obj,
        extra_headers={"Prefer": "resolution=merge-duplicates"},
        params={"on_conflict": "user_id,analysis_id"},
        json={
            "user_id": user_id,
            "analysis_id": analysis_id,
            "repo_name": repo_name,
            "repo_url": repo_url,
            "analyzed_at": analyzed_at,
            "stats_json": stats_json,
            "result_json": result_json,
            "repo_dir": repo_dir,
        },
    )


def list_analysis_history(user_id: str, session_obj: Any, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """List analysis_history rows for the authenticated user, newest first."""
    rows, _ = list_analysis_history_with_count(user_id, session_obj, limit=limit, include_count=False)
    return rows


def list_analysis_history_with_count(
    user_id: str,
    session_obj: Any,
    limit: Optional[int] = None,
    include_count: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """List analysis_history rows and optionally return total count in one request."""
    params: Dict[str, Any] = {
        "user_id": f"eq.{user_id}",
        "select": "id,analysis_id,repo_name,repo_url,analyzed_at,stats_json",
        "order": "analyzed_at.desc",
    }
    if limit is not None:
        params["limit"] = str(limit)
    extra_headers = {"Prefer": "count=exact"} if include_count else None
    resp = _request_with_refresh("GET", "/rest/v1/analysis_history", session_obj, extra_headers=extra_headers, params=params)
    rows = resp.json() if resp.status_code == 200 else []
    total = len(rows)
    content_range = resp.headers.get("Content-Range", "")
    if "/" in content_range:
        try:
            total = int(content_range.split("/")[-1])
        except ValueError:
            pass
    return rows, total


def count_analysis_history(user_id: str, session_obj: Any) -> int:
    """Return total number of saved analyses for the user."""
    resp = _request_with_refresh(
        "GET",
        "/rest/v1/analysis_history",
        session_obj,
        extra_headers={"Prefer": "count=exact"},
        params={"user_id": f"eq.{user_id}", "select": "id", "limit": "1"},
    )
    content_range = resp.headers.get("Content-Range", "")
    if "/" in content_range:
        try:
            return int(content_range.split("/")[-1])
        except ValueError:
            pass
    if resp.status_code == 200:
        return len(resp.json())
    return 0


def get_analysis_by_analysis_id(user_id: str, analysis_id: str, session_obj: Any) -> Optional[Dict[str, Any]]:
    """Fetch a single analysis_history row by analysis_id."""
    resp = _request_with_refresh(
        "GET",
        "/rest/v1/analysis_history",
        session_obj,
        params={
            "user_id": f"eq.{user_id}",
            "analysis_id": f"eq.{analysis_id}",
            "select": "id,analysis_id,repo_name,repo_url,analyzed_at,stats_json,result_json,repo_dir",
        },
    )
    if resp.status_code == 200:
        rows = resp.json()
        return rows[0] if rows else None
    return None


def get_analysis_by_history_id(user_id: str, history_id: int, session_obj: Any) -> Optional[Dict[str, Any]]:
    """Fetch a single analysis_history row by numeric history id."""
    resp = _request_with_refresh(
        "GET",
        "/rest/v1/analysis_history",
        session_obj,
        params={
            "id": f"eq.{history_id}",
            "user_id": f"eq.{user_id}",
            "select": "id,analysis_id,repo_url,result_json,repo_dir",
        },
    )
    if resp.status_code == 200:
        rows = resp.json()
        return rows[0] if rows else None
    return None


def delete_analysis_by_history_id(user_id: str, history_id: int, session_obj: Any) -> Optional[Dict[str, Any]]:
    """Delete an analysis_history row and return the deleted row if found."""
    resp = _request_with_refresh(
        "DELETE",
        "/rest/v1/analysis_history",
        session_obj,
        extra_headers={"Prefer": "return=representation"},
        params={"id": f"eq.{history_id}", "user_id": f"eq.{user_id}"},
    )
    if resp.status_code == 200:
        rows = resp.json()
        return rows[0] if rows else None
    return None
