"""生成完全虚构的本地测试备份，不需要 vivo 设备。"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import struct
import zlib


def png(rgb):
    def chunk(kind, data):
        return struct.pack(">I",len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind+data))
    header=struct.pack(">IIBBBBB",16,16,8,2,0,0,0)
    raw=b"".join(b"\0"+bytes(rgb)*16 for _ in range(16))
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b"")


def make_demo(root):
    root=Path(root)
    if root.exists():
        raise FileExistsError("示例目录必须尚不存在")
    db_dir=root/"database"
    db_dir.mkdir(parents=True)
    with closing(sqlite3.connect(db_dir/"NoteSync.db")) as c, c:
        c.executescript("""
            CREATE TABLE NoteBook(guid TEXT, nameNew TEXT);
            CREATE TABLE Resource(guid TEXT, noteGuid TEXT, name TEXT, mime TEXT);
            CREATE TABLE Note(guid TEXT, title TEXT, contentNote TEXT, noteBookGuid TEXT,
                              createTime INTEGER, updateTime INTEGER, type INTEGER);
            INSERT INTO NoteBook VALUES ('demo-folder','学习');
        """)
        for i,color in enumerate(((40,130,200),(220,120,60)),1):
            guid=f"demo-note-{i}"
            img=f"demo-image-{i}"
            html=f"<h2>第 {i} 条记录</h2><p><b>示例内容</b>，图片与另一条笔记同名。</p><vnote-image guid='{img}' filename='image.png'/>"
            c.execute("INSERT INTO Note VALUES (?,?,?,?,?,?,?)",
                      (guid,"实验记录",html,"demo-folder",1600000000000,1600000001000,0))
            c.execute("INSERT INTO Resource VALUES (?,?,?,?)",(img,guid,"image.png","image/png"))
            dest=root/"data"/"Note"/"Resource"/img/"hash"
            dest.mkdir(parents=True)
            (dest/"image.png").write_bytes(png(color))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    make_demo(parser.parse_args().directory)
