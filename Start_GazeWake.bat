@echo off
rem ----------------------------------------------------------------------------------------------------
rem  GazeWake - DOUBLE-CLICK this file to start the viewer for recorded walks. A window opens and stays
rem  open while GazeWake runs (close it to stop); the viewer appears in your web browser.
rem  The first time, GazeWake asks for the folder with your eye-tracker recordings and remembers it.
rem  You can also drag a folder with recordings, or one recording (a zip file), onto this file.
rem  Options (for example in a shortcut):  --choose-folder  --data-root "FOLDER"  --zip "FILE"  --no-browser
rem  Python 3.11 or newer is needed. It is taken from, in this order: the variable GAZEWAKE_PYTHON | the
rem  py launcher | python on the PATH. The window stays open at the end (GAZEWAKE_NO_PAUSE=1 switches that off).
rem  Keep this file plain ASCII with Windows line ends: it is read by cmd.exe.
rem ----------------------------------------------------------------------------------------------------
setlocal
rem  Never run a py.exe or python.exe that happens to lie in the current folder (for example a downloaded data folder): look in the PATH only.
rem  This comes before the first program is looked up by name (chcp is one).
set "NoDefaultCurrentDirectoryInExePath=1"
title GazeWake
set "ROOT=%~dp0"
set "OLDCP="
for /f "tokens=2 delims=:" %%a in ('chcp') do set "OLDCP=%%a"
if defined OLDCP set "OLDCP=%OLDCP: =%"
if defined OLDCP set "OLDCP=%OLDCP:.=%"
chcp 65001 >nul
set "PYEXE="
set "PYARG="
set "OLDPY="
set "RC=0"

rem --- a program folder deep inside other folders: Windows cannot open files whose path is longer than 259 characters
if not "%ROOT:~200,1%"=="" goto :toolong

if defined GAZEWAKE_PYTHON goto :given
rem  (paths are handed over in variables, not as arguments: a call would read a percent sign in a folder name a second time)
set "CAND=py"
set "CARG=-3"
call :try
if defined PYEXE goto :run
set "CAND=python"
set "CARG="
call :try
if defined PYEXE goto :run
goto :nopython

:given
if not exist "%GAZEWAKE_PYTHON%" goto :givenmissing
set "CAND=%GAZEWAKE_PYTHON%"
set "CARG="
call :try
if defined PYEXE goto :run
goto :nopython

:run
"%PYEXE%" %PYARG% -E -B -X utf8 "%ROOT%run_gazewake.py" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" if not "%RC%"=="1" if not "%RC%"=="2" call :crashed
goto :end

:try
rem  CAND = python program, CARG = extra option (for the py launcher). Sets PYEXE/PYARG if this Python is 3.11 or newer.
rem  Exit code 3 of the little test means "works, but is older"; any other failure means "not a usable Python".
if /i not "%CAND%"=="py" if /i not "%CAND%"=="python" if not exist "%CAND%" exit /b 1
"%CAND%" %CARG% -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 3)" >nul 2>nul
if errorlevel 4 exit /b 1
if errorlevel 3 goto :tryold
if errorlevel 1 exit /b 1
set "PYEXE=%CAND%"
set "PYARG=%CARG%"
exit /b 0
:tryold
set "OLDPY=1"
exit /b 1

:toolong
echo.
echo  STOP: the folder of this program is too deep inside other folders.
echo  Windows cannot open files whose path is longer than 259 characters.
echo  Move the whole GazeWake folder closer to the drive root, for example to C:\GazeWake,
echo  and double-click again.
set "RC=1"
goto :end

:givenmissing
echo.
echo  STOP: the Python program named in the variable GAZEWAKE_PYTHON does not exist.
set "RC=1"
goto :end

:nopython
echo.
if defined OLDPY goto :oldpython
echo  GazeWake needs Python, and no Python was found on this PC.
echo  Install it from python.org (Downloads, Windows). In the installer tick "Add python.exe to PATH".
echo  Then double-click Start_GazeWake.bat again.
set "RC=1"
goto :end

:oldpython
echo  GazeWake needs Python 3.11 or newer, but the Python on this PC is older.
echo  Install the newest Python from python.org (Downloads, Windows). In the installer tick "Add python.exe to PATH".
echo  Then double-click Start_GazeWake.bat again.
set "RC=1"
goto :end

:crashed
echo.
echo  GazeWake stopped unexpectedly (exit code %RC%).
echo  Please tell the person who maintains the project what you did just before, and what this window shows.
exit /b 0

:end
echo.
if defined OLDCP chcp %OLDCP% >nul
if not defined GAZEWAKE_NO_PAUSE pause
exit /b %RC%
