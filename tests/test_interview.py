"""Acceptance contracts. Every invocation runs on a disposable synthetic workspace."""
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'tests/scenarios'
KEY = 'show-20260913-drama'
OTHER = 'show-20260914-short'
V = '--expect-version'


class Interview(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.d = self.tmp / 'local'
        shutil.copytree(ROOT/'tools', self.d/'tools')
        for name in ('AGENTS.md','CLAUDE.md','GEMINI.md','.gitignore'):
            shutil.copy(ROOT/name,self.d/name)

    def call(self, *args, tool='tm', fail=False):
        r = subprocess.run([sys.executable,'tools/'+tool+'.py',*map(str,args)], cwd=self.d,
                env=dict(os.environ,TM_ROOT=str(self.d),TM_NO_GIT='1',PYTHONUTF8='1'),
                capture_output=True,encoding='utf8',timeout=15)
        out = r.stdout+r.stderr
        self.assertNotIn('Traceback',out)
        self.assertNotIn("can't open file",out)
        self.assertEqual(r.returncode!=0,fail,out)
        return out

    def setup(self,*args):
        self.call('--yes','--actor','甲',*args,tool='setup')

    def kb(self,*args,**kw):
        return self.call(*args,tool='context',**kw)

    def new(self,*args,key=KEY):
        self.call('new','--title','潮声花絮','--id',key,'--owner','甲',*args)

    def brief(self,*args,key=KEY):
        return self.call('brief',key,*args)

    def v(self):
        return re.search('version: (\\w+)',self.brief())[1]

    def test_matrix(self):
        with (DATA/'interview.tsv').open(encoding='utf8') as f:
            rows=list(csv.DictReader(f,delimiter='\t'))
        self.assertEqual([int(x['题号']) for x in rows],list(range(1,23)))
        for x in rows:
            self.assertTrue(all(x.values()) and hasattr(self,'test_'+x['程序测试']))

    def test_setup(self):
        for mode in ['solo','shared','roles']:
            self.setup('--mode',mode)
            self.call('new','--domain','art','--slug',mode,'--title',mode,'--next','看稿','--as','甲')
            self.assertIn(mode,self.call('find',mode))
            self.assertEqual(json.loads((self.d/'.tm-local.json').read_text())['mode'],mode)
        self.call('check','--strict')

    def test_first_card_during_setup(self):
        for extra in ([],['--first-light']):
            with self.subTest(extra):
                key='show-20260915-first'+('-light' if extra else '')
                self.setup('--knowledge','off','--raw','off','--first-id',key,'--first-title','首映安排','--first-next','订场地',*extra)
                self.assertIn('订场地',self.brief(key=key))

    def test_park(self):
        self.new('--idea','等离线字幕')
        self.new('--todo','以后审稿',key=OTHER)
        third='show-20260915-extra'
        self.new('--next','交片',key=third)
        version=re.search('version: (\\w+)',self.brief(key=third))[1]
        self.call('close',third,'--as','甲',V,version,'--status','parked')
        for x in [KEY,OTHER,third]:
            self.assertIn(x,self.call('find','--parked'))
            self.assertNotIn(x,self.call('find'))
            self.assertIn('搁置',self.brief(key=x))
        self.assertNotIn('交片',self.call('find','--all'))
        self.call('check','--strict')

    def test_grow(self):
        self.new('--idea','听海的人想拍无声片','--source','对话7')
        self.assertIn('听海的人想拍无声片',self.brief())
        self.call('write',KEY,'summary','--as','甲',V,self.v(),'--status','active','--next','画分镜','开始筹备')
        self.assertIn('进行中',self.brief())
        self.assertIn('听海的人想拍无声片',self.brief('--full'))
        self.assertIn('对话7',self.brief('--full'))
        self.assertEqual(len(list(self.d.rglob(KEY+'.md'))),1)

    def test_boundary(self):
        self.setup('--exclude','蓝幕机位')
        self.new('--idea','只考虑短片')
        for cmd in [('note',KEY,'蓝幕机位'),('write',KEY,'log','蓝幕机位'),
                    ('new','--id',OTHER,'--title','蓝幕机位','--light')]:
            self.call(*cmd,fail=True)
        self.assertFalse(any('蓝幕机位' in p.read_text(encoding='utf8') for p in self.d.rglob('*.md')))
        self.assertIn('搁置',self.brief())

    def test_link(self):
        self.new('--idea','蓝幕')
        self.call('write',KEY,'log','--as','甲','--mention','这次想试方言')
        self.new('--idea','另做灯塔展','--related',KEY,key=OTHER)
        self.assertIn(KEY,self.brief(key=OTHER))
        self.assertIn('方言',self.brief('--full'))
        self.assertIn('搁置',self.brief())
        self.assertIn('提及 2',self.call('find','--parked'))
        self.call('new','--id','art-20261201-test','--title','另项','--owner','甲','--related','err-20261201-bad',fail=True)

    def test_source(self):
        doc=self.d/'script.md'
        doc.write_text('剧本正文'*40,encoding='utf8')
        self.new('--next','核对剧本')
        self.new('--light','--related',KEY,'--next','等导演回音',key=OTHER)
        self.assertEqual(self.call('find').count('｜下一步：'),2)
        v=re.search('version: (\\w+)',self.brief(key=OTHER))[1]
        self.call('close',OTHER,V,v,'--as','甲','--status','waiting')
        self.assertIn('等用户',self.call('find',OTHER))
        self.assertEqual(doc.read_text(encoding='utf8'),'剧本正文'*40)

    def test_cross(self):
        self.new('--next','核对原件')
        a=('write',KEY,'log','--as','乙')
        self.call(*a,'我猜已验证',fail=True)
        self.call(*a,'--evidence','签收单3','样张到货')
        self.call('note',KEY,'--as','乙','建议取消')
        self.assertIn('建议取消',self.brief())
        self.call('write',KEY,'decisions','--as','乙','--kind','原话','--source','用户回信7',V,self.v(),'--status','parked','先搁置')
        self.assertIn('负责人：甲',self.brief())
        self.assertIn('搁置',self.brief())
        self.assertIn('签收单3',self.brief('--full'))
        self.call('write',KEY,'summary','--as','乙',V,self.v(),'猜测',fail=True)
        self.call('write',KEY,'summary','--as','乙',V,self.v(),'--authorized','用户要求整理#8','已确认')
        self.assertIn('用户要求整理#8',self.brief('--full'))

    def test_reversal(self):
        self.new('--next','周五发布')
        self.call('write',KEY,'notes','--as','甲','禁用风琴')
        a=('write',KEY,'decisions','--as','甲','--kind','原话','--source','访谈3')
        self.call(*a,'发布')
        first=self.v()
        self.call(*a,V,first,'--replaces','1','--retire','1','--status','parked','撤回计划，解除乐器限制')
        b=self.brief()
        self.assertIn('搁置',b)
        self.assertNotIn('禁用风琴',b)
        self.assertNotIn('周五发布',b)
        self.assertIn('禁用风琴',self.brief('--full'))
        self.call('write',KEY,'summary','--as','甲',V,first,'过期',fail=True)

    def test_collect(self):
        self.new('--next','选角')
        feed=DATA/'events.jsonl'
        self.setup('--knowledge','cards')
        self.kb('collect','--feed',feed,fail=True)
        self.kb('collect')
        self.assertIn('选角',self.kb('queue'))
        self.assertNotIn('暖色',self.kb('queue'))
        self.setup('--knowledge','extended')
        self.kb('collect','--feed',feed)
        q=self.kb('queue')
        self.assertIn('撤回暖色',q)
        self.kb('collect','--feed',feed)
        self.assertEqual(q,self.kb('queue'))
        self.call('write',KEY,'log','--as','甲','选角结束')
        self.kb('collect')
        self.assertIn('选角结束',self.kb('queue'))

    def test_location(self):
        self.setup('--knowledge','cards')
        self.new('--next','先选角')
        self.kb('collect')
        self.assertTrue((self.d/'knowledge').is_dir())
        p=self.tmp/'external library'
        self.setup('--kb-root',p)
        self.assertNotIn('先选角',self.kb('queue'))
        self.kb('collect')
        self.assertIn('先选角',self.kb('queue'))
        self.assertNotIn(str(p),self.brief('--full'))

    def add(self,kind,text,scope='public',**kw):
        return self.kb('add','构图',text,'--scope',scope,'--kind',kind,'--source','演练12',**kw)

    def test_confirm(self):
        self.setup('--knowledge','cards')
        self.add('draft','可能偏爱喜剧')
        self.assertNotIn('喜剧',self.kb('read','构图'))
        self.assertIn('喜剧',self.kb('queue'))
        self.add('confirmed','本人明确选择记录片','public',fail=True)
        self.kb('add','构图','本人更喜欢纪录片','--kind','confirmed','--source','访谈3','--confirmation','本人：选纪录片')
        self.assertIn('纪录片',self.kb('read','构图'))
        self.assertNotIn('喜剧',self.kb('read','构图'))

    def test_observe(self):
        self.setup('--knowledge','cards')
        self.add('observation','这次练习缺景深','learn')
        self.assertNotIn('景深',self.kb('read','构图','--scope','learn'))
        r=self.kb('read','构图','--scope','learn','--history','--observations')
        for s in ['景深','演练12','learn','甲']:
            self.assertIn(s,r)
        self.assertRegex(r,r'20\d\d-\d\d-\d\d')
        self.assertNotIn('景深',self.kb('read','构图','--history','--observations'))

    def confirm(self,topic,text,scope='public'):
        self.kb('add',topic,text,'--kind','confirmed','--scope',scope,'--source','对话Q','--confirmation','本人：'+text)

    def test_scope(self):
        self.setup('--knowledge','cards')
        self.confirm('排版','短段落')
        self.confirm('编号','保留编号','author')
        self.confirm('旁白','禁用旁白','show-a')
        self.add('draft','这次专业一点','author')
        r=self.kb('read','--scope','author')
        self.assertIn('短段落',r)
        self.assertIn('保留编号',r)
        self.assertNotIn('旁白',r)
        self.assertNotIn('专业',r)
        self.assertNotIn('编号',self.kb('read'))
        self.assertNotIn('保留编号',self.call('find','--all'))

    def test_trajectory(self):
        self.setup('--knowledge','cards')
        self.confirm('看片','只看分镜')
        self.confirm('看片','优先脚本')
        self.assertNotIn('只看分镜',self.kb('read','看片'))
        r=self.kb('read','看片','--history')
        self.assertLess(r.index('只看分镜'),r.index('优先脚本'))
        self.assertIn('对话Q',r)
        self.assertIn('优先脚本',self.kb('read','看片'))

    def test_recall(self):
        self.setup('--knowledge','cards')
        self.new('--idea','做海报')
        self.confirm('配色','橙色')
        self.confirm('配色','绿色')
        r=self.kb('review')
        for x in ['橙色','绿色',KEY]:
            self.assertIn(x,r)
        self.assertIn('搁置',self.brief())

    def test_opportunity(self):
        self.new('--idea','拍花絮','--when','离线字幕')
        self.assertNotIn(KEY,self.call('find','--opportunity','改进配色'))
        self.assertIn(KEY,self.call('find','--opportunity','工具乙新增离线字幕支持'))
        self.assertIn('搁置',self.brief())

    def transfer(self,*args,**kwargs):
        return self.call(*args,tool='transfer',**kwargs)

    def seed(self):
        self.src=self.tmp/'legacy'
        self.snap=self.tmp/'snapshot'
        self.out=self.tmp/'restored'
        for path,text in [
            ('memory/show/active/old.md','---\nid: '+KEY+'\nowner: 甲\nstatus: 进行中\n---\n# 夜航\n## 当前状态\n等待交片'),
            ('memory/show/archive/2025-01/lost.md','---\nid: '+OTHER+'\nstatus: 已取消\n---\n# 旧想法\n批量整理，依据缺失'),
            ('todos/notes.md','再核对一次预告'),
            ('artifacts/paper.txt','模拟附件'),
            ('events/reminder.md','暂停发布')]:
            p=self.src/path
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(text,encoding='utf8')
        self.transfer('snapshot',self.src,self.snap)
        self.plan=self.snap/'review.json'
        self.rows=json.loads(self.plan.read_text(encoding='utf8'))

    def test_inventory(self):
        self.seed()
        self.assertEqual(len(self.rows),5)
        self.assertIn(KEY,str(self.rows))
        self.assertIn(OTHER,str(self.rows))
        self.transfer('verify',self.snap,'--source',self.src)
        (self.src/'todos/late.md').write_text('第三项',encoding='utf8')
        self.transfer('verify',self.snap,'--source',self.src,fail=True)
        self.plan.write_text(json.dumps(self.rows[:-1]))
        self.transfer('verify',self.snap,fail=True)

    def resolve(self):
        for row in self.rows:
            row.update(action='keep',evidence='已读附件，保留')
            if row['id']==OTHER:
                row.update(action='uncertain',evidence='无取消原话')
            if row['id']==KEY:
                row.update(action='waiting',title='夜航',summary='样片已交',next='等导演',owner='甲',evidence='访谈7')
        self.plan.write_text(json.dumps(self.rows))

    def test_uncertain(self):
        self.seed()
        self.transfer('stage',self.snap,self.out,'--source',self.src,fail=True)
        self.assertFalse(self.out.exists())
        self.resolve()
        self.transfer('stage',self.snap,self.out,'--source',self.src)
        self.d=self.out
        self.assertIn('等用户',self.brief())
        self.assertIn('待核实',self.brief(key=OTHER))
        self.assertIn('搁置',self.brief(key=OTHER))
        self.assertNotIn(OTHER,self.call('find'))
        self.assertIn('批量整理',self.brief('--full',key=OTHER))
        self.call('check','--strict')

    def test_rollback(self):
        self.seed()
        self.transfer('restore',self.snap,self.out)
        self.transfer('verify',self.snap,'--source',self.out)
        self.transfer('restore',self.snap,self.out,fail=True)
        f=next((self.snap/'original').rglob('paper.txt'))
        f.write_text('破损',encoding='utf8')
        self.transfer('restore',self.snap,self.tmp/'bad',fail=True)

    def test_one_line(self):
        self.setup('--mode','shared')
        tid=re.search('misc-\\d{8}-jot-\\w+',self.call('new','--idea','浮桥与野鸥'))[0]
        self.assertIn('浮桥与野鸥',self.brief(key=tid))
        v=re.search('version: (\\w+)',self.brief(key=tid))[1]
        self.call('write',tid,'log','--mention','--as','另一对话',V,v,'--when','新镜头','换个镜头试试')
        self.assertIn(tid,self.call('find','--opportunity','新镜头上市'))
        self.assertIn('另一对话',self.brief('--full',key=tid))
        self.assertIn('搁置',self.brief(key=tid))

    def test_hold_handoff(self):
        self.new('--idea','等离线字幕')
        self.call('close',KEY,'--status','handoff','--as','甲',V,self.v())
        self.call('close',KEY,'--owner','乙','--as','乙',V,self.v(),'--status','active',fail=True)
        self.call('close',KEY,'--owner','乙','--as','乙',V,self.v())
        self.assertIn('搁置',self.brief())
        self.call('close',KEY,'--as','乙',V,self.v(),'--status','active',fail=True)
        self.call('close',KEY,'--as','乙',V,self.v(),'--status','active','--next','画分镜')
        self.assertIn('画分镜',self.brief())

    def test_badge_is_not_authority(self):
        self.new('--next','等签字')
        v=self.v()
        self.call('write',KEY,'log','--as','乙','--force','擅改',fail=True)
        self.call('write',KEY,'decisions','--as','乙','--kind','转述','--source','听说','--status','active',V,v,'批准',fail=True)
        self.call('write',KEY,'decisions','--as','乙','--kind','原话','--source','原文','--retire','2',V,v,'取消',fail=True)
        self.call('write',KEY,'log','--as','乙','--when','假条件','--evidence','单据',V,v,'改条件',fail=True)
        self.call('close',KEY,'--as','乙','--force','--done',V,v,fail=True)
        self.assertEqual(self.v(),v)

    def test_bad_feed(self):
        self.setup('--knowledge','extended','--exclude','绯红')
        self.new('--next','校正色彩')
        f=self.tmp/'feed'
        f.write_text((DATA/'events.jsonl').read_text(encoding='utf8').replace('撤回暖色','绯红'),encoding='utf8')
        self.kb('collect','--feed',f,fail=True)
        self.assertNotIn('校正色彩',self.kb('queue'))
        self.assertNotIn('暖色',self.kb('queue'))
        self.setup('--knowledge','off')
        self.kb('collect',fail=True)

    def test_resolve(self):
        self.setup('--knowledge','cards')
        self.add('draft','个人猜想')
        self.kb('resolve','1','--reason','来源不明，保留轨迹')
        self.assertNotIn('个人猜想',self.kb('queue'))
        self.assertIn('个人猜想',(self.d/'knowledge/.agent-work/history.json').read_text(encoding='utf8'))
        self.kb('resolve','1','--reason','重复',fail=True)

    def test_other_install(self):
        path=self.tmp/'portable'
        self.setup('--knowledge','cards','--kb-root',path)
        self.confirm('旁白','过去先采用旁白')
        second=self.tmp/'second'
        shutil.copytree(self.d/'tools',second/'tools')
        shutil.copy(self.d/'AGENTS.md',second/'AGENTS.md')
        self.d=second
        self.setup('--mode','solo','--knowledge','cards','--kb-root',path)
        self.assertIn('过去先采用旁白',self.kb('read','旁白'))
        self.confirm('旁白','本片只留对白')
        self.kb('add','旁白','变更','--kind','retired','--confirmation','本人：撤销默认','--source','本次')
        self.assertNotIn('本片只留对白',self.kb('read','旁白'))
        self.assertIn('本片只留对白',self.kb('read','旁白','--history'))

    def test_duplicate_and_inbox(self):
        self.seed()
        self.resolve()
        for x in self.rows:
            if x['path'].startswith('todos/'):
                x.update(action='merge',target=KEY,evidence='同一任务的旧待办')
            if x['path'].startswith('events/'):
                x.update(action='note',target=KEY,evidence='未确认限制')
        self.plan.write_text(json.dumps(self.rows))
        self.transfer('stage',self.snap,self.out,'--source',self.src)
        self.d=self.out
        self.assertIn('暂停发布',self.brief())
        self.assertIn('核对一次预告',self.brief('--full'))
        self.call('close',KEY,'--done','--as','甲',V,self.v(),fail=True)

    def test_ready_for_plugin(self):
        self.seed()
        self.resolve()
        self.transfer('stage',self.snap,self.out,'--source',self.src)
        self.d=self.out
        self.setup('--knowledge','cards')
        self.kb('collect')
        self.assertIn('样片已交',self.kb('queue'))
        self.assertIn('待核实',self.kb('queue'))


    def test_delta_reaudit(self):
        self.seed()
        self.resolve()
        (self.src/'todos/notes.md').write_text('改成待定',encoding='utf8')
        (self.src/'todos/more.md').write_text('补充',encoding='utf8')
        (self.src/'artifacts/paper.txt').unlink()
        delta=self.tmp/'delta'
        self.transfer('snapshot',self.src,delta,'--previous',self.snap)
        after=json.loads((delta/'review.json').read_text())
        self.assertEqual([r['action'] for r in after if r['path'].startswith('todos/')],['',''])
        self.assertEqual([r['action'] for r in after if r['id']==KEY],['waiting'])
        self.assertIn('paper.txt',(delta/'changes.json').read_text())
        self.transfer('stage',delta,self.out,'--source',self.src,fail=True)
        self.transfer('restore',self.snap,self.out)
        self.assertTrue((self.out/'artifacts/paper.txt').exists())

    def test_typed_option(self):
        self.new('--idea','不拍片尾')
        original=self.v()
        for bad in ['--mentionn','--retires','--whenn','--source']:
            self.call('write',KEY,'log','--as','甲','试试新内容',bad,fail=True)
        self.assertEqual(original,self.v())
        self.call('write',KEY,'log','--as=甲','--mention','再想想')
        self.assertIn('提及 2',self.call('find','--parked'))

    def test_provenance_and_hold(self):
        self.new('--idea','下一步：考虑雨声','--source','本地采访9')
        self.assertIn(KEY,self.call('find','本地采访9'))
        self.call('write',KEY,'summary','--as','甲',V,self.v(),'--status','active','--next','none','决定启动',fail=True)
        self.call('close',KEY,'--as','甲',V,self.v(),'--status','active','--next','none',fail=True)
        self.assertIn('下一步：考虑雨声',self.brief('--full'))
        self.call('check','--strict')

    def test_stop_without_replacement(self):
        self.new('--next','周五公开样片')
        self.call('write',KEY,'decisions','--as','甲','--kind','原话','--source','会议5','暂停制作，等我通知')
        self.assertNotIn('周五公开样片',self.brief())
        self.assertNotIn('周五公开样片',self.call('find'))
        self.assertIn('周五公开样片',self.brief('--full'))
        self.call('close',KEY,'--as','甲',V,self.v(),'--done',fail=True)

    def test_public_and_specific_review(self):
        self.setup('--knowledge','cards')
        self.confirm('节奏','公共看法')
        self.call('new','--idea','配色备选','--id',KEY,'--owner','甲')
        self.call('new','--idea','网络扩容','--id','net-20261215-filming','--owner','甲')
        self.assertIn('公共看法',self.kb('read','节奏','--scope','show'))
        self.assertIn('配色备选',self.kb('review','--scope','show'))
        self.assertNotIn('网络扩容',self.kb('review','--scope','show'))
        self.assertNotIn('配色备选',self.kb('review','节奏','--scope','show'))

    def test_readonly_settings_and_snapshot(self):
        self.setup('--knowledge','cards')
        self.assertIn('"cards"',self.call('--show',tool='setup'))
        self.call('--show','--yes','--clean-demo',tool='setup',fail=True)
        self.seed()
        self.transfer('snapshot',self.src,self.src/'nested',fail=True)
        self.transfer('stage',self.snap,self.src/'candidate','--source',self.src,fail=True)

    def test_archived_header_mismatch(self):
        self.new('--next','试印')
        self.call('close',KEY,'--as','甲',V,self.v(),'--done','--summary','印完')
        p=next((self.d/'tasks').rglob(KEY+'.md'))
        p.write_text(p.read_text(encoding='utf8').replace('id: '+KEY,'id: '+OTHER),encoding='utf8')
        self.call('check',fail=True)
        self.setup('--knowledge','cards')
        self.kb('collect',fail=True)

    def test_local_entry_preserved(self):
        p=self.d/'CLAUDE.md'
        p.write_text('这是一份独立入口',encoding='utf8')
        self.call('--yes','--lang','English',tool='setup',fail=True)
        self.call('sync',fail=True)
        self.assertFalse((self.d/'.tm-local.json').exists())
        self.assertEqual(p.read_text(encoding='utf8'),'这是一份独立入口')


    def test_delayed_statement(self):
        self.setup('--knowledge','cards')
        def fact(text, date, *extra):
            self.kb('add','旁白',text,'--date',date,'--source','访谈'+date,'--kind','confirmed',
                    '--confirmation','本人在访谈中确认',*extra)
        fact('现在只用对白','2025-04-16','--reason','本人在访谈中说节奏太慢')
        fact('过去曾用旁白','2023-06-02')
        fact('试用一小段','2024-08-10')
        self.assertNotIn('过去曾用旁白',self.kb('read','旁白'))
        self.assertIn('现在只用对白',self.kb('read','旁白'))
        before=self.kb('read','旁白','--as-of','2024-08-09')
        self.assertIn('过去曾用旁白',before)
        self.assertNotIn('试用一小段',before)
        self.assertNotIn('节奏太慢',before)
        h=self.kb('read','旁白','--history')
        self.assertLess(h.index('过去曾用旁白'),h.index('试用一小段'))
        self.assertLess(h.index('试用一小段'),h.index('现在只用对白'))
        self.assertIn('本人在访谈中说节奏太慢',h)
        self.kb('add','旁白','撤销这项默认','--date','2025-05-10','--source','第五次',
                '--kind','retired','--confirmation','本人第五次取消')
        fact('补充过去的过渡观点','2024-09-01')
        self.assertEqual('',self.kb('read','旁白'))
        self.assertIn('现在只用对白',self.kb('read','旁白','--as-of','2025-05-09'))
        self.assertNotIn('补充过去的过渡观点',self.kb('read','旁白','--as-of','2025-05-09'))

    def test_observation_is_not_a_cause(self):
        self.setup('--knowledge','cards')
        self.kb('add','镜头','可能是有进步','--source','习作1','--kind','observation',
                '--reason','我猜是每天练习',fail=True)
        self.kb('add','镜头','新习作','--source','习作1','--kind','observation',
                '--date','2024-02-30',fail=True)
        self.kb('add','镜头','一篇旧习作','--source','习作2','--kind','observation',
                '--date','2023-07-01')
        self.assertNotIn('旧习作',self.kb('read','镜头','--history'))
        self.assertNotIn('旧习作',self.kb('read','镜头','--history','--observations','--as-of','2023-06-30'))
        selected=self.kb('read','镜头','--history','--observations','--as-of','2023-07-01')
        self.assertIn('旧习作',selected)
        self.assertNotIn('我猜',selected)
        self.kb('read','--as-of','2023-06-31',fail=True)


    def test_onboarding_followup(self):
        status=json.loads(self.call('--show',tool='setup'))
        self.assertFalse(status['configured'])
        result=self.call('--yes','--mode','shared','--actor','对话甲',tool='setup')
        self.assertIn('跟进',result)
        self.assertTrue(json.loads(self.call('--show',tool='setup'))['configured'])
        self.call('new','--title','封面送审','--id',KEY,'--status','waiting','--next','等美编回复','--source','work/cover.md')
        for term in ['等用户','@shared','美编','work/cover.md']:
            self.assertIn(term,self.brief())
        self.assertEqual(self.call('list'),self.call('find'))
        self.call('new','--idea','备选片名','--status','active',fail=True)
        self.assertNotIn('备选片名',self.call('find','--all'))
        self.call('check','--strict')

    def test_single_import(self):
        self.setup('--knowledge','cards')
        feed=DATA/'events.jsonl'
        before=(self.d/'.tm-local.json').read_bytes()
        args=('collect','--feed',feed)
        self.kb('collect','--once','授权书',fail=True)
        self.kb(*args,'--once',' ',fail=True)
        self.assertIn('新增候选 2',self.kb(*args,'--once','本轮授权'))
        self.assertIn('本轮授权',self.kb('queue'))
        self.assertIn('新增候选 0',self.kb(*args,'--once','本轮授权再次导入'))
        self.assertEqual(before,(self.d/'.tm-local.json').read_bytes())
        self.kb(*args,fail=True)
        self.setup('--knowledge','off')
        self.kb(*args,'--once','本轮授权',fail=True)

    def test_scope_hint(self):
        self.setup('--knowledge','cards')
        self.confirm('用光','暖白色','privatefilm')
        help_text=self.kb('read','用光','--history')
        self.assertIn('--scope',help_text)
        for phrase in ['privatefilm','暖白色']:
            self.assertNotIn(phrase,help_text)
        self.assertEqual(help_text,self.kb('read','无此主题','--history'))
        self.assertIn('--confirmation',self.add('confirmed','须有确认',fail=True))
        self.assertIn('必填',self.kb('add','-h'))
        self.assertIn('暖白色',self.kb('read','用光','--scope','privatefilm'))

    def test_parked_direct_update(self):
        self.new('--next','马上发布')
        self.call('write',KEY,'notes','--as','甲','--source','访谈4','禁用旧封面')
        self.assertIn('访谈4',self.brief())
        self.call('write',KEY,'decisions','--as','甲','--kind','原话','--source','访谈5','周日发')
        denied=self.call('close',KEY,'--as','乙',V,self.v(),'--status','暂停',fail=True)
        self.assertIn('--authorized',denied)
        self.call('write',KEY,'decisions','--as','乙',V,self.v(),'--kind','原话','--source','访谈6',
                  '--status','暂停','--summary','先搁置，等通知','--replaces','1','--retire','1','撤回发布及封面要求，先搁置')
        b=self.brief()
        for term in ['搁置','等通知','负责人：甲']:
            self.assertIn(term,b)
        for term in ['马上发布','周日发','禁用旧封面','尚未核对']:
            self.assertNotIn(term,b)
        self.assertIn('周日发',self.brief('--full'))
        self.call('check','--strict')

    def test_external_clue(self):
        self.new('--idea','收集街声','--when','便携录音')
        self.call('write',KEY,'log','--as','甲','--source','资料乙','有新设备，待核实')
        self.call('write',KEY,'log','--as','乙','--source','资料甲','建议开工',fail=True)
        self.call('write',KEY,'log','--as','甲','--mention','想加小贩叫卖')
        self.assertIn('资料乙',self.brief('--full'))
        self.assertIn('提及 2',self.call('find','--parked'))
        self.assertIn('形式：light',self.brief())
        self.assertIn('小贩叫卖',self.brief())
        self.assertIn('未授权执行',self.brief())
        self.call('write',KEY,'summary','--as','甲',V,self.v(),'--status','active','--next','试录街声','获准开始')
        self.assertIn('形式：standard',self.brief())
        self.assertIn('收集街声',self.brief('--full'))

    def test_old_next_hidden(self):
        self.new('--next','周六送印')
        self.call('close',KEY,'--as','甲',V,self.v(),'--status','暂停')
        self.assertNotIn('周六送印',self.brief())
        self.assertIn('周六送印',self.brief('--full'))
        self.assertNotIn('周六送印',self.call('find','--all'))
        self.assertIn('搁置',self.brief())


    def test_retitle(self):
        self.setup('--mode','shared','--knowledge','cards')
        self.call('new','--id',KEY,'--title','前奏用旧曲','--status','parked','--summary','选曲待核对')
        d=('write',KEY,'decisions','--kind','原话','--source','访谈3','--as','乙')
        self.call(*d,V,self.v(),'前奏用旧曲')
        prev=self.v()
        self.call(*d,V,prev,'--replaces','1','--title','前奏配乐','--summary','保留环境音','取消选曲')
        b=self.brief()
        self.assertIn('前奏配乐',b)
        self.assertNotIn('前奏用旧曲',b)
        self.assertIn('原题',self.brief('--full'))
        self.assertIn('前奏用旧曲',self.brief('--full'))
        self.assertIn('搁置摘要',b)
        self.assertNotIn('前奏用旧曲',self.call('find','--parked'))
        self.assertNotIn('前奏用旧曲',(self.d/'tasks/show/INDEX.md').read_text(encoding='utf8'))
        self.kb('collect')
        self.assertIn('前奏配乐',self.kb('queue'))
        self.call('write',KEY,'summary','--title','已过期',V,prev,'旧状态',fail=True)

    def test_retitle_guards(self):
        self.new('--next','等签字')
        v=self.v()
        for extra in [('--as','乙',V,v),('--as','甲',),('--as','甲',V,v,'--title','多行\n文字')]:
            self.call('write',KEY,'summary','--title','临时名',*extra,'新内容',fail=True)
        self.call('write',KEY,'log','--as','乙','--evidence','单据','--title','临时名',V,v,'交接',fail=True)
        self.call('write',KEY,'decisions','--as','乙','--kind','原话','--source','记录7','--title','临时名',V,v,'追加',fail=True)
        self.assertEqual(v,self.v())
        self.call('write',KEY,'summary','--as','甲','--title','定稿讨论',V,v,'等待签字')
        self.assertIn('定稿讨论',self.brief())
        self.assertIn('原题',self.brief('--full'))

    def test_split_clues(self):
        self.new('--idea','河堤取景','--when','全景相机 防抖')
        self.new('--idea','河畔拍鸟','--when','全景相机防抖',key=OTHER)
        for phrase in ['全景相机已支持防抖','防抖功能已移植到全景相机']:
            result=self.call('find','--opportunity',phrase)
            self.assertIn(KEY,result)
            self.assertIn('仅线索',result)
        self.assertIn(OTHER,self.call('find','--opportunity','全景相机已支持防抖'))
        for wrong in ['相机换肤','全景相机升级','全景相机不支持防抖','已支持防抖']:
            self.assertNotIn(KEY,self.call('find','--opportunity',wrong))
            self.assertNotIn(OTHER,self.call('find','--opportunity',wrong))
        self.assertNotIn(KEY,self.call('find'))
        self.assertIn('搁置',self.brief())

    def test_history_labels(self):
        self.setup('--knowledge','cards')
        self.confirm('布局','竖向','gallery')
        self.confirm('布局','横向','gallery')
        self.confirm('布局','圆形','cinema')
        a=self.kb('read','布局','--history','--scope','gallery')
        self.assertIn('已由 #2 取代',a)
        self.assertEqual(a.count('当前有效'),1)
        self.assertNotIn('圆形',a)
        self.kb('add','布局','留白','--date','2022-02-02','--kind','confirmed',
                '--source','旧版','--scope','gallery','--confirmation','本人确认')
        b=self.kb('read','布局','--scope','gallery','--as-of','2023-02-02','--history')
        self.assertIn('截至查询日有效',b)
        self.assertNotIn('当前有效',b)
        self.assertNotIn('取代',b)
        self.assertIn('已由 #1 取代',self.kb('review','--scope','gallery'))

    def test_summary_only_revision(self):
        self.new('--summary','起初考虑慢节奏','--next','交给剪辑')
        self.call('write',KEY,'decisions','--as','甲','--kind','原话','--source','访谈6','撤回，先停')
        self.call('write',KEY,'summary','--as','甲',V,self.v(),'--status','parked','--next','等通知','改为快节奏，暂不执行')
        self.assertNotIn('慢节奏',self.brief())
        self.assertIn('慢节奏',self.brief('--full'))
        self.assertIn('搁置摘要',self.brief())
        self.assertNotIn('交给剪辑',self.brief())
        self.assertIn('交给剪辑',self.brief('--full'))
        self.assertIn('改为快节奏',self.brief())


    def test_mixed_times(self):
        self.setup('--knowledge','cards')
        self.confirm('时长','先试七分钟','audio')
        f=self.d/'knowledge/.agent-work/history.json'
        today=json.loads(f.read_text(encoding='utf8'))['records'][0]['date'][:10]
        a=('add','时长','改为五分钟','--kind','confirmed','--source','现场2',
           '--confirmation','本人确认','--scope','audio')
        self.kb(*a,'--date',today)
        self.assertIn('改为五分钟',self.kb('read','时长','--scope','audio'))
        before=f.read_bytes()
        self.assertIn('已存在',self.kb(*a))
        self.assertEqual(before,f.read_bytes())
        self.kb('add','时长','历史一分钟','--scope','audio','--date','2020-12-01',
                '--source','旧档','--confirmation','本人确认','--kind','confirmed')
        self.assertIn('历史一分钟',self.kb('read','时长','--scope','audio','--as-of','2021-05-08'))
        self.assertIn('改为五分钟',self.kb('read','时长','--scope','audio'))
        self.assertEqual(3,self.kb('read','时长','--scope','audio','--history').count('## 时长'))

    def test_repeated_revision(self):
        self.setup('--knowledge','cards')
        self.confirm('音量','轻声')
        f=self.d/'knowledge/.agent-work/history.json'
        obj=json.loads(f.read_text(encoding='utf8'))
        first=obj['records'][0]
        obj['records'].append(dict(first,n=2,date=first['date'][:10]))
        f.write_text(json.dumps(obj,ensure_ascii=False),encoding='utf8')
        before=f.read_bytes()
        h=self.kb('read','音量','--history')
        self.assertEqual(1,h.count('## 音量'))
        self.assertIn('重复',h)
        self.assertEqual(before,f.read_bytes())
        self.confirm('音量','大声')
        self.confirm('音量','轻声')
        self.assertEqual(3,self.kb('read','音量','--history').count('## 音量'))
        self.kb('add','音量','轻声','--kind','confirmed','--confirmation','另一次确认','--source','独立证据')
        self.assertEqual(4,self.kb('read','音量','--history').count('## 音量'))
        self.kb('add','音量','停用','--kind','retired','--confirmation','明确取消','--source','会议1')
        self.assertNotIn('轻声',self.kb('read','音量'))
        self.confirm('音量','轻声')
        self.assertIn('轻声',self.kb('read','音量'))

    def test_project_no_match(self):
        self.setup('--knowledge','cards')
        self.confirm('时长','三分钟','bridge')
        self.confirm('构图','方形','other')
        self.add('observation','旧观察','bridge')
        self.add('draft','私人建议','bridge')
        result=self.kb('read','桥','--scope','bridge')
        self.assertIn('主题',result)
        self.assertIn('--topics',result)
        self.assertNotIn('三分钟',result)
        catalog=self.kb('read','--topics','--scope','bridge')
        self.assertIn('时长',catalog)
        for s in ['方形','构图','三分钟','旧观察','私人建议']:
            self.assertNotIn(s,catalog)
        self.assertNotIn('时长',self.kb('read','--topics'))
        self.assertNotIn('时长',self.kb('read','--topics','--scope','bridge','--as-of','2001-02-03'))

    def test_link_visibility(self):
        self.setup('--mode','shared')
        self.call('new','--id',KEY,'--idea','拍摄海鸥')
        self.call('new','--id',OTHER,'--related',KEY,'--idea','办摄影展')
        self.assertIn(OTHER,self.brief())
        prev=self.brief(key=OTHER)
        self.call('write',KEY,'summary',V,self.v(),'--status','active','--next','做计划','本人已授权做计划')
        self.assertIn(OTHER,self.brief())
        self.assertIn('授权',self.call('find'))
        self.assertEqual(prev,self.brief(key=OTHER))

    def test_lookup_after_backfill(self):
        self.setup('--knowledge','cards')
        self.confirm('画幅','方形','museum')
        q=('read','画幅','--scope','museum','--as-of','2023-12-31')
        initial=self.kb(*q)
        self.assertNotIn('方形',initial)
        prompt=self.kb('add','画幅','宽银幕','--scope','museum','--source','档案B',
                       '--date','2022-05-06','--kind','confirmed','--confirmation','本人确认')
        self.assertIn('--as-of',prompt)
        self.assertIn('重新查询',prompt)
        self.assertIn('2023-12-31',initial)
        self.assertIn('未找到',initial)
        for extra in [(),('--history',)]:
            result=self.kb(*q,*extra)
            for term in ('宽银幕','档案B','2022-05-06','2023-12-31','截至查询日有效','补录'):
                self.assertIn(term,result)
            self.assertNotIn('方形',result)
            self.assertNotIn('当前有效',result)
        self.assertIn('方形',self.kb('read','画幅','--scope','museum'))
        self.assertNotIn('宽银幕',self.kb('read','画幅','--as-of','2023-12-31'))
        self.assertEqual('museum · 画幅',self.kb('read','--topics','--scope','museum','--as-of','2023-12-31').strip())

    def test_backdated_retirement(self):
        self.setup('--knowledge','cards')
        def record(day,kind,text):
            return self.kb('add','纸张',text,'--date',day,'--kind',kind,
                           '--source','设计册','--confirmation','本人确认')
        record('2020-02-29','confirmed','浅灰')
        record('2024-01-01','confirmed','亮白')
        notice=record('2022-05-20','retired','停止沿用')
        self.assertIn('--as-of',notice)
        self.assertIn('浅灰',self.kb('read','纸张','--as-of','2022-05-19'))
        cutoff=self.kb('read','纸张','--as-of','2022-05-20')
        self.assertIn('截至查询日已撤销',cutoff)
        self.assertIn('2022-05-20',cutoff)
        self.assertNotIn('浅灰',cutoff)
        self.assertNotIn('亮白',cutoff)
        self.assertNotIn('纸张',self.kb('read','--topics','--as-of','2022-05-20'))
        self.assertIn('亮白',self.kb('read','纸张'))
        draft=self.kb('add','纸张','粉色','--kind','draft','--date','2022-05-21','--source','讨论')
        self.assertNotIn('--as-of',draft)


if __name__ == '__main__':
    unittest.main()
