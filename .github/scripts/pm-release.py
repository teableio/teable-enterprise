#!/usr/bin/env python3
"""Send one immutable delivery event, attested by this Actions job."""
import hashlib
import json
import os
import re
import sys
import time
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

ENDPOINT = "https://web--pm.teable.site/release-api/receipt"
PROTOCOL = "pm-release-v1"
FIELDS = {
    "build": ["TAG", "EDITION", "COMMIT_MESSAGE", "COMMIT", "AUTHOR", "PR"],
    "built": ["RECORD_ID", "EDITION", "STATUS", "START_TIME"],
    "staging": ["RECORD_ID", "DEPLOY_RESULT", "IMAGE_TAG"],
    "validate": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "TARGET", "IMAGE_TAG"],
    "launch": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "REGION", "IMAGE_TAG"],
    "finalize": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "TARGET"],
    "failed": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "TARGET"],
    "rollbackCheck": ["SOURCE_LAUNCH_ID", "ROLLBACK_LOCK_ID", "REGION", "IMAGE_TAG"],
    "rollbackDone": ["SOURCE_LAUNCH_ID", "ROLLBACK_LOCK_ID", "REGION", "IMAGE_TAG"],
    "rollbackFailed": ["SOURCE_LAUNCH_ID", "ROLLBACK_LOCK_ID"],
    "artifactCheck": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "IMAGE_TAG", "RELEASE_NOTE"],
    "artifactDone": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "IMAGE_TAG"],
    "artifactFailed": ["RELEASE_RECORD_ID", "PUBLISH_LOCK_ID", "IMAGE_TAG"],
    "probe": [],
    "noticeClaim": ["SOURCE_RUN"],
    "noticeSent": ["SOURCE_RUN"],
    "noticeRejected": ["SOURCE_RUN"],
}


def build_id(value):
    """The receipt's build ID, an opaque key such as "cloud/release.<date>.<number>"."""
    # It becomes a step output, so it has to stay on one line.
    if type(value) not in (int, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", str(value)):
        raise ValueError("Missing build ID")
    return str(value)


def payload(action, env):
    fields = {field: env.get(field, "") for field in FIELDS[action]}
    return json.dumps(dict(event=action, **fields), ensure_ascii=False, separators=(",", ":")).encode()


def send(action):
    body = payload(action, os.environ)
    # Bind the short-lived attestation to these exact bytes. Never log the JWT.
    audience = PROTOCOL + ":" + hashlib.sha256(body).hexdigest()
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    url += ("&" if "?" in url else "?") + urlencode({"audience": audience})
    auth = "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
    with urlopen(Request(url, headers={"Authorization": auth, "User-Agent": "Teable-Release-Actions/1"}), timeout=15) as response:
        token = json.load(response)["value"]
    request = Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "Teable-Release-Actions/1", "X-Release-Identity": token,
    })
    with urlopen(request, timeout=25) as response:
        if response.url != ENDPOINT:
            raise RuntimeError("Unexpected receipt redirect")
        result = json.load(response)
    if result.get("protocol") != PROTOCOL or result.get("event") != action:
        raise RuntimeError("This endpoint did not acknowledge the event")
    if action in ("build", "built"):
        record = build_id(result.get("id"))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("record_id=" + record, file=out)
    if action == "staging":
        notice = result.get("staging")
        if str(result.get("id")) != os.environ["RECORD_ID"] or not isinstance(notice, dict):
            raise ValueError("Missing staging metadata for the acknowledged build")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            # A single line, even when titles contain newlines or Actions syntax.
            print("staging=" + json.dumps(notice, ensure_ascii=True), file=out)
    print("Project Management acknowledged " + action)
    return result


def deliver(action):
    # The same run can acknowledge these two events again after a lost response.
    if action not in ("launch", "finalize"):
        return send(action)
    try:
        return send(action)
    except HTTPError as exc:
        if exc.code not in (408, 429, 500, 502, 503, 504):
            raise
        exc.close()
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        pass
    print(f"::warning::Temporary {action} receipt failure. Retrying only the receipt.")
    time.sleep(5)
    return send(action)


if __name__ == "__main__":
    try:
        deliver(sys.argv[1])
    except HTTPError as exc:
        host = urlparse(exc.url).hostname
        kind = exc.headers.get_content_type()
        trace = exc.headers.get("cf-ray", "-")
        sys.exit(f"{host} rejected {sys.argv[1]} (HTTP {exc.code}, {kind}, trace {trace})")
