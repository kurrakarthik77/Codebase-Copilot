"""Unit and integration tests for Codebase Copilot and account security."""
import io
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import app as app_module
from app import (
    ANALYSIS_CACHE,
    ANALYSIS_DIRS,
    ANALYSIS_OWNERS,
    SAMPLE_REPO_DIR,
    app,
    init_db,
    parse_github_url,
    run_all_agents,
)


class TestCodebaseCopilot(unittest.TestCase):
    def setUp(self):
        self.original_config = {
            key: app.config.get(key)
            for key in ("DATABASE", "SECRET_KEY", "TESTING", "SESSION_COOKIE_SECURE")
        }
        self.temp_dir = tempfile.TemporaryDirectory()
        app.config.update(
            DATABASE=os.path.join(self.temp_dir.name, "test.sqlite3"),
            SECRET_KEY="test-session-secret",
            TESTING=True,
            SESSION_COOKIE_SECURE=False,
        )
        init_db()
        ANALYSIS_CACHE.clear()
        ANALYSIS_DIRS.clear()
        ANALYSIS_OWNERS.clear()
        self.client = app.test_client()
        self.register_and_login(self.client, "Test User", "test@example.com", "test_user")
        self.sample_path = str(SAMPLE_REPO_DIR)

    def tearDown(self):
        self.temp_dir.cleanup()
        app.config.update(self.original_config)

    @staticmethod
    def csrf_token(client, page="/login"):
        client.get(page)
        with client.session_transaction() as session_data:
            return session_data["_csrf_token"]

    def register_and_login(self, client, full_name, email, username):
        token = self.csrf_token(client, "/signup")
        response = client.post(
            "/signup",
            data={
                "csrf_token": token,
                "full_name": full_name,
                "email": email,
                "username": username,
                "password": "a-very-secure-password",
                "confirm_password": "a-very-secure-password",
            },
        )
        self.assertEqual(response.status_code, 302)
        token = self.csrf_token(client, "/login")
        response = client.post(
            "/login",
            data={
                "csrf_token": token,
                "identifier": email,
                "password": "a-very-secure-password",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_url_parser(self):
        self.assertEqual(
            parse_github_url("https://github.com/pallets/flask"),
            {"owner": "pallets", "repo": "flask"},
        )
        self.assertEqual(
            parse_github_url("https://github.com/pallets/flask.git"),
            {"owner": "pallets", "repo": "flask"},
        )
        self.assertEqual(parse_github_url("pallets/flask"), {"owner": "pallets", "repo": "flask"})
        self.assertIsNone(parse_github_url("invalid-url-here"))

    def test_all_agents_on_sample_repo(self):
        data = run_all_agents("demo-user/ecommerce-microservice", self.sample_path)
        repo = data["repository_analysis"]
        self.assertGreater(repo["total_files"], 0)
        self.assertGreater(repo["total_lines"], 0)
        self.assertIn("Python", [item["language"] for item in repo["languages"]])
        self.assertTrue(repo["dependency_graph"].get("nodes"))

        understanding = data["code_understanding"]
        self.assertGreater(understanding["total_classes_found"], 0)
        self.assertGreater(understanding["total_functions_found"], 0)
        self.assertTrue(understanding["files"])
        self.assertTrue(understanding.get("graph"))

        bugs = data["bug_detection"]
        self.assertGreater(bugs["total_issues"], 0)
        self.assertIn("CRITICAL", bugs["severity_counts"])
        review = data["code_review"]
        self.assertIn("quality_score", review)
        self.assertIn("maintainability_grade", review)
        self.assertTrue(review["duplicate_blocks"])
        docs = data["documentation"]
        self.assertIn("readme_markdown", docs)
        self.assertIn("mermaid_diagram", docs)
        self.assertGreater(data["code_improvement"]["total_improvements"], 0)

    def test_home_and_authenticated_dashboard(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Welcome back, Test User", dashboard.data)

        anonymous = app.test_client()
        self.assertEqual(anonymous.get("/dashboard").status_code, 302)
        self.assertEqual(anonymous.get("/api/history").status_code, 401)

    def test_registration_validation_and_duplicate_prevention(self):
        client = app.test_client()
        token = self.csrf_token(client, "/signup")
        invalid = client.post(
            "/signup",
            data={
                "csrf_token": token,
                "full_name": "",
                "email": "not-an-email",
                "username": "x",
                "password": "short",
                "confirm_password": "different",
            },
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertIn(b"Enter a valid email address", invalid.data)

        for field_value in ("test@example.com", "other@example.com"):
            token = self.csrf_token(client, "/signup")
            response = client.post(
                "/signup",
                data={
                    "csrf_token": token,
                    "full_name": "Duplicate User",
                    "email": field_value,
                    "username": "test_user",
                    "password": "a-very-secure-password",
                    "confirm_password": "a-very-secure-password",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"already", response.data)

        connection = sqlite3.connect(app.config["DATABASE"])
        try:
            password_hash = connection.execute(
                "SELECT password_hash FROM users WHERE email = ?",
                ("test@example.com",),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertTrue(password_hash.startswith("scrypt:"))
        self.assertNotEqual(password_hash, "a-very-secure-password")

    def test_valid_and_invalid_login(self):
        client = app.test_client()
        token = self.csrf_token(client, "/login")
        invalid = client.post(
            "/login",
            data={"csrf_token": token, "identifier": "test_user", "password": "wrong"},
        )
        self.assertEqual(invalid.status_code, 200)
        self.assertIn(b"Email/username or password is incorrect", invalid.data)

        token = self.csrf_token(client, "/login")
        valid = client.post(
            "/login",
            data={
                "csrf_token": token,
                "identifier": "TEST@example.com",
                "password": "a-very-secure-password",
                "remember_me": "on",
            },
        )
        self.assertEqual(valid.status_code, 302)
        with client.session_transaction() as session_data:
            self.assertTrue(session_data.permanent)

    def test_csrf_logout_and_authentication_required(self):
        missing_token = self.client.post("/logout")
        self.assertEqual(missing_token.status_code, 400)
        token = self.csrf_token(self.client, "/dashboard")
        logged_out = self.client.post("/logout", data={"csrf_token": token})
        self.assertEqual(logged_out.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        self.assertEqual(self.client.post("/api/analyze-sample").status_code, 401)

    def test_sample_analysis_history_is_user_private(self):
        token = self.csrf_token(self.client, "/")
        response = self.client.post(
            "/api/analyze-sample", headers={"X-CSRF-Token": token}
        )
        self.assertEqual(response.status_code, 200)
        analysis_id = response.get_json()["analysis_id"]
        self.assertNotEqual(analysis_id, "sample-repo")
        self.assertEqual(self.client.get(f"/api/results/{analysis_id}").status_code, 200)
        self.assertIn(b"Repository overview", self.client.get(f"/dashboard?id={analysis_id}").data)
        self.assertEqual(len(self.client.get("/api/history").get_json()), 1)

        other_user = app.test_client()
        self.register_and_login(other_user, "Other User", "other@example.com", "other_user")
        self.assertEqual(other_user.get("/api/history").get_json(), [])
        self.assertEqual(other_user.get(f"/api/results/{analysis_id}").status_code, 404)
        self.assertEqual(
            other_user.get(f"/dashboard?id={analysis_id}").headers["Location"],
            "/dashboard",
        )

    def test_github_analysis_uses_api_metadata_and_existing_engine(self):
        token = self.csrf_token(self.client, "/")
        metadata = {
            "name": "sample_repo",
            "owner": "test-owner",
            "url": "https://github.com/test-owner/sample_repo",
            "description": "Test repository",
            "primary_language": "Python",
            "languages": {"Python": 1000, "JavaScript": 200},
            "stars": 9,
            "forks": 2,
            "open_issues": 1,
            "default_branch": "main",
            "updated_at": "2026-01-02T00:00:00Z",
            "created_at": "2020-01-02T00:00:00Z",
            "total_commits": 37,
        }
        with patch("app.fetch_github_metadata", return_value=metadata), patch(
            "app.download_github_repo", return_value=self.sample_path
        ):
            response = self.client.post(
                "/api/analyze",
                json={"repo_url": "https://github.com/test-owner/sample_repo"},
                headers={"X-CSRF-Token": token},
            )
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertEqual(result["data"]["github_metadata"]["stars"], 9)
        self.assertGreater(
            result["data"]["github_metadata"]["total_lines_of_code"], 0
        )
        self.assertTrue(result["data"]["repository_analysis"]["dependency_graph"]["nodes"])
        self.assertTrue(result["data"]["code_understanding"].get("graph"))

    def test_file_content_and_export_apis(self):
        token = self.csrf_token(self.client, "/")
        response = self.client.post(
            "/api/analyze-sample", headers={"X-CSRF-Token": token}
        )
        analysis_id = response.get_json()["analysis_id"]
        file_response = self.client.get(
            f"/api/file-content?analysis_id={analysis_id}&path=models.py"
        )
        self.assertEqual(file_response.status_code, 200)
        self.assertIn("class User", file_response.get_json()["content"])
        traversal = self.client.get(
            f"/api/file-content?analysis_id={analysis_id}&path=../../app.py"
        )
        self.assertEqual(traversal.status_code, 404)
        docs = self.client.get(f"/api/export-docs/{analysis_id}")
        self.assertEqual(docs.status_code, 200)
        self.assertEqual(docs.mimetype, "text/markdown")
        self.assertEqual(self.client.get(f"/api/export-json/{analysis_id}").status_code, 200)

    def test_remove_saved_history(self):
        token = self.csrf_token(self.client, "/")
        response = self.client.post(
            "/api/analyze-sample", headers={"X-CSRF-Token": token}
        )
        self.assertEqual(response.status_code, 200)
        history = self.client.get("/api/history").get_json()[0]
        token = self.csrf_token(self.client, "/dashboard")
        deleted = self.client.post(
            f"/history/{history['history_id']}/delete",
            data={"csrf_token": token},
        )
        self.assertEqual(deleted.status_code, 302)
        self.assertEqual(self.client.get("/api/history").get_json(), [])

    def test_project_download_excludes_private_database(self):
        project_dir = Path(self.temp_dir.name) / "project"
        private_dir = project_dir / "instance"
        private_dir.mkdir(parents=True)
        (project_dir / "README.md").write_text("Project source", encoding="utf-8")
        database_path = private_dir / "accounts.sqlite3"
        database_path.write_text("private account data", encoding="utf-8")

        with patch.object(app_module, "BASE_DIR", project_dir), patch.dict(
            app.config, {"DATABASE": str(database_path)}
        ):
            response = app.test_client().get("/download-project")
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            names = archive.namelist()
        response.close()
        self.assertIn("README.md", names)
        self.assertNotIn("instance/accounts.sqlite3", names)


if __name__ == "__main__":
    unittest.main()
