@echo off
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
  echo 没有找到 Python。请先安装 Python 3。安装方法以后另写教程。
  pause
  exit /b 1
)
python -c "import fastapi, uvicorn, jinja2, multipart, PIL" >nul 2>&1
if errorlevel 1 (
  echo 第一次运行，正在安装组件，可能要等一会儿...
  python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo 组件安装失败。
    pause
    exit /b 1
  )
)
python -m app
