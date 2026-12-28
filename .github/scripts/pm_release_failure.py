"""Explain which stage failed without treating a missing receipt as a failed rollout."""
import json
import os
import sys
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, build_opener

from pm_release_notice import NoRedirect


def report(env):
    region = env["REGION"]
    if region not in ("teable.cn", "teable.ai"):
        raise ValueError("Unknown deployment region")
    skipped = env.get("DEPLOY_SKIPPED") == "true"
    if skipped:
        title = "部署已跳过"
    elif env["DEPLOY_RESULT"] != "success":
        title = {"failure": "部署失败", "cancelled": "部署已取消",
                 "skipped": "发布前置步骤未完成，部署已跳过"}.get(env["DEPLOY_RESULT"], "部署结果未知")
    elif region == "teable.ai" and (env["PROMOTE_RESULT"] != "success" or env["ALIYUN_RESULT"] != "success"):
        title = "部署成功，镜像发布未完成"
    else:
        if env["LAUNCH_RESULT"] != "success":
            title, job = "部署成功，Launch 记录回写失败", f"Record {region} Launch"
        else:
            title, job = "部署成功，Release 收敛失败", f"Finalize {region} release"
        return "orange", title, (
            f"请勿重复部署。原发布锁有效时，在原运行中只重新运行 **{job}** 作业补记。"
            "锁已过期或版本有变时，请先核对发版台。"
        )
    result = "发版台已记录失败。" if env["SETTLE_RESULT"] == "success" else "发版台未确认收到失败回执。"
    return "red", title, result + "请核对实际版本和失败步骤，如需重新部署请从发版台重新获取全局锁。"


def card(env):
    color, title, advice = report(env)
    cn = env["REGION"] == "teable.cn"
    label = "teable.cn（ACK）" if cn else "teable.ai（EKS）"
    stages = [("发布锁预检", "PREFLIGHT"), ("Aliyun 镜像准备", "ENSURE") if cn else ("Release tag", "STAMP"),
              ("CDN patch", "PATCH"), ("ACK 部署" if cn else "EKS 部署", "DEPLOY")]
    if not cn:
        stages += [("latest 提升", "PROMOTE"), ("Aliyun 同步", "ALIYUN")]
    stages += [("Launch 记录", "LAUNCH"), ("Release 收敛", "FINALIZE")]
    lines = []
    for name, key in stages:
        value = "skipped" if key == "DEPLOY" and env.get("DEPLOY_SKIPPED") == "true" else env[key + "_RESULT"]
        lines.append(f"**{name}**　{value}")
    url = f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["GITHUB_RUN_ID"]}'
    lines += [advice, f"[查看 Actions]({url})"]
    return {
        "msg_type": "interactive",
        "card": {
            "header": {"template": color, "title": {
                "tag": "plain_text", "content": f'{label} {title} {env["IMAGE_TAG"]}',
            }},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}}],
        },
    }


def main():
    alert = card(os.environ)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(alert["card"]["elements"][0]["text"]["content"], file=summary)
    hook = os.environ["FEISHU_WEBHOOK_URL"]
    if urlparse(hook).scheme != "https" or not urlparse(hook).hostname:
        raise ValueError("Missing bot URL")
    payload = json.dumps(alert, ensure_ascii=False).encode()
    request = Request(hook, data=payload, headers={"Content-Type": "application/json"})
    with build_opener(NoRedirect).open(request, timeout=20) as response:
        result = json.load(response)
    code = result.get("code", result.get("StatusCode"))
    if type(code) is not int or code != 0:
        raise RuntimeError("Feishu did not acknowledge the release alert")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        sys.exit(f"Release alert stopped with HTTP {exc.code}")
    except Exception as exc:
        sys.exit(f"Release alert stopped ({type(exc).__name__}). Check delivery before retrying.")
