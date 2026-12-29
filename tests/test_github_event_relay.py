import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))
import github_action as auth
import github_event_relay as relay


WORKFLOW_ID = "11111111-1111-4111-8111-111111111111"
RUN_ID = "22222222-2222-4222-8222-222222222222"
VERSION_ID = "33333333-3333-4333-8333-333333333333"
RECEIPT = {"run_id": RUN_ID, "published_version_id": VERSION_ID}
REPOSITORY = "fixture-owner/project"
REPOSITORY_ID = 123456789


class Response(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode("utf-8"))
        self.status = status


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.env = {
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_REPOSITORY_ID": str(REPOSITORY_ID),
            "GITHUB_REF": "refs/heads/main",
            "WORKFLOW_RELAY_ID": WORKFLOW_ID,
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example.invalid/token?fixture=1",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request-token-fixture",
        }
        self.event = {
            "repository": {"id": REPOSITORY_ID, "full_name": REPOSITORY, "other": "omit-me"},
            "action": "closed",
            "pull_request": {
                "id": 456, "number": 7, "title": "fixture", "state": "closed",
                "updated_at": "2026-01-01T00:00:00Z", "merged": True,
                "body": "must not forward", "labels": ["omit-me"],
                "base": {"ref": "main", "extra": "omit-me"},
                "head": {"ref": "topic", "sha": "a" * 40},
            },
        }

    def invoke(self, response=202, body=RECEIPT, oidc_error=False, oidc_body=None):
        requests = []

        def open_request(request, timeout):
            requests.append(request)
            if len(requests) == 1:
                if oidc_error:
                    raise HTTPError(request.full_url, 403, "secret error body", {}, io.BytesIO(b"secret"))
                return Response(200, {"value": "oidc-token-fixture"} if oidc_body is None else oidc_body)
            if isinstance(response, Exception):
                raise response
            if response >= 300:
                raise HTTPError(request.full_url, response, "secret error body", {},
                                io.BytesIO(json.dumps(body).encode("utf-8")))
            return Response(response, body)

        with patch.dict(os.environ, self.env, clear=True), patch.object(auth.OPENER, "open", side_effect=open_request):
            try:
                result = relay.relay_merge(self.event)
            except auth.SafeProtocolError:
                self.requests = requests
                raise
        self.requests = requests
        return result

    def test_real_merge_shape_and_ack(self):
        self.assertEqual(self.invoke(), (202, RUN_ID, VERSION_ID))
        self.assertEqual(len(self.requests), 2)
        token, request = self.requests
        self.assertEqual(token.full_url, "https://oidc.example.invalid/token?fixture=1&audience=workflow-github-action")
        self.assertEqual(token.get_header("Authorization"), "Bearer request-token-fixture")
        self.assertEqual(request.full_url,
                         "https://workflow.lirtual.dpdns.org/triggers/github/" + WORKFLOW_ID + "/repo-123456789")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer oidc-token-fixture")
        self.assertEqual(json.loads(request.data), {
            "repository": {"id": REPOSITORY_ID, "full_name": REPOSITORY},
            "action": "closed",
            "pull_request": {"id": 456, "number": 7, "title": "fixture", "state": "closed",
                             "updated_at": "2026-01-01T00:00:00Z", "merged": True,
                             "base": {"ref": "main"}, "head": {"ref": "topic", "sha": "a" * 40}},
        })

    def test_master_and_idempotent_ack(self):
        self.env["GITHUB_REF"] = "refs/heads/master"
        self.event["pull_request"]["base"]["ref"] = "master"
        self.assertEqual(self.invoke(response=200), (200, RUN_ID, VERSION_ID))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(json.loads(self.requests[1].data)["pull_request"]["base"]["ref"], "master")

    def assert_preflight_rejected(self, code="unexpected_merge_event"):
        with self.assertRaisesRegex(auth.SafeProtocolError, "^" + code + "$"):
            self.invoke()
        self.assertEqual(self.requests, [])

    def test_unmerged_is_not_admitted(self):
        self.event["pull_request"]["merged"] = False
        self.assert_preflight_rejected()

    def test_nonclosed_is_not_admitted(self):
        self.event["action"] = "opened"
        self.assert_preflight_rejected()

    def test_wrong_native_event_is_not_admitted(self):
        self.env["GITHUB_EVENT_NAME"] = "push"
        self.assert_preflight_rejected()

    def test_wrong_repository_is_not_admitted(self):
        self.event["repository"]["full_name"] = "other/project"
        self.assert_preflight_rejected()

    def test_wrong_repository_id_is_not_admitted(self):
        self.event["repository"]["id"] += 1
        self.assert_preflight_rejected()

    def test_wrong_branch_is_not_admitted(self):
        self.env["GITHUB_REF"] = "refs/pull/7/merge"
        self.assert_preflight_rejected()

    def test_missing_event_timestamp_is_not_admitted(self):
        del self.event["pull_request"]["updated_at"]
        self.assert_preflight_rejected()

    def test_invalid_workflow_id_cannot_supply_destination(self):
        self.env["WORKFLOW_RELAY_ID"] = "https://elsewhere.invalid/"
        self.assert_preflight_rejected("workflow_id_invalid")

    def test_oversized_event_fails_before_token_request(self):
        self.event["pull_request"]["title"] = "a" * (48 * 1024)
        self.assert_preflight_rejected("event_projection_too_large")

    def test_oidc_failure_does_not_send_workflow_request(self):
        with self.assertRaisesRegex(auth.SafeProtocolError, "^oidc_request_http_403$"):
            self.invoke(oidc_error=True)
        self.assertEqual(len(self.requests), 1)

    def test_malformed_oidc_receipt_does_not_send(self):
        with self.assertRaisesRegex(auth.SafeProtocolError, "^oidc_receipt_invalid$"):
            self.invoke(oidc_body=["invalid"])
        self.assertEqual(len(self.requests), 1)

    def assert_single_failed_send(self, code, **kwargs):
        with self.assertRaisesRegex(auth.SafeProtocolError, "^" + code + "$"):
            self.invoke(**kwargs)
        self.assertEqual(len(self.requests), 2)

    def test_exact_capacity_rejection_is_visible_without_retry(self):
        self.assert_single_failed_send("relay_not_admitted_capacity", response=429,
                                       body={"error": "run_capacity_exceeded"})

    def test_generic_429_is_not_claimed_as_known_capacity_rejection(self):
        self.assert_single_failed_send("relay_http_429", response=429,
                                       body={"error": "unrecognized"})

    def test_redirect_does_not_receive_another_request(self):
        self.assert_single_failed_send("relay_http_302", response=302,
                                       body={"secret": "omit-me"})

    def test_other_rejection_is_not_retried(self):
        self.assert_single_failed_send("relay_http_409", response=409,
                                       body={"error": "published_version_changed"})

    def test_ambiguous_server_failure_is_not_retried(self):
        self.assert_single_failed_send("relay_admission_unconfirmed_http_503", response=503)

    def test_transport_loss_is_not_retried(self):
        self.assert_single_failed_send("relay_admission_unconfirmed",
                                       response=URLError("secret network detail"))

    def test_incomplete_ack_is_not_retried(self):
        self.assert_single_failed_send("relay_admission_unconfirmed",
                                       body={"run_id": RUN_ID})

    def test_oversized_ack_is_unconfirmed(self):
        self.assert_single_failed_send("relay_admission_unconfirmed",
                                       body=RECEIPT | {"extra": "x" * (8 * 1024)})

    def test_cli_never_prints_raw_error(self):
        env = self.env | {"GITHUB_EVENT_PATH": "/fixture/event.json"}
        out, err = io.StringIO(), io.StringIO()
        with (patch.dict(os.environ, env, clear=True),
              patch.object(Path, "read_text", return_value=json.dumps(self.event)),
              patch.object(relay, "relay_merge", side_effect=ValueError("credential-secret-fixture")),
              patch("sys.stdout", out), patch("sys.stderr", err)):
            with self.assertRaises(SystemExit):
                relay.main()
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "GitHub merge relay failed: relay_configuration_invalid\n")

if __name__ == "__main__":
    unittest.main()
