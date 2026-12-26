"""A user's stop must stop the old next step. A partial change must not freeze the whole task."""
import hashlib
import unittest

from tests.test_v22_setup_and_raw import WorkspaceTest
from tools import tm

NEXT = "整理测试结果并写说明"
STOPS = """
算了，这个别做了
算了
那就算了吧
这个就算了
这件事不做了
先别做了，等我想清楚
先不弄了
不搞了
这个不用做了
不需要做了
别继续了
不要继续做了
先停一下
停
停吧
先停下来
都停了吧
暂停
这个项目先暂停
暂缓一周
先放一放
先放着，下个月再说
这个先搁置
搁置吧
放弃吧
放弃这个项目
打住
等我通知再动
先别动，等我回来
取消
取消这个任务
整个计划取消
撤回刚才的授权
原计划作废
撤销上一条决定
不再推进
不再需要了
停止开发
这个 先 停
我改主意了，不做了
太贵了，算了
目前先不推进
Stop.
please stop this for now
put it on hold
let's pause this
cancel the task
never mind, forget it
don't continue
""".strip().splitlines()
PARTS = """
不再用蓝色，改成绿色
封面别做了
不要做深色模式
先别改正式库
停止使用旧接口
暂停自动续费
取消周报推送
放弃方案B
上一版配色作废
不用做表格
如果三天没回，就算了
超过预算的话就停
要不要先停一下？
是不是可以不做了？
stop using the blue theme
""".strip().splitlines()
KEEP_GOING = """
不再用蓝色，改成绿色，其他继续做
封面别做了，其余照旧
继续做，不再用蓝色
总算了结了
打算了解一下成本
我算了一下，大概要三天
费用算了两遍，都是对的
不要停，继续
不用暂停
别停下来
不要做得太花
不要做成表格形式的
没有取消，还是按计划走
可以，就按这个做
用户同意先发草稿
字体大一点，颜色淡一点
停车场那张图保留
之前说先停，现在继续
不停地重试也可以
等我看完初稿给意见
默认关闭，由用户打开
don't stop, keep going
no need to pause
""".strip().splitlines()


class Wording(unittest.TestCase):
    def effects(self, lines, step=NEXT):
        return {line: tm.decision_effect(line, step) for line in lines}

    def test_a_stop_pauses(self):
        self.assertEqual({k: v for k, v in self.effects(STOPS).items() if v != "pause"}, {})

    def test_a_partial_or_unsure_stop_asks(self):
        self.assertEqual({k: v for k, v in self.effects(PARTS).items() if v != "ask"}, {})

    def test_everything_else_goes_on(self):
        self.assertEqual({k: v for k, v in self.effects(KEEP_GOING).items() if v != ""}, {})

    def test_stopping_the_next_step_itself_pauses(self):
        for line, step in (("先别发布", "发布到公开仓库"), ("封面别做了，其余照旧", "做封面初稿"),
                           ("不再用蓝色，改成绿色，继续做", "用蓝色画三张封面"),
                           ("取消周报推送", "配置周报推送时间"), ("stop using the blue theme", "apply the blue theme")):
            self.assertEqual(tm.decision_effect(line, step), "pause", line)

    def test_the_task_named_in_the_title_is_the_whole_task(self):
        self.assertEqual(tm.decision_effect("分镜试稿不做了", NEXT, "短片 · 分镜试稿"), "pause")
        self.assertEqual(tm.decision_effect("分镜试稿不做了", NEXT, "短片制作"), "ask")
        for line in ("先不改了，用着还行", "先别发", "先不用修", "先不继续改了"):
            self.assertEqual(tm.decision_effect(line, NEXT), "pause", line)


class Cards(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.tid = self.new_card("cover")
        self.card = self.root / f"tasks/demo/active/{self.tid}.md"
        self.write_card("summary", "--next", NEXT, "- 现状：初稿已出")

    def write_card(self, section, *args, code=0):
        version = hashlib.sha256(self.card.read_bytes()).hexdigest()
        return self.run_cli("tm.py", "write", self.tid, section, "--expect-version", version, *args, code=code).stdout

    def decide(self, words, *args):
        return self.write_card("decisions", "--kind", "原话", "--source", "聊天", *args, words)

    def brief(self):
        return self.run_cli("tm.py", "brief", self.tid).stdout

    def test_giving_up_stops_the_old_step(self):
        self.assertIn("已暂停", self.decide("算了，这个别做了"))
        self.assertNotIn(NEXT, self.brief())
        self.assertIn("暂停，核对最新决定", self.run_cli("tm.py", "find", self.tid).stdout)

    def test_partial_change_keeps_the_step_and_reminds(self):
        out = self.decide("不再用蓝色，改成绿色")
        self.assertIn("没有自动暂停", out)
        self.assertIn("问用户", out)
        brief = self.brief()
        self.assertIn("下一步：" + NEXT, brief)
        self.assertIn("决定 [1]", brief)
        self.write_card("summary", "--next", NEXT, "- 现状：已改成绿色")
        self.assertNotIn("决定 [1] 提到", self.brief())

    def test_partial_change_with_continue_is_silent(self):
        out = self.decide("不再用蓝色，改成绿色，继续做")
        self.assertNotIn("没有自动暂停", out)
        self.assertIn("下一步：" + NEXT, self.brief())

    def test_reviewed_stop_does_not_pause_again(self):
        self.decide("先停一下")
        self.write_card("summary", "--next", "等用户恢复", "- 现状：已停")
        self.decide("封面字体大一点")
        self.assertIn("下一步：等用户恢复", self.brief())
        self.decide("还是算了")
        self.assertIn("暂停，核对最新决定", self.brief())

    def test_an_unreviewed_stop_still_counts_after_a_harmless_decision(self):
        self.decide("先停一下")
        self.decide("封面字体大一点")
        self.assertIn("暂停，核对最新决定", self.brief())

    def test_replacing_a_decision_still_needs_review(self):
        self.decide("用蓝色")
        self.decide("用绿色", "--replaces", "1")
        self.assertIn("暂停，核对最新决定", self.brief())


if __name__ == "__main__":
    unittest.main()
