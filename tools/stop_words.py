#!/usr/bin/env python3
"""用户的一条决定：是停下整件事，只停一部分，还是照常继续。

只做兜底提醒。判断不了就返回 ask，由执行者去问用户，不替用户下结论。
"""
from __future__ import annotations

import re

# 停止类说法。前后的排除项挡掉“总算了结”“算了一下”“停车场”“不要做得太花”这类同形词。
STOP = re.compile(r"""
    (?<![总打计估换折合核推预清运测演盘结])算了(?!一|[两几多半笔下遍解结又出个]|\d)
  | (?:先|暂时|都|就)?(?:不用|不要|不必|不需要|没必要|无需|不想|不|别|甭)(?:再|用|先|急着)*
      (?:做|弄|搞|干|推进|继续|执行|开发|进行|开始)(?![得成出到法工手作])(?:下去)?
  | (?:先|暂时)(?:不|别)动 | (?:别|不要)(?:再)?动(?!不动)
  | (?:先|暂时|暂)(?:别|不(?!过|说|少|同|错|定|确))(?:再|用|急着)?
  | 不用了(?!解) | 不要了(?!解) | 不需要(?=了|$) | 不再(?:需要)?
  | (?:先|暂|叫|都|全)?停(?![车电水机留顿靠放产职播经更用在滞药课歇])(?:止|下来|下|掉|手|工)?
  | 停用 | 暂缓 | 缓一缓 | 先缓缓 | 先放(?:一放|一下|着|下) | 放一放 | 先?搁(?:置|一搁|着|下)
  | 放弃 | 打住 | 作罢 | 取消 | 撤回 | 撤销 | 撤消 | 作废 | 收回 | 废弃 | 中止 | 终止
  | 等我(?:的)?(?:通知|消息|回来|回复|确认|指示)
  | \b(?:stop(?:ped|ping)?|pause[ds]?|cancel(?:led|ed)?|abort|halt|hold\ off|on\ hold|hold\ on|never\ ?mind
      |forget\ (?:it|this|that|about)|call\ (?:it|this|that)\ off|drop\ (?:it|this|that)|shelve|scrap|give\ up
      |(?:do\ not|don't|dont|no\ longer)\ (?:continue|proceed|go\ ahead|do|start|work\ on|need)
      |supersed\w*|revok\w*|withdraw\w*)\b
""", re.X | re.I)
# “不要停”“没有取消”“不停地”：先拿掉，不算停止。“要不要停”“能不能停”是疑问，不在此列。
NEGATED = re.compile(r"""
    (?<![要能会可])(?:不要|别|不用|不能|不会|不必|不需要|无需|没有|没|未|不)(?:再|被|先)?
      (?:暂停|停(?:止|下来|下|掉|工)?|取消|放弃|搁置|作废|撤回|撤销|中止|终止)(?:地|的)?
  | \b(?:do\ not|don't|dont|no\ need\ to|never|not|without|won't|can't|shouldn't)\ (?:stop|pause|cancel|halt|abort|hold)\w*
""", re.X | re.I)
KEEP = re.compile(r"继续|接着|照旧|照常|照做|照样|不变|按(?:原)?计划|\b(?:keep going|carry on|go on|go ahead|continue|proceed)\b", re.I)
UNSURE = re.compile(r"如果|要是|假如|假设|万一|的话|除非|一旦|要不要|是不是|是否|能不能|可不可以|需不需要|该不该|用不用|[吗？?]"
                    r"|\b(?:if|unless|once|should (?:we|i)|can (?:we|i))\b", re.I)
