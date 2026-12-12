# Eidos Services Documentation

## Overview

This directory contains documentation for creating, deploying, and maintaining Eidos services.

All Eidos services run as **user services** (`systemctl --user`) and follow the patterns documented here.

---

## 📚 Index

| Document                                               | Description                                                                                        |
|--------------------------------------------------------|----------------------------------------------------------------------------------------------------|
| [service_creation_guide.md](service_creation_guide.md) | Complete guide for creating new services — templates, rules, deployment checklist, common pitfalls |
| [service_catalog.md](service_catalog.md)               | Complete catalog of all Eidos services with descriptions, types, ports, and status                 |
| *[future: service_deployment.md]*                      | Deployment procedures, rollback, monitoring                                                        |
| *[future: service_debugging.md]*                       | Debugging common issues, log analysis, recovery                                                    |
| *[future: service_migration.md]*                       | Migrating system services to user services (like time-service)                                     |

---

## 🔗 Quick Links

- **Service template:** See [service_creation_guide.md#-service-template-copy-this](service_creation_guide.md#-service-template-copy-this)
- **Deployment checklist:** See [service_creation_guide.md#-deployment-checklist](service_creation_guide.md#-deployment-checklist)
- **Common pitfalls:** See [service_creation_guide.md#-common-pitfalls-summary](service_creation_guide.md#-common-pitfalls-summary)
- **Working examples:** See [service_creation_guide.md#-reference-working-services](service_creation_guide.md#-reference-working-services)
- **Service catalog:** See [service_catalog.md](service_catalog.md)

---

## 📁 Service Directory Structure

```
services/
├── <service-name>/
│   ├── systemd/              # Optional: service files for symlinking
│   │   ├── <service>.service
│   │   └── <service>.timer
│   ├── src/                  # Python package
│   ├── pyproject.toml        # Or requirements.txt
│   └── README.md
```

---

*Maintained by the Eidos team. Update when patterns change.*