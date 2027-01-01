from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cursor_atlas import workspace
from cursor_atlas.deletion import build_delete_plan
from cursor_atlas.models import CatalogReport, ROLE_ORDER, SchemeRecord, SchemeVariant, SkinCard, SourceRef


class LibrarySyncModeTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.base = Path(self._temp.name)
        self.local = self.base / "LocalAppData"
        self.local.mkdir()
        self.source = self.base / "素材A"
        (self.source / "角色" / "子目录").mkdir(parents=True)
        (self.source / "alpha.zip").write_bytes(b"alpha")
        (self.source / "角色" / "子目录" / "beta.zip").write_bytes(b"beta")
        (self.source / "说明.txt").write_text("not an archive", encoding="utf-8")
        self._env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.local)})
        self._env.start()
        self.library = self.local / "CursorAtlas" / "Library"

    def tearDown(self):
        self._env.stop()
        self._temp.cleanup()

    def test_same_volume_roots_are_mirrored_with_hardlinks(self):
        result = workspace.sync_library([str(self.source)])
        self.assertEqual(result.archives, 2)
        self.assertEqual(result.in_place, 0)
        self.assertEqual(result.created, 2)
        mirror_root = self.library / "素材A"
        self.assertEqual(result.scan_roots, [str(mirror_root.resolve())])
        for relative in ("alpha.zip", Path("角色") / "子目录" / "beta.zip"):
            original = self.source / relative
            mirror = mirror_root / relative
            self.assertTrue(mirror.is_file())
            self.assertTrue(os.path.samefile(original, mirror))

        second = workspace.sync_library([str(self.source)])
        self.assertEqual(second.created, 0)
        self.assertEqual(second.reused, 2)
        self.assertEqual(second.archives, 2)
        self.assertEqual(second.scan_roots, [str(mirror_root.resolve())])

    def test_cross_volume_roots_are_scanned_in_place_without_copying(self):
        def volume_of(path):
            text = str(Path(path).resolve())
            if text.startswith(str(self.library.resolve())):
                return 1
            return 2

        with mock.patch.object(workspace, "_volume_id", side_effect=volume_of):
            result = workspace.sync_library([str(self.source)])
        self.assertEqual(result.in_place, 1)
        self.assertEqual(result.created, 0)
        self.assertEqual(result.archives, 2)
        self.assertEqual(result.scan_roots, [str(self.source.resolve())])
        self.assertFalse((self.library / "素材A").exists())
        for path in self.library.rglob("*.zip"):
            self.fail(f"unexpected mirror copy: {path}")

    def test_hardlink_failure_rolls_back_and_falls_back_to_original_root(self):
        with mock.patch.object(workspace.os, "link", side_effect=OSError("hardlinks unsupported")):
            result = workspace.sync_library([str(self.source)])
        self.assertEqual(result.in_place, 1)
        self.assertEqual(result.created, 0)
        self.assertEqual(result.archives, 2)
        self.assertEqual(result.scan_roots, [str(self.source.resolve())])
        leftover = [p for p in (self.library / "素材A").rglob("*") if p.is_file()] if (self.library / "素材A").exists() else []
        self.assertEqual(leftover, [])


class InPlaceDeletionTests(unittest.TestCase):
    def test_delete_plan_resolves_original_zip_scanned_in_place(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work = base / "CursorAtlas"
            source_root = base / "Quark" / "鼠标指针皮肤"
            (work / "Library").mkdir(parents=True)
            source_root.mkdir(parents=True)
            archive = source_root / "alpha.zip"
            archive.write_bytes(b"original skin bytes")
            variant = SchemeVariant(
                scheme_name="Alpha Animated",
                source=SourceRef("zip", str(archive), "Alpha Animated/"),
                roles={role: f"Alpha Animated/{role}.ani" for role in ROLE_ORDER},
                missing_roles=[],
                digest="a" * 24,
                content_key="a" * 24,
            )
            record = SchemeRecord(
                scheme_name=variant.scheme_name,
                primary=variant,
                family_key="alpha",
                uid="r0000",
                origin="author",
                directory_family_key="alpha",
            )
            report = CatalogReport(
                scanned_roots=[str(source_root)],
                active=record,
                cards=[
                    SkinCard(
                        uid="c0000",
                        title="Alpha",
                        subtitle="1 个方案",
                        family_key="alpha",
                        primary=record,
                        members=[record],
                        author="作者订阅",
                        series="Alpha",
                    )
                ],
                notices=[],
                stats=SimpleNamespace(),
            )
            plan = build_delete_plan(report, "c0000", [str(source_root)], workspace=work)
            self.assertEqual(plan.originals, (str(archive),))
            self.assertEqual(plan.managed_links, ())
            self.assertEqual(plan.original_bytes, len(b"original skin bytes"))


if __name__ == "__main__":
    unittest.main()
