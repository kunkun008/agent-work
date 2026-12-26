# OpenMausBot 对话怎么进原文层

> 2026-12-26 在 OpenMausBot 0.1.212 上实测。全文是通用步骤，不含个人信息。

导出是整理知识库的第一步，不常驻后台，也不另设导出任务。

## 1. 先和本人定三件事

1. **导出谁的**：哪些助手的对话可以存。别人专用的、测试用的助手先排除，单个对话也能排除。
2. **从哪天开始**：存得越早越全。以前整理过的时间段可以只存不核对。
3. **多久整理一次**：导出跟着整理一起跑。软件每个对话只给出最近 2,000 条，工具记录也算在内。聊得多就每天整理，免得前面的取不到。

## 2. 登记一次

```bash
openmausbot bots --json          # 查助手编号
python3 tools/setup.py --yes --knowledge extended --raw on --raw-auto openmausbot \
  --raw-include <助手编号> --raw-exclude <助手或对话编号> --raw-since 2026-12-20
python3 adapters/export_openmausbot.py --configured --dry-run   # 只看条数，不写文件
```

- `--raw-include` 可重复，只增不减。`--raw-exclude` 也可重复，每次给出完整清单，会替换旧清单。
- 加 `--raw-review-since 2026-12-20`，更早的就只存不核对。
- 没选过的助手不导出，会列出来提醒先问用户。

## 3. 以后每次整理

```bash
python3 tools/context.py collect
python3 tools/context.py queue
```

`collect` 先把各对话的新增内容写进 `raw/openmausbot/YYYY-MM.jsonl`，再把本人说的话和任务卡的变化列入待整理。怎么核对、怎么收尾见 [原文层说明](../README.md)。

原文层尽量多留。哪些能进知识库，按知识库自己的规则。

- **算本人的话**：本人在软件里打的字，和在提问卡片上选的答案。只有这些会列入待整理。
- **存下来作上下文**：助手的回答、别的助手说的、定时任务的提示、改设置的通知。不是这个助手自己说的，正文前面用［］写明是谁；分不清来源的写“来源不明”。
- **不存**：工具运行记录和执行命令的审批。图片和附件只存名字或位置。
- 命中密钥、证件号、银行卡号或禁记词的消息不存。`<private>` 没写完整的，只存能确定不私密的部分。本人的话遇到这两种会列出是哪条，整理时回原对话核对。
- 选中的助手所在的群聊一起存。被排除的助手说的话不存，由它发起、没有本人参与的对话也不存。
- 某个对话没导出来，水位线就不动，下次接着取，不漏也不重复。软件没给出来的那段会列出时间。

出处编号是 `omb:<对话编号前 8 位>#<消息编号>`，`python3 tools/tm.py trace --ref 编号` 可以翻回当时那段话。

## 4. 导不出来时

- **找不到 `openmausbot` 命令**：在装有 OpenMausBot 的那台机器上整理。
- **助手没有权限运行导出**：由用户在宿主机终端导出到一个空目录，助手再接手：

  ```bash
  openmausbot export --bot <助手编号> --max-files 0 --max-screens 0 --out <空目录>
  python3 adapters/export_openmausbot.py --from-export-dir <空目录> --dry-run   # 看过没问题再去掉 --dry-run
  python3 tools/context.py collect --feed raw/openmausbot/YYYY-MM.jsonl
  ```

- **想停**：`python3 tools/setup.py --yes --raw-auto none`。已有原文和笔记都保留。
