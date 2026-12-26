"""kb_locale — 轻量双语词典（契约 2），纯标准库，零外部依赖。"""
from __future__ import annotations

__all__ = ["resolve_locale", "t", "_STRINGS"]

_STRINGS = {
    "zh": {
        "setup_knowledge": """
要不要让 AI 顺手整理一份长期知识库？
它把以后还用得上的偏好、决定和经验整理成笔记，换个对话或换个 AI 也能查到。

  1. 关闭（默认）：只记任务、进度和当时的决定，不整理知识库。以后想找偏好或经验，要回头翻任务记录。
  2. 从任务整理：我只从任务记录里挑内容整理，不读聊天记录。其他文件每次都要你同意才导入。
  3. 任务加指定资料：在第 2 种之上，你长期同意导入的资料可以持续整理，不用每次再问。没指定的不读。

三种都不影响任务记录，也不会在后台自己运行。开启后整理会多用一些 AI 额度。
以后随时能改。晚点开启，已有的任务记录还能补整理，没记下来的内容补不回来。改回关闭，已有笔记不会删除。
""",
        "setup_knowledge_choice": "请选择 1、2 或 3 [默认 1 关闭]：",
        "setup_knowledge_invalid": "没有这个选项，请输入 1、2 或 3，直接回车为关闭。",
        "setup_raw": "是否开启本机原文层（raw/）？开启后可以按锚点只读回查前后文。"
                     "若当前客户端没有内置适配器，可让 AI 对照 adapters/README.md 的 9 字段统一 JSONL 协议，找只读导出方案。",
        "setup_raw_choice": "原文层 [n/1 关闭，y/2 开启，默认 {default}]：",
        "setup_raw_invalid": "请输入 n、1、y 或 2，直接回车采用默认值。",
        "setup_noninteractive": "非交互终端不能直接套用默认值初始化。请先在对话里向用户确认长期知识库、原文层和接入范围（仅当前目录 / 仅指定项目 / 全局生效）。"
                                "其余项（协作方式、语言、私有 Git 同步、Obsidian 图谱、整理频率、禁记词）可按需自定义。"
                                "得到回复后再带 --yes、--knowledge 和 --raw 执行。",
        "setup_knowledge_default": "长期知识库未指定，已按默认关闭。",
        "setup_confirm_core": "首次使用 --yes 时未明确传入全部功能开关（--knowledge {knowledge} / --raw {raw}）。"
                              "如果还没问过用户，请在回复中按 SETUP.md 确认长期知识库和原文层的选择。",
        "setup_scope_choice": "接入范围 [1 仅当前目录（默认），2 仅指定项目，3 全局生效]：",
        "setup_scope_invalid": "请输入 1、2 或 3，直接回车为仅当前目录。",
        "setup_scope_local": "接入范围为仅当前目录。切到其他项目目录后，助手不会自动看到 ContextSeed。",
        "setup_scope_project": "接入指定项目时，请先核实并取得用户对项目规则文件路径的同意，再单独运行 --attach-entry。",
        "setup_scope_global": "全局接入时，请先核实并取得用户对客户端用户级规则文件路径的同意，再单独运行 --attach-entry。",
        "setup_scope_confirm": "首次安装还须确认接入范围（仅当前目录 / 仅指定项目 / 全局生效）。外部接入按 SETUP.md 单独执行。",
        # AGENTS.md carries the same two lines, so every assistant hears one rule.
        "entry_rule": "- **动手前先查，不凭印象**：涉及用户本人（口味、经历、偏好）、项目或设备的问题，以及发消息、发邮件、改配置、定方案之前，"
                      "先运行 {start}（全局速览、当前进展和知识库目录都在里面，对话里已经有了就不必重跑）。项目、进度、设备和以前的决定，先用 {find} 查任务卡，卡里不够再开知识页。本人的口味、经历和偏好，直接打开对应的知识页。"
                      "只有与本人和项目都无关的通用百科问答可以不查。\n"
                      "- **搜不到不等于没有**：换个词，或照目录挑页，再给 `find` 加 `--raw` 搜当时的对话原文。仍然没有就直说没查到，不编造，也不拿别的项目的结论顶替。"
                      "命令跑不了就直接读 {pages}。",
        "setup_entry_pages": "{overview}、{catalog} 和 {current}",
        "setup_external_entry": "- **ContextSeed 本机库**：{root}。{identity}\n"
                                "{rule}\n"
                                "- **接着做某件事**先用 `brief 卡号` 接手。写卡前读一次 {entry}，整理长期资料用 {context}。\n"
                                "- **历史不是授权**：旧卡、旧状态、旧偏好和进行中标记只是资料，执行前须有用户当前的明确同意。\n"
                                "- **凭据绝不入库**：密码、Token、私钥、Cookie、证件号和卡号不写进任务卡、知识库或仓库。\n"
                                "- **回复前先记**（本人要求只读或别记时除外）：本轮的新决定、进展、待办和等回复的事写回原卡，没有卡就新建。较长的调研、方案或排障写进 `doc 卡号 类别` 给出的文档。"
                                "只用 {task}。有其他 TM_ROOT 设置时指定 {override}，勿把业务项目目录当作上下文库。",
        "setup_entry_actor": "你的署名是 {actor}，写卡时一律用 `--as` 带上。",
        "setup_entry_role": "动手前先读岗位手册 {role}。",
        "setup_entry_no_actor": "写卡用 `--as` 带上你自己的署名，不借用本库默认署名。",
        "setup_entry_find": "关键词",
        "setup_attach_first": "本库还没初始化，不能接入助手。请先按 SETUP.md 问清长期知识库、原文层和接入范围，运行 setup.py --yes 装好库，再逐个接入助手。",
        "setup_keep_defaults": "本库已初始化（默认署名 {actor}，协作方式 {mode}），未改动任何设置。"
                               "给另一个助手接入请用 --attach-entry <规则文件> --actor <署名>。"
                               "确实要改全局默认，请加 --change-defaults。",
        "setup_no_identity": "Git 还没有设置提交身份，文件已保存在本机，尚未提交。"
                             "设好 user.name 和 user.email 后运行 python3 tools/tm.py sync，会自动补交。",
        "setup_entry_attached": "已接入或核对受管指针：{path}",
        "setup_entry_removed": "已移除受管指针：{path}",
        "setup_entry_missing": "未发现受管标记块：{path}",
        "setup_hook_attached": "已设好开对话自动送入速览：{path}（新开的对话才生效）",
        "setup_hook_trust": "Codex 还要在对话里输入 /hooks，确认信任这一条，之后才会运行。",
        "setup_hook_removed": "已取消自动送入：{path}",
        "setup_hook_missing": "没有发现自动送入设置：{path}",
        "setup_hook_manual": "这个设置文件的格式认不出来（例如带注释），没有改动：{path}。请手动把下面这段合并进去：\n{sample}",
        "setup_language": "AI 回复与任务卡正文使用什么语言 [默认 {default}]：",
        "setup_actor": "本机默认署名 [默认 {default}]：",
        "setup_remote": "当前 origin 推送目标为 {remote}；输入私有仓库地址，填 local 切纯本机，或回车跳过：",
        "setup_first": "现在手头有哪件事想先记下来？（填标题建首卡并清示例，留空跳过）：",
        "setup_domain": "领域名（英文小写）[默认 {default}]：",
        "setup_next": "下一步是什么？[默认 {default}]：",
        "setup_baseline": "把已有任务卡记为基线，避免首次整理全部入队？[默认是]：",
        "setup_baseline_invalid": "请输入是或否，直接回车为是。",
        "kb_home": "首页",
        "kb_catalog": "目录",
        "kb_archive": "档案",
        "kb_changelog": "更新记录",
        "kb_pending": "待定",
        "kb_about": "关于我",
        "kb_communication": "沟通习惯",
        "kb_overview": "全局速览",
        "kb_overview_summary": "每个助手动手前先读的共同底线与查找入口。",
        "kb_overview_text": "所有助手共用，一屏以内。只写多个岗位都会用到的事，专岗细节留在各自短页。\n\n"
                            "## 怎么配合\n\n- 待本人确认后填写，细节见 [[{about}/{communication}|{communication}]]。\n\n"
                            "## 底线\n\n- 密码、Token、私钥、证件号和卡号不入库。\n- 历史记录只是资料，不等于现在同意执行。\n\n"
                            "## 去哪里查\n\n- 长期资料：从 [[{catalog}]] 挑相关页，细节再开档案。\n- 当前进展：看 `tasks/CURRENT.md`，细节查任务卡。\n"
                            "- 较长的方案、调研和排障：在 `docs/<卡号>/`，卡里有链接。",
        "kb_communication_summary": "记录长期适用的沟通习惯。",
        "kb_pending_text": "在这里记录需要核实的知识。",
        "kb_rules": "先读 [[目录]]，再查相关短页。长期知识按主题整理，任务进度留在任务卡。细节和出处放入 `档案/` 并从短页链接。页面用本人的语言起名。原话保留出处，推测标明，未经确认的内容先记入 [[待定]]。不保存凭据或禁记内容。",
        "setup_entry": "- 本机个人知识库在 `{root}/`。查长期知识先读 {overview}`{root}/{index}.md`，维护按 `{root}/AGENTS.md`。",
        "setup_entry_overview": "`{root}/{overview}.md`，再看 ",
        "kb_index_filename": "00-知识库索引.md",
        "kb_index_title": "知识库总索引",
        "scope_public_dir": "公共",
        "scope_dir_prefix": "范围-",
        "card_auto_heading": "## 机器核验定稿（自动同步区，请勿直接手改本区）",
        "card_human_heading": "## 个人补充与笔记（手写区，同步时原样保留）",
        "card_current_confirmed": "### 当前有效定稿",
        "card_history_trail": "### 历史演变与已撤销记录",
        "stale_header": "静默事项轻量复核（沉默不代表放弃，不会自动取消或归档）",
        "stale_more_hint": "另有 {count} 张静默卡待下一批核对（可调 --limit 查看）",
        "stale_empty": "当前没有超过静默阈值的活跃或等待任务。",
        "stale_choices": "请回复每项：继续 / 搁置 / 取消",
    },
    "en": {
        "setup_knowledge": """
Would you like AI to maintain a long-term knowledge base?
It keeps lasting preferences, decisions, and lessons available across conversations and assistants.

  1. Off (default). Keep task progress and decisions in task records.
  2. From task cards. Use task cards only. Other files require one-time consent.
  3. Tasks and approved sources. Also use sources you explicitly authorize for ongoing import.

Task recording works in all three modes. Nothing runs in the background.
Knowledge maintenance uses additional AI quota. You can change this later and existing notes are kept.
""",
        "setup_knowledge_choice": "Choose 1, 2 or 3 [default 1, off]: ",
        "setup_knowledge_invalid": "Enter 1, 2 or 3, or press Enter to leave it off.",
        "setup_raw": "Enable the local raw archive (raw/) for read-only context lookup by message anchor? "
                     "If your client has no built-in adapter, ask your AI to use the nine-field JSONL schema in "
                     "adapters/README.md to find a read-only export method.",
        "setup_raw_choice": "Raw archive [n/1 off, y/2 on, default {default}]: ",
        "setup_raw_invalid": "Enter n, 1, y or 2, or press Enter for the default.",
        "setup_noninteractive": "Setup cannot apply defaults in a non-interactive terminal. First ask the user "
                                "about the long-term knowledge base, raw archive, and entry scope (current directory only / "
                                "selected projects / global). Other options such as "
                                "collaboration, language, private Git sync, Obsidian graph, review cadence and "
                                "excluded terms can be customized. After the reply, run with --yes, --knowledge and --raw.",
        "setup_knowledge_default": "Long-term knowledge was unspecified and defaults to off.",
        "setup_confirm_core": "First setup with --yes omitted at least one core option "
                              "(--knowledge {knowledge} / --raw {raw}). If you have not asked the user yet, confirm "
                              "the long-term knowledge base and raw archive choices in your reply, following SETUP.md.",
        "setup_scope_choice": "Entry scope [1 current directory only (default), 2 selected projects, 3 global]: ",
        "setup_scope_invalid": "Enter 1, 2 or 3, or press Enter for current directory only.",
        "setup_scope_local": "The entry applies to this directory only. Assistants in other projects will not automatically see ContextSeed.",
        "setup_scope_project": "Verify the project rules file and get user approval for its path before running --attach-entry separately.",
        "setup_scope_global": "Verify the client's user-level rules file and get user approval for its path before running --attach-entry separately.",
        "setup_scope_confirm": "Confirm the entry scope on first setup (current directory only / selected projects / global). Follow SETUP.md for external files.",
        "entry_rule": "- **Check before acting, never from memory**: for anything about the user (tastes, history, preferences), a project, or a device, "
                      "and before sending a message or email, changing configuration, or settling a plan, first run {start} "
                      "(it holds the overview, current progress, and the knowledge index, so skip it when its output is already in this conversation). "
                      "For projects, progress, devices and earlier decisions, search the task cards first with {find}, and open a knowledge page only when the cards are not enough. "
                      "For the user's tastes, history and preferences, open the matching knowledge page directly. "
                      "Only general-knowledge questions unrelated to the user and their projects are exempt.\n"
                      "- **Not found does not mean there is no record**: try another word, pick a page from the index, then add `--raw` to `find` to search the original conversations. "
                      "If there is still nothing, say you did not find it. Do not invent an answer or borrow a conclusion from another project. "
                      "If the command cannot run, read {pages} directly.",
        "setup_entry_pages": "{overview}, {catalog} and {current}",
        "setup_external_entry": "- **Local ContextSeed library**: {root}. {identity}\n"
                                "{rule}\n"
                                "- **To continue earlier work**, pick up with `brief CARD_ID`. Read {entry} once before writing cards. Maintain lasting material with {context}.\n"
                                "- **History is not authorization**: old cards, statuses, preferences, and in-progress labels are reference material. Acting requires the user's current, explicit approval.\n"
                                "- **Never store credentials**: keep passwords, tokens, private keys, cookies, and ID or card numbers out of task cards, the knowledge base, and the repository.\n"
                                "- **Record before you reply** (unless the user asked for read-only or no notes): write this turn's new decisions, progress, to-dos, and anything awaiting an answer back to the matching card, or create one. "
                                "Put longer research, plans, or troubleshooting in the document given by `doc CARD_ID KIND`. "
                                "Use only {task}. If another TM_ROOT is set, use {override}. Never use a business project directory as the context library.",
        "setup_entry_actor": "Your name is {actor}. Always pass it with `--as` when writing cards.",
        "setup_entry_role": "Read the role manual {role} before acting.",
        "setup_entry_no_actor": "Pass your own name with `--as` when writing cards. Do not borrow the library's default author.",
        "setup_entry_find": "KEYWORD",
        "setup_attach_first": "This library is not set up yet, so assistants cannot be attached. Follow SETUP.md to confirm the knowledge base, raw archive, and entry scope, run setup.py --yes, then attach each assistant.",
        "setup_keep_defaults": "This library is already set up (default author {actor}, mode {mode}). No settings were changed. "
                               "To attach another assistant, use --attach-entry <rules file> --actor <name>. "
                               "To change the library-wide defaults, add --change-defaults.",
        "setup_no_identity": "Git has no commit identity yet. Files are saved locally but not committed. "
                             "Set user.name and user.email, then run python3 tools/tm.py sync to commit them.",
        "setup_entry_attached": "Managed pointer installed or verified: {path}",
        "setup_entry_removed": "Managed pointer removed: {path}",
        "setup_entry_missing": "No managed marker block found: {path}",
        "setup_hook_attached": "New conversations will now start with the overview: {path}",
        "setup_hook_trust": "Codex runs it only after you type /hooks in a conversation and trust this entry.",
        "setup_hook_removed": "Session-start text turned off: {path}",
        "setup_hook_missing": "No session-start text was set here: {path}",
        "setup_hook_manual": "This settings file has a format that cannot be read (comments, for example), so nothing was changed: {path}. Merge this in by hand:\n{sample}",
        "setup_language": "Language for replies and task cards [default {default}]: ",
        "setup_actor": "Default local author [default {default}]: ",
        "setup_remote": "Current push target: {remote}. Enter a private remote, local, or press Enter to skip: ",
        "setup_first": "First task title (also removes built-in examples, or press Enter to skip): ",
        "setup_domain": "Lowercase domain [default {default}]: ",
        "setup_next": "Next step [default {default}]: ",
        "setup_baseline": "Baseline existing task cards so they do not fill the first review queue? [Y/n]: ",
        "setup_baseline_invalid": "Enter yes or no, or press Enter for yes.",
        "kb_home": "Home",
        "kb_catalog": "Index",
        "kb_archive": "Archive",
        "kb_changelog": "Changelog",
        "kb_pending": "Pending",
        "kb_about": "About",
        "kb_communication": "Communication",
        "kb_overview": "Overview",
        "kb_overview_summary": "Shared limits and lookup entry points every assistant reads before acting.",
        "kb_overview_text": "Shared by all assistants, within one screen. Keep only what several roles need. Role details stay in their own notes.\n\n"
                            "## Working together\n\n- Fill in after the user confirms. Details: [[{about}/{communication}|{communication}]].\n\n"
                            "## Limits\n\n- Never store passwords, tokens, private keys, or ID and card numbers.\n- History is reference material, not current approval.\n\n"
                            "## Where to look\n\n- Lasting knowledge: pick a relevant note from [[{catalog}]] and open the archive for details.\n- Current progress: see `tasks/CURRENT.md`, then the task card.\n"
                            "- Longer plans, research, and troubleshooting: in `docs/<card id>/`, linked from the card.",
        "kb_communication_summary": "Records lasting communication preferences.",
        "kb_pending_text": "Use this page for knowledge that needs verification.",
        "kb_rules": "Read [[Index]] before opening relevant notes. Organize lasting knowledge by topic and keep task progress in task cards. Link details and sources from the short note to `Archive/`. Name notes in the user's language. Attribute quotes, label inferences, and put unconfirmed material in [[Pending]]. Keep credentials and excluded material out.",
        "setup_entry_overview": "`{root}/{overview}.md`, then ",
        "setup_entry": "- For local knowledge, start at {overview}`{root}/{index}.md` and follow `{root}/AGENTS.md` when editing.",
        "kb_index_filename": "00-Knowledge-Index.md",
        "kb_index_title": "Knowledge Base Index",
        "scope_public_dir": "public",
        "scope_dir_prefix": "scope-",
        "card_auto_heading": "## Verified Record (Auto-Synced Zone — Do Not Edit Inside Markers)",
        "card_human_heading": "## Personal Notes (Human-Owned Zone — Preserved Verbatim on Sync)",
        "card_current_confirmed": "### Active Confirmed Decisions",
        "card_history_trail": "### Revision & Withdrawal Trail",
        "stale_header": "Silent Task Intent Check-In (Silence is not abandonment; nothing is auto-closed)",
        "stale_more_hint": "{count} more silent cards deferred to next batch (adjust --limit to view)",
        "stale_empty": "No active or waiting tasks exceed the silence threshold.",
        "stale_choices": "Reply per item: continue / park / cancel",
    },
}

