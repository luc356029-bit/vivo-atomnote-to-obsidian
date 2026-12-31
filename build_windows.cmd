@echo off
setlocal
cd /d "%~dp0"
python -m unittest discover -s tests -v || exit /b 1
python -m PyInstaller --noconfirm --clean --onefile --name vivo-atomnote-to-obsidian-v2 vivo_to_obsidian.py || exit /b 1
dist\vivo-atomnote-to-obsidian-v2.exe --version || exit /b 1
echo Built dist\vivo-atomnote-to-obsidian-v2.exe
