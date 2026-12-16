@echo off
cd /d "%~dp0"
python -m app.pack
if errorlevel 1 (
  echo 打包失败。
  pause
  exit /b 1
)
echo.
echo 打包完成。压缩包在 dist 文件夹里。
pause
