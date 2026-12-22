"""Render the recorded cloud build, not the actor dispatching the deployment."""
import json
import os
import re
import sys
from urllib.parse import urlparse
from urllib.request import Request, build_opener

from pm_release_notice import NoRedirect


def clean(value, size=220):
    return " ".join(value.split())[:size]


def pull(value):
    """Link a PR number or URL. Anything else stays text."""
    text = clean(value, 96)
    number = re.fullmatch(r"(?:https://github\.com/teableio/teable-ee/pull/|#)?([1-9]\d*)", text)
    if not number:
        return text, False
    n = number[1]
    return f"[#{n}](https://github.com/teableio/teable-ee/pull/{n})", True


def card(env):
    earlier = []
    if env.get("RECORD_ID"):
        meta = json.loads(env["STAGING"])
        author, pr = meta["author"], meta["pr"]
        # Other PRs this build is the first to ship, mostly because their own
        # build was cancelled by the next merge.
        earlier = [link for link, known in map(pull, meta.get("earlier", [])) if known]
        issues = [f'{item["code"]} · {clean(item["title"])}' for item in meta["issues"]]
    else:
        # Manual deployments can still supply explicit metadata.
        author, pr = env.get("AUTHOR", ""), env.get("PR", "")
        issues = [clean(t) for t in env.get("ISSUES", "").splitlines() if t.strip()]
    tag = clean(env["IMAGE_TAG"])
    superseded = env.get("EKS_SUPERSEDED") == "true"
    success = env["DEPLOY_SUCCESS"] == "true" and not superseded
    title = "🚀 Staging 部署成功" if success else "❌ Staging 部署失败"
    if superseded:
        title = "Staging 已被更新的版本取代，未安装"
    pr, linked = pull(pr)

    def field(label, text, linked=False):
        return {"is_short": True, "text": {
            "tag": "lark_md" if linked else "plain_text", "content": f"{label}\n{text}"}}

    more = []
    if earlier:
        text = " ".join(earlier[:20])
        if len(earlier) > 20:
            text += f" 等 {len(earlier)} 个"
        more = [field("一并部署的 PR", text, True)]

    def encode(count):
        lines = ["• " + t for t in issues[:count]]
        if len(issues) > count:
            lines.append(f"另有 {len(issues) - count} 个问题，详见项目管理。")
        text = "\n".join(lines) or "无关联 Issue"
        return json.dumps({"msg_type": "interactive", "card": {
            "header": {"template": "yellow" if success else "red",
                       "title": {"tag": "plain_text", "content": f"{title} {tag}"}},
            "elements": [
                {"tag": "div", "fields": [field("Tag", tag), field("Author", clean(author, 120) or "未知"),
                                           field("PR", pr or "无", linked), *more]},
                {"tag": "hr"},
                # Titles are user input. Never interpret them as Markdown, links or mentions.
                {"tag": "div", "text": {"tag": "plain_text", "content": "📋 关联 Issue\n" + text}},
            ]}}, ensure_ascii=False).encode()

    count = min(len(issues), 50)
    payload = encode(count)
    while len(payload) > 18000 and count:
        count = count * 3 // 4
        payload = encode(count)
    return payload


def deliver(env, post):
    result = post(card(env))
    code = result.get("code", result.get("StatusCode"))
    if type(code) is not int or code != 0:
        raise RuntimeError("Missing or negative bot acknowledgement")
    print("Feishu accepted the staging notification, code 0")


def main():
    hook = os.environ["FEISHU_WEBHOOK_URL"]
    if urlparse(hook).scheme != "https" or not urlparse(hook).hostname:
        raise ValueError("Missing bot URL")

    def post(payload):
        req = Request(hook, data=payload, headers={"Content-Type": "application/json"})
        with build_opener(NoRedirect).open(req, timeout=20) as response:
            return json.load(response)

    deliver(os.environ, post)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(f"Staging notification stopped ({type(exc).__name__}). Check delivery before retrying.")
