"""判斷要看哪個 repo：在暫存資料夾裡做出各種安裝方式和遠端網址，看它選哪一個、要不要問。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC / "scripts"))
import target  # noqa: E402


class Address(unittest.TestCase):
    """遠端網址是不是 GitHub，是哪一個 repo。"""

    def test_github(self):
        for url in ("https://github.com/acme/app.git", "https://github.com/acme/app", "https://www.github.com/acme/app/", "https://me:secret@github.com/acme/app.git", "git@github.com:acme/app.git",
                    "ssh://git@github.com/acme/app.git", "ssh://git@ssh.github.com:443/acme/app.git", "git://github.com/acme/app.git", "HTTPS://GitHub.com/acme/app",
                    "http://local_proxy@127.0.0.1:41000/git/acme/app"):  # 最後一個是雲端環境的代理
            self.assertEqual(target.on_github(url), ("acme/app", ""), url)

    def test_other_hosts(self):
        for url, host in (("https://gitlab.com/acme/app.git", "gitlab.com"), ("git@bitbucket.org:acme/app.git", "bitbucket.org"), ("https://notgithub.com/acme/app", "notgithub.com"),
                          ("https://github.com.evil.test/acme/app", "github.com.evil.test"), ("https://dev.azure.com/acme/team/_git/app", "dev.azure.com")):
            repo, why = target.on_github(url)
            self.assertIsNone(repo, url)
            self.assertIn(f"{host}，不是 GitHub", why)

    def test_not_an_address(self):
        for url in ("", "/srv/git/app.git", "C:/repos/app", "https://github.com/acme", "https://github.com/"):
            self.assertIsNone(target.on_github(url)[0], url)

    def test_company_github(self):
        """公司自己架的 GitHub：要先設定 GH_HOST，讀資料的程式才知道去哪裡讀。"""
        for url in ("https://git.acme.test/team/app.git", "https://acme.ghe.com/team/app"):
            host = url.split("/")[2]
            with mock.patch.dict(os.environ, {"GH_HOST": ""}):
                self.assertIn("GH_HOST", target.on_github(url)[1])
            with mock.patch.dict(os.environ, {"GH_HOST": host}):
                self.assertEqual(target.on_github(url), ("team/app", ""))

    def test_ssh_alias(self):
        """有好幾個帳號的人會用別名，例如 git@github-work:acme/app.git。"""
        with mock.patch.object(target, "ssh_host", return_value="github.com") as ask:
            self.assertEqual(target.on_github("git@github-work:acme/app.git"), ("acme/app", ""))
            ask.assert_called_with("github-work")
        with mock.patch.object(target, "ssh_host", return_value="github-work"):  # 沒有裝 ssh，或沒有這個別名
            self.assertIsNone(target.on_github("git@github-work:acme/app.git")[0])

    def test_ssh_host_is_safe(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(target.ssh_host("github-work"), "github-work")
        with mock.patch("subprocess.run") as run:  # 網址來自 repo 的設定，不能讓它變成 ssh 的選項
            self.assertEqual(target.ssh_host("-oProxyCommand=x"), "-oProxyCommand=x")
            run.assert_not_called()


class Place(unittest.TestCase):
    """預設看目前的資料夾；看不出是哪個 repo 才問。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.home = self.top / "home"
        self.home.mkdir()
        skip = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "GH_HOST")
        self.env = {**{k: v for k, v in os.environ.items() if k not in skip and not k.startswith("GIT_")}, "HOME": str(self.home), "USERPROFILE": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"}

    def git(self, *args):
        subprocess.run(["git", *map(str, args)], env=self.env, check=True, capture_output=True)

    def repo(self, name, **remotes):
        path = self.top / name
        path.mkdir(parents=True)
        self.git("init", "-q", path)
        for remote, url in remotes.items():
            self.git("-C", path, "remote", "add", remote, url)
        return path

    def install(self, *parts):
        """只裝需要的部分：SKILL.md 和 scripts。"""
        place = Path(*parts) / "flow-diagnostic"
        shutil.copytree(SRC / "scripts", place / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (place / "SKILL.md").write_text("x", encoding="utf-8")
        return place

    def ask(self, skill, cwd, **env):
        r = subprocess.run([sys.executable, "-B", str(skill / "scripts/target.py")], cwd=cwd, env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def check(self, skill, cwd, level, repo, candidates=(), **env):
        out = self.ask(skill, cwd, **env)
        self.assertEqual((out["level"], out["ask"], out["repo"], out["candidates"]), (level, repo is None, repo, list(candidates)), out["why"])
        return out

    def test_installed_in_a_repo(self):
        app = self.repo("app", origin="https://github.com/acme/app.git")
        skill = self.install(app, ".claude/skills")
        self.check(skill, app, "project", "acme/app")
        self.check(skill, app / ".claude", "project", "acme/app")  # 在子資料夾裡執行
        web = self.install(app, "apps/web/.claude/skills")  # 裝在 repo 的子專案裡
        self.check(web, app, "project", "acme/app")
        self.git("-C", app, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        self.git("-C", app, "worktree", "add", "-q", self.top / "wt")
        self.check(skill, self.top / "wt", "project", "acme/app")

    def test_other_tools_and_paths(self):
        codex = self.repo("codex-app", origin="git@github.com:acme/app2.git")
        self.check(self.install(codex, ".agents/skills"), codex, "project", "acme/app2")
        spaced = self.repo("我的 專案", origin="https://github.com/acme/zh.git")
        self.check(self.install(spaced, ".claude/skills"), spaced, "project", "acme/zh")

    def test_repo_is_not_on_github(self):
        """來源在別的地方：要問，並且說出是哪裡。"""
        lab = self.repo("lab", origin="https://gitlab.com/acme/lab.git")
        self.assertIn("gitlab.com，不是 GitHub", self.check(self.install(lab, ".claude/skills"), lab, "project", None)["why"])
        none = self.repo("none")
        self.assertIn("沒有設定遠端", self.check(self.install(none, ".claude/skills"), none, "project", None)["why"])

    def test_several_remotes(self):
        mirror = self.repo("mirror", origin="https://gitlab.com/acme/m.git", github="https://github.com/acme/m.git")
        self.check(self.install(mirror, ".claude/skills"), mirror, "project", None, ["acme/m"])  # origin 不是 GitHub，但有另一個遠端是
        renamed = self.repo("renamed", upstream="https://github.com/acme/only.git")
        self.check(self.install(renamed, ".claude/skills"), renamed, "project", "acme/only")  # 只有一個遠端，不叫 origin

    def test_installed_globally(self):
        """裝在哪裡都一樣：目前的資料夾是 GitHub 專案，就直接看它。"""
        plain = self.repo("plain", origin="https://github.com/acme/plain")
        for place in ((self.home, ".claude/skills"), (self.home, ".claude/skills/synced/org_user"), (self.home, ".agents/skills"), (self.home, ".claude/plugins/cache/m/p/1.0/skills"), (self.top, "mnt/skills/user")):
            with self.subTest(place=place[1]):
                skill = self.install(*place)
                self.check(skill, plain, "global", "acme/plain")
        (plain / "src").mkdir()
        out = self.check(skill, plain / "src", "global", "acme/plain")  # 在子資料夾裡執行
        self.assertEqual(Path(out["root"]).resolve(), plain)
        self.check(skill, self.home, "global", None)  # 不在任何 repo 裡
        lab = self.repo("lab", origin="https://gitlab.com/acme/lab.git")
        self.assertIn("gitlab.com，不是 GitHub", self.check(skill, lab, "global", None)["why"])

    def test_installed_in_both(self):
        """不管執行的是哪一份，都看目前的資料夾。"""
        app = self.repo("app", origin="https://github.com/acme/app.git")
        inside, everywhere = self.install(app, ".claude/skills"), self.install(self.home, ".claude/skills")
        self.check(everywhere, app, "global", "acme/app")
        plain = self.repo("plain", origin="https://github.com/acme/plain")
        self.check(inside, plain, "project", "acme/plain")  # skill 在 A，人在 B
        self.check(inside, self.home, "project", "acme/app")  # 不在任何 repo 裡，就看 skill 所在的那一個
        lab = self.repo("lab", origin="https://gitlab.com/acme/lab.git")
        out = self.check(inside, lab, "project", None, ["acme/app"])  # 目前的 repo 不在 GitHub 上：要問，不能默默改看別的
        self.assertIn("gitlab.com，不是 GitHub", out["why"])

    def test_folder_with_several_repos(self):
        folder = self.top / "work"
        for name in ("a", "b"):
            self.repo(f"work/{name}", origin=f"https://github.com/acme/{name}")
        self.check(self.install(self.home, ".claude/skills"), folder, "global", None, ["acme/a", "acme/b"])

    def test_home_is_a_repo_too(self):
        """家目錄本身是 git 專案（備份設定檔）：裝在那裡的仍然是全域，在那裡執行也要先問。"""
        self.git("init", "-q", self.home)
        self.git("-C", self.home, "remote", "add", "origin", "https://github.com/me/dotfiles")
        plain = self.repo("plain", origin="https://github.com/acme/plain")
        skill = self.install(self.home, ".claude/skills")
        self.check(skill, plain, "global", "acme/plain")
        (self.home / "notes").mkdir()
        for cwd in (self.home, self.home / "notes"):
            self.assertIn("家目錄", self.check(skill, cwd, "global", None, ["me/dotfiles"])["why"])
        config = self.repo("config", origin="https://github.com/me/config")  # 設定資料夾另外指定
        self.check(self.install(config, ".claude/skills"), plain, "global", "acme/plain", CLAUDE_CONFIG_DIR=str(config / ".claude"))


if __name__ == "__main__":
    unittest.main()
