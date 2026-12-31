# -*- coding: utf-8 -*-
"""vivo 原子笔记 → Obsidian；只读备份，安全地增量导出。"""
import argparse
import ctypes
from ctypes import wintypes
from contextlib import closing
from datetime import datetime, timezone, timedelta
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from uuid import uuid4

VERSION = "2.0"
MANIFEST = ".vivo-export.json"
BJT = timezone(timedelta(hours=8))
UNCATEGORIZED_FOLDER = "未分类"
class VivoHTMLToMarkdown(HTMLParser):
    """将 Vivo 便签 HTML 转换为 Obsidian 兼容的 Markdown。"""

    def __init__(self, resource_map):
        super().__init__()
        self.result = []
        self.current_line = []
        self.resource_map = resource_map
        self.in_list = False
        self.list_type = None
        self.list_counter = 0
        self.in_table = False
        self.table_rows = []
        self.current_row = []
        self.current_cell = []
        self.in_cell = False
        self.bold = False
        self.italic = False
        self.underline = False
        self.strikethrough = False
        self.in_heading = False
        self.heading_level = 0
        self.in_blockquote = False
        self.in_code = False
        self.in_pre = False
        self.tag_stack = []
        self.link_stack = []
        self.missing_images = set()

    def _flush_line(self):
        line = ''.join(self.current_line).strip()
        if line:
            self.result.append(line)
        self.current_line = []

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        self.tag_stack.append(tag)

        if tag == 'p':
            if self.current_line:
                self._flush_line()
        elif tag == 'br':
            self._flush_line()
        elif tag == 'div':
            if self.current_line:
                self._flush_line()
        elif tag in ('b', 'strong'):
            self.bold = True
            self.current_line.append('**')
        elif tag in ('i', 'em'):
            self.italic = True
            self.current_line.append('*')
        elif tag == 'u':
            self.underline = True
            self.current_line.append('<u>')
        elif tag in ('s', 'strike', 'del'):
            self.strikethrough = True
            self.current_line.append('~~')
        elif tag == 'ul':
            if self.current_line:
                self._flush_line()
            self.in_list = True
            self.list_type = 'ul'
        elif tag == 'ol':
            if self.current_line:
                self._flush_line()
            self.in_list = True
            self.list_type = 'ol'
            self.list_counter = 0
        elif tag == 'li':
            if self.current_line:
                self._flush_line()
            if self.list_type == 'ol':
                self.list_counter += 1
                self.current_line.append(f'{self.list_counter}. ')
            else:
                self.current_line.append('- ')
        elif tag == 'blockquote':
            if self.current_line:
                self._flush_line()
            self.in_blockquote = True
        elif tag == 'code':
            self.in_code = True
            self.current_line.append('`')
        elif tag == 'pre':
            if self.current_line:
                self._flush_line()
            self.in_pre = True
            self.result.append('```')
        elif tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            if self.current_line:
                self._flush_line()
            self.in_heading = True
            self.heading_level = int(tag[1])
            self.current_line.append('#' * self.heading_level + ' ')
        elif tag == 'table':
            if self.current_line:
                self._flush_line()
            self.in_table = True
            self.table_rows = []
        elif tag == 'tr':
            self.current_row = []
        elif tag in ('td', 'th'):
            self.in_cell = True
            self.current_cell = []
        elif tag == 'vnote-image':
            guid = attrs_dict.get('guid', '')
            filename = attrs_dict.get('filename', '')
            if guid in self.resource_map:
                self.current_line.append(f'![[{self.resource_map[guid]}]]')
            else:
                self.missing_images.add(guid or filename or "unknown")
                self.current_line.append('[图片附件缺失]')
        elif tag == 'img':
            src = attrs_dict.get('src', '')
            alt = attrs_dict.get('alt', '')
            if src:
                self.current_line.append(f'![{alt}]({src})')
        elif tag == 'a':
            href = attrs_dict.get('href', '')
            self.link_stack.append(href)
            if href:
                self.current_line.append('[')
        elif tag == 'vnote-todo':
            checked = attrs_dict.get('checked', '')
            if checked == 'true':
                self.current_line.append('- [x] ')
            else:
                self.current_line.append('- [ ] ')
        elif tag == 'input':
            input_type = attrs_dict.get('type', '')
            if input_type == 'checkbox':
                checked = 'checked' in attrs_dict
                self.current_line.append('- [x] ' if checked else '- [ ] ')

    def handle_endtag(self, tag):
        if self.tag_stack and self.tag_stack[-1] == tag:
            self.tag_stack.pop()

        if tag == 'p':
            self._flush_line()
            self.result.append('')
        elif tag == 'div':
            self._flush_line()
        elif tag in ('b', 'strong'):
            self.bold = False
            self.current_line.append('**')
        elif tag in ('i', 'em'):
            self.italic = False
            self.current_line.append('*')
        elif tag == 'u':
            self.underline = False
            self.current_line.append('</u>')
        elif tag in ('s', 'strike', 'del'):
            self.strikethrough = False
            self.current_line.append('~~')
        elif tag in ('ul', 'ol'):
            self.in_list = False
            self.list_type = None
        elif tag == 'li':
            self._flush_line()
        elif tag == 'blockquote':
            self.in_blockquote = False
        elif tag == 'code':
            self.in_code = False
            self.current_line.append('`')
        elif tag == 'pre':
            self.in_pre = False
            self._flush_line()
            self.result.append('```')
        elif tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.in_heading = False
            self._flush_line()
        elif tag == 'table':
            self.in_table = False
            self._render_table()
        elif tag == 'tr':
            if self.current_row:
                self.table_rows.append(self.current_row)
        elif tag in ('td', 'th'):
            self.in_cell = False
            self.current_row.append(''.join(self.current_cell).strip().replace('|', r'\|').replace('\n', '<br>'))
            self.current_cell = []
        elif tag == 'a':
            href = self.link_stack.pop() if self.link_stack else ''
            if href:
                self.current_line.append('](' + href.replace(' ', '%20').replace(')', '%29') + ')')

    def handle_data(self, data):
        if self.in_cell:
            self.current_cell.append(data)
        elif self.in_pre:
            self.result.append(data)
        elif self.in_blockquote:
            for line in data.split('\n'):
                self.current_line.append('> ' + line)
                self._flush_line()
        else:
            self.current_line.append(data)

    def handle_entityref(self, name):
        char = unescape(f'&{name};')
        (self.current_cell if self.in_cell else self.current_line).append(char)

    def handle_charref(self, name):
        char = unescape(f'&#{name};')
        (self.current_cell if self.in_cell else self.current_line).append(char)

    def _render_table(self):
        if not self.table_rows:
            return
        max_cols = max(len(row) for row in self.table_rows)
        for row in self.table_rows:
            while len(row) < max_cols:
                row.append('')
        col_widths = [3] * max_cols
        for row in self.table_rows:
            for i, cell in enumerate(row):
                col_widths[i] = max(col_widths[i], len(cell))
        header = self.table_rows[0]
        self.result.append('| ' + ' | '.join(cell.ljust(col_widths[i]) for i, cell in enumerate(header)) + ' |')
        self.result.append('| ' + ' | '.join('-' * col_widths[i] for i in range(max_cols)) + ' |')
        for row in self.table_rows[1:]:
            self.result.append('| ' + ' | '.join(cell.ljust(col_widths[i]) for i, cell in enumerate(row)) + ' |')

    def get_markdown(self):
        if self.current_line:
            self._flush_line()
        cleaned = []
        prev_empty = False
        for line in self.result:
            is_empty = line.strip() == ''
            if is_empty and prev_empty:
                continue
            cleaned.append(line)
            prev_empty = is_empty
        return '\n'.join(cleaned).strip('\n')



