@echo off
setlocal
cd /d "%~dp0"
if not exist .pack\Scripts\python.exe (
  python -m venv --copies .pack || exit /b 1
)
.pack\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.22.3 || exit /b 1
.pack\Scripts\python.exe app_version.py || exit /b 1
.pack\Scripts\python.exe -m PyInstaller --clean --noconfirm --onefile --windowed --noupx ^
  --version-file build\windows-version.txt ^
  --icon web\SquadCaptions.ico ^
  --name SquadCaptions --collect-all sherpa_onnx ^
  --add-data "web:web" --add-data "models\*.onnx:models" ^
  --add-data "models\asr\*.onnx:models\asr" --add-data "models\asr\tokens.txt:models\asr" app.py
