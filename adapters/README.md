# External Raw-Archive Adapters (`adapters/`)

ContextSeed keeps the core workspace decoupled from any specific AI client. Cleaned raw conversation logs stay under `raw/` in a unified, append-friendly plain-text JSONL format so `tools/tm.py trace` can read provenance across tools without locking you into one vendor, and they can be tracked in your own private Git repository once credentials and `<private>` content are filtered out.

## Unified JSONL Schema (9 fields)

Each line in `raw/<source>/<YYYY-MM>.jsonl` is a JSON object with:

- `id`: stable message anchor, with a source-specific prefix to avoid collisions
- `topic`: readable topic or thread title
- `text`: message body after privacy and credential filtering
- `scope`: the project or other scope approved for this export
- `date`: message date as `YYYY-MM-DD`
- `speaker`: `user` for what the person typed or picked themselves, `assistant` for everything else. A line from another source, such as a scheduled prompt or a different bot, starts with that source in ［brackets］
- `source_app`: client identifier such as `openmausbot`
- `thread`: stable thread or session identifier
- `ts`: ISO 8601 message timestamp with a time zone

Use only approved chats. Filter credentials and excluded content before writing, and keep the rest as it is:
what may enter the knowledge base is decided later, by its own rules. Remove `<private>` sections. When the tags do
not match up, keep only what is certain to be outside them (`kb_safety.public_part`). A dry run can verify the schema,
stable anchors and filtering without writing files. Keep the source history read-only.

## Included Adapters

- `export_openmausbot.py`: Read-only adapter for OpenMausBot exported thread directories or JSON files. Supports `--dry-run`, secret/private filtering, and incremental cursor tracking (`raw/cursors.json`). It uses the exclusions saved by `tools/setup.py --raw-exclude` and `--exclude`. With `--configured` it exports the bots chosen by `tools/setup.py --raw-auto openmausbot --raw-include ID` through the official `openmausbot export` command. `tools/context.py collect` runs that step by itself, so no separate export job is needed. One-to-one chats and group rooms are both covered.

Adapters for other AI clients (Claude Code, Codex, Cursor, Gemini, ChatGPT exports) are intentionally left out until verified against each client's real export format.

### 三来源历史重导

仅使用已完成授权和脱敏的九字段月文件。早期一次性导入脚本按月覆盖，禁止直接对正式目录重跑。先在独立目录准备增量，再执行以下命令，输出目录必须全新且位于原文库之外。

```sh
python3 adapters/history_merge.py gemini raw/gemini "$CLEAN_INPUT" "$NEW_REVIEW_DIR"
```

同一会话、时间、角色、正文一致时 Gemini 复用旧引用，新增消息使用稳定摘要。正文或时间变化可能形成新记录，人工核对同秒新增、缺失角色与重新编辑的消息。源内歧义直接停止。Claude 与 ChatGPT 同编号正文冲突时停止。仅生成待复核副本，不自动发布，不替代脱敏。

ChatGPT 候选目录需用完整导出生成活动分支索引。缺少历史、角色变化、索引不一致时应先查明原因。

```sh
python3 adapters/branch_order.py "$EXTRACTED" "$NEW_REVIEW_DIR"
```

验收时抽查同秒问答、跨月父子链、原引用与新增消息。确认归属和隐私后才可纳入原文库。回查使用分支序号，原时间保持不变。
