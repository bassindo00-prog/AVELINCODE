# AVELIN CODE

Universal AI Coding Agent — Windows Desktop Application (PySide6 + Monaco Editor + Windows ConPTY + Multi-Provider + Multi-Agent).

## Menjalankan Aplikasi

1. Pastikan virtual environment `.venv` sudah terpasang (sudah dikonfigurasi di folder ini):
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
   Atau klik dua kali `Launch_AvelinCode.bat`.

2. Untuk membangun executable Windows (`.exe`):
   ```powershell
   .\build_exe.ps1
   ```
   Hasil build berada di `dist\AvelinCode\AvelinCode.exe`.

## Fitur Utama

- **Universal AI Model Providers** (`avelin/providers/`): OpenAI, Anthropic Claude, Google Gemini, OpenRouter, DeepSeek, Groq, Mistral, xAI Grok, Together AI, Fireworks AI, Ollama, LM Studio, Custom OpenAI-compatible, dan Custom HTTP endpoint. Mendukung multi-API key (disimpan aman di Windows Credential Manager / DPAPI), model listing, test connection, fallback chain, retry, streaming, dan estimasi biaya/token.
- **Agent Engine & Multi-Agent** (`avelin/agent/`): Loop `ANALYZE -> PLAN -> TOOL CALL -> EXECUTE -> OBSERVE -> FIX -> VERIFY -> RESPOND` dengan mode Single-Agent maupun Multi-Agent (`Manager`, `Coder`, `Debugger`, `Reviewer`) dan per-path file locking.
- **Local Windows Terminal** (`avelin/terminal/`): Windows ConPTY (`pywinpty`) + `xterm.js` untuk PowerShell, CMD, PowerShell Core (`pwsh`), dan Git Bash, multi-tab, pemilihan working directory, dan manajemen proses.
- **File System & Monaco Editor** (`avelin/files/`, `avelin/ui/editor_panel.py`): Akses seluruh drive Windows (dengan sistem izin & proteksi path sistem), search & grep, Monaco Editor + Diff Viewer.
- **Git Integration** (`avelin/git/`): Init, clone, status, stage/unstage, commit, push/pull/fetch, branch management, merge, conflict detection, diff viewer, dan commit history.
- **Security & Permissions** (`avelin/core/permissions.py`): Kontrol tingkat READ / WRITE / EXECUTE, konfirmasi penghapusan, path sistem terproteksi, dan perintah berisiko, serta execution log di SQLite.
