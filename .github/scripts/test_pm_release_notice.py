"""Offline tests. Never read a webhook or make requests."""
import json
import unittest
from unittest.mock import Mock

from pm_release_notice import card, deliver, source_region

TAG = "release.2026-12-15T00-00-00Z.123"
REPO = {"full_name": "teableio/teable-enterprise"}
RUN = dict(id=123, repository=REPO, head_repository=REPO, head_branch="main",
           path=".github/workflows/manual-ack-cn-deploy.yaml",
           event="workflow_dispatch", conclusion="success")
NOTICE = dict(region="teable.cn", tag=TAG, note="中文说明\n第二行")


class NotificationTest(unittest.TestCase):
    def test_only_successful_production_runs(self):
        self.assertEqual(source_region(RUN, "123"), "teable.cn")
        self.assertEqual(source_region(dict(RUN, path=".github/workflows/manual-ecs-deploy.yml"), "123"), "teable.ai")
        for change in (dict(id=124), dict(head_branch="trial"), dict(head_repository={"full_name":"other/repo"}),
                       dict(conclusion="startup_failure"), dict(conclusion="failure"), dict(conclusion=None),
                       dict(path=".github/workflows/rollback-launch.yaml"),
                       dict(path=".github/workflows/manual-ecs-staging-deploy.yml"), dict(event="pull_request")):
            with self.assertRaises(ValueError):
                source_region(dict(RUN, **change), "123")

    def test_card_preserves_notes_as_plain_text_within_bot_size(self):
        data = json.loads(card(NOTICE, "123"))["card"]
        self.assertIn("teable.cn", data["header"]["title"]["content"])
        self.assertIn("#123", data["header"]["title"]["content"])
        self.assertIn(TAG, str(data))
        self.assertIn({"tag": "plain_text", "content": NOTICE["note"]},
                      [e.get("text") for e in data["elements"]])
        self.assertLess(len(card(dict(NOTICE, note='繁\\"'*11000), "123")), 19000)

    def test_one_send_only_and_record_result(self):
        for response in ({"code":0}, {"StatusCode":0}):
            dispatch = Mock(return_value=response)
            receipt = Mock(side_effect=[{"notice":NOTICE}, {}])
            deliver("123", "teable.cn", receipt, dispatch)
            self.assertEqual([c[0][0] for c in receipt.call_args_list], ["noticeClaim", "noticeSent"])
            dispatch.assert_called_once()

    def test_no_message_when_duplicate_or_mismatched(self):
        dispatch = Mock()
        deliver("123","teable.cn",Mock(return_value={"notice":None}),dispatch)
        with self.assertRaises(ValueError):
            deliver("123","teable.ai",Mock(return_value={"notice":NOTICE}),dispatch)
        dispatch.assert_not_called()

    def test_rejection_and_unknown_outcomes_are_distinct(self):
        for result in ({"code":19024}, {"code":19024,"StatusCode":0}, {}, TimeoutError()):
            receipt = Mock(side_effect=[{"notice":NOTICE},{}])
            dispatch = Mock(side_effect=[result])
            with self.assertRaises((RuntimeError,TimeoutError)):
                deliver("123","teable.cn",receipt,dispatch)
            dispatch.assert_called_once()
            self.assertEqual(receipt.call_count, 2 if isinstance(result,dict) and "code" in result else 1)
            if receipt.call_count == 2:
                receipt.assert_called_with("noticeRejected")


if __name__ == "__main__":
    unittest.main()
