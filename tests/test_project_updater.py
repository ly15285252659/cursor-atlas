import os
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from cursor_atlas import __version__
from cursor_atlas import project_info, updater


class ProjectIdentityTests(unittest.TestCase):
    def test_identity_and_bilibili_links(self):
        self.assertEqual(project_info.DEVELOPER_NAME, "洛雨烟云")
        self.assertEqual(project_info.SKIN_AUTHOR_NAME, "闪电蘑菇")
        self.assertEqual(project_info.DEVELOPER_BILI_UID, "497536938")
        self.assertEqual(project_info.SKIN_AUTHOR_BILI_UID, "24615859")
        self.assertEqual(project_info.DEVELOPER_BILI_URL, "https://space.bilibili.com/497536938")
        self.assertEqual(project_info.SKIN_AUTHOR_BILI_URL, "https://space.bilibili.com/24615859")
        text = "\n".join(project_info.DEVELOPER_STATEMENT)
        for value in ("闪电蘑菇", "洛雨烟云", "鼠标启动器", "其他鼠标皮肤", "Star", "版权"):
            self.assertIn(value, text)

    def test_unconfigured_repository_is_placeholder(self):
        with mock.patch.dict(os.environ, {"CURSOR_ATLAS_REPOSITORY_URL": "", "CURSOR_ATLAS_UPDATE_API_URL": ""}), mock.patch.object(project_info, "REPOSITORY_URL", "【待补充：仓库 URL】"), mock.patch.object(project_info, "UPDATE_API_URL", ""):
            self.assertFalse(project_info.repository_configured())
            self.assertEqual(updater.api_endpoint(), "")
            result = updater.check_for_update()
            self.assertEqual(result.status, "unconfigured")
            self.assertIn("待补充", result.message)


class UpdaterTests(unittest.TestCase):
    def test_github_release_update_available(self):
        endpoint = updater.api_endpoint("https://github.com/example/cursor-atlas", "")
        self.assertEqual(endpoint, "https://api.github.com/repos/example/cursor-atlas/releases/latest")
        payload = {"tag_name": "v9.8.7", "html_url": "https://github.com/example/cursor-atlas/releases/tag/v9.8.7", "body": "notes", "published_at": "2026-01-01T00:00:00Z"}
        result = updater.check_for_update("0.6.0", repo_url="https://github.com/example/cursor-atlas", api_url="https://api.github.com/repos/example/cursor-atlas/releases/latest", fetcher=lambda url, timeout: payload)
        self.assertEqual(result.status, "update_available")
        self.assertEqual(result.latest_version, "9.8.7")
        self.assertEqual(result.release_url, payload["html_url"])
        self.assertIn("发现新版本", result.message)

    def test_up_to_date_and_version_compare(self):
        payload = {"tag_name": "v0.6.0"}
        result = updater.check_for_update("0.6.0", api_url="https://updates.invalid/latest", fetcher=lambda url, timeout: payload)
        self.assertEqual(result.status, "up_to_date")
        self.assertTrue(updater.is_newer("0.7.0", "0.6.0"))
        self.assertTrue(updater.is_newer("0.10.0", "0.9.9"))
        self.assertFalse(updater.is_newer("0.6.0", "0.6.0"))
        self.assertFalse(updater.is_newer("v0.5.9", "0.6.0"))

    def test_gitee_and_gitlab_endpoints(self):
        self.assertEqual(updater.api_endpoint("https://gitee.com/example/cursor-atlas", ""), "https://gitee.com/api/v5/repos/example/cursor-atlas/releases/latest")
        self.assertEqual(updater.api_endpoint("https://gitlab.com/example/cursor-atlas", ""), "https://gitlab.com/api/v4/projects/example%2Fcursor-atlas/releases?per_page=1")

    def test_network_error_is_reported(self):
        def broken(url, timeout):
            raise urllib.error.URLError("offline")
        result = updater.check_for_update("0.6.0", api_url="https://updates.invalid/latest", fetcher=broken)
        self.assertEqual(result.status, "error")
        self.assertIn("无法连接上游仓库", result.message)

    def test_github_tags_fallback_when_no_release(self):
        calls = []
        def fetch(url, timeout):
            calls.append(url)
            if url.endswith("/releases/latest"):
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return [{"name": "v0.6.0", "commit": {"sha": "abc"}}]
        result = updater.check_for_update("0.6.0", api_url="https://api.github.com/repos/example/cursor-atlas/releases/latest", fetcher=fetch)
        self.assertEqual(result.status, "up_to_date")
        self.assertTrue(result.source_url.endswith("/tags"))
        self.assertEqual(len(calls), 2)

    def test_current_package_version(self):
        self.assertEqual(__version__, "0.8.2")

    def test_release_notes_credit_contributor_in_in_app_summary(self):
        notes = (Path(__file__).resolve().parents[1] / "docs" / "releases" / "v0.8.2.md").read_text(encoding="utf-8")
        items = updater.summarize_release_notes(notes, max_items=5, max_chars=110)
        self.assertEqual(len(items), 5)
        self.assertIn("@jcfun", items[0])
        self.assertIn("jcfun/cursor-atlas", items[0])

    def test_release_notes_are_summarized_as_short_plain_bullets(self):
        notes = "# 标题\n\n## 新功能\n- **自动检查更新**：启动后静默检查。\n- 修复[菜单关闭](https://example.invalid)。\n- `更新公告`只弹一次。\n1. 第四项\n- 第五项\n- 第六项不应出现\n"
        items = updater.summarize_release_notes(notes, max_items=5, max_chars=40)
        self.assertEqual(items[0], "自动检查更新：启动后静默检查。")
        self.assertEqual(items[1], "修复菜单关闭。")
        self.assertIn("更新公告只弹一次。", items)
        self.assertEqual(len(items), 5)
        self.assertTrue(all(len(item) <= 40 for item in items))
        self.assertFalse(any("第六项" in item or "example.invalid" in item for item in items))


if __name__ == "__main__":
    unittest.main()
