"""User wording is test input only. Every operation, due date and resource is read from Topic 3."""

import unittest
from copy import deepcopy

from studio import course
from studio.base import Clarify
from studio.language import interpret


class LanguageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = course.load("BASE")

    def parse(self, text, previous=None):
        return interpret(self.s, text, previous)

    def test_official_text_and_instruction(self):
        for item in course.catalog():
            if item["ref"] == item["dataset"]:
                continue
            s = course.load(item["ref"])
            for report in [s["instruction"], s["description"] + s["instruction"]]:
                with self.subTest(s["ref"], report=report):
                    f = interpret(s, report)
                    self.assertEqual(f["action"], "schedule")
                    self.assertEqual(s["events"], f["events"])
                    self.assertTrue(f["allow"])

    def test_literal_clock_and_minutes(self):
        for text, end in [
            (
                "M01 在 10 点发生故障，预计 12 点恢复。请优先保障紧急任务 T02 和订单交期，尽量减少计划变更，必要时更换设备。",
                720,
            ),
            ("一号机 上午十点 停机 一小时三十分钟", 690),
            ("1号铣床10:00故障，预计两个半小时后恢复", 750),
            ("m 01：10:00—14:00故障", 840),
            ("Ｍ０１上午十点故障，十点半修好", 630),
            ("M01故障从10点持续1.5小时", 690),
            ("M01现在故障，半小时后修复", 630),
            ("M1从10点到十一点一刻停机", 675),
            ("M01从10点停机到次日1点半", 1530),
            ("M01下午两点恢复", 840),
            ("M01恢复时间由12点改到10点半", 630),
            ("M01恢复推迟30分钟，到12:30", 750),
            ("M01提前半小时恢复", 690),
        ]:
            with self.subTest(text=text):
                f = self.parse(text)
                self.assertEqual(f["changes"], [dict(target="M01", start=600, end=end, kind="fault")])
                self.assertEqual(f["action"], "schedule")
                self.assertTrue(f["allow"])

    def test_strategy_questions_are_not_adjustment_commands(self):
        context = {"allow": True, "last": "verified", "events": self.s["events"]}
        for text in (
            "右移比换机好在哪里",
            "右移比换机好在哪里？",
            "比起换机，右移有哪些优势",
            "换机比右移强在哪",
            "两种方案的利弊呢",
            "右移比换机好多少",
            "右移和换机的不同点",
            "哪种好",
            "对比一下这两个方案的优缺点",
            "右移和换机的区别",
            "有什么区别",
            "哪个方案更好",
            "为什么不选换机",
            "为啥不换机",
            "为何只右移",
            "右移有啥好处",
            "那它好在哪儿",
            "和另一个方案差多少",
            "右移好还是换机好",
            "哪个方案变动少",
            "换机不是只改一个任务吗",
            "两种方案都延期，为什么还选右移",
            "和换机相比呢",
        ):
            with self.subTest(text=text):
                shot = self.parse(text, context)
                self.assertEqual((shot["action"], shot["topic"]), ("query", "why"))
                self.assertTrue(shot["strategy_review"])
                self.assertTrue(shot["allow"])
                self.assertEqual(shot["changes"], [])
                self.assertEqual(shot["events"], context["events"])
        older = interpret(self.s, "右移比换机好在哪里", context, version="4.1.0")
        self.assertEqual(older["action"], "schedule")
        self.assertNotIn("strategy_review", older)

    def test_comparison_does_not_override_a_new_report_or_instruction(self):
        context = {"last": "verified", "allow": True}
        for text in (
            "请比较任务右移和设备替代",
            "重新比较右移和换机，哪个更好？",
            "给出完整调整并解释为什么这么选",
            "请禁止换机，解释为什么右移好",
            "禁止将T02改派至M02，再比较两种方案",
            "如果不换机，会更好吗？",
            "M01 10点到14点故障，右移好还是换机好？",
            "恢复时间改为中午，哪个方案更好？",
        ):
            with self.subTest(text=text):
                frame = self.parse(text, context)
                self.assertEqual(frame["action"], "schedule")
                self.assertNotIn("strategy_review", frame)
        self.assertFalse(self.parse("请禁止换机，解释为什么右移好", context)["allow"])
        for text in (
            "D07 是什么规则？",
            "M02 有哪些空闲时段？",
            "如果不换机，M01最迟几点恢复？",
            "为什么不能把 T02 提前到 11 点？",
        ):
            self.assertNotIn("strategy_review", self.parse(text, context))
        for msg in (
            "M01在10点发生故障，右移比换机好在哪里",
            "M02刚刚坏了，为什么不选右移",
            "M02发生故障，右移比换机好在哪里？",
            "M02 12点坏了右移和换机哪个更好？",
        ):
            with self.subTest(text=msg), self.assertRaises(Clarify):
                self.parse(msg, context)
        same = self.parse("M01故障，为什么不用换机", context)
        self.assertTrue(same["strategy_review"])
        new = self.parse("M01 10点到14点故障右移和换机哪个更好？", context)
        self.assertEqual((new["action"], new["changes"][0]["end"]), ("schedule", 840))

    def test_questions_do_not_replan(self):
        for topic, questions in {
            "orders": ["急单的交期是几点？", "J3的订单任务有哪些？", "J02能否按期？"],
            "machines": ["M02正在干什么", "空闲设备有哪些？", "M01几点恢复？"],
            "tasks": [
                "T02 可以用哪些设备，最早什么时候能加工？",
                "M01的候选任务有哪些？",
                "T06要等哪道工序？",
            ],
            "impact": ["M01故障会影响哪些任务？", "哪些任务会受影响？"],
            "plan": ["查看生产计划"],
            "rules": ["D04 和 D03 的适用条件是什么？", "HC-D01", "如何保护在制任务，有什么规则？"],
            "why": ["为什么推荐设备替代？", "为何不换机？"],
        }.items():
            for question in questions:
                with self.subTest(text=question):
                    f = self.parse(question, {"allow": False})
                    self.assertEqual((f["action"], f["topic"], f["allow"]), ("query", topic, False))
                    self.assertEqual(f["events"], self.s["events"])

    def test_window_questions_are_not_reservations(self):
        for question in (
            "M02在12:00到16:00被占用吗？",
            "M02在12点可用吗",
            "M01 14点恢复吗",
            "M01恢复时间是14:00吗？",
            "M02有没有故障？",
            "请查下11:00到12:00的M02",
            "M02 在11点到12点有空吗？",
            "为什么不能把T02提前到11点？",
            "能不能换机",
            "要不要换机",
        ):
            with self.subTest(question=question):
                f = self.parse(question)
                self.assertEqual(f["action"], "query")
                self.assertTrue(f["allow"])
                self.assertFalse(f["changes"])
                self.assertEqual(f["events"], self.s["events"])
        self.assertEqual(self.parse("M01从10点到14点故障，能否按期？")["changes"][0]["end"], 840)
        self.assertEqual(self.parse("M01从10点到14点故障，T02 要不要换机？")["allow"], True)
        with self.assertRaises(Clarify):
            self.parse("M01不能在14点恢复")
        with self.assertRaises(Clarify) as exc:
            self.parse("M01 11点坏了，什么时候能恢复？")
        with self.assertRaisesRegex(Clarify, "同类时段重叠"):
            self.parse("下午两点恢复", {"pending": exc.exception.pending})

    def test_missing_subject_or_time(self):
        for text in (
            "M01发生了故障，比较方案",
            "M02停机了",
            "M03故障请调度",
            "M01 10点坏了，什么时候能恢复？",
            "故障从10点持续到12点",
            "M03预计13点恢复",
            "M01 10点故障，交期14点",
            "M01在10点故障，M03也故障，请分析",
            "M01从10点故障到12点，M03也坏了，请比较",
            "M03在13点到14点",
            "M01修好时间可能是12:00或13:00",
            "M01故障恢复时间未知",
        ):
            with self.subTest(text=text), self.assertRaises(Clarify):
                self.parse(text)

    def test_supplements(self):
        for *reports, expected in [
            ("M01故障了，请调度", "10点到下午两点", ("M01", "fault", 600, 840)),
            ("M03 11点坏了，什么时候能恢复？", "下午两点恢复", ("M03", "fault", 660, 840)),
            ("M01断电了", "从10点开始", "半小时后恢复", ("M01", "fault", 600, 630)),
            ("M01十点故障，结束时间未定", "中午修复", ("M01", "fault", 600, 720)),
            ("M03坏了预计13点恢复", "11点开始", ("M03", "fault", 660, 780)),
            ("10点发生故障，预计11点半恢复", "设备是M03", ("M03", "fault", 600, 690)),
            ("当前发生故障，请分析", "M01", "10点到11:30", ("M01", "fault", 600, 690)),
            ("M03在13点到14点", "维修", ("M03", "maintenance", 780, 840)),
            ("M01 10点故障，M03也坏了，请比较", "M01 11点修复", "13点到14点", ("M03", "fault", 780, 840)),
        ]:
            with self.subTest(reports=reports):
                ctx = {}
                for line in reports[:-1]:
                    with self.assertRaises(Clarify) as exc:
                        self.parse(line, ctx)
                    self.assertIsNotNone(exc.exception.pending)
                    ctx["pending"] = exc.exception.pending
                f = self.parse(reports[-1], ctx)
                self.assertEqual(f["action"], "schedule")
                self.assertEqual(
                    tuple(f["changes"][-1][k] for k in ("target", "kind", "start", "end")), expected
                )
                if len(f["changes"]) == 2:
                    self.assertEqual(f["changes"][0]["end"], 660)

    def test_parallel_and_sequential(self):
        for text in ["M01，M03同时故障10:00到11:00", "M01和M03均于10点故障，预计11点恢复"]:
            f = self.parse(text)
            self.assertEqual([e["target"] for e in f["changes"]], ["M01", "M03"])
            with self.assertRaises(Clarify):
                self.parse("预计13点恢复", f)
        initial = self.parse("M01午后两点恢复，M02也被借走了，从中午到下午四点")
        before = deepcopy(initial)
        ext = self.parse("钻床13点到14:10维护，T02物料11:30到货", initial)
        self.assertEqual(
            [(e["kind"], e["end"]) for e in ext["events"]],
            [("fault", 840), ("busy", 960), ("maintenance", 850), ("material", 690)],
        )
        denied = self.parse("M01提前半小时恢复，不能换机", ext)
        self.assertFalse(denied["allow"])
        permitted = self.parse("允许换机了", denied)
        self.assertTrue(permitted["allow"])
        after = self.parse("取消M02外占", permitted)
        self.assertEqual(len(after["events"]), 3)
        self.assertEqual(after["events"][0]["end"], 810)
        self.assertEqual(initial, before)
        self.assertEqual(self.s, course.load("BASE"))

    def test_ambiguous_and_unsupported(self):
        for text in [
            "M01和M03故障10点到11点",
            "M01和M03同时故障10点，预计未知",
            "M01十点没发生故障，预计11点恢复",
            "M99停机10点到12点",
            "X99故障10:00到11:00",
            "A01T1可能需要换机",
            "M01于09:00发生故障，11:00恢复",
            "M01于10:00故障，10:65恢复",
            "M01故障10:00到11:00共2小时",
            "M02在10:00故障，预计12:00恢复",
            "撤销M01故障",
            "T04待料到11:30",
            "请修改交期为15:00",
            "取消订单",
            "从零排程",
            "一号钻床10:00停机2小时",
            "M01从10:00到14:00故障，M01从11:00到16:00故障",
            "禁止换机但允许换机",
        ]:
            with self.subTest(text=text), self.assertRaises(Clarify):
                self.parse(text)
        with self.assertRaisesRegex(Clarify, "固定外占"):
            interpret(course.load("S3"), "M02外占改为下午5点结束")
