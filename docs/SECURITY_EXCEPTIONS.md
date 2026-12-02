# Security Exceptions (`# nosec` Registry)

Every `# nosec` annotation in `app/` and `modules/` is listed below with its Bandit rule, justification, and review status.

| File | Line | Rule | Call | Reason / Control | Reviewer |
|---|---|---|---|---|---|
| `app/app.py` | 20 | `B404` | `import subprocess` | Required only for Windows clipboard copy via System32 `clip.exe` (`shell=False`, stdin bytes only). | pending owner |
| `app/app.py` | 689 | `B606` | `os.startfile(str(resolved))` | Path is resolved and validated to be inside `get_reports_dir()`, `get_logs_dir()`, or `PROJECT_ROOT` before calling `os.startfile`. | pending owner |
| `app/app.py` | 1573 | `B603` | `subprocess.run([_clip], input=matched_name.encode("utf-16le"), check=True)` | Executable is fixed `%SystemRoot%\System32\clip.exe`, `shell=False`, matched name passed only via stdin. | pending owner |
| `app/app.py` | 1581 | `B603` | `subprocess.run([_clip], input=str(rec_id).encode("utf-16le"), check=True)` | Executable is fixed `%SystemRoot%\System32\clip.exe`, `shell=False`, record ID passed only via stdin. | pending owner |
| `app/app.py` | 1881 | `B603` | `subprocess.run([_clip], input=str(item["primary_name"]).encode("utf-16le"), check=True)` | Executable is fixed `%SystemRoot%\System32\clip.exe`, `shell=False`, primary name passed only via stdin. | pending owner |
| `app/desktop_launcher.py` | 369 | `B404` | `import subprocess` | Required only for shutdown watchdog self-termination fallback on Windows (`shell=False`). | pending owner |
| `app/desktop_launcher.py` | 371 | `B603` | `subprocess.run([_taskkill, "/F", "/T", "/PID", str(os.getpid())], shell=False, ...)` | Executable is fixed `%SystemRoot%\System32\taskkill.exe`, `shell=False`, arguments are fixed flags plus current `os.getpid()`. | pending owner |
