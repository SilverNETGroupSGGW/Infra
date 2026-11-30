"""Tests scripts/google_play.py against a mock of the Google Play Developer API."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from tests.support import MockApi, PlaySpec, fake_gh, run_script

PACKAGE = "com.example.app"
EDITS = f"/androidpublisher/v3/applications/{PACKAGE}/edits"
UPLOADS = f"/upload/androidpublisher/v3/applications/{PACKAGE}/edits"
BUNDLE = b"PK\x03\x04 an App Bundle"
BETA_TRACK = {
    "track": "beta",
    "releases": [{
        "name": "v4.3.0-beta.1",
        "versionCodes": ["4030001"],
        "status": "completed",
        "releaseNotes": [{"language": "pl-PL", "text": "Beta notes"}],
    }],
}
DRAFT_APP = "Only releases with status draft may be created on draft app."
DRAFT_ERROR = {"error": {"code": 400, "message": DRAFT_APP, "status": "INVALID_ARGUMENT"}}


class PlayMock:
    """Answers like the Play Developer API for a given state of the app."""

    def __init__(self, bundles=None, tracks=None, used=False, manual_review=False,
                 errors=(), draft_app=None):
        self.bundles = bundles or {}  # version code -> sha256
        self.tracks = tracks or {}
        self.used = used
        self.manual_review = manual_review
        # "put" or "commit": where Play refuses a release that is not a draft.
        self.draft_app = draft_app
        self.spec = PlaySpec()
        self.puts = []
        # The first answers: 200 answers normally, None drops the connection
        # and another status is an error.
        self.errors = list(errors)

    def __call__(self, request):
        assert request.headers["Authorization"] == "Bearer token"
        status = self.errors.pop(0) if self.errors else 200
        if status is None:
            return None, None
        if status != 200:
            return status, {"error": {"code": status, "message": "Try again"}}
        path, query = request.path, request.query
        if request.method == "POST" and path == EDITS:
            assert request.json() == {}
            return 200, {"id": "e1", "expiryTimeSeconds": "1"}
        if request.method == "GET" and path == f"{EDITS}/e1/bundles":
            return 200, {"bundles": [
                {"versionCode": int(code), "sha256": sha} for code, sha in self.bundles.items()
            ]}
        if request.method == "POST" and path == f"{UPLOADS}/e1/bundles":
            assert query == {"uploadType": "media"}
            assert request.headers["Content-Type"] == "application/octet-stream"
            assert request.raw == BUNDLE
            if self.used:
                return 403, {"error": {"code": 403, "message":
                    "APK specifies a version code that has already been used."}}
            return 200, {"versionCode": 4030001, "sha256": "x"}
        if path.startswith(f"{EDITS}/e1/tracks/"):
            track = path.rsplit("/", 1)[1]
            if request.method == "GET":
                return 200, self.tracks.get(track, {"track": track, "releases": []})
            if request.method == "PUT":
                body = request.json()
                assert request.headers["Content-Type"] == "application/json"
                self.spec.validate(body, "Track")
                assert body["track"] == track
                if self.draft_app == "put" and any(
                    release.get("status") != "draft" for release in body["releases"]
                ):
                    return 400, DRAFT_ERROR
                self.puts.append(body)
                return 200, body
        if request.method == "POST" and path == f"{EDITS}/e1:commit":
            assert "changesInReviewBehavior" not in query
            assert request.raw == b""
            if (self.draft_app == "commit" and self.puts
                    and self.puts[-1]["releases"][0]["status"] != "draft"):
                return 400, DRAFT_ERROR
            if self.manual_review and "changesNotSentForReview" not in query:
                return 400, {"error": {"code": 400, "message":
                    "Changes cannot be sent for review automatically. Please set "
                    "the query parameter changesNotSentForReview to true."}}
            return 200, {"id": "e1"}
        raise AssertionError(f"unexpected request {request}")


class GooglePlayTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        fake_gh(self.dir)
        self.bundle = self.dir / "app.aab"
        self.bundle.write_bytes(BUNDLE)

    def run_play(self, mock, **env):
        api = MockApi(mock)
        self.addCleanup(api.close)
        values = {
            "PLAY_API": api.url,
            "ACCESS_TOKEN": "token",
            "PACKAGE_NAME": PACKAGE,
            "BUNDLE_PATH": str(self.bundle),
            "VERSION_CODE": "4030001",
            "BETA_TRACK": "beta",
            "NOTES_LANGUAGE": "pl-PL",
            "GITHUB_REPOSITORY": "owner/repo",
            "FAKE_NOTES": "",
            "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}",
            # Keeps a CI run of these tests out of the real job summary.
            "GITHUB_STEP_SUMMARY": str(self.dir / "summary.md"),
        }
        values.update(env)
        result = run_script("google_play.py", dict(os.environ, **values), skip_sleep=True)
        self.assertEqual(api.errors, [], result.stderr)
        return result, api

    def test_beta_upload(self):
        mock = PlayMock()
        result, api = self.run_play(
            mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1", FAKE_NOTES="Nowości"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"POST {UPLOADS}/e1/bundles", api.calls())
        self.assertEqual(mock.puts, [{"track": "beta", "releases": [{
            "name": "v4.3.0-beta.1",
            "versionCodes": ["4030001"],
            "status": "completed",
            "releaseNotes": [{"language": "pl-PL", "text": "Nowości"}],
        }]}])
        self.assertEqual(api.calls()[-1], f"POST {EDITS}/e1:commit")
        self.assertFalse((self.dir / "summary.md").exists())

    def test_beta_track_with_another_name(self):
        mock = PlayMock()
        result, _ = self.run_play(
            mock, MODE="build", TRACK="openBeta", BETA_TRACK="openBeta", TAG="v4.3.0-beta.1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([put["track"] for put in mock.puts], ["openBeta"])

        mock = PlayMock(tracks={"openBeta": dict(BETA_TRACK, track="openBeta")})
        result, _ = self.run_play(
            mock, MODE="promote", TRACK="production", BETA_TRACK="openBeta", TAG="v4.3.0-beta.1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            mock.puts[0]["releases"][0]["releaseNotes"],
            [{"language": "pl-PL", "text": "Beta notes"}],
        )

    def test_publish_an_uploaded_beta_to_a_testing_track(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK})
        result, api = self.run_play(
            mock, MODE="promote", TRACK="alpha", TAG="v4.3.0-beta.1", FAKE_NOTES="Notes"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(f"POST {UPLOADS}/e1/bundles", api.calls())
        self.assertEqual(mock.puts, [{"track": "alpha", "releases": [{
            "name": "v4.3.0-beta.1",
            "versionCodes": ["4030001"],
            "status": "completed",
            "releaseNotes": [{"language": "pl-PL", "text": "Notes"}],
        }]}])

    def test_production_upload_without_notes(self):
        mock = PlayMock()
        result, _ = self.run_play(mock, MODE="build", TRACK="production", TAG="v4.3.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mock.puts, [{"track": "production", "releases": [{
            "name": "v4.3.0", "versionCodes": ["4030001"], "status": "completed",
        }]}])

    def test_long_notes_are_shortened(self):
        mock = PlayMock()
        result, _ = self.run_play(
            mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1", FAKE_NOTES="x" * 600
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = mock.puts[0]["releases"][0]["releaseNotes"][0]["text"]
        self.assertEqual(len(text), 500)
        self.assertTrue(text.endswith("…"))

    def test_rerun_with_the_same_bundle_does_not_upload_again(self):
        sha = hashlib.sha256(BUNDLE).hexdigest()
        mock = PlayMock(bundles={"4030001": sha})
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already uploaded", result.stdout)
        self.assertNotIn(f"POST {UPLOADS}/e1/bundles", api.calls())
        self.assertEqual(len(mock.puts), 1)

    def test_reused_build_number_with_another_bundle_fails(self):
        mock = PlayMock(bundles={"4030001": "another"})
        result, api = self.run_play(mock, MODE="build", TRACK="production", TAG="v4.3.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already uploaded with another build", result.stderr)
        self.assertEqual(mock.puts, [])
        self.assertNotIn(f"POST {EDITS}/e1:commit", api.calls())

    def test_version_code_used_according_to_the_api_fails(self):
        mock = PlayMock(used=True)
        result, _ = self.run_play(mock, MODE="build", TRACK="production", TAG="v4.3.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("This build number was already uploaded", result.stderr)
        self.assertEqual(mock.puts, [])

    def test_promote_with_notes(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK})
        result, api = self.run_play(
            mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1",
            FAKE_NOTES="Release notes",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(f"POST {UPLOADS}/e1/bundles", api.calls())
        self.assertEqual(mock.puts, [{"track": "production", "releases": [{
            "name": "v4.3.0",
            "versionCodes": ["4030001"],
            "status": "completed",
            "releaseNotes": [{"language": "pl-PL", "text": "Release notes"}],
        }]}])

    def test_promote_without_notes_keeps_the_beta_notes(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK})
        result, _ = self.run_play(mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            mock.puts[0]["releases"][0]["releaseNotes"],
            [{"language": "pl-PL", "text": "Beta notes"}],
        )

    def test_promote_a_beta_that_a_later_beta_replaced(self):
        mock = PlayMock(
            bundles={"4030001": "sha"},
            tracks={"beta": {"track": "beta", "releases": [{
                "name": "v4.3.0-beta.2", "versionCodes": ["4030002"], "status": "completed",
            }]}},
        )
        result, _ = self.run_play(
            mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1", FAKE_NOTES="Notes"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mock.puts[0]["releases"][0]["versionCodes"], ["4030001"])

    def test_promote_a_beta_that_was_never_uploaded_fails(self):
        mock = PlayMock()
        result, _ = self.run_play(mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not in Google Play", result.stderr)
        self.assertEqual(mock.puts, [])

    def test_staged_rollout_in_progress_stops_the_release(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK, "production": {
            "track": "production",
            "releases": [{"name": "4.2.0", "versionCodes": ["420003"],
                          "status": "inProgress", "userFraction": 0.2}],
        }})
        result, _ = self.run_play(mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("staged rollout", result.stderr)
        self.assertEqual(mock.puts, [])

    def test_release_never_replaces_a_newer_version_code(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK, "production": {
            "track": "production",
            "releases": [{"name": "v4.4.0", "versionCodes": ["4040099"],
                          "status": "completed"}],
        }})
        result, api = self.run_play(mock, MODE="promote", TRACK="production",
                                    TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("higher than 4030001", result.stderr)
        self.assertEqual(mock.puts, [])
        self.assertNotIn(f"POST {EDITS}/e1:commit", api.calls())

    def test_beta_takes_a_lower_version_code(self):
        mock = PlayMock(tracks={"beta": {"track": "beta", "releases": [{
            "name": "v4.4.0-beta.1", "versionCodes": ["4040001"], "status": "completed",
        }]}})
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mock.puts[0]["releases"][0]["versionCodes"], ["4030001"])
        self.assertEqual(api.calls()[-1], f"POST {EDITS}/e1:commit")

    def test_halted_rollout_is_replaced(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK, "production": {
            "track": "production",
            "releases": [{"name": "4.2.0", "versionCodes": ["420003"],
                          "status": "halted", "userFraction": 0.2}],
        }})
        result, _ = self.run_play(mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(mock.puts), 1)

    def test_commit_that_needs_a_manual_review_is_left_for_play_console(self):
        mock = PlayMock(manual_review=True)
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(api.calls().count(f"POST {EDITS}/e1:commit"), 2)
        self.assertEqual(
            api.requests[-1].query.get("changesNotSentForReview"), "true"
        )
        self.assertIn("Send the changes for review in Play Console", result.stdout)

    def test_draft_app_gets_a_draft_release(self):
        mock = PlayMock(draft_app="put")
        result, api = self.run_play(
            mock, MODE="build", TRACK="alpha", BETA_TRACK="alpha", TAG="1.0.1-beta.2",
            FAKE_NOTES="Nowości",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mock.puts, [{"track": "alpha", "releases": [{
            "name": "1.0.1-beta.2",
            "versionCodes": ["4030001"],
            "status": "draft",
            "releaseNotes": [{"language": "pl-PL", "text": "Nowości"}],
        }]}])
        self.assertEqual(api.calls().count(f"PUT {EDITS}/e1/tracks/alpha"), 2)
        self.assertEqual(api.calls().count(f"POST {EDITS}/e1:commit"), 1)
        self.assertEqual(api.calls()[-1], f"POST {EDITS}/e1:commit")
        self.assertIn(f"::warning::{PACKAGE} is still a draft app", result.stdout)
        self.assertIn("saved as a draft on the alpha track", result.stdout)
        self.assertIn(
            "is a draft release on the alpha track", (self.dir / "summary.md").read_text()
        )

    def test_draft_app_refusal_at_commit_is_saved_as_a_draft(self):
        mock = PlayMock(draft_app="commit")
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [put["releases"][0]["status"] for put in mock.puts], ["completed", "draft"]
        )
        self.assertEqual(api.calls().count(f"POST {EDITS}/e1:commit"), 2)
        self.assertIn(f"::warning::{PACKAGE} is still a draft app", result.stdout)

    def test_promote_on_a_draft_app_saves_a_draft(self):
        beta = dict(BETA_TRACK, releases=[dict(BETA_TRACK["releases"][0], status="draft")])
        mock = PlayMock(draft_app="put", tracks={"beta": beta})
        result, api = self.run_play(mock, MODE="promote", TRACK="production", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(f"POST {UPLOADS}/e1/bundles", api.calls())
        release = mock.puts[0]["releases"][0]
        self.assertEqual(release["name"], "v4.3.0")
        self.assertEqual(release["status"], "draft")
        self.assertEqual(release["releaseNotes"], [{"language": "pl-PL", "text": "Beta notes"}])
        self.assertIn("draft release on the production track", result.stdout)

    def test_draft_app_with_manual_review(self):
        mock = PlayMock(draft_app="put", manual_review=True)
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(api.requests[-1].query.get("changesNotSentForReview"), "true")
        self.assertIn("Send the changes for review in Play Console", result.stdout)
        self.assertIn(f"::warning::{PACKAGE} is still a draft app", result.stdout)

    def test_another_400_on_the_track_is_not_retried(self):
        # The fifth request is the track PUT.
        mock = PlayMock(errors=[200, 200, 200, 200, 400])
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(api.calls().count(f"PUT {EDITS}/e1/tracks/beta"), 1)
        self.assertNotIn(f"POST {EDITS}/e1:commit", api.calls())
        self.assertNotIn("draft", result.stdout)

    def test_promote_names_the_release_after_the_version(self):
        mock = PlayMock(tracks={"beta": BETA_TRACK})
        result, _ = self.run_play(mock, MODE="promote", TRACK="production", TAG="4.3.0-rc1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(mock.puts[0]["releases"][0]["name"], "4.3.0")

    def test_rate_limits_and_server_errors_are_retried(self):
        mock = PlayMock(errors=[429, 503])
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(api.calls()[:3], [f"POST {EDITS}"] * 3)

    def test_commit_is_not_sent_again(self):
        mock = PlayMock(errors=[200, 200, 200, 200, 200, 503])
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(api.calls().count(f"POST {EDITS}/e1:commit"), 1)

    def test_network_errors_on_reads_are_retried(self):
        mock = PlayMock(errors=[200, None])
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(api.calls()[1:3], [f"GET {EDITS}/e1/bundles"] * 2)

    def test_network_error_on_a_write_is_not_retried(self):
        mock = PlayMock(errors=[None])
        result, api = self.run_play(mock, MODE="build", TRACK="beta", TAG="v4.3.0-beta.1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Network error", result.stderr)
        self.assertEqual(api.calls(), [f"POST {EDITS}"])


if __name__ == "__main__":
    unittest.main()