def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def digest_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sanitize_filename(value, limit=96):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\[\]#^]', "_", str(value or ""))
    name = name.strip(". ")[:limit].rstrip(". ") or "untitled"
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.I):
        name = "_" + name
    return name


def key(path):
    # Windows is case-insensitive; avoid equivalent Unicode spellings as well.
    import unicodedata
    return unicodedata.normalize("NFC", str(path)).casefold()


def allocate(base, owner, reserved):
    """Readable base, stable ID suffix only when another identity owns it."""
    parent, name = base.rsplit("/", 1) if "/" in base else ("", base)
    stem, ext = os.path.splitext(name)
    prefix = parent + "/" if parent else ""
    candidate = base
    suffix = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:10]
    i = 0
    while key(candidate) in reserved and reserved[key(candidate)] != owner:
        i += 1
        candidate = f"{prefix}{stem}~{suffix}{'-'+str(i) if i > 1 else ''}{ext}"
    reserved[key(candidate)] = owner
    return candidate


def safe_path(root, relative):
    p = Path(relative)
    if p.is_absolute() or not p.parts or any(part in ("..", ".") for part in p.parts):
        raise ValueError("不安全的输出路径")
    candidate = root / p
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise ValueError("输出路径越界或符号链接")
    if any(q.is_symlink() for q in (candidate, *candidate.parents) if q != root.parent):
        raise ValueError("输出路径含符号链接")
    return candidate


