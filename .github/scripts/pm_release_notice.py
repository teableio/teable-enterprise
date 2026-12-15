"""Announce one recorded regional production release. Never retry an ambiguous POST."""
import json
import os
import re
import runpy
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = "teableio/teable-enterprise"
REGIONS = {
    ".github/workflows/manual-ecs-deploy.yml": "teable.ai",
    ".github/workflows/manual-ack-cn-deploy.yaml": "teable.cn",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def source_region(run, source):
    if not (str(run["id"]) == source
            and run["repository"]["full_name"] == REPO
            and run["head_repository"]["full_name"] == REPO
            and run["head_branch"] == "main" and run["event"] == "workflow_dispatch"
            and run["conclusion"] == "success" and run["path"] in REGIONS):
        raise ValueError("A successful main deployment is required")
    return REGIONS[run["path"]]


def card(notice, source):
    tag, note, region = notice["tag"], notice["note"], notice["region"]
    if not (region in REGIONS.values() and re.fullmatch(r"release\.\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ\.\d+", tag)
            and note.strip() and re.fullmatch(r"[0-9]+", source)):
        raise ValueError("Invalid release receipt")
    label = "国际区" if region == "teable.ai" else "国内区"
    title = f"Teable {label} {region} 发布成功 · #{tag.split('.')[-1]}"
    link = f"https://github.com/{REPO}/actions/runs/{source}"

    # Use plain text for the approved changelog so it cannot mention a group.
    # Leave room for the card envelope inside Feishu's 20 KB request limit.
    def encode(text):
        return json.dumps({"msg_type": "interactive", "card": {
            "config": {"wide_screen_mode": True},
            "header": {"template": "green", "title": {"tag": "plain_text", "content": title}},
            "elements": [
                {"tag": "div", "text": {"tag": "plain_text", "content": tag}},
                {"tag": "hr"},
                {"tag": "div", "text": {"tag": "plain_text", "content": text}},
                {"tag": "action", "actions": [
                    {"tag": "button", "text": {"tag": "plain_text", "content": "查看部署记录"},
                     "type": "default", "url": link},
                    {"tag": "button", "text": {"tag": "plain_text", "content": "项目首页"},
                     "type": "default", "url": "https://pm.teable.site/"}
                ]}
            ]
        }}, ensure_ascii=False).encode()

    payload = encode(note)
    while len(payload) > 18000:
        note = note[:len(note) * 3 // 4]
        payload = encode(note.rstrip() + "\n…完整说明见项目首页的部署记录。")
    return payload


def deliver(source, region, receipt, post):
    notice = receipt("noticeClaim")["notice"]
    if notice is None:
        print("Already claimed. No second message was sent.")
        return
    if notice["region"] != region:
        raise ValueError("Regional receipt mismatch")
    result = post(card(notice, source))
    code = result.get("code", result.get("StatusCode"))
    if type(code) is not int:
        raise RuntimeError("Missing bot acknowledgement")
    if code != 0:
        receipt("noticeRejected")
        raise RuntimeError(f"Bot refused delivery, code {code}")
    print(f'Feishu accepted {region} {notice["tag"]}, source run {source}, code 0')
    receipt("noticeSent")


def main():
    source = os.environ["SOURCE_RUN"]
    if not re.fullmatch(r"[0-9]+", source):
        raise ValueError("Invalid deployment run")
    hook = os.environ["FEISHU_WEBHOOK_URL"]
    if urlparse(hook).scheme != "https" or not urlparse(hook).hostname:
        raise ValueError("Missing bot URL")
    opener = build_opener(NoRedirect)
    request = Request(f"https://api.github.com/repos/{REPO}/actions/runs/{source}",
                      headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                               "Accept": "application/vnd.github+json"})
    with opener.open(request, timeout=15) as response:
        region = source_region(json.load(response), source)

    def post(payload):
        req = Request(hook, data=payload, headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=20) as result:
            return json.load(result)

    receipt = runpy.run_path(str(Path(__file__).with_name("pm-release.py")))["send"]
    deliver(source, region, receipt, post)


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        sys.exit(f"Notification HTTP {exc.code} on {urlparse(exc.url).hostname}")
    except (ValueError, RuntimeError) as exc:
        sys.exit(f"Notification stopped: {exc}")
    except Exception as exc:
        sys.exit(f"Notification stopped: {type(exc).__name__}. Check delivery before retrying.")
