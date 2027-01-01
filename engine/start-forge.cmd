@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "MP_RC=1"
for /f "tokens=2 delims=:" %%C in ('chcp') do set "MP_CP=%%C"
chcp 65001 >nul
set "MP_HOME=%~dp0."
where.exe node.exe >nul 2>&1
if errorlevel 1 goto nonode
if /i "%~1"=="--check" goto check
if "%~1"=="" goto start
if /i "%~1"=="--start" goto start
if /i "%~1"=="--import" goto import
node.exe "%MP_HOME%\forge-connector.js" --import "%MP_HOME%" "%~f1"
goto done
:import
node.exe "%MP_HOME%\forge-connector.js" --import "%MP_HOME%" "%~f2"
goto done
:check
node.exe "%MP_HOME%\forge-connector.js" --check "%MP_HOME%"
goto done
:start
node.exe "%MP_HOME%\forge-connector.js" --start "%MP_HOME%"
goto done
:nonode
echo [ERROR] Node.js 22+ is required. https://nodejs.org/
goto finish
:done
set "MP_RC=%ERRORLEVEL%"
:finish
if /i not "%~1"=="--check" if /i not "%~1"=="--import" if /i not "%~1"=="--start" pause
if defined MP_CP chcp %MP_CP% >nul
endlocal & exit /b %MP_RC%
