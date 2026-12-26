"""Run only in disposable copies. Never inherit the template remote."""
from pathlib import Path
import tempfile, unittest, sys, os, shutil, subprocess, re, concurrent.futures

ROOT=Path(__file__).resolve().parents[1]
ID="demo-20261210-backup-audit"
OWNER="运维示例"

class Flow(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.d=self.root/"local"
        for name in ("tasks","tools","templates","agents"):
            shutil.copytree((ROOT/"tests/fixtures/tasks" if name=="tasks" else ROOT/name),self.d/name)
        for name in ("AGENTS.md","CLAUDE.md","GEMINI.md","INDEX.md",".gitignore"):
            shutil.copy(ROOT/name,self.d/name)
        self.card=self.d/"tasks"/"demo"/"active"/(ID+".md")
        self.inbox=self.card.parent.parent/"inbox"/ID

    def cmd(self,*args,fail=False,setup=False):
        r=subprocess.run([sys.executable,"tools/setup.py" if setup else "tools/tm.py",*args],cwd=self.d,
            capture_output=True,encoding="utf8",env=dict(os.environ,PYTHONUTF8="1",TM_ROOT=str(self.d),TM_NO_GIT="0",GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1"),timeout=20)
        out=r.stdout+r.stderr
        self.assertNotIn("Traceback",out)
        if fail is not None: self.assertEqual(r.returncode!=0,fail,out)
        return out

    def ver(self):
        return re.search("version: (\\w+)",self.cmd("brief",ID))[1]

    def write(self,v,text,fail=False):
        return self.cmd("write",ID,"summary","--as",OWNER,"--expect-version",v,text,fail=fail)

    def test_race(self):
        v=self.ver()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            out=list(pool.map(lambda t:self.write(v,t,None),["进度甲","进度乙"]))
        self.assertEqual(sum("已写入" in x for x in out),1)
        self.write(v,"旧进度",True)
        self.assertNotIn("旧进度",self.card.read_text(encoding="utf8"))

    def test_archive_search(self):
        key="demo-20261120-initial-setup"
        self.assertNotIn(key,self.cmd("find","初始化"))
        out=self.cmd("find","--all","初始化")
        self.assertIn("近似候选",out)
        self.assertIn(key,out)
        self.assertNotIn("近似候选",self.cmd("find","--all","初始"))
        self.assertNotIn(key,self.cmd("find","--all","--domain","other","初始化"))
        self.assertIn("双向拉取",self.cmd("brief",key,"--full"))

    def test_role_pointer(self):
        target=self.root/"client"
        args=("--role","netadmin","--out",str(target),"--all-clients")
        self.cmd(*args,setup=True)
        for name in ("AGENTS.md","CLAUDE.md","GEMINI.md"):
            self.assertIn("agents/netadmin/AGENT.md",(target/name).read_text(encoding="utf8"))
        (target/"AGENTS.md").write_text("local",encoding="utf8")
        self.cmd(*args,setup=True,fail=True)
        self.assertEqual((target/"AGENTS.md").read_text(),"local")

    def test_legacy_layout(self):
        self.card.rename(self.card.parent.parent/self.card.name)
        old=self.d/"tasks/archive/2026"
        old.mkdir(parents=True)
        card=next((self.d/"tasks/demo/archive/2026").glob("*.md"))
        card.rename(old/card.name)
        self.assertIn(ID,self.cmd("brief",ID))
        self.assertIn(card.stem,self.cmd("brief",card.stem))
        self.assertIn(card.stem,self.cmd("find","--all","同步"))
        self.cmd("check")

    def test_resume_waiting(self):
        def close(who,*args,fail=False):
            self.cmd("close",ID,"--as",who,"--expect-version",self.ver(),*args,fail=fail)
        close(OWNER,"--status","waiting")
        close(OWNER,"--status","handoff")
        close("Beta","--owner","Beta","--status","active",fail=True)
        close("Beta","--owner","Beta")
        self.assertIn("状态：等用户",self.cmd("brief",ID))
        close("Gamma","--owner","Gamma",fail=True)
        self.assertIn("负责人：Beta",self.cmd("brief",ID))

    def test_direct_resume(self):
        self.cmd("close",ID,"--as",OWNER,"--status","waiting","--expect-version",self.ver())
        self.cmd("write",ID,"log","--as",OWNER,"直接续做，无需先交出")
        self.cmd("close",ID,"--as","Beta","--owner","Beta","--force","--expect-version",self.ver())
        result=self.cmd("brief",ID)
        self.assertIn("负责人：Beta",result)
        self.assertIn("状态：等用户",result)

    def test_duplicates(self):
        other=self.card.parent.parent/self.card.name
        shutil.copy(self.card,other)
        before=self.card.read_bytes()
        for args in (["brief",ID],["find",ID],["check"],["write",ID,"log","--as",OWNER,"重复"],
                     ["new","--id",ID,"--title","重复","--owner",OWNER]):
            out=self.cmd(*args,fail=True)
            self.assertIn(ID,out)
        self.assertEqual(before,self.card.read_bytes())
        other.rename(self.d/"tasks/demo/archive/2026"/"demo-20261001-renamed.md")
        self.assertIn("重复任务 ID",self.cmd("brief",ID,fail=True))

    def test_replacement_pair(self):
        args=("write",ID,"decisions","--as",OWNER,"--kind","原话","--source","test","--replaces","1","--expect-version",self.ver())
        self.cmd(*args,"--summary","暂停","撤回原计划",fail=True)
        self.cmd(*args,"--summary","暂缓执行","--next","等待复核","撤回原计划")
        result=self.cmd("brief",ID)
        self.assertIn("下一步：等待复核",result)
        self.assertIn("暂缓执行",result)
        self.assertNotIn("14 份",result)
        self.assertIn("14 份",self.cmd("brief",ID,"--full"))

    def test_pending_decision(self):
        self.cmd("write",ID,"decisions","--as",OWNER,"--kind","原话","--source","test","撤回异地演练")
        # Naming one part does not stop the whole matter: the plan stays, with a reminder right under it.
        self.assertRegex(self.cmd("brief",ID),r"下一步：.*\n提醒：决定 \[2\] 提到停止或改变一部分，还没核对进摘要")
        self.cmd("write",ID,"decisions","--as",OWNER,"--kind","原话","--source","test","--expect-version",self.ver(),"这件事先不做了")
        self.assertNotIn("再执行异地恢复",self.cmd("brief",ID))
        self.write(self.ver(),"核对中",True)
        self.cmd("write",ID,"summary","--as",OWNER,"--expect-version",self.ver(),"--next","等反馈","暂停")
        self.assertIn("下一步：等反馈",self.cmd("brief",ID))

    def test_result_and_exclusions(self):
        self.cmd("write",ID,"log","--as",OWNER,"旧导入无效，已回退")
        self.assertIn("旧导入无效",self.cmd("brief",ID))
        self.cmd("note",ID,"--as",OWNER,"--ack",next(self.inbox.glob("*.md")).name)
        self.cmd("close",ID,"--as",OWNER,"--expect-version",self.ver(),"--done","--summary","已回读校验全部文件")
        result=self.cmd("brief",ID)
        self.assertIn("已回读校验全部文件",result)
        self.assertNotIn("下一步：",result)

    def test_owner(self):
        self.cmd("write",ID,"log","--as","other","bad",fail=True)

    def test_handoff(self):
        v=self.ver()
        self.cmd("close",ID,"--as",OWNER,"--status","handoff","--next","仅复核正文","--expect-version",v)
        self.assertEqual(self.cmd("brief",ID).count("下一步："),1)
        self.assertIn("仅复核正文",self.cmd("brief",ID))
        self.cmd("close",ID,"--as",OWNER,"--next","旧动作","--expect-version",v,fail=True)

    def test_decision(self):
        args=("write",ID,"decisions","--as",OWNER,"--kind","原话","--source","demo","--replaces","1")
        self.cmd(*args,"--expect-version",self.ver(),"撤回原计划")
        brief=self.cmd("brief",ID)
        self.assertNotIn("14 份",brief)
        self.assertIn("撤回原计划",brief)
        self.assertIn("14 份",self.cmd("brief",ID,"--full"))
        self.cmd(*args,"--expect-version",self.ver(),"重复",fail=True)

    def test_ack(self):
        first=next(self.inbox.glob("*.md"))
        self.cmd("note",ID,"--as","second","暂停")
        self.cmd("note",ID,"--as",OWNER,"--ack-all",fail=True)
        self.cmd("note",ID,"--as",OWNER,"--ack",first.name)
        self.assertIn("暂停",self.cmd("brief",ID))
        self.assertEqual(len(list(self.inbox.glob("*.md"))),1)

    def test_kb(self):
        kb=self.root/"kb"
        kb.mkdir()
        self.cmd("write",ID,"summary","--as",OWNER,"--expect-version",self.ver(),"--kb","demo","完成核对")
        args=("check","--kb-root",str(kb))
        self.cmd(*args,fail=True)
        page=kb/"a.md"
        page.write_text("---\nid: demo\n---\n",encoding="utf8")
        self.cmd(*args)
        page.rename(kb/"b.md")
        self.assertIn("b.md",self.cmd(*args))
        shutil.copy(kb/"b.md",page)
        self.cmd(*args,fail=True)

    def test_edited_demo(self):
        self.cmd("write",ID,"log","--as",OWNER,"保留数据")
        self.cmd("--yes","--clean-demo","--actor","Alice",setup=True)
        self.assertIn("保留数据",self.cmd("brief",ID,"--full"))

    def test_archive(self):
        self.cmd("close",ID,"--done","--as",OWNER,"--expect-version",self.ver(),fail=True)
        self.cmd("note",ID,"--as",OWNER,"--ack",next(self.inbox.glob("*.md")).name)
        self.cmd("close",ID,"--done","--as",OWNER,"--expect-version",self.ver())
        self.assertFalse(self.card.exists())
        self.assertTrue(list((self.d/"tasks/demo/archive").glob("*/"+ID+".md")))
        self.assertIn(ID,self.cmd("brief",ID))

    def test_setup(self):
        self.cmd("--yes","--detach-origin","--actor","Alice","--lang","中文","--first-domain","qa","--first-slug","trial","--first-title","验收","--first-next","执行测试",setup=True)
        self.cmd("check","--strict")

    def test_local_remote(self):
        def git(*args):
            subprocess.run(["git",*args],cwd=self.d,check=True,capture_output=True,timeout=10)
        git("init","-b","main")
        git("config","user.name","Tester")
        git("config","user.email","tester@example.invalid")
        git("add",".")
        git("commit","-m","seed")
        remote=self.root/"remote.git"
        git("clone","--bare",".",str(remote))
        git("remote","add","origin",str(remote))
        git("remote","set-url","origin",str(self.root/"unreachable.git"))
        self.cmd("write",ID,"log","--as",OWNER,"offline-demo")
        self.assertIn("offline-demo",self.cmd("brief",ID,"--full"))
        git("remote","set-url","origin",str(remote))
        self.cmd("sync")
        git("clone",str(remote),"../second")
        self.d=self.root/"second"
        self.assertIn("offline-demo",self.cmd("brief",ID,"--log","1"))
        git("config","user.name","Tester")
        git("config","user.email","tester@example.invalid")
        v=self.ver()
        self.d=self.root/"local"
        self.write(v,"甲端改动")
        self.d=self.root/"second"
        self.write(v,"乙端改动")
        self.cmd("sync",fail=None)
        merged=self.cmd("brief",ID,"--full")
        for words in ("甲端改动","乙端改动"):self.assertIn(words,merged)
        self.d=self.root/"local"
        self.assertIn("甲端改动",self.cmd("brief",ID))

if __name__=="__main__":unittest.main()
