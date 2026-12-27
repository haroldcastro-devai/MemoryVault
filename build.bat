@echo off
setlocal
cd /d "%~dp0"
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm --clean --onefile --windowed --name MemoryVault --distpath dist --workpath build main.py
echo.
echo EXE: "%cd%\dist\MemoryVault.exe"
echo El vault cifrado se crea en "%LOCALAPPDATA%\MemoryVault\vault.bin" al primer acceso.
echo Puedes cambiar la carpeta con la variable de entorno MEMORYVAULT_HOME.
endlocal