def read_source(database_dir):
    db = Path(database_dir) / "NoteSync.db"
    if not db.is_file():
        raise FileNotFoundError("找不到 NoteSync.db")
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        folders = conn.execute("SELECT guid, nameNew FROM NoteBook").fetchall()
        resources = conn.execute("SELECT guid, noteGuid, name, mime FROM Resource").fetchall()
        notes = conn.execute(
            "SELECT guid, title, contentNote, noteBookGuid, createTime, updateTime, type FROM Note"
        ).fetchall()
    for rows, label in [(folders, "文件夹"), (resources, "附件"), (notes, "笔记")]:
        ids = [row[0] for row in rows]
        if any(not isinstance(x, str) or not x for x in ids) or len(set(ids)) != len(ids):
            raise ValueError(f"{label} ID 缺失或重复，停止导出")
    return folders, resources, notes


def source_resource(root, guid, name):
    # Never follow arbitrary paths from the source database.
    if guid in (".", "..") or "/" in guid or "\\" in guid:
        return None
    folder = root / guid
    if not folder.is_dir() or folder.is_symlink():
        return None
    files = []
    for p in folder.rglob("*"):
        if p.is_file() and not p.is_symlink() and not p.name.startswith("thumb_"):
            if p.resolve().is_relative_to(root.resolve()):
                files.append(p)
    exact = [p for p in files if p.name == name]
    return exact[0] if len(exact) == 1 else (files[0] if len(files) == 1 else None)


def first_text(html):
    return unescape(re.sub(r"<[^>]+>", " ", html or "")).strip()[:8]


def date_string(ms):
    try:
        return datetime.fromtimestamp(ms / 1000, BJT).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return "unknown_date"


