from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import vivo_to_obsidian as app


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.resources = self.data / "Note" / "Resource"
        self.resources.mkdir(parents=True)
        self.database = self.root / "database"
        self.database.mkdir()
        self.db = self.database / "NoteSync.db"
        self.out = self.root / "out"
        self.sql("""
          CREATE TABLE NoteBook(guid TEXT, nameNew TEXT);
          CREATE TABLE Resource(guid TEXT, noteGuid TEXT, name TEXT, mime TEXT);
          CREATE TABLE Note(guid TEXT, title TEXT, contentNote TEXT, noteBookGuid TEXT,
                            createTime INTEGER, updateTime INTEGER, type INTEGER);
          INSERT INTO NoteBook VALUES ('f1','学习'), ('f2','学习');
        """)
    def sql(self, text, params=None):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            if params is None:
                conn.executescript(text)
            else:
                conn.execute(text, params)
    def note(self, ident, title, body, folder="f1"):
        self.sql("INSERT INTO Note VALUES (?,?,?,?,?,?,?)",
                 (ident,title,body,folder,1600000000000,1600000001000,0))
    def resource(self, ident, note, name, data):
        self.sql("INSERT INTO Resource VALUES (?,?,?,?)",(ident,note,name,"image/png"))
        folder = self.resources / ident / "hash"
        folder.mkdir(parents=True)
        (folder / name).write_bytes(data)
    def export(self, **kw):
        return app.export_notes(self.data,self.database,self.out,**kw)
    def manifest(self):
        return json.loads((self.out/app.MANIFEST).read_text(encoding="utf-8"))
    def record(self, ident):
        return self.manifest()["files"][ident]
    def content(self, ident):
        return (self.out/self.record(ident)["path"]).read_text(encoding="utf-8")
    def snapshot(self):
        return {p.relative_to(self.out).as_posix():(p.read_bytes(),p.stat().st_mtime_ns)
                for p in self.out.rglob("*") if p.is_file()}
    def test_same_title_and_existing_suffix(self):
        self.note("a","实验","<p>甲</p>")
        self.note("b","实验","<p>乙</p>")
        self.note("c","实验（1）","<p>丙</p>")
        self.note("d","EXAMPLE","<p>丁</p>")
        self.note("e","example","<p>戊</p>")
        self.note("f","实验","<p>己</p>","f2")
        self.assertEqual(self.export()["added"],6)
        self.assertEqual(len(list(self.out.rglob("*.md"))),6)
        for ident, label in zip("abcdef","甲乙丙丁戊己"):
            self.assertEqual(self.content("note:"+ident).strip(),label)
    def test_same_attachment_name_correct_links(self):
        self.note("a","第一","<vnote-image guid='a-img' filename='same.png'/>")
        self.note("b","第二","<vnote-image guid='b-img' filename='same.png'/>")
        self.resource("a-img","a","same.png",b"first")
        self.resource("b-img","b","same.png",b"second")
        self.export()
        for ident, data in [("a",b"first"),("b",b"second")]:
            path=self.record("resource:"+ident+"-img")["path"]
            self.assertIn("![["+path+"]]", self.content("note:"+ident))
            self.assertEqual((self.out/path).read_bytes(),data)
        self.assertNotEqual(self.record("resource:a-img")["path"],self.record("resource:b-img")["path"])
    def test_noop_and_incremental(self):
        self.note("a","一","<p>甲</p>")
        self.note("b","二","<p>乙</p>")
        self.export()
        before=self.snapshot()
        self.assertEqual(self.export()["unchanged"],2)
        self.assertEqual(before,self.snapshot())
        self.sql("UPDATE Note SET contentNote=?, updateTime=? WHERE guid='b'",("<p>更新</p>",1600000002000))
        self.note("c","三","<p>丙</p>")
        r=self.export()
        self.assertEqual((r["added"],r["updated"],r["unchanged"]),(1,1,1))
        p=self.record("note:a")["path"]
        self.assertEqual(before[p],self.snapshot()[p])
    def test_rename_retired_and_absent_retained(self):
        self.note("a","旧题","<p>甲</p>")
        self.note("b","保留","<p>乙</p>")
        self.export()
        old=self.out/self.record("note:a")["path"]
        self.sql("UPDATE Note SET title='新题' WHERE guid='a'; DELETE FROM Note WHERE guid='b';")
        result=self.export()
        self.assertEqual((result["renamed"],result["retained_absent"]),(1,1))
        self.assertFalse(old.exists())
        self.assertEqual(self.content("note:a").strip(),"甲")
        self.assertEqual(self.content("note:b").strip(),"乙")
        self.assertEqual(len(list((self.out/".vivo-retired").rglob("*.md"))),1)
    def test_missing_image_explicit(self):
        self.note("a","图","<vnote-image guid='missing' filename='same.png'/>")
        self.sql("INSERT INTO Resource VALUES ('missing','a','same.png','image/png')")
        report=self.export()
        self.assertEqual(report["missing_attachments"],1)
        self.assertIn("图片附件缺失",self.content("note:a"))
        self.assertNotIn("![[",self.content("note:a"))
    def test_missing_cache_preserves_previously_valid_attachment(self):
        self.note("a","图","<vnote-image guid='img' filename='same.png'/>")
        self.resource("img","a","same.png",b"first")
        self.export()
        before=self.snapshot()
        (self.resources/"img"/"hash"/"same.png").unlink()
        report=self.export()
        self.assertEqual(report["missing_attachments"],1)
        self.assertTrue(report["warnings"])
        self.assertEqual(before,self.snapshot())

    def test_legacy_directory_preserved(self):
        self.out.mkdir()
        (self.out/"legacy.md").write_text("legacy", encoding="utf-8")
        self.note("a","一","<p>甲</p>")
        with self.assertRaises(ValueError): self.export()
        self.assertEqual((self.out/"legacy.md").read_text(encoding="utf-8"),"legacy")
    def test_edited_file_not_overwritten(self):
        self.note("a","一","<p>甲</p>")
        self.export()
        p=self.out/self.record("note:a")["path"]
        p.write_text("manual edits", encoding="utf-8")
        with self.assertRaises(ValueError): self.export()
        self.assertEqual(p.read_text(encoding="utf-8"),"manual edits")
    def test_invalid_database_and_empty_source_preserve(self):
        self.note("a","一","<p>甲</p>")
        self.export()
        before=self.snapshot()
        self.sql("DELETE FROM Note;")
        with self.assertRaises(ValueError): self.export()
        self.assertEqual(before,self.snapshot())
        self.sql("DROP TABLE Note;")
        with self.assertRaises(sqlite3.Error): self.export()
        self.assertEqual(before,self.snapshot())
    def test_dry_run_and_original_hash(self):
        self.note("a","一","<p>甲</p>")
        before=hashlib.sha256(self.db.read_bytes()).hexdigest()
        self.assertEqual(self.export(dry_run=True)["added"],1)
        self.assertFalse(self.out.exists())
        self.export()
        self.assertEqual(before,hashlib.sha256(self.db.read_bytes()).hexdigest())
    def test_failure_rolls_back(self):
        self.note("a","一","<p>甲</p>")
        self.note("b","二","<p>乙</p>")
        self.export()
        before=self.snapshot()
        self.sql("UPDATE Note SET contentNote='修改';")
        actual=app.os.replace
        hits=[0]
        def simulate(src,dst):
            if Path(src).name=="new-1" and hits[0]==0:
                hits[0]+=1
                raise OSError("simulated failure")
            return actual(src,dst)
        with patch.object(app.os,"replace",side_effect=simulate):
            with self.assertRaises(OSError): self.export()
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.export()["updated"],2)
    def test_windows_names_and_external_path(self):
        self.note("a","CON","<p>甲</p>")
        self.note("b","<unsafe>","<p>乙</p>")
        self.note("c","A/B","<p>丙</p>")
        self.export()
        for ident in "abc":
            p=self.out/self.record("note:"+ident)["path"]
            self.assertTrue(p.is_file())
            self.assertTrue(p.resolve().is_relative_to(self.out.resolve()))
        self.assertTrue((self.out/self.record("note:a")["path"]).name.startswith("_CON"))
        with self.assertRaises(ValueError): app.safe_path(self.out,"../outside")
    def test_formats_and_timestamp(self):
        self.note("a","格式","<h2>标题</h2><p><b>粗体</b> <i>斜体</i> <a href='https://example.com'>链接</a></p><ul><li>条目</li></ul><table><tr><th>列</th></tr><tr><td>值</td></tr></table>")
        self.export()
        text=self.content("note:a")
        for segment in ("## 标题","**粗体**","*斜体*","[链接](https://example.com)","- 条目","| 列","| 值"):
            self.assertIn(segment,text)
        p=self.out/self.record("note:a")["path"]
        self.assertEqual(p.stat().st_mtime,1600000001)
    def test_lock_blocks_concurrent_execution(self):
        self.note("a","一","<p>甲</p>")
        lock=self.out.parent/(".out.vivo-export.lock")
        lock.write_text("123", encoding="utf-8")
        with self.assertRaises(ValueError): self.export()
        self.assertFalse(self.out.exists())
        self.assertEqual(lock.read_text(encoding="utf-8"),"123")

    def test_case_only_rename_does_not_conflict(self):
        self.note("a","Demo","<p>甲</p>")
        self.export()
        old=self.record("note:a")["path"]
        self.sql("UPDATE Note SET title='DEMO' WHERE guid='a';")
        self.export()
        self.assertEqual(old,self.record("note:a")["path"])
        self.assertEqual(len(list(self.out.rglob("*.md"))),1)

    def test_corrupt_manifest_does_not_write(self):
        self.note("a","一","<p>甲</p>")
        self.export()
        corrupt=self.manifest()
        corrupt["files"]["note:a"]["path"]="../outside.md"
        (self.out/app.MANIFEST).write_text(json.dumps(corrupt), encoding="utf-8")
        before=self.snapshot()
        with self.assertRaises(ValueError): self.export()
        self.assertEqual(before,self.snapshot())
        self.assertFalse((self.root/"outside.md").exists())

    def test_cli(self):
        self.note("a","一","<p>甲</p>")
        r=subprocess.run([sys.executable,str(Path(app.__file__)), "--data",str(self.data),
                          "--database",str(self.database),"--output",str(self.out)],
                         capture_output=True,text=True,encoding="utf-8")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn("导出完成",r.stdout)
        self.assertEqual(self.content("note:a").strip(),"甲")


if __name__=="__main__":
    unittest.main()
