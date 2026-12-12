@echo off
setlocal DisableDelayedExpansion
if not defined LOCALAPPDATA exit /b 1
set "ELECTRON_RUN_AS_NODE=1"
set "DSH_HOME=%LOCALAPPDATA%\QuantumHarnessNext\installed-harness"
set "DSH_AGENTS_HOME=%DSH_HOME%\agents"
"%~dp0..\..\..\..\Quantum Harness.exe" --expose-internals "%~dp0..\..\..\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js" %*
exit /b %errorlevel%