def set_timestamps(path, created, updated):
    if updated and updated > 0:
        os.utime(path, (updated / 1000, updated / 1000))
    elif created and created > 0:
        os.utime(path, (created / 1000, created / 1000))
    if sys.platform != "win32" or not created or created <= 0:
        return
    # 64-bit Windows handles must not use ctypes' default c_int return type.
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    dll.CreateFileW.restype = wintypes.HANDLE
    dll.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                ctypes.c_void_p, ctypes.c_void_p]
    dll.SetFileTime.restype = wintypes.BOOL
    dll.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = dll.CreateFileW(str(path), 0x100, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError("设置创建时间失败")
    try:
        ticks = int(created * 10000) + 116444736000000000
        ft = wintypes.FILETIME(ticks & 0xffffffff, ticks >> 32)
        if not dll.SetFileTime(handle, ctypes.byref(ft), None, None):
            raise OSError("设置创建时间失败")
    finally:
        dll.CloseHandle(handle)


def read_manifest(output):
    path = safe_path(output, MANIFEST)
    if not path.exists():
        if output.exists() and any(output.iterdir()):
            raise ValueError("输出目录已有文件但没有 V2 清单；请使用新目录，旧导出不会被覆盖")
        return {"version": VERSION, "folders": {}, "files": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION or not isinstance(data.get("files"), dict):
        raise ValueError("无法识别 V2 导出清单")
    seen = set()
    for rec in data["files"].values():
        p = safe_path(output, rec["path"])
        if key(rec["path"]) in seen:
            raise ValueError("清单存在重复路径")
        seen.add(key(rec["path"]))
        if p.exists() and (not p.is_file() or digest_file(p) != rec["sha256"]):
            raise ValueError(f"此前导出的文件已被修改：{rec['path']}。为保护编辑内容，停止导出")
    return data


def _export_notes(data_dir, database_dir, output_dir, *, dry_run=False):
    """以 GUID 追踪身份；先校验并暂存全部变化，再应用；未变文件不写入。"""
    data_dir, database_dir, output = map(lambda p: Path(p).expanduser().resolve(),
                                          (data_dir, database_dir, output_dir))
    resource_dir = data_dir / "Note" / "Resource"
    if not (data_dir / "Note").is_dir():
        raise FileNotFoundError("data 中找不到 Note 子目录")
    for source in (data_dir, database_dir):
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise ValueError("输出目录不得与源备份目录重叠")
    folders, resources, notes = read_source(database_dir)
    old = read_manifest(output)
    old_files = old["files"]
    if old_files and not notes:
        raise ValueError("源记录为空，停止更新；先确认 vivo 办公套件已正常同步")
    # Reserve prior and unrelated paths, so another identity cannot overwrite them.
    reserved = {key(rec["path"]): ident for ident, rec in old_files.items()}
    if output.exists():
        for p in output.rglob("*"):
            if p.is_file() or p.is_symlink():
                rel = p.relative_to(output).as_posix()
                reserved.setdefault(key(rel), "__unmanaged__")
    folder_reserved = {key("attachments"): "__attachments__", key(UNCATEGORIZED_FOLDER): "__uncategorized__",
                       key(".vivo-retired"): "__retired__", key(MANIFEST): "__manifest__"}
    for guid, entry in old.get("folders", {}).items():
        folder_reserved[key(entry["path"])] = guid
    mapped_folders = {}
    for guid, name in sorted(folders):
        base = sanitize_filename(name or guid)
        previous = old.get("folders", {}).get(guid)
        path = previous["path"] if previous and key(previous["base"]) == key(base) else allocate(base, guid, folder_reserved)
        mapped_folders[guid] = {"base": base, "path": path}
    report = {"source_notes": len(notes), "added": 0, "updated": 0, "renamed": 0,
              "unchanged": 0, "attachments": 0, "missing_attachments": 0,
              "retained_absent": 0, "warnings": [], "dry_run": dry_run}
    planned = {}
    final = dict(old_files)  # missing source rows are retained, never silently deleted
    present_ids = set()
    # A missing cache file should not degrade an already verified export.
    paths = {ident.split(":", 1)[1]: rec["path"]
             for ident, rec in old_files.items()
             if ident.startswith("resource:") and safe_path(output, rec["path"]).is_file()}

    def assign(ident, base):
        previous = old_files.get(ident)
        return previous["path"] if previous and key(previous["base"]) == key(base) else allocate(base, ident, reserved)

    for guid, note_guid, name, mime in sorted(resources):
        if mime == "table":
            continue
        ident = "resource:" + guid
        present_ids.add(ident)
        src = source_resource(resource_dir, guid, name)
        if not src:
            report["missing_attachments"] += 1
            if guid in paths:
                report["warnings"].append(f"附件 {guid} 源文件缺失；保留上次已核验的副本。")
            continue
        stem, ext = os.path.splitext(name or src.name)
        base = "attachments/" + sanitize_filename(stem, 80) + (("." + sanitize_filename(ext[1:], 12)) if ext else "")
        rel = assign(ident, base)
        paths[guid] = rel
        rec = {"path": rel, "base": base, "sha256": digest_file(src)}
        final[ident] = rec
        planned[ident] = (rec, src, None)
        report["attachments"] += 1

    for guid, title, html, folder, created, updated, _ in sorted(notes, key=lambda row: row[0]):
        ident = "note:" + guid
        present_ids.add(ident)
        dirname = mapped_folders.get(folder, {}).get("path", UNCATEGORIZED_FOLDER)
        name = sanitize_filename((title or "").strip() or first_text(html) or date_string(created) + "_untitled")
        base = f"{dirname}/{name}.md"
        rel = assign(ident, base)
        parser = VivoHTMLToMarkdown(paths)
        parser.feed(html or "")
        parser.close()
        report["warnings"].extend(f"笔记 {guid} 的图片资源未找到：{x}" for x in sorted(parser.missing_images))
        content = (parser.get_markdown() + "\n").encode("utf-8")
        rec = {"path": rel, "base": base, "sha256": digest_bytes(content),
               "created_ms": created, "updated_ms": updated}
        final[ident] = rec
        planned[ident] = (rec, content, (created, updated))
        previous = old_files.get(ident)
        if not previous:
            report["added"] += 1
        elif previous["path"] != rel:
            report["renamed"] += 1
        elif previous != rec or not safe_path(output, rel).is_file():
            report["updated"] += 1
        else:
            report["unchanged"] += 1
    report["retained_absent"] = sum(1 for ident in old_files if ident not in present_ids)
    if report["retained_absent"]:
        report["warnings"].append("源端缺失的历史文件已保留，请先确认源同步完整再手动清理。")
    # Check uniqueness before any writes, including case-folded names.
    all_paths = [key(rec["path"]) for rec in final.values()]
    if len(all_paths) != len(set(all_paths)):
        raise ValueError("输出路径冲突，停止导出")
    if dry_run:
        return report

    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"version": VERSION, "folders": {**old.get("folders", {}), **mapped_folders}, "files": final}
    changed = []
    retired = []
    for ident, (rec, content, times) in planned.items():
        previous = old_files.get(ident)
        dst = safe_path(output, rec["path"])
        if previous == rec and dst.is_file():
            continue
        if dst.exists() and not (previous and previous["path"] == rec["path"]):
            raise ValueError(f"目标路径已存在：{rec['path']}")
        changed.append((rec["path"], content, times, rec["sha256"]))
        if previous and previous["path"] != rec["path"]:
            old_path = safe_path(output, previous["path"])
            if old_path.is_file():
                retired.append(previous["path"])
    if manifest == old and not changed and not retired:
        return report
    # All generation and source checks finish before any exported file is replaced.
    # Every applied operation has an inverse for ordinary I/O errors.
    stage = Path(tempfile.mkdtemp(prefix=".vivo-stage-", dir=output.parent))
    keep_stage = False
    try:
        for i, (_, content, times, sha) in enumerate(changed):
            path = stage / f"new-{i}"
            if isinstance(content, Path):
                shutil.copy2(content, path)
            else:
                path.write_bytes(content)
            if digest_file(path) != sha:
                raise ValueError("源内容在读取期间发生变化，请重新运行")
            if times:
                set_timestamps(path, *times)
        manifest_file = stage / "manifest"
        manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        backups, created_dirs = [], []
        def mkdir(path):
            missing = []
            while not path.exists():
                missing.append(path)
                path = path.parent
            for d in reversed(missing):
                d.mkdir()
                created_dirs.append(d)
        def install(src, dst):
            mkdir(dst.parent)
            backup = None
            if dst.exists():
                backup = stage / f"old-{len(backups)}"
                os.replace(dst, backup)
            backups.append((dst, backup))
            os.replace(src, dst)
        try:
            for i, (rel, _, _, _) in enumerate(changed):
                install(stage / f"new-{i}", safe_path(output, rel))
            for rel in retired:
                src = safe_path(output, rel)
                dst = safe_path(output, ".vivo-retired/" + uuid4().hex + "/" + rel)
                # Archive rather than overwrite a prior export. Keep it outside the active note tree.
                mkdir(dst.parent)
                os.replace(src, dst)
                backups.append((src, dst))
            install(manifest_file, safe_path(output, MANIFEST))
        except BaseException:
            try:
                for dst, backup in reversed(backups):
                    if dst.exists():
                        dst.unlink()
                    if backup is not None and backup.exists():
                        os.replace(backup, dst)
                for d in reversed(created_dirs):
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            except OSError as exc:
                keep_stage = True
                raise OSError(f"回滚未完成；保留恢复文件：{stage}，请勿再次运行") from exc
            raise
    finally:
        if not keep_stage:
            shutil.rmtree(stage)
    return report


def export_notes(data_dir, database_dir, output_dir, *, dry_run=False):
    output = Path(output_dir).expanduser().resolve()
    # Check before creating lock or directories; source directories are never targets.
    for source in (data_dir, database_dir):
        source = Path(source).expanduser().resolve()
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise ValueError("输出目录不得与源备份目录重叠")
    if dry_run:
        return _export_notes(data_dir, database_dir, output, dry_run=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.parent / ("." + output.name + ".vivo-export.lock")
    try:
        with lock.open("x", encoding="utf-8") as f:
            f.write(str(os.getpid()) + "\n")
    except FileExistsError as exc:
        raise ValueError("检测到另一次导出或上次异常退出；确认未运行并检查恢复文件后再删除锁文件") from exc
    try:
        return _export_notes(data_dir, database_dir, output)
    except OSError as exc:
        if "回滚未完成" in str(exc):
            # Prevent a retry over a partially recovered folder.
            lock = None
        raise
    finally:
        if lock is not None:
            lock.unlink()


def get_desktop_path():
    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf) == 0:
            return Path(buf.value)
    return Path.home() / "Desktop"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = argparse.ArgumentParser(description="vivo 原子笔记 → Obsidian V2")
    args.add_argument("--data", type=Path, help="vivo data 文件夹")
    args.add_argument("--database", type=Path, help="vivo database 文件夹")
    args.add_argument("--output", type=Path, help="输出目录（默认桌面 obsidian转换结果）")
    args.add_argument("--dry-run", action="store_true", help="仅预检，无输出写入")
    args.add_argument("--version", action="version", version=VERSION)
    opts = args.parse_args(argv)
    interactive = not opts.data and not opts.database
    try:
        if interactive:
            print("原子笔记 → Obsidian 转换工具 V2")
            opts.data = Path(input("请输入 data 文件夹路径：").strip().strip('"'))
            opts.database = Path(input("请输入 database 文件夹路径：").strip().strip('"'))
        if not opts.data or not opts.database:
            args.error("--data 和 --database 必须同时提供")
        output = opts.output or get_desktop_path() / "obsidian转换结果"
        report = export_notes(opts.data, opts.database, output, dry_run=opts.dry_run)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        print("预检完成" if opts.dry_run else f"导出完成：{output}")
        return 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    finally:
        if interactive and sys.stdin.isatty():
            input("按回车键退出...")


if __name__ == "__main__":
    raise SystemExit(main())
