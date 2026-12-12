# Eidos Service Creation Guide

**Purpose:** Standardize service creation to avoid mistakes like `time-service` (system service with `ProtectHome=tmpfs` blocking python access).

---

## ⚡ Golden Rule

**All Eidos services are user services** (`systemctl --user`), installed in `~/.config/systemd/user/`.

**Never** create services in `/etc/systemd/system/`.

---

## 📁 Service File Location

Two patterns exist:

| Pattern                                 | When to Use                                              | Example                                                           |
|-----------------------------------------|----------------------------------------------------------|-------------------------------------------------------------------|
| **Direct in `~/.config/systemd/user/`** | Simple services, one-off                                 | `curiosity-daemon.service`, `identity-monitor.service`            |
| **Symlink from project**                | Services with dedicated `systemd/` folder in service dir | `identity.service` → `services/identity/systemd/identity.service` |

**Recommendation:** Use **direct files** for new services. Symlinks add complexity.

---

## 📋 Service Template (Copy This)

```ini
[Unit]
Description=Eidos <Service Name> — <One-line purpose>
Documentation=https://github.com/eidos/eidos
After=network.target [dependency.service]
Wants=[dependency.service]

[Service]
Type=simple
WorkingDirectory=%h/projects/eidos/services/<service-name>
ExecStart=%h/projects/eidos/.venv/bin/python -m <module> [args]
Environment=PYTHONPATH=%h/projects/eidos/services/<service-name>/src
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
SyslogIdentifier=<service-name>

# Resource limits (adjust as needed)
MemoryMax=512M
CPUQuota=50%

# Security hardening (DISABLED for user service compatibility)
# NoNewPrivileges=yes
# PrivateTmp=yes
# PrivateDevices=yes
# ProtectSystem=strict
# ProtectHome=read-only
# ProtectKernelTunables=yes
# ProtectKernelModules=yes
# ProtectControlGroups=yes
# RestrictRealtime=yes
# RestrictSUIDSGID=yes
# LockPersonality=yes
# MemoryDenyWriteExecute=yes
# SystemCallFilter=@system-service
# SystemCallErrorNumber=EPERM
# ProtectProc=invisible
# ProcSubset=pid

[Install]
WantedBy=default.target
```

---

## ⚠️ Critical Rules (What Broke time-service)

### 1. Use `%h` not `/home/erika`
- ✅ `WorkingDirectory=%h/projects/eidos/services/...`
- ✅ `ExecStart=%h/projects/eidos/.venv/bin/python ...`
- ❌ `WorkingDirectory=/home/erika/projects/...`
- ❌ `ExecStart=/home/erika/.hermes/installs/.../venv/bin/python ...`

### 2. Use project `.venv` python, NOT `.hermes/installs/...`
- ✅ `%h/projects/eidos/.venv/bin/python`
- ❌ `/home/erika/.hermes/installs/.../venv/bin/python`

### 3. NEVER use `ProtectHome=tmpfs`
- **Why it breaks:** Mounts tmpfs over entire `$HOME`, making `.hermes` python binaries inaccessible
- ✅ `ProtectHome=read-only` (if hardening enabled)
- ✅ **Default: comment out ALL hardening** (see template)

### 4. User service = `WantedBy=default.target`
- ❌ `WantedBy=multi-user.target` (system target)
- ✅ `WantedBy=default.target` (user target)

### 5. No `User=` / `Group=` in user services
- System services need `User=erika`
- User services run as the user automatically

---

## 🔧 Timer Template (If Needed)

```ini
[Unit]
Description=<Service Name> Timer — <purpose>
Documentation=https://github.com/eidos/eidos

[Timer]
OnCalendar=hourly          # or daily, weekly, *-*-* 03:00:00
AccuracySec=1m
RandomizedDelaySec=5m      # prevents thundering herd
Persistent=true            # run immediately if missed

[Install]
WantedBy=timers.target
```

---

## ✅ Deployment Checklist

After creating service file:

```bash
# 1. Place in user directory
cp <service>.service ~/.config/systemd/user/
# (or create symlink if using project systemd/ folder)

# 2. If timer needed
cp <service>.timer ~/.config/systemd/user/

# 3. Reload user daemon
systemctl --user daemon-reload

# 4. Enable and start
systemctl --user enable --now <service>.service
systemctl --user enable --now <service>.timer  # if timer

# 5. Verify
systemctl --user status <service>.service
journalctl --user -u <service> -f
```

---

## 📦 Adding to Repo (Optional)

If service should persist across machines:

1. Create `services/<name>/systemd/` directory
2. Place `.service` and `.timer` files there
3. Symlink from `~/.config/systemd/user/`:
   ```bash
   ln -sf ~/projects/eidos/services/<name>/systemd/<name>.service ~/.config/systemd/user/
   ln -sf ~/projects/eidos/services/<name>/systemd/<name>.timer ~/.config/systemd/user/
   ```
4. Commit to git

---

## 🔍 Reference: Working Services

| Service                     | Location                                     | Type              |
|-----------------------------|----------------------------------------------|-------------------|
| `identity.service`          | `services/identity/systemd/` (symlink)       | MCP server        |
| `identity-monitor.service`  | `~/.config/systemd/user/` (direct)           | HTTP monitor      |
| `curiosity-daemon.service`  | `~/.config/systemd/user/` (direct)           | Daemon            |
| `future-letters.service`    | `services/future-letters/systemd/` (symlink) | MCP server        |
| `stackchan-gateway.service` | `~/.config/systemd/user/` (direct)           | MCP gateway       |
| `time-service.service`      | `~/.config/systemd/user/` (direct)           | **Fixed version** |

---

## 🚨 Common Pitfalls Summary

| Pitfall                      | Symptom                                       | Fix                                      |
|------------------------------|-----------------------------------------------|------------------------------------------|
| System service               | `systemctl status` shows it, `--user` doesn't | Move to `~/.config/systemd/user/`        |
| `ProtectHome=tmpfs`          | `226/NAMESPACE` error, python not found       | Remove or use `read-only`                |
| Absolute paths               | Works on one machine, fails on another        | Use `%h`                                 |
| `.hermes` python             | Breaks on Hermes update                       | Use `%h/projects/eidos/.venv/bin/python` |
| `multi-user.target`          | Service won't enable/start                    | Use `default.target`                     |
| `User=erika` in user service | Warning/error                                 | Remove line                              |

---

## 📝 Quick Command Reference

```bash
# Check status (user)
systemctl --user status <service>

# View logs (user)
journalctl --user -u <service> -f

# Restart (user)
systemctl --user restart <service>

# Stop/disable (user)
systemctl --user stop <service> && systemctl --user disable <service>

# Daemon reload (user)
systemctl --user daemon-reload

# List all user services
systemctl --user list-units --type=service --state=active

# List timers
systemctl --user list-timers
```

---

*Created after debugging time-service (Dec 2026). Keep updated as patterns evolve.*