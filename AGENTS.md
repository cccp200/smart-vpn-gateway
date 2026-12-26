---
description: Project architecture, failover design, systemd refresh timer, and operational rules for smart-vpn-gateway.
---

# Smart VPN Gateway — Project Notes

## Architecture
- Single Docker Compose service `smart-gateway` (`ghcr.io/sagernet/sing-box:latest`, `network_mode: host`, `tun0`) routing Apple TV / LAN traffic transparently via NordVPN WireGuard (NordLynx).
- Three VPN countries:
  - `albanien`: YouTube domains (ad-free)
  - `danmark`: DR and TV 2 domains (`dr.dk`, `dr-massive.com`, `tv2.dk`, `tv2api.dk`, `tv2a.dk`, `tv2i.dk`, `tv2s.dk`, plus DR keywords)
  - `sverige`: SVT Play domains (`svt.se`, `svtplay.se`, `svtstatic.se`, `svtid.se`, plus `svt-live`/`svt-vod`)
- DNS queries for each country's domains go to `103.86.96.100:53` with `detour` set to the country's outbound tag (`albanien`, `danmark`, `sverige`). Tailscale (`100.64.0.0/10`) is excluded from `tun0`, and QUIC (`udp/443`) is rejected.

## Multi-Server Failover (`urltest`)
- Each country has 3 WireGuard endpoints (`<country>-1`, `<country>-2`, `<country>-3`), preferring distinct `/24` subnets.
- Outbounds `albanien`, `danmark`, and `sverige` are `sing-box` `urltest` groups (`url: https://www.gstatic.com/generate_204`, `interval: 3m`, `tolerance: 100`, `idle_timeout: 30m`, `interrupt_exist_connections: false`).

## Automatic Server Refresh (`systemd --user` Timer)
- `generate-nordvpn-configs.py --refresh --restart` (optional `--force-refresh`):
  - Reuses the existing WireGuard `private_key` from `config.json`.
  - Checks all configured endpoints against NordVPN's API (`status == "online"`).
  - Replaces offline servers, updates rotated `public_key`s, and keeps up to 3 diverse servers per country.
  - Preserves custom `dns`, `inbounds`, and `route` rules; keeps existing servers on transient API failures.
  - Validates changes with `docker exec -i smart-gateway sing-box check -c /dev/stdin` before writing `config.json` atomically (`chmod 0600`), and restarts `smart-gateway` only when `config.json` actually changed.
- Daily timer: `~/.config/systemd/user/smart-vpn-refresh.timer` & `.service` (`04:00` + up to `15m` randomized delay, `Persistent=true`).
  - On this host, Docker is installed via snap (`/snap/bin/docker`), so the unit explicitly sets `PATH=...:/snap/bin`.
  - `setup.sh` installs and enables this user timer automatically on new hosts (and attempts `sudo loginctl enable-linger "$USER"`).

## Operational Rules
- **Never commit `config.json`** — it contains the real NordLynx `private_key` (ignored via `.gitignore`). Keep `config.example.json` using placeholders only.
- **Always validate before restarting** — run `docker exec smart-gateway sing-box check -c /etc/sing-box/config.json` (or via stdin) before `docker compose restart`.
- **Verify after changes** — check `curl -sI` against `https://tv2.dk`, `https://www.svtplay.se`, and `https://www.youtube.com`, and inspect `docker logs --since 1m smart-gateway` for DNS/connection errors.
