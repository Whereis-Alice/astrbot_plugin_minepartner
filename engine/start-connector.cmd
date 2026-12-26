@echo off
setlocal
pushd "%~dp0" || exit /b 1
where.exe node >nul 2>&1 || goto neednode
where.exe npm.cmd >nul 2>&1 || goto neednode
node -e "process.exit(Number(process.versions.node.split('.')[0]) >= 22 ? 0 : 1)" || goto neednode
if not exist "node_modules\mineflayer\package.json" call npm.cmd run setup || goto fail
if not exist "connector.json" node pair.js || goto fail
node connector.js
if errorlevel 1 goto fail
popd
exit /b 0
:neednode
echo Please install Node.js 22 or later with npm and reopen this file.
:fail
echo MinePartner stopped. See README.md for connection instructions.
popd
pause
exit /b 1
