# Deployment architecture — planned

```mermaid
flowchart TB
  Mac[Apple Silicon macOS development] --> Local[Local Docker Compose]
  Repo[Private GitHub + Actions] --> Image[Reviewed container images]
  Image --> Proxy
  Tail[Tailscale] --> Proxy
  subgraph Host[Ubuntu 24.04 verification host: TX1320 M3, Xeon E3-1270 v6, 32 GB]
    Proxy[Reverse proxy / TLS] --> UI[Frontend :3020]
    Proxy --> API[API :3021]
    API --> PG[(PostgreSQL)]
    API --> Redis[(Redis)]
    API --> MinIO[(MinIO)]
    API --> Worker[CPU OCR worker]
    API --> Bao[OpenBao]
    Prom[Prometheus] --> Graf[Grafana :3022]
  end
```

This is a target topology, not a deployed system. Phase 0 Compose runs only API and frontend on localhost. Before remote deployment: verify port availability, Tailscale access, firewall, TLS, backups and restore, storage capacity, OpenBao unseal/backup, RAM under OCR load, CPU latency, and monitoring. GPU OCR on GTX 1650 is optional and requires separate driver/runtime/accuracy verification. No remote server access occurs in Phase 0. Production exposure and scaling strategy require client approval and workload measurements.
