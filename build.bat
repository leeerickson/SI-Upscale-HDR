@echo off
:: Builds dist\SI Upscale HDR.exe  (needs: pip install pyside6 pyinstaller pillow)
cd /d "%~dp0"
python make_icon.py || goto :err
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "SI Upscale HDR" --icon icon.ico ^
  --add-data "luts;luts" --add-data "icons;icons" --add-data "fonts;fonts" ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick --exclude-module PySide6.Qt3DCore ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts --exclude-module PySide6.QtPdf ^
  --exclude-module PySide6.QtNetwork --exclude-module PySide6.QtOpenGL --exclude-module tkinter ^
  --exclude-module numpy ^
  app.py || goto :err
echo.
echo Built: "%~dp0dist\SI Upscale HDR.exe"
exit /b 0
:err
echo BUILD FAILED
exit /b 1
