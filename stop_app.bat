@echo off
echo =======================================================
echo                  Stopping Clearance Check
echo =======================================================

echo Stopping Clearance Check / Streamlit processes...
powershell -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*streamlit run*' -or $_.Name -eq 'streamlit.exe' -or $_.Name -eq 'ClearanceCheck.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1

echo Application stopped successfully.