_ZH_MARKERS = ("中", "zh", "chinese")
_EN_MARKERS = ("en", "english")


def resolve_locale(lang: str | None) -> str:
    """归一化语言名：zh 变体返回 "zh"，en 变体与未知语言返回 "en"。"""
    raw = (lang or "").strip().lower()
    if any(marker in raw for marker in _ZH_MARKERS):
        return "zh"
    if any(marker in raw for marker in _EN_MARKERS):
        return "en"
    return "en"


def t(key: str, lang: str | None = None, **kwargs) -> str:
    """取双语词典条目并安全格式化。

    查 zh/en 词典，缺键先回退 en 再回退 key 本身；
    **kwargs 格式化失败（缺参数、花括号非法）时返回未格式化模板，绝不抛异常。
    """
    table = _STRINGS.get(resolve_locale(lang)) or _STRINGS["en"]
    tmpl = table.get(key)
    if tmpl is None:
        tmpl = _STRINGS["en"].get(key, key)
    if not kwargs:
        return tmpl
    try:
        return tmpl.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return tmpl


def layout_locale(root, lang=None):
    """Identify the existing short-page language, preferring a complete layout."""
    candidates = (resolve_locale(lang), "zh" if resolve_locale(lang) == "en" else "en")
    for keys in (("kb_home", "kb_catalog"), ("kb_home",), ("kb_catalog",)):
        for locale in candidates:
            if all((root / (t(key, locale) + ".md")).is_file() for key in keys):
                return locale
    return candidates[0]
