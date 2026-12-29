#!/usr/bin/env python3
"""Forward one trusted, bounded GitHub PR merge event to Workflow.

The source repository's direct GitHub job supplies OIDC identity. Workflow
independently verifies it against the published source binding. This relay
does not retry ambiguous admission or dispatch another event.
"""
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

import github_action as auth

ORIGIN = "https://workflow.lirtual.dpdns.org"
AUDIENCE = "workflow-github-action"
MAX_EVENT_BYTES = 48 * 1024
MAX_RECEIPT_BYTES = 8 * 1024


def project_merge(event):
    """Read only identity and the native PR fields required by Workflow."""
    try:
        repository = event["repository"]
        pr = event["pull_request"]
        repo_id = repository["id"]
        repo_name = repository["full_name"]
        base = pr["base"]["ref"]
        head = pr["head"]
        if not (
            os.getenv("GITHUB_EVENT_NAME") == "pull_request"
            and event["action"] == "closed"
            and pr["merged"] is True
            and type(repo_id) is int and repo_id > 0
            and str(repo_id) == os.getenv("GITHUB_REPOSITORY_ID")
            and isinstance(repo_name, str) and repo_name == os.getenv("GITHUB_REPOSITORY")
            and isinstance(base, str) and os.getenv("GITHUB_REF") == "refs/heads/" + base
            and type(pr["id"]) is int and pr["id"] > 0
            and type(pr["number"]) is int and pr["number"] > 0
            and isinstance(pr["title"], str)
            and isinstance(pr["updated_at"], str) and pr["updated_at"]
        ):
            raise ValueError()
        payload = {
            "repository": {"id": repo_id, "full_name": repo_name},
            "action": "closed",
            "pull_request": {
                key: pr[key] for key in ("id", "number", "title", "state", "updated_at", "merged")
            } | {"base": {"ref": base}, "head": {"ref": head["ref"], "sha": head["sha"]}},
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise auth.SafeProtocolError("unexpected_merge_event") from None
    if len(body) > MAX_EVENT_BYTES:
        raise auth.SafeProtocolError("event_projection_too_large")
    return repo_id, body


def relay_merge(event):
    workflow_id = os.getenv("WORKFLOW_RELAY_ID", "")
    if not auth.UUID.fullmatch(workflow_id):
        raise auth.SafeProtocolError("workflow_id_invalid")
    repo_id, body = project_merge(event)
    try:
        token = auth.github_token(AUDIENCE)
    except auth.SafeProtocolError:
        raise
    except Exception:
        raise auth.SafeProtocolError("oidc_receipt_invalid") from None
    request = urllib.request.Request(
        f"{ORIGIN}/triggers/github/{workflow_id}/repo-{repo_id}",
        method="POST",
        data=body,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with auth.OPENER.open(request, timeout=25) as response:
            status = response.status
            data = response.read(MAX_RECEIPT_BYTES + 1)
        if status not in (200, 202) or len(data) > MAX_RECEIPT_BYTES:
            raise ValueError()
        receipt = json.loads(data)
        if not isinstance(receipt, dict):
            raise ValueError()
        run_id = receipt.get("run_id")
        version_id = receipt.get("published_version_id")
        if not all(isinstance(x, str) and auth.UUID.fullmatch(x) for x in (run_id, version_id)):
            raise ValueError()
    except urllib.error.HTTPError as error:
        with error:
            if error.code == 429:
                try:
                    details = json.loads(error.read(MAX_RECEIPT_BYTES + 1))
                except Exception:
                    details = None
                if isinstance(details, dict) and details.get("error") == "run_capacity_exceeded":
                    raise auth.SafeProtocolError("relay_not_admitted_capacity") from None
            # A rejection can have an existing admission; a 5xx can be ambiguous.
            diagnostic = "relay_admission_unconfirmed_http_" if error.code >= 500 else "relay_http_"
            raise auth.SafeProtocolError(diagnostic + str(error.code)) from None
    except Exception:
        # A malformed ACK or transport loss does not prove no admission.
        raise auth.SafeProtocolError("relay_admission_unconfirmed") from None
    return status, run_id, version_id


def main():
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        status, run_id, version_id = relay_merge(event)
        print(f"ACK {status} run_id={run_id} published_version_id={version_id}")
    except auth.SafeProtocolError as error:
        print(f"GitHub merge relay failed: {error}", file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print("GitHub merge relay failed: relay_configuration_invalid", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
