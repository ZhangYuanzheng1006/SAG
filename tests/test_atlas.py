"""合成事件的顺序与失败分支，非真实客户端集成测试。"""
import unittest

from examples.replay import scenario


class AtlasTest(unittest.TestCase):
    def setUp(self):
        self.state, self.events = scenario()
        (_, self.submit, _, self.start, self.turn, self.report,
         self.sync, self.resume) = self.events

    def apply(self, *events):
        for event in events:
            self.state.apply(event)

    def reject(self, event, reason):
        with self.assertRaisesRegex(ValueError, reason):
            self.state.apply(event)

    def test_cross_device_handoff(self):
        self.apply(*self.events[:5])
        self.assertEqual((self.state.page, self.state.run, self.state.status),
                         ("p15", "r17", "running"))
        self.apply(self.report)
        self.assertEqual((self.state.status, self.state.board_version), ("succeeded", 7))
        self.reject(self.resume, "先刷新")
        self.apply(self.sync, self.resume)
        self.assertEqual(self.state.board_version, 8)
        self.assertEqual(self.state.session, ("desk", "dsh", "desktop", "s42"))
        self.assertEqual(self.state.starts, 1)

    def test_retries_do_not_execute_again(self):
        self.apply(*self.events, self.submit, self.start, self.report, self.sync)
        self.assertEqual((self.state.starts, self.state.status), (1, "succeeded"))
        self.reject(self.start | {"run": "r18"}, "另启执行")

    def test_reused_key_with_changed_input(self):
        self.apply(self.submit)
        for change in ({"target": "other"}, {"artifact": "A17"}, {"action": "write"}):
            self.reject(self.submit | change, "请求冲突")
        self.assertEqual(self.state.starts, 0)

    def test_wrong_delivery_and_run(self):
        self.reject(self.start, "投递不匹配")
        self.apply(self.submit, self.start)
        self.reject(self.report | {"run": "r18"}, "执行不匹配")

    def test_two_editors_turn_the_same_page(self):
        self.apply(self.submit, self.start, self.turn)
        self.reject(self.turn | {"page": "p16"}, "页版本冲突")
        self.assertEqual((self.state.page, self.state.run), ("p15", "r17"))

    def test_unknown_outcome_needs_reconciliation(self):
        self.apply(self.submit, self.start, self.report | {"status": "uncertain", "receipt": ""})
        self.reject(self.sync, "缺少已核对")
        self.reject(self.start | {"run": "retry"}, "另启执行")
        self.apply(self.report | {"seq": 2})
        self.assertEqual((self.state.status, self.state.starts), ("succeeded", 1))

    def test_cancel_racing_with_commit(self):
        pending = self.report | {"status": "cancelling", "receipt": ""}
        self.apply(self.submit, self.start, pending, self.report | {"seq": 2}, pending)
        self.assertEqual(self.state.status, "succeeded")
        self.reject(pending | {"seq": 3, "status": "cancelled"}, "非法状态转换")

    def test_wrong_or_contradictory_receipt(self):
        self.apply(self.submit, self.start)
        self.reject(self.report | {"receipt": "merge-A17"}, "缺少目标收据")
        self.apply(self.report)
        self.reject(self.report | {"status": "failed", "receipt": ""}, "同序号内容冲突")

    def test_missing_board_delta(self):
        self.apply(self.submit, self.start, self.report)
        self.reject(self.sync | {"version": 9}, "缺少卡片增量")
        self.reject(self.sync | {"base": 8, "version": 9}, "重取卡片基线")
        self.assertEqual(self.state.board_version, 7)

    def test_location_requires_instance(self):
        self.apply(*self.events[:-1])
        self.reject(self.resume | {"session": ["desk", "dsh", "s42"]}, "缺少会话定位")
        self.assertFalse(self.state.session)

    def test_same_session_id_in_another_instance(self):
        self.apply(*self.events[:-1])
        other = ["desk", "dsh", "sandbox", "s42"]
        self.reject(self.resume | {"session": other}, "未核实原生会话")
        self.assertFalse(self.state.session)

    def test_same_version_cannot_replace_window(self):
        self.apply(*self.events[:-1])
        self.reject(self.sync | {"locator": "window-25"}, "同版卡片内容冲突")
        self.apply(self.resume)
        self.assertEqual(self.state.locator, "window-24")

    def test_revocation_precedes_offline_replay(self):
        self.apply(*self.events, {"op": "revoke"})
        for event in (self.sync, self.resume, self.events[0]):
            self.reject(event, "视图不可用")
        self.assertFalse(self.state.published or self.state.session)
