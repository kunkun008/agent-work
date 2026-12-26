"""Private passages and credentials never reach a card, a note or Git."""
import os
import subprocess
import unittest

from tests.test_v22_setup_and_raw import WorkspaceTest
from tools import tm

# Samples are joined at run time, so this file never holds a complete credential.
J = "".join
SECRETS = {
    "亚马逊云密钥": J(["AK", "IA", "Q3EGXMPLE7Z2", "WXYT"]),
    "阿里云密钥": J(["LT", "AI", "5tQxMpLe9ZkWbVn3Rj"]),
    "腾讯云密钥": J(["AK", "ID", "z8krbsJ5yKBZQpn74WFkmLPx3"]),
    "登录令牌": J(["ey", "JhbGciOiJIUzI1NiJ9", ".", "ey", "JzdWIiOiIxMjM0NTY3ODkwIn0", ".", "dozjgNryP4J3jVmNHl0w5N"]),
    "谷歌密钥": J(["AI", "za", "SyD4xMpLe0123456789abcdefghijklmnopq"]),
    "机器人令牌": J(["712345", "6789", ":", "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw1"]),
    "节点链接 vless": J(["vless", "://", "8f2b6c1e-4d3a-4b7f-9c1d-2e5f6a7b8c9d", "@", "198.51.100.7:443?type=tcp"]),
    "节点链接 trojan": J(["trojan", "://", "s3cretTr0janPw", "@", "node.example.net:443"]),
    "节点链接 vmess": J(["vmess", "://", "eyJ2IjoiMiIsInBzIjoiZGVtbyIsImFkZCI6IjE5OC4ifQ"]),
    "节点链接 ss": J(["ss", "://", "YWVzLTI1Ni1nY206cGFzc3dvcmQxMjM", "@", "198.51.100.7:8388"]),
    "订阅链接 路径": J(["https://", "panel.example.net", "/sub/", "k7Qz9mP2xV4bN8"]),
    "订阅链接 参数": J(["https://", "panel.example.net", "/api/v1/client/subscribe?", "token=", "9f8e7d6c5b4a39281706"]),
    "群机器人地址": J(["https://", "qyapi.weixin.qq.com/cgi-bin/webhook/send?", "key=", "693a91f6-7xxx-4bc4-97a0-0ec2sifa5aaa"]),
    "银行卡 连写": J(["6222", "0212", "3456", "7894"]),
    "银行卡 分段": " ".join(["4111", "1111", "1111", "1111"]),
    "手机号": J(["138", "1234", "5678"]),
    "手机号 分段": "-".join(["138", "1234", "5678"]),
    "手机号 国际": "+86 " + J(["159", "8765", "4321"]),
    "网址带密码": J(["https://", "admin", ":", "Tr0ub4dor", "@", "nas.example.net/files"]),
    "数据库地址": J(["postgres", "://", "app", ":", "Tr0ub4dor", "@", "db.example.net/app"]),
    "口语密码 就是": "后台密码就是 " + J(["Tr0ub", "4dor88"]),
    "口语密码 还是": "密码还是之前那个，" + "WiFi 密码用的是" + J(["Tr0ub", "4dor88"]),
    "口语密码 倒装": J(["Tr0ub", "4dor88"]) + " 是路由器的登录密码",
    "英文口语 is": "The wifi password is " + J(["Tr0ub", "4dor88"]),
    "英文口语 now": "the password for the guest network is now '" + J(["Tr0ub", "4dor88"]) + "'",
    "英文口语 改成": "Please change the router password to " + J(["Tr0ub", "4dor88"]),
    "英文口语 密钥": "my API key is " + J(["9f8e7d", "6c5b4a"]),
    "环境变量": J(["DB_PASS", "WORD=", "Tr0ub4dor88"]),
    "客户端密钥": J(["client_", "secret: ", "a8f5f167f44f4964e6c998dee827110c"]),
    "WireGuard 私钥": J(["Private", "Key = ", "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="]),
    "JSON 密码": J(['{"user": "nas", "pass', 'word": "', 'Tr0ub4dor88"}']),
    "JSON 私钥": J(['"private', 'Key": "', 'mL0aF3xq9dPz7TnVb2KcRr5Yt8WgHs1JuEiXo4AyQkM",']),
    "JSON 令牌": J(['{"access_', 'token":"', '9f8e7d6c5b4a39281706"}']),
    "字符串里的 JSON": J(['"body": "{\\"pass', 'word\\": \\"', 'Tr0ub4dor88\\"}"']),
    "节点配置 yaml": J(["type: vless\n    server: 198.51.100.7\n    uu", "id: ", "8f2b6c1e-4d3a-4b7f-9c1d-2e5f6a7b8c9d\n    flow: xtls-rprx-vision"]),
    "节点配置 json": J(['"protocol": "vless", "settings": {"clients": [{"i', 'd": "', '8f2b6c1e-4d3a-4b7f-9c1d-2e5f6a7b8c9d", "flow": ""}]}']),
    "紧跟中文的密钥": "密钥换成了" + J(["sk", "-", "proj-", "a1b2c3d4e5f6g7h8i9j0k1"]),
}
HARMLESS = {
    "内存字节": "模型占用 17179869184 字节",
    "大整数": "一共 15000000000 个词元",
    "毫秒时间戳": "消息时间 1766688888888",
    "聊天编号": "msg-1766688888888888-ab12",
    "占位节点": "格式是 vless://UUID@host:443",
    "占位密码": "连接串写成 postgres://user:password@host/db",
    "本机代理": "代理填 socks5://127.0.0.1:1080 或 http://192.168.1.1:7890",
    "普通网址": "见 https://github.com/example/repo/releases/tag/v2.4.0?tab=readme",
    "普通链接路径": "教程在 https://example.com/link/how-to-use-2026",
    "密码工具": "密码用 1Password 保管，密钥用 ed25519",
    "密码规则": "密码要改成随机的，由本人保管",
    "卡号字样": "卡号 kb-20261226-contextseed-switch-ready",
    "哈希": "提交 a6c646e6b1f0d2c3e4a5968778695a4b3c2d1e0f",
    "网页参数": "https://example.com/search?key=router&page=2",
    "客服热线": "客服 400-820-8820",
    "版本号": "ContextSeed 2.4.0，Python 3.11.2",
    "地址": "NAS 在 192.168.1.2，端口 8443",
    "英文密码规则": "The password is 12-character minimum, the token is 40-hex, and the API key is rate-limited",
    "英文密码工具": "The admin password is 1Password-managed and was SHA256-hashed",
    "英文改密码": "Reset the password to something longer than 16 characters",
    "英文版本号": "The token was v2.4.0-rc.1 only",
    "英文限量": "Each token is 1-of-1",
    "JSON 类型说明": '{"password": "string", "token": null, "secret": ""}',
    "JSON 界面文字": '{"password": "Passwort", "apiKey": "API Key"}',
    "JSON 取自环境": '"password": "${DB_PASS1}", "privateKey": "..."',
    "JSON 对话编号": '{"id": "8f2b6c1e-4d3a-4b7f-9c1d-2e5f6a7b8c9d", "type": "message"}',
    "节点旁的消息出处": "现网是 type: vless，出处 omb:12ab34cd#8f2b6c1e-4d3a-4b7f-9c1d-2e5f6a7b8c9d",
    "免密执行": "sudoers 写成 hermes ALL=(root) NOPASSWD:/usr/bin/systemctl",
}


