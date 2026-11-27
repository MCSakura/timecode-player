@echo off
whoami /groups > "%USERPROFILE%\Desktop\_iltest.txt" 2>&1
echo. >> "%USERPROFILE%\Desktop\_iltest.txt"
echo probe-done >> "%USERPROFILE%\Desktop\_iltest.txt"
