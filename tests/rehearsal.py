"""End-to-end rehearsal on a new, fully synthetic copy. Never takes a user corpus."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import field

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "tools"))
import tm

def check(condition, label):
    if not condition:
        raise AssertionError(label)
    print("PASS", label, flush=True)


def hashes(folder):
    return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in folder.rglob("*") if f.is_file()}


def run(root, name, *args, expected=0):
    cp = subprocess.run([sys.executable, "tools/" + name + ".py", *args], cwd=root, timeout=55,
                        env=dict(os.environ, TM_ROOT=str(root), TM_NO_GIT="1",
                                 PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1"),
                        text=True, encoding="utf8", capture_output=True)
    if cp.returncode != expected or "Traceback" in cp.stderr:
        raise RuntimeError((name, cp.returncode, cp.stdout[-400:], cp.stderr[-400:]))
    return cp.stdout + cp.stderr


def reviewed(item, head, sections):
    """Known answers for these specific fictional inputs only."""
    key = head["id"]
    item.update(action=head["status"], owner=head["owner"], next=head["next"],
                title=head["title"], kb=head["kb"], summary=sections["摘要"],
                evidence="合成样本 " + key + "，已核对状态及出处",
                recorded=head["updated"])
    if head["status"] == "handoff":
        item["resume"] = "active"
    if head["status"] in ("done", "cancelled"):
        item["result"] = sections["摘要"].splitlines()[-1].removeprefix("- 现状：")
        if key == "net-20251006-repair":
            item["result"] = "更换转接线，复测通过。"
    if key == "studio-20261216-pull":
        item.update(action="parked", summary="暂不公开，原决定已撤回", decisions=["撤回，等授权复核。"])
    elif key == "life-20261216-cloth":
        item.update(action="uncertain", evidence="选型原文只剩第二个，缺少选项")
    else:
        item["decisions"] = [re.sub(r"^- \[\d+\] ", "", s)
                             for s in sections["用户决定"].splitlines() if s.strip()]
    item["limits"] = [s.removeprefix("- ") for s in sections["注意事项"].splitlines() if s.strip()]
    if key == "net-20261216-retry":
        item["limits"].append("[已排除] 两次导入均无效，仅可在副本复现")


def rehearse(dest):
    field.build(dest / "field")
    root = dest / "field" / "workspace"
    data, snap, snap2 = [dest / name for name in ("旧数据", "快照一", "快照二")]
    out, restored = dest / "试迁", dest / "恢复"
    original = {}
    for card in sorted((root / "tasks").rglob("*.md")):
        if card.name in ("INDEX.md", "ARCHIVE.md", "CURRENT.md"):
            continue
        target = data / card.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(card, target)
        if "inbox" not in card.relative_to(root).parts:
            head, _, sec = tm.parse_card(card.read_text(encoding="utf8"))
            original[head["id"]] = (head, sec)
    shutil.copytree(root / "artifacts", data / "artifacts")
    (data / "artifacts" / "wave.bin").write_bytes(bytes(range(256)))
    (data / "日常待办.md").write_text("交接时还有一张样片签收单要核对", encoding="utf8")
    check(len(original) == 206, "源卡清单共 206 项")
    old = hashes(data)
    run(root, "transfer", "snapshot", data, snap)
    plan = json.loads((snap / "review.json").read_text(encoding="utf8"))
    for row in plan:
        if row["id"]:
            reviewed(row, *original[row["id"]])
        elif "inbox/" in row["path"]:
            row.update(action="note", target="studio-20261216-music", evidence="原留言尚未处理")
        elif row["path"] == "日常待办.md":
            row.update(action="merge", target="bench-20261216-sample", evidence="同一批样片")
        else:
            row.update(action="keep", evidence="演练附件只作原件备份")
    (snap / "review.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf8")
    (data / "新待办.md").write_text("以后复查展架承重", encoding="utf8")
    msg = run(root, "transfer", "stage", snap, out, "--source", data, expected=2)
    check(not out.exists() and "变更" in msg, "发现新增待办，旧快照无法直接切换")
    baseline = hashes(data)
    run(root, "transfer", "snapshot", data, snap2, "--previous", snap)
    plan = json.loads((snap2 / "review.json").read_text(encoding="utf8"))
    added = [r for r in plan if not r["action"]]
    check([x["path"] for x in added] == ["新待办.md"], "相同记录沿用判断，新增项待核")
    added[0].update(action="parked", evidence="新待办仅供未来复核", target="hall-20261219-load",
                    title="展架承重", owner="场务员", summary="以后复查展架承重")
    (snap2 / "review.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf8")
    run(root, "transfer", "stage", snap2, out, "--source", data)
    run(root, "transfer", "restore", snap2, restored)
    run(root, "transfer", "verify", snap2, "--source", restored)
    check(hashes(data) == hashes(restored) == hashes(out / ".migration/original") == baseline,
          "全部原件逐字节一致，含二进制附件、散件和未读留言")
    check(hashes(snap / "original") == old, "第一次快照不变")
    mapping = json.loads((out / ".migration/mapping.json").read_text(encoding="utf8"))
    check({r["path"]:r["sha256"] for r in mapping} == baseline and len(mapping) == len(baseline),
          f"{len(mapping)} 个输入文件均有对应关系")
    active = list((out / "tasks").glob("*/active/*.md"))
    archived = list((out / "tasks").glob("*/archive/*/*.md"))
    check(len(active) == 56 and len(archived) == 151 and
          {p.stem for p in active + archived} == set(original) | {"hall-20261219-load"},
          "206 张原卡和 1 个新待办，编号无遗漏或重复")
    for p in active + archived:
        if p.stem not in original:
            continue
        prior = original[p.stem][0]
        h, _, sections = tm.parse_card(p.read_text(encoding="utf8"))
        status = "parked" if p.stem in {"studio-20261216-pull","life-20261216-cloth"} else prior["status"]
        if (h["status"], h["owner"], h["kb"]) != (status, prior["owner"], prior["kb"]):
            raise AssertionError((p.stem, "归属、状态或知识引用不一致"))
        if p.stem not in sections["迁移前原件"]:
            raise AssertionError((p.stem, "卡片缺原件"))
    check(True, "逐卡核对负责人、有效状态、知识引用和原件指针")

    def brief(key, *extra):
        return run(out, "tm", "brief", key, *extra)

    check("周五发出" not in brief("studio-20261216-pull")
          and "周五发出" in brief("studio-20261216-pull","--full"), "旧计划只出现在历史中")
    check("先换掉旧曲" in brief("studio-20261216-music"), "未读留言需继续处理")
    check("签收单" in brief("bench-20261216-sample","--full"), "合并的零散待办可追溯")
    check("待核实" in brief("life-20261216-cloth"), "缺少选项不擅自做决定")
    check("手工抽查" in brief("bench-20261216-review"), "手工抽查保留，未伪造自动验证")
    check("已取消" in brief("life-20251006-crate"), "取消状态不计入完成")
    check("禁止覆盖原件" in brief("net-20261216-retry"), "活跃限制未丢失")
    check("未找到知识 ID old-chart" in run(out, "tm", "check", "--kb-root", str(root / "knowledge"), expected=1),
          "已知断链仍会报告")
    check("未消化留言" in run(out, "tm", "check", "--strict",expected=1),
          "带未读的候选未获得严格放行")
    run(out, "setup", "--yes", "--knowledge", "cards")
    check("207" in run(out, "context", "collect") and "新增候选 0" in run(out, "context", "collect"),
          "迁移后 207 张卡可供整理，未变内容不重复")
    check(all(f.parent.name == "2025" for f in archived), "归档按原年份保留")
    check("更换转接线" in brief("net-20251006-repair"), "接手即见已核对的维修结论")
    print("合成演练完成。没有切换真实库。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, help="只接受一个全新的目录")
    args = parser.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        rehearse(args.out.resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            rehearse(Path(tmp))
