# Time Service

Internal clock service for the Eidos agent architecture. Provides accurate time without subprocess calls, syncs with NTP on startup and periodically, and updates the StateVector every minute.

## Features

- **NTP Synchronization**: Syncs with multiple NTP servers (pool.ntp.org, time.google.com, time.cloudflare.com) with exponential moving average smoothing
- **Internal Clock**: Maintains time without subprocess calls - fast and reliable
- **StateVector Integration**: Updates `/home/erika/.hermes/state/system_state.json` with current time every minute
- **Persistence**: Saves time state to `/home/erika/.hermes/state/time_state.json` for recovery across restarts
- **Systemd Integration**: Runs as a user service with hourly timer for additional syncs

## Architecture

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   NTP Servers   │────▶│   Time Service   │────▶│   StateVector   │
│  (pool.ntp.org) │     │  (NTP + offset)  │     │ (system_state)  │
└─────────────────┘     └──────────────────┘     └─────────────────┘
                              │
                              ▼
                       ┌──────────────────┐
                       │  Time State      │
                       │  (time_state)    │
                       └──────────────────┘
```

## Installation

```bash
cd /home/erika/projects/eidos/services/time-service
uv sync
```

## Usage

### As a daemon (systemd)
```bash
systemctl --user enable --now time-service.service
systemctl --user enable --now time-service.timer
```

### CLI commands
```bash
# Run daemon (foreground)
python -m time_service --daemon

# Sync once and exit
python -m time_service --once

# Force NTP sync
python -m time_service --sync

# Show status
python -m time_service --status
```

### As a library
```python
from time_service import TimeService, TimeConfig

config = TimeConfig()
service = TimeService(config)

# Get current time (with NTP offset applied)
now = service.now()
print(service.now_iso())
print(service.get_formatted_time())

# Check sync status
print(f"Synced: {service.is_synced}")
print(f"NTP offset: {service.ntp_offset_ms:.1f}ms")
```

## Configuration

Edit `config.yaml` or use environment variables (`.env`):

```yaml
ntp:
  servers:
    - "pool.ntp.org"
    - "time.google.com"
    - "time.cloudflare.com"
  sync_interval_hours: 24

update:
  interval_seconds: 60

timezone: "EET"
```

## State Files

- **Time State**: `/home/erika/.hermes/state/time_state.json` - Persistent time state with NTP offset
- **System State**: `/home/erika/.hermes/state/system_state.json` - Shared StateVector updated every minute

## Systemd Service Files

Located in `systemd/`:
- `time-service.service` - Main service unit
- `time-service.timer` - Hourly sync timer with 5min random delay

## Testing

```bash
uv run pytest tests/
```