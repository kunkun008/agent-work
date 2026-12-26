#!/usr/bin/env python3
"""Local, non-destructive migration rehearsal over a user-approved data directory."""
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

import tm


def reject(message):
    tm.die(message,2)


def dump(path, data):
    tm.atomic_write(path,json.dumps(data,ensure_ascii=False,indent=2))


def inventory(root):
    if not root.is_dir() or root.is_symlink():
        reject("只能选择已授权、已脱敏的数据目录。")
    result=[]
    for f in sorted(root.rglob("*")):
        if f.is_symlink() or f.name in (".git",".tm-local.json",".env","__pycache__") or f.suffix in (".key",".pem"):
            reject("来源含链接、运行设置或仓库元数据，请使用独立数据副本。")
        if f.is_dir():
            continue
        if not f.is_file():
            reject("拒绝特殊文件。")
        rel=f.relative_to(root).as_posix()
        data=f.read_bytes()
        text=data.decode("utf-8-sig",errors="replace")
        tm.refuse_secrets(rel+"\n"+text,"待核对材料")
        tid=""
        if f.suffix==".md" and text.startswith("---"):
            m=re.search(r"(?m)^id:[ \t]*(\S+)",text.split("---",2)[1])
            if m:
                tid=m[1]
        result.append(dict(path=rel,id=tid,sha256=hashlib.sha256(data).hexdigest()))
    if not result:
        reject("来源为空。")
    return result


def snapshot(root,out,previous=None):
    manifest=inventory(root)
    shutil.copytree(root,out/"original",symlinks=True)
    if inventory(out/"original")!=manifest or inventory(root)!=manifest:
        reject("复制期间来源变化。")
    dump(out/"manifest.json",manifest)
    rows=[dict(x,action="",evidence="") for x in manifest]
    if previous:
        # Only reuse a disposition for exactly the same path, ID and bytes.
        old={r["path"]:r for r in verify(previous,None)}
        current={r["path"] for r in rows}
        changes={"added":[],"changed":[],"removed":sorted(set(old)-current)}
        for row in rows:
            path=row["path"]
            if path not in old:
                changes["added"].append(path)
            elif all(row[k]==old[path][k] for k in ("id","sha256")):
                row.update(old[path])
            else:
                changes["changed"].append(path)
        dump(out/"changes.json",changes)
        print("增量",len(changes["added"]),"新增",len(changes["changed"]),"变化",
              len(changes["removed"]),"移除。移除清单另查，旧快照仍保留。")
    dump(out/"review.json",rows)
    print("待逐项核对",len(manifest),"项。")


def verify(snap,source):
    files=inventory(snap/"original")
    if json.loads((snap/"manifest.json").read_text(encoding="utf8"))!=files:
        reject("原件哈希与清单不符。")
    if source and files!=inventory(source):
        reject("发现新增、删除或变更，需核对增量后重新生成快照。")
    plan=json.loads((snap/"review.json").read_text(encoding="utf8"))
    if (not isinstance(plan,list) or
            [{k:row[k] for k in ("id","path","sha256")} for row in plan]!=files):
        reject("核对表与原件不一一对应。")
    return plan


def original_time(row):
    # The import date and the date of the old material are different facts.
    when = row.get("recorded")
    if when is not None:
        when = tm.one_line(when, "历史日期")
        if tm.parse_date(when) is None:
            reject("历史日期必须以有效的 YYYY-MM-DD 开头。")
    group = re.search(r"(?:^|/)archive/(\d{4})(?:-\d{2})?/", row["path"])
    year = group[1] if group else (when[:4] if when else "undated")
    return when, year


def convert(plan,source,out):
    # The immutable input list supplies all filesystem paths. The review supplies decisions.
    ids={}
    targets={}
    by_target={}
    for row in plan:
        action=row["action"]
        tid=row.get("target") or row["id"]
        key=row["path"]
        if not str(row.get("evidence") or "").strip() or not action:
            reject("存在未核对条目。")
        tm.refuse_secrets(json.dumps(row,ensure_ascii=False),"核对表")
        if action=="keep":
            if row["id"] and key.startswith(("memory/","tasks/")):
                reject("旧任务须明确处理状态，不能只保留副本。")
            continue
        tm.domain_of(tid)
        targets[key]=tid
        by_target.setdefault(tid,[]).append(row)
        if action in ("merge","note"):
            continue
        if action not in ("uncertain","waiting","active","parked","handoff","done","cancelled") or tid in ids:
            reject("状态非法或目标卡重复。合并需要逐项指定唯一主卡。")
        ids[tid]=row
    for key,tid in targets.items():
        if tid not in ids:
            reject("合并或留言缺目标。")
    for tid,row in ids.items():
        action=row["action"]
        status="parked" if action=="uncertain" else action
        archived=status in ("done","cancelled")
        title=tm.one_line(row.get("title") or Path(row["path"]).stem,"标题")
        owner=tm.one_line(row.get("owner") or "待核实","负责人")
        if action!="uncertain" and (not row.get("summary") or not row.get("owner")):
            reject("已定状态必须有摘要与负责人。")
        nxt="none" if status=="parked" or archived else tm.one_line(row.get("next"),"下一步")
        head=dict(id=tid,domain=tm.domain_of(tid),title=title,owner=owner,status=status,
                  next=nxt,kb=row.get("kb","none"),settle="none",updated=tm.now_str()+" 迁移复核",form="standard")
        recorded, year = original_time(row)
        if recorded:
            head["recorded"] = recorded
            if archived:
                head["updated"] = recorded
        elif archived:
            head["updated"] = "日期未核实"
        head["imported"] = tm.now_str()
        if status=="handoff":
            if row.get("resume") not in ("waiting","parked","active"):
                reject("待接手项缺交出前状态。")
            head["resume_status"]=row["resume"]
        summary="待核实，未授权执行。"+row["evidence"] if action=="uncertain" else row["summary"]
        sections={"摘要":tm.normalize_step(tm.sanitize_section_body(summary),nxt),
                  "用户决定":"","注意事项":"","日志":"- 迁移依据："+tm.one_line(row["evidence"],"依据")}
        if "result" in row:
            if not archived:
                reject("只有已结束的任务能有结案结果。")
            sections["结案结果"] = tm.sanitize_section_body(tm.one_line(row["result"],"结案结果"))
        for field,name in (("decisions","用户决定"),("limits","注意事项")):
            if not isinstance(row.get(field,[]),list):
                reject("决定和限制按条目填写数组。")
            for i,line in enumerate(row.get(field,[]),1):
                if "⟦" in line:
                    reject("只写仍有效且经核对的决定或限制。")
                sections[name]+=f"- [{i}] "+tm.one_line(line,name)+"\n"
        originals=[]
        for item in by_target[tid]:
            key=item["path"]
            content=(source/key).read_text(encoding="utf-8-sig")
            if item["action"]=="note":
                if archived:
                    reject("归档前须核对未处理留言。")
                tm.atomic_write(out/"tasks"/head["domain"]/"inbox"/tid/(item["sha256"][:12]+"-"+str(len(originals))+".md"),content)
            originals.extend(["原始路径 "+key,"核对 "+item["evidence"],*content.splitlines()])
        sections["迁移前原件"]="\n".join("> "+line for line in originals)
        body=tm.dump_card(head,"# "+title,sections)
        tm.parse_card(body)
        tm.refuse_secrets(body,"迁移草稿")
        bucket="archive/"+year if archived else "active"
        tm.atomic_write(out/"tasks"/head["domain"]/bucket/(tid+".md"),body)
    # Keep exact provenance, including loose items and artifacts, outside the action queue.
    dump(out/".migration"/"mapping.json",plan)
    shutil.copytree(source,out/".migration"/"original",symlinks=True)
    if inventory(out/".migration"/"original")!=inventory(source):
        reject("复制后原件不一致。")
    for name in ("AGENTS.md","CLAUDE.md","GEMINI.md","GUIDE.md","SETUP.md","LICENSE",".gitignore","VERSION"):
        if (tm.ROOT/name).is_file():
            shutil.copyfile(tm.ROOT/name,out/name)
    for name in ("tools","templates","agents"):
        src=tm.ROOT/name
        if src.is_dir():
            shutil.copytree(src,out/name,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    for cmd in ("sync","check"):
        subprocess.run([sys.executable,"tools/tm.py",cmd],cwd=out,check=True,
                       env=dict(os.environ,TM_ROOT=str(out),TM_NO_GIT="1"))
    print("候选记录",len(ids),"，原件",len(plan),"。只生成副本，未切换。")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sp=ap.add_subparsers(dest="cmd",required=True)
    for cmd in ("snapshot","verify","stage","restore"):
        p=sp.add_parser(cmd)
        p.add_argument("root",type=Path,help="snapshot 给脱敏数据目录，其余给快照目录")
        if cmd=="snapshot":
            p.add_argument("--previous",type=Path,help="同一资料库的上次快照，仅复用未变文件的核对结果")
        if cmd!="verify":
            p.add_argument("out",type=Path,help="全新、与来源分开的目标目录")
        if cmd in ("verify","stage"):
            p.add_argument("--source",required=cmd=="stage",type=Path,help="比较原库是否又有变更")
    a=ap.parse_args()
    if a.root.is_symlink():
        reject("拒绝链接。")
    root=a.root.resolve()
    if a.cmd=="verify":
        print("已核对文件和路径",len(verify(root,a.source)),"条。状态判断需另审。")
        return
    out=a.out.resolve()
    if (a.out.is_symlink() or out.exists() or out.is_relative_to(root)
            or (a.cmd=="stage" and out.is_relative_to(a.source.resolve()))):
        reject("拒绝覆盖或嵌套写入。")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        dest=Path(tmp)/"fresh"
        if a.cmd=="snapshot":
            if a.previous and (a.previous.is_symlink() or out.is_relative_to(a.previous.resolve())
                               or a.previous.resolve().is_relative_to(root)):
                reject("旧快照与来源或目标必须分开。")
            snapshot(root,dest,a.previous)
        elif a.cmd=="stage":
            plan=verify(root,a.source)
            convert(plan,root/"original",dest)
            if (root/"changes.json").is_file():
                changes=json.loads((root/"changes.json").read_text(encoding="utf8"))
                tm.refuse_secrets(json.dumps(changes,ensure_ascii=False),"增量清单")
                dump(dest/".migration"/"changes.json",changes)
                if changes.get("removed"):
                    print("存在移除的旧文件，请对照旧快照另行复核，不能据此批准切换。")
            if verify(root,a.source)!=plan:
                reject("核对表在生成期间变动。")
        else:
            # Recovery must not depend on a possibly damaged review file.
            manifest=json.loads((root/"manifest.json").read_text(encoding="utf8"))
            if inventory(root/"original")!=manifest:
                reject("原件损坏，停止恢复。")
            shutil.copytree(root/"original",dest,symlinks=True)
            if inventory(dest)!=manifest:
                reject("恢复后校验失败。")
        if out.exists():
            reject("目标已被占用。")
        dest.rename(out)


if __name__=="__main__":
    try:
        main()
    except (KeyError,TypeError,ValueError,AttributeError,OSError,subprocess.CalledProcessError) as e:
        reject("材料或核对表不完整，未覆盖已有目录 · "+type(e).__name__)
