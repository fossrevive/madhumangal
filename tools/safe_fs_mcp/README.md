# `tools/safe_fs_mcp/` — Custom Guardrailed Filesystem MCP & OS Sandbox

Pure-Python 3 stdlib MCP (`stdio` JSON-RPC 2.0) filesystem server and dry-run-by-default Windows NTFS sandbox script designed to protect personal folders and signing secrets even when agents run with `--dangerously-skip-permissions`.

## Threat Model: Why OS ACLs + Shell-Less MCP Are Both Required

1. **MCP Tool Boundary Alone Isn't Enough If Shell Is Unrestricted:** An agent with `--dangerously-skip-permissions` and shell execution could run `Remove-Item` or `del` outside the MCP server. Pair `safe-fs-mcp` with a low-privilege Windows account (`agy_runner`) whose NTFS `Deny` ACLs physically block `Desktop`, `Downloads`, `.madhu_keystores`, `.ssh`, `AppData`, and `Madhumangal_Agent_Bridge` at the OS kernel level.
2. **OS ACLs Alone Aren't Enough Inside Allowed Folders:** Inside an allowed workspace (e.g., personal notes or a Desktop drop folder), an unrestricted `edit`/`rm` tool could still overwrite or delete existing files. `safe-fs-mcp` removes **all** delete/unlink/overwrite tools from the agent tool surface:
   - `safe_write_new`: atomic `O_CREAT | O_EXCL` (fails `EEXIST` if file exists — **never edits/overwrites**).
   - `safe_archive`: moves to `<same_dir>/_old/<YYYYMMDD_HHMMSS>_<name>` (**never deletes**).
   - **Zero delete / unlink / rmtree tool exists** in `ops.py` or `tools/list`.

## Guard Modes (`guard_policy.json` & `/guard`)

| Mode | Enabled Tools | Intended Scope |
|---|---|---|
| `ro` | `safe_list`, `safe_read`, `safe_stat`, `safe_policy_status` | Read-only audits & Q&A |
| `safe_write` | Read tools + `safe_write_new` + `safe_archive` | **Default** for Desktop / Personal (`allowed_roots`) |
| `code_repo` | Read tools + `safe_write_new` + `safe_archive` | Strictly allowlisted Git repos (`code_repo_roots` w/ `.git` only) |

### Immutable Denylist (Cannot Be Overridden)
`.madhu_keystores`, `notify.env`, `*.p12`, `*.key`, `*.pem`, `*.jks`, `*.keystore`, `.ssh`, `Windows`, `System32`, `SysWOW64`, `AppData`, plus `realpath` symlink-escape checks and append-only audit logs (`.shared/safe_fs_mcp_audit.jsonl`).

## AGY CLI MCP Registration Snippet

Add to `~/.gemini/antigravity-cli/settings.json`:

```json
{
  "mcpServers": {
    "safe-fs": {
      "command": "C:\\Users\\saura\\Documents\\Projects\\transcribe\\.venv\\Scripts\\python.exe",
      "args": [
        "-m", "tools.safe_fs_mcp.server",
        "--override-policy", "C:\\Users\\saura\\Documents\\Projects\\transcribe\\.shared\\safe_fs_guard_policy.json"
      ]
    }
  }
}
```

## Telegram `/guard` Controls

Handled dynamically by `tools/tg_agy_relay/manager.py` and `tools/ag_drive_bridge.py`:
- `/guard status` — Show current mode, profile, and allowlisted roots
- `/guard ro` — Switch to read-only mode
- `/guard safe_write` — Switch to Desktop/Personal create-only + `_old/` archive mode
- `/guard code_repo` — Restrict file ops strictly to allowlisted Git repos

Because `server.py` reloads persistent policy on every `tools/list` and `tools/call`, `/guard` changes take effect immediately without restarting the MCP server.

## Windows OS Hardening (`setup_windows_sandbox.ps1`)

Dry-run by default (makes zero OS changes unless `-Apply` is passed):

```powershell
# Preview exact user & NTFS ACL commands (safe, zero mutations):
powershell -ExecutionPolicy Bypass -File tools\safe_fs_mcp\setup_windows_sandbox.ps1

# Apply from an elevated Administrator PowerShell only after reviewing dry-run output:
powershell -ExecutionPolicy Bypass -File tools\safe_fs_mcp\setup_windows_sandbox.ps1 -Apply
```

> [!NOTE]
> **NTFS Inheritance Nuance:** Because Windows NTFS `Deny` overrides inherited `Allow`, `setup_windows_sandbox.ps1` never puts a blanket `Deny` on `Documents` if workspaces live inside `Documents\Projects\...`. It denies non-project sibling folders under `Documents` explicitly (or recommends keeping code workspaces under `C:\Projects\`).
