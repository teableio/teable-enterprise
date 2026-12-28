"""Offline tests for regional settlement, operator instructions and safe retries."""
import importlib.util
import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from pm_release_failure import card, main, report

spec = importlib.util.spec_from_file_location("receipt", Path(__file__).with_name("pm-release.py"))
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)


def run(region="teable.cn", **results):
    env = dict(REGION=region, IMAGE_TAG='test "tag"\nsecond line', GITHUB_REPOSITORY="owner/repo",
               GITHUB_SERVER_URL="https://github.com", GITHUB_RUN_ID="123", SETTLE_RESULT="skipped",
               PREFLIGHT_RESULT="success", STAMP_RESULT="success", ENSURE_RESULT="success",
               PATCH_RESULT="success", DEPLOY_RESULT="success", PROMOTE_RESULT="success",
               ALIYUN_RESULT="success", LAUNCH_RESULT="failure", FINALIZE_RESULT="skipped")
    env.update(results)
    return env


class FailureTest(unittest.TestCase):
    def test_only_the_failed_receipt_job_is_suggested(self):
        for region in ("teable.cn", "teable.ai"):
            for failure in ("failure", "cancelled"):
                for launch, final, job in ((failure, "skipped", f"Record {region} Launch"),
                                           ("success", failure, f"Finalize {region} release")):
                    env = run(region, LAUNCH_RESULT=launch, FINALIZE_RESULT=final)
                    data = card(env)["card"]
                    self.assertEqual(data["header"]["template"], "orange")
                    self.assertIn("部署成功", data["header"]["title"]["content"])
                    self.assertEqual(data["header"]["title"]["tag"], "plain_text")
                    text = data["elements"][0]["text"]["content"]
                    self.assertIn(job, text)
                    self.assertIn("请勿重复部署", text)
                    self.assertNotIn("发版台已记录失败", text)
                    self.assertNotIn(env["IMAGE_TAG"], text)
                    self.assertIn("https://github.com/owner/repo/actions/runs/123", text)
                    self.assertIn(job, (Path(__file__).parents[1] / "workflows" /
                                  ("manual-ack-cn-deploy.yaml" if region == "teable.cn"
                                   else "manual-ecs-deploy.yml")).read_text())

    def test_failed_or_unconfirmed_rollout_never_offers_a_receipt(self):
        for region in ("teable.cn", "teable.ai"):
            for state in ("failure", "skipped", "cancelled"):
                for outcome in ("failure", "skipped", "success"):
                    color, title, advice = report(run(region, DEPLOY_RESULT=state, SETTLE_RESULT=outcome))
                    self.assertEqual(color, "red")
                    self.assertNotIn("部署成功", title)
                    self.assertNotIn("补记", advice)
                    self.assertEqual("发版台已记录失败" in advice, outcome == "success")

    def test_skipped_rollout_and_incomplete_image_promotion_are_distinct(self):
        data = json.dumps(card(run("teable.ai", DEPLOY_SKIPPED="true")), ensure_ascii=False)
        self.assertIn("部署已跳过", data)
        self.assertNotIn("部署成功", data)
        self.assertNotIn("补记", data)
        for key in ("PROMOTE_RESULT", "ALIYUN_RESULT"):
            for state in ("failure", "cancelled", "skipped"):
                color, title, advice = report(run("teable.ai", **{key: state}))
                self.assertEqual(color, "red")
                self.assertIn("镜像发布未完成", title)
                self.assertNotIn("补记", advice)

    @patch("pm_release_failure.build_opener")
    def test_failed_bot_acknowledgement_keeps_the_job_summary_and_sends_only_once(self, opener):
        env = run(FEISHU_WEBHOOK_URL="https://bot.invalid/release")
        post = opener.return_value.open
        post.return_value = BytesIO(b'{"code":19024}')
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with patch.dict(os.environ, dict(env, GITHUB_STEP_SUMMARY=str(summary)), clear=True):
                with self.assertRaises(RuntimeError):
                    main()
            self.assertIn("Record teable.cn Launch", summary.read_text())
        post.assert_called_once()
        self.assertEqual(json.loads(post.call_args.args[0].data), card(env))

    @patch("time.sleep")
    def test_one_retry_for_only_transient_regional_receipts(self, sleep):
        for action in ("launch", "finalize"):
            for error in (TimeoutError(), URLError("timeout"), HTTPError("url", 503, "", {}, BytesIO())):
                with patch.object(receipt, "send", side_effect=[error, "ok"]) as send:
                    self.assertEqual(receipt.deliver(action), "ok")
                    self.assertEqual([c.args for c in send.call_args_list], [(action,), (action,)])
        self.assertEqual(sleep.call_count, 6)
        with patch.object(receipt, "send", side_effect=TimeoutError()) as send:
            with self.assertRaises(TimeoutError):
                receipt.deliver("launch")
            self.assertEqual(send.call_count, 2)

    @patch("time.sleep")
    def test_lock_rejections_other_events_and_unknown_results_are_not_retried(self, sleep):
        for action, error in (("launch", HTTPError("url", 409, "", {}, BytesIO())),
                              ("finalize", HTTPError("url", 403, "", {}, BytesIO())),
                              ("launch", RuntimeError()), ("failed", TimeoutError()),
                              ("noticeClaim", TimeoutError()), ("validate", TimeoutError())):
            with patch.object(receipt, "send", side_effect=error) as send:
                with self.assertRaises(type(error)):
                    receipt.deliver(action)
                send.assert_called_once_with(action)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