class SecretRules(unittest.TestCase):
    def test_every_sample_is_caught(self):
        missed = [name for name, sample in SECRETS.items() if not tm.scan_secrets(f"备注：{sample}。")]
        self.assertEqual(missed, [])

    def test_harmless_text_passes(self):
        flagged = {name: hits for name, sample in HARMLESS.items() if (hits := tm.scan_secrets(sample))}
        self.assertEqual(flagged, {})


class PrivatePassages(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.tid = self.new_card("hush", "--next", "核对报价")
        self.card = self.root / f"tasks/demo/active/{self.tid}.md"

    def write_card(self, section, *args, code=0, stdin=None):
        version = tm.hashlib.sha256(self.card.read_bytes()).hexdigest()
        return self.run_cli("tm.py", "write", self.tid, section, "--expect-version", version, *args, code=code, stdin=stdin)

    def test_marked_passage_is_dropped_and_the_rest_is_kept(self):
        r = self.write_card("log", "报价已核对 <private>客户私下说预算只有三万</private> 等回复")
        text = self.card.read_text(encoding="utf-8")
        self.assertIn("报价已核对", text)
        self.assertIn("等回复", text)
        self.assertNotIn("预算只有三万", text)
        self.assertNotIn("private", text)
        self.assertIn("已略去", r.stdout)

    def test_stdin_and_options_are_cleaned_too(self):
        with self.write("piped.txt", "管道内容 <PRIVATE>别记这句</PRIVATE> 保留").open() as piped:
            self.write_card("log", stdin=piped)
        self.write_card("summary", "--next", "等报价<private>他嫌贵</private>", "- 现状：谈价")
        self.run_cli("tm.py", "note", self.tid, "--as", "旁人", "留言 <private>秘密留言</private> 可见")
        self.write_card("decisions", "--kind", "原话", "--source", "聊天<private>王某的群</private>", "先等报价")
        everything = "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "tasks").rglob("*.md"))
        for hidden in ("别记这句", "他嫌贵", "秘密留言", "王某的群"):
            self.assertNotIn(hidden, everything)
        for kept in ("管道内容", "等报价", "留言", "先等报价"):
            self.assertIn(kept, everything)

    def test_only_private_or_unclosed_is_refused(self):
        before = self.card.read_bytes()
        self.write_card("log", "<private>全部私密</private>", code=2)
        self.write_card("log", "前面 <private>忘了闭合", code=2)
        self.write_card("log", "＜private＞全角也算＜/private＞", code=2)
        self.assertEqual(self.card.read_bytes(), before)

    def test_backticks_only_mention_the_tag(self):
        self.write_card("log", "`<private>` 标签里的内容不入卡")
        self.assertIn("`<private>` 标签里的内容不入卡", self.card.read_text(encoding="utf-8"))

    def test_new_card_is_cleaned(self):
        self.run_cli("tm.py", "new", "--domain", "misc", "--slug", "mixed", "--next", "询价",
                     "--title", "买相机<private>送人的惊喜</private>")
        self.run_cli("tm.py", "new", "--idea", "周末去海边<private>和谁去不说</private>")
        everything = "\n".join(p.read_text(encoding="utf-8") for p in self.root.rglob("*.md"))
        self.assertNotIn("送人的惊喜", everything)
        self.assertNotIn("和谁去不说", everything)

    def test_credentials_are_refused_without_echo(self):
        before = self.card.read_bytes()
        for name in ("手机号", "节点链接 vless", "口语密码 就是", "登录令牌"):
            r = self.write_card("log", "记一下 " + SECRETS[name], code=2)
            self.assertNotIn(SECRETS[name][-8:], r.stdout + r.stderr)
        self.assertEqual(self.card.read_bytes(), before)

    def test_an_old_hit_does_not_lock_the_card(self):
        text = self.card.read_text(encoding="utf-8")
        self.card.write_text(text.rstrip() + "\n- 2026-01-01 08:00 旧记录：联系电话 " + SECRETS["手机号"] + "\n", encoding="utf-8")
        self.write_card("log", "后续进展照常记录")
        self.assertIn("后续进展照常记录", self.card.read_text(encoding="utf-8"))
        self.assertIn("手机号", self.run_cli("tm.py", "check", code=1).stdout)


class PrivateDocuments(WorkspaceTest):
    def test_a_document_with_a_private_passage_stays_out_of_git(self):
        env = {**self.env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        env.pop("TM_NO_GIT")
        git = lambda *args: subprocess.run(["git", "-C", str(self.root), *args], env=env, check=True,
                                           capture_output=True, encoding="utf-8").stdout
        tid = self.new_card("private-doc")
        self.write(".gitignore", ".tm*\n__pycache__/\n")
        git("init", "-q"); git("add", "-A"); git("commit", "-qm", "base")
        self.run_cli("tm.py", "doc", tid, "记录", env=env)
        doc = self.root / f"docs/{tid}/notes.md"
        doc.write_text("公开结论\n<private>\n私下的话\n</private>\n", encoding="utf-8")
        r = self.run_cli("tm.py", "write", tid, "log", "先记进展", env=env)
        self.assertIn("未提交", r.stdout)
        self.assertNotIn("私下的话", git("show", f"HEAD:docs/{tid}/notes.md"))
        doc.write_text("公开结论，说明 `<private>` 标签的用法\n", encoding="utf-8")
        self.run_cli("tm.py", "write", tid, "log", "改好了", env=env)
        self.assertIn("标签的用法", git("show", f"HEAD:docs/{tid}/notes.md"))


if __name__ == "__main__":
    unittest.main()
