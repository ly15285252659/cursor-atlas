"""Persistent workspace library and catalog cache."""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .catalog import default_scan_root, discover_roots, scan_catalog
from .win_cursors import read_active_cursors


CACHE_SCHEMA = 1
CACHE_NAME = "catalog-index-v1.pkl"


def workspace_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas"


def library_dir() -> Path:
    return workspace_dir() / "Library"


def cache_dir() -> Path:
    return workspace_dir() / "Cache"


def cache_file() -> Path:
    return cache_dir() / CACHE_NAME


@dataclass
class LibrarySync:
    source_roots: list[str]
    scan_roots: list[str]
    created: int = 0
    reused: int = 0
    fallback: int = 0
    in_place: int = 0
    archives: int = 0
    elapsed_ms: float = 0.0


def _normalized_roots(roots: list[str] | None) -> list[str]:
    if roots is None:
        return [str(Path(p).resolve()) for p in discover_roots()]
    result: list[str] = []
    for text in roots:
        path = Path(str(text)).expanduser()
        if path.is_dir():
            resolved = str(path.resolve())
            if os.path.normcase(resolved) not in {os.path.normcase(x) for x in result}:
                result.append(resolved)
    return result


def _same_file(source: Path, dest: Path) -> bool:
    try:
        a, b = source.stat(), dest.stat()
        return a.st_size == b.st_size and a.st_mtime_ns == b.st_mtime_ns
    except OSError:
        return False


def _volume_id(path: Path) -> int | None:
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def _count_archives(root: Path) -> int:
    archives = 0
    try:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d.casefold() != "__macosx"]
            archives += sum(1 for name in filenames if name.casefold().endswith(".zip"))
    except OSError:
        pass
    return archives


def sync_library(source_roots: list[str]) -> LibrarySync:
    started = time.perf_counter()
    sources = _normalized_roots(source_roots)
    result = LibrarySync(source_roots=sources, scan_roots=[])
    library = library_dir()
    library.mkdir(parents=True, exist_ok=True)
    library_volume = _volume_id(library)
    used: set[str] = set()
    for text in sources:
        root = Path(text).resolve()
        try:
            root.relative_to(library.resolve())
            result.scan_roots.append(str(root))
            continue
        except ValueError:
            pass
        archives = _count_archives(root)
        result.archives += archives
        if library_volume is None or _volume_id(root) != library_volume:
            # 跨卷无法建立 NTFS 硬链接：直接原位扫描源目录，避免把整目录复制到工作区。
            result.in_place += 1
            result.scan_roots.append(str(root))
            continue
        name = root.name or "素材"
        candidate = name
        index = 2
        while candidate.casefold() in used:
            candidate = f"{name}-{index}"
            index += 1
        used.add(candidate.casefold())
        dest_root = library / candidate
        dest_root.mkdir(parents=True, exist_ok=True)
        created_links: list[Path] = []
        reused = 0
        unsupported = False
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d.casefold() != "__macosx")
            for filename in sorted(filenames):
                if not filename.casefold().endswith(".zip"):
                    continue
                source = Path(dirpath) / filename
                try:
                    rel = source.relative_to(root)
                    dest = dest_root / rel
                    if dest.exists() and _same_file(source, dest):
                        reused += 1
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if dest.exists():
                        dest.unlink()
                    os.link(source, dest)
                except OSError:
                    unsupported = True
                    break
                created_links.append(dest)
            if unsupported:
                break
        if unsupported:
            # 文件系统不支持硬链接：回滚本次新建的链接，改为原位扫描源目录，不做整目录复制。
            for link in created_links:
                try:
                    link.unlink()
                except OSError:
                    pass
            result.in_place += 1
            result.scan_roots.append(str(root))
            continue
        result.reused += reused
        result.created += len(created_links)
        result.scan_roots.append(str(dest_root))
    result.elapsed_ms = (time.perf_counter() - started) * 1000.0
    return result


def _source_signature(sources: list[str]) -> str:
    digest = hashlib.sha256()
    digest.update(f"schema:{CACHE_SCHEMA}\n".encode("ascii"))
    legacy = default_scan_root()
    legacy_norm = os.path.normcase(str(Path(legacy).resolve())) if legacy else ""
    for root_text in sorted(sources, key=os.path.normcase):
        root = Path(root_text)
        digest.update(b"root:" + os.path.normcase(str(root)).encode("utf-8") + b"\n")
        try:
            walker = os.walk(root, followlinks=False)
            for dirpath, dirnames, filenames in walker:
                dirnames[:] = sorted(d for d in dirnames if d.casefold() != "__macosx")
                for filename in sorted(filenames):
                    lower = filename.casefold()
                    if not lower.endswith(".zip"):
                        if os.path.normcase(str(root.resolve())) != legacy_norm or not lower.endswith((".inf", ".cur", ".ani")):
                            continue
                    path = Path(dirpath) / filename
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    rel = str(path.relative_to(root)).replace("\\", "/")
                    digest.update(f"{rel}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", errors="replace"))
        except OSError:
            continue
    return digest.hexdigest()


def _reconcile_active(report: Any) -> bool:
    try:
        current = read_active_cursors()
    except Exception:
        return False
    name = current.scheme_name.casefold()
    chosen = next((r for r in report.all_records() if r.scheme_name.casefold() == name), None)
    if chosen is None:
        return False
    for record in report.all_records():
        record.is_active = record is chosen
    report.active = chosen
    return True


def scan_workspace(roots: list[str] | None = None, force: bool = False) -> Any:
    started = time.perf_counter()
    sources = _normalized_roots(roots)
    sync = sync_library(sources)
    signature = _source_signature(sync.source_roots)
    path = cache_file()
    if not force and path.is_file():
        try:
            with path.open("rb") as handle:
                payload = pickle.load(handle)
            if payload.get("schema") == CACHE_SCHEMA and payload.get("signature") == signature:
                report = payload["report"]
                if _reconcile_active(report):
                    report.cache_hit = True
                    report.cache_error = ""
                    report.cache_lookup_ms = (time.perf_counter() - started) * 1000.0
                    report.library_created = sync.created
                    report.library_reused = sync.reused
                    report.library_archives = sync.archives
                    report.workspace_sync_ms = sync.elapsed_ms
                    return report
        except (OSError, ValueError, EOFError, pickle.PickleError, AttributeError, TypeError):
            pass
    report = scan_catalog(sync.scan_roots)
    report.cache_hit = False
    report.cache_error = ""
    report.cache_lookup_ms = 0.0
    report.library_created = sync.created
    report.library_reused = sync.reused
    report.library_archives = sync.archives
    report.workspace_sync_ms = sync.elapsed_ms
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        with temp.open("wb") as handle:
            pickle.dump({"schema": CACHE_SCHEMA, "signature": signature, "report": report}, handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(temp, path)
    except OSError as exc:
        report.cache_error = str(exc)
    return report

