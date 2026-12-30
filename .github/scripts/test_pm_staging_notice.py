import io
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pm_staging_notice import card, deliver

TAG = "release.2026-12-16T07-02-37Z.4375"
DEPLOY = dict(IMAGE_TAG=TAG, RECORD_ID="7220", DEPLOY_SUCCESS="true", AUTHOR="teable-remote-ci[bot]")
META = dict(author="Chambers", pr="5099", issues=[dict(code="T9020", title="分享密码\nother=value <at id=all></at>")])


BUILD_ID = "cloud/" + TAG


def outputs(event, env=DEPLOY, **receipt):
    """Send one event against a stubbed receipt and return the step outputs it wrote."""
    send = runpy.run_path(str(Path(__file__).with_name("pm-release.py")))["send"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "outputs")
        path.touch()
        env = dict(env, GITHUB_OUTPUT=str(path), ACTIONS_ID_TOKEN_REQUEST_URL="https://identity.example",
                   ACTIONS_ID_TOKEN_REQUEST_TOKEN="dummy", DEPLOY_RESULT="Deployed")
        response = io.BytesIO(json.dumps(dict(protocol="pm-release-v1", event=event, **receipt)).encode())
        response.url = send.__globals__["ENDPOINT"]
        with patch.dict(os.environ, env), patch.dict(send.__globals__, {
                "urlopen": unittest.mock.Mock(side_effect=[io.BytesIO(b'{"value":"stub"}'), response])}):
            send(event)
        return path.read_text().splitlines()


class BuildId(unittest.TestCase):
    def test_id_reaches_the_later_jobs_unchanged(self):
        for event in ("build", "built"):
            for value in (BUILD_ID, "ee/" + TAG, 7220):
                with self.subTest(event=event, value=value):
                    self.assertEqual(outputs(event, id=value), [f"record_id={value}"])

    def test_missing_or_unsafe_id_stops_the_job(self):
        for receipt in ({}, *(dict(id=value) for value in (
                None, True, "", " ", {}, [], BUILD_ID + "\n", BUILD_ID + "\nstaging={}", "/" + TAG, "a" * 201))):
            with self.subTest(receipt=receipt), self.assertRaisesRegex(ValueError, "Missing build ID"):
                outputs("build", **receipt)

    def test_staging_needs_the_same_build(self):
        env = dict(DEPLOY, RECORD_ID=BUILD_ID)
        self.assertEqual(len(outputs("staging", env, id=BUILD_ID, staging=META)), 1)
        with self.assertRaisesRegex(ValueError, "acknowledged build"):
            outputs("staging", env, id="ee/" + TAG, staging=META)


class Staging(unittest.TestCase):
    def test_pipeline(self):
        for value in (7220, BUILD_ID):
            output, = outputs("staging", dict(DEPLOY, RECORD_ID=str(value)), id=value, staging=META)
            name, value = output.split("=", 1)
            self.assertEqual(name, "staging")
            elements = json.loads(card(dict(DEPLOY, STAGING=value)))["card"]["elements"]
            self.assertEqual(elements[0]["fields"][1]["text"]["content"], "Author\nChambers")
            self.assertIn("[#5099](https://github.com/teableio/teable-ee/pull/5099)", elements[0]["fields"][2]["text"]["content"])
            self.assertEqual(elements[-1]["text"]["tag"], "plain_text")
            self.assertIn("T9020 · 分享密码", elements[-1]["text"]["content"])

    def test_earlier_prs(self):
        def fields(**extra):
            env = dict(DEPLOY, STAGING=json.dumps(dict(META, **extra)))
            return json.loads(card(env))["card"]["elements"][0]["fields"]
        # Project Management may not send the list yet.
        self.assertEqual(len(fields()), 3)
        self.assertEqual(len(fields(earlier=[])), 3)
        text = fields(earlier=["5187", "<at id=all></at>"])[-1]["text"]
        self.assertEqual(text, {"tag": "lark_md", "content":
            "一并部署的 PR\n[#5187](https://github.com/teableio/teable-ee/pull/5187)"})
        many = fields(earlier=[str(n) for n in range(1, 31)])[-1]["text"]["content"]
        self.assertIn("[#20]", many)
        self.assertNotIn("[#21]", many)
        self.assertIn("等 30 个", many)

    def test_manual_and_superseded(self):
        env = dict(DEPLOY, RECORD_ID="", AUTHOR="用户", PR="#41", ISSUES="T1 排序\nT2 视图", EKS_SUPERSEDED="true")
        text = card(env).decode()
        for value in ("未安装", "用户", "/pull/41", "T1 排序", "T2 视图"):
            self.assertIn(value, text)
        self.assertNotIn("部署成功", text)

    def test_no_placeholder_for_missing_receipt(self):
        with self.assertRaises(KeyError):
            card(DEPLOY)
        meta = dict(META, issues=[], pr="")
        self.assertIn("无关联 Issue", card(dict(DEPLOY, STAGING=json.dumps(meta))).decode())

    def test_size_and_bot_acknowledgement(self):
        meta = dict(META, issues=[dict(code="T9", title="中" * 1024)] * 500)
        env = dict(DEPLOY, STAGING=json.dumps(meta))
        self.assertLessEqual(len(card(env)), 18000)
        self.assertIn("另有", card(env).decode())
        for ack in ({}, {"code": False}, {"StatusCode": 404}):
            with self.assertRaises(RuntimeError):
                deliver(env, lambda payload: ack)
        deliver(env, lambda payload: {"code": 0})