# “算了，就用绿色”是换个做法，不一定是停下。
INSTEAD = re.compile(r"就用|还是用|改用|改成|改为|换成|就这样|就按|\buse\b|\binstead\b", re.I)
GENERIC = re.compile("|".join(sorted("""
这个 这件 这事 这张 这项 这次 这块 这边 这些 那个 那件 那事 那些 它们 它 整个 整件 整体 全部 所有 全都 一切 都 全 我们 我 咱们 你们 你 大家 用户 本人
项目 任务 计划 事情 事儿 事 工作 卡片 卡 活儿 东西 方案 授权 决定 安排 开发 推进 执行 进行 制作 继续 操作 动作 下去 步骤 下一步 做 弄 搞 动
先 暂时 暂且 目前 现在 当前 今天 今晚 最近 近期 本周 这周 明天 以后 之后 后面 接下来 再说 再 又 还是 就 也 那么 那 干脆 直接 索性 可以 请 麻烦 帮我 把 给 将 被 对
然后 所以 了 吧 啊 呀 哦 嗯 哈 呢 的 地 得 着 过 个 件 张 项 次 一下 一会儿 一段时间 几天 一周 两周 个月 下个月 下月 下周 明年 年后 到时候 到时 有空 等等 等 后 到
想清楚 想好 考虑 通知 回来 上一条 刚才 之前 此前 原来 原 旧 本 该 此 一 急
""".split(), key=len, reverse=True)))
GENERIC_EN = set("""please now for this that it its the a an task tasks project work working on whole entire thing everything all let's lets let us we i you put just here
right away then ok okay well so should to be is are has been doing anymore more longer further time being today until next week month notice again and or plan decision previous
last old current card step immediately temporarily for my your user of in at""".split())


def content(text: str) -> str:
    """去掉“这个、任务、先、please”这类泛称后，还剩下什么具体对象。"""
    text = GENERIC.sub(" ", text)
    text = re.sub(r"[A-Za-z][A-Za-z']*", lambda m: "" if m.group(0).lower() in GENERIC_EN else m.group(0), text)
    return " ".join(re.findall(r"[\u3400-\u9fff]+|[A-Za-z][A-Za-z']*|\d+", text))


def shares(words: str, step: str) -> bool:
    """具体对象是否正出现在下一步里：中文看连续两个字，英文看四个字母以上的词。"""
    pairs = {run[i:i + 2] for run in re.findall(r"[\u3400-\u9fff]{2,}", words) for i in range(len(run) - 1)}
    names = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", words)}
    return any(p in step for p in pairs) or bool(names & {w.lower() for w in re.findall(r"[A-Za-z]{4,}", step)})


def effect(words: str, step: str = "", title: str = "") -> str:
    """pause：旧的下一步必须停；ask：像是只停一部分，拿不准就问用户；空：照常继续。

    说的正是标题里的这件事，按整件算；说的正是下一步要做的东西，旧的下一步也得停。
    """
    def thing(text):
        return " ".join(w for w in content(text).split() if w.lower() not in title.lower())

    words = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", words.replace("’", "'"))
    partial = keep = False
    for sentence in re.split(r"(?<=[。；;！!？?\n])|(?<=\.)\s", words):
        unsure = bool(UNSURE.search(sentence))
        clauses = [c for c in re.split(r"[，,、。；;！!？?\n：:]+|\.(?=\s|$)", sentence) if c.strip()]
        for i, clause in enumerate(clauses):
            clause = NEGATED.sub(" ", clause)
            hits = list(STOP.finditer(clause))
            if not hits:
                keep = keep or bool(KEEP.search(clause))
                continue
            before, after = thing(clause[:hits[0].start()]), thing(STOP.sub(" ", clause[hits[-1].end():]))
            if len(after) == 1 and re.match("先|暂|.*继续", hits[0].group(0)):
                after = ""  # “先不改了”“先别发”：只有动作，没有对象
            keep = keep or bool(KEEP.search(STOP.sub(" ", clause)))
            target = after or before
            other_way = hits[0].group(0).startswith("算了") and INSTEAD.search(" ".join(clauses[i + 1:]))
            if unsure:
                partial = True
            elif not (before or after) and not other_way:
                return "pause"
            elif target and shares(target, step):
                return "pause"
            else:
                partial = True
    return "ask" if partial and not keep else ""
