# vivo 原子笔记 → Obsidian

将 vivo 办公套件同步到电脑的原子笔记转换为 Markdown 和图片附件，可以直接作为 Obsidian Vault 打开，也便于长期备份、迁移和检索。

原子笔记中的数据长期积累后，逐条复制到其他工具的成本很高。这个项目最初用于一次性导出，后来在实际使用中增加了增量更新的需求：只更新发生变化的笔记，保留未改变的文件，同时避免重名覆盖和图片错链。

## 功能

- 转换笔记中的标题、段落、加粗、斜体、列表、基本表格和链接。
- 按源端分类导出，未分类笔记单独存放；附件通过 ID 对应，同名图片不会互相覆盖。
- 首次完整导出，此后仅增量写入新增、修改或改名的笔记；没有变化的文件内容和修改时间保持不变。
- 保存源端创建和编辑时间（清单中保留原始毫秒时间戳，文件修改时间按编辑时间设置；Windows 另设创建时间）。
- 只读打开 SQLite 数据库，所有处理在指定的输出目录内完成，不写回 vivo 笔记。
- 输出新增、更新、改名、未变、缺失附件及来源缺失记录的统计；预检时不生成文件。

## 使用

### Python 运行（V2）

Windows 10/11，Python 3.9 及以上，无需安装第三方库。下载本仓库源码后，在目录中运行：

```bash
python vivo_to_obsidian.py
```

按提示输入 data 与 database 文件夹的路径，结果默认在桌面的「obsidian转换结果」。

vivo 办公套件完成同步后，一般可以在资源管理器地址栏输入 `%AppData%\pcsuite` 找到这两个目录：

```text
pcsuite/
├── data/Note/Resource/
└── database/NoteSync.db
```

如果已有旧版导出目录，V2 不会覆盖它。指定一个新目录即可：

```powershell
python vivo_to_obsidian.py --data "$env:APPDATA\pcsuite\data" --database "$env:APPDATA\pcsuite\database" --output "$HOME\Desktop\原子笔记V2"
```

追加 `--dry-run` 可以先查看将发生的变化，不写入输出。

### Windows 可执行程序

[旧版 Releases](../../releases) 中的 exe 是 V1，仍可用于一次性导出，**不具备 V2 的增量与校验功能**。V2 可执行文件由同一份源码构建；构建方法见 [build_windows.cmd](build_windows.cmd)。新版本在 Windows 验证后再使用对应的构建产物，不将旧 exe 标为 V2。自行构建时先运行 `python -m pip install pyinstaller`，再执行 `build_windows.cmd`。

## 导出效果

使用完全虚构的两条示例笔记。它们具有相同标题、相同图片文件名，图片内容不同。V2 将它们保存为不同文件，并让每篇笔记指向各自的图片。

```text
原子笔记V2/
├── 学习/
│   ├── 实验记录.md
│   └── 实验记录~<ID>.md
├── attachments/
│   ├── image.png
│   └── image~<ID>.png
└── .vivo-export.json
```

其中 `.vivo-export.json` 记录来源 ID、文件路径、时间和哈希，用于增量更新与保护已有文件。请不要删除或手动编辑它。

运行示例（不访问真实笔记）：

```bash
python examples/make_demo.py demo-backup
python vivo_to_obsidian.py --data demo-backup/data --database demo-backup/database --output demo-vault
python vivo_to_obsidian.py --data demo-backup/data --database demo-backup/database --output demo-vault
```

第一次输出新增 2 篇；第二次未修改数据库时输出未变 2 篇。可以直接打开 demo-vault 查看 Markdown 和两张不同图片。

## 增量与数据保护

| 情况 | 处理方式 |
| --- | --- |
| 同名笔记、文件夹或附件 | 按来源 ID 区分，必要时追加稳定后缀 |
| 笔记标题、分类改变 | 更新路径，旧导出文件存入隐藏的 `.vivo-retired/` |
| 源端笔记消失 | 保留历史导出，提示检查电脑端同步状态，不擅自删除 |
| 输出已被手动修改 | 停止更新，防止覆盖编辑 |
| 图片缺失或来源不唯一 | 标记缺失，不随意选择同名文件 |
| 数据库读取或暂存失败 | 保留既有输出；一般写入失败时回滚 |
| 源数据未变化 | 不重写原文件 |

这个工具只做本地单向导出，不能保证手机上未同步到电脑的内容已包含在备份中。它也不能完整还原原子笔记的所有专有样式、复杂富文本或音视频功能。电源中断、磁盘故障等情况仍可能需要手动恢复；请保留原备份，勿把导出当作唯一副本。

可将结果目录当作 Obsidian Vault，若需要自行用 Git 管理版本，建议使用自己的私有仓库。程序不内置联网、自动上传或账号凭据，不会将任何笔记发送给第三方。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试时使用临时创建的 SQLite 数据库与合成附件，覆盖同名覆盖、图片映射、增量更新、标题改名、缺失数据、人工编辑保护、失败回滚、预检及命令行等场景，无需真实笔记。

## License

MIT
