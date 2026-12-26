#!/usr/bin/env python3
import argparse
import base64
import copy
import json
import os
import subprocess
import sys
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")
CONTAINER_NAME = "smart-gateway"

COUNTRIES = {
    "albanien": 2,
    "danmark": 58,
    "sverige": 208,
}

SERVERS_PER_COUNTRY = 3

URLTEST_CONFIG = {
    "url": "https://www.gstatic.com/generate_204",
    "interval": "3m",
    "tolerance": 100,
    "idle_timeout": "30m",
    "interrupt_exist_connections": False,
}


def _extract_wg_pubkey(server_obj):
    for tech in server_obj.get("technologies", []):
        if tech.get("identifier") == "wireguard_udp":
            for meta in tech.get("metadata", []):
                if meta.get("name") == "public_key":
                    return meta.get("value")
    return None


def _subnet_24(ip):
    parts = ip.split(".")
    if len(parts) == 4:
        return ".".join(parts[:3])
    return ip


def get_private_key_from_token(token):
    url = "https://api.nordvpn.com/v1/users/services/credentials"
    auth_header = "Basic " + base64.b64encode(f"token:{token}".encode()).decode()
    req = urllib.request.Request(
        url, headers={"Authorization": auth_header, "User-Agent": "curl/7.68.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            return data.get("nordlynx_private_key")
    except Exception as e:
        print(f"Fejl ved hentning af privat nøgle fra NordVPN API: {e}", file=sys.stderr)
        return None


def get_active_servers_map(country_id):
    url = (
        "https://api.nordvpn.com/v1/servers"
        f"?limit=500&filters[country_id]={country_id}"
        "&filters[servers_technologies][identifier]=wireguard_udp"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "curl/7.68.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        servers = json.loads(resp.read().decode())
    active = {}
    for s in servers:
        if s.get("status") != "online":
            continue
        ip = s.get("station")
        pubkey = _extract_wg_pubkey(s)
        if ip and pubkey:
            active[ip] = {
                "name": s.get("name"),
                "hostname": s.get("hostname"),
                "station": ip,
                "pubkey": pubkey,
            }
    return active


def get_recommended_servers(
    country_id, count=SERVERS_PER_COUNTRY, exclude_ips=None, avoid_subnets=None
):
    if count <= 0:
        return []
    exclude_ips = set(exclude_ips or ())
    avoid_subnets = set(avoid_subnets or ())

    url = (
        "https://api.nordvpn.com/v1/servers/recommendations"
        f"?filters[country_id]={country_id}&filters[servers_technologies][id]=35&limit=20"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "curl/7.68.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        servers = json.loads(resp.read().decode())

    candidates = []
    seen_ips = set(exclude_ips)
    for s in servers:
        ip = s.get("station")
        pubkey = _extract_wg_pubkey(s)
        if not ip or not pubkey or ip in seen_ips:
            continue
        seen_ips.add(ip)
        candidates.append(
            {
                "name": s.get("name"),
                "hostname": s.get("hostname"),
                "station": ip,
                "pubkey": pubkey,
            }
        )

    selected = []
    selected_ips = set()
    used_subnets = set(avoid_subnets)

    # First pass: prefer distinct /24 subnets
    for c in candidates:
        if len(selected) >= count:
            break
        sn = _subnet_24(c["station"])
        if sn not in used_subnets:
            selected.append(c)
            selected_ips.add(c["station"])
            used_subnets.add(sn)

    # Second pass: fill any remaining slots with distinct IPs
    if len(selected) < count:
        for c in candidates:
            if len(selected) >= count:
                break
            if c["station"] not in selected_ips:
                selected.append(c)
                selected_ips.add(c["station"])

    return selected


def make_wireguard_endpoint(tag, private_key, server):
    return {
        "type": "wireguard",
        "tag": tag,
        "address": ["10.5.0.2/32"],
        "private_key": private_key,
        "peers": [
            {
                "address": server["station"],
                "port": 51820,
                "public_key": server["pubkey"],
                "allowed_ips": ["0.0.0.0/0", "::/0"],
            }
        ],
    }


def make_urltest_outbound(country_name, member_tags):
    outbound = {
        "type": "urltest",
        "tag": country_name,
        "outbounds": list(member_tags),
    }
    outbound.update(URLTEST_CONFIG)
    return outbound


def atomic_write_config(cfg):
    tmp_path = CONFIG_PATH + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, CONFIG_PATH)


def validate_config_with_sing_box(cfg):
    try:
        inspect = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER_NAME],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError:
        return True, ""
    except Exception as e:
        return False, f"Kunne ikke inspicere {CONTAINER_NAME}: {e}"

    if inspect.returncode != 0 or inspect.stdout.strip() != "true":
        return True, ""

    proc = subprocess.run(
        ["docker", "exec", "-i", CONTAINER_NAME, "sing-box", "check", "-c", "/dev/stdin"],
        input=json.dumps(cfg),
        text=True,
        capture_output=True,
        timeout=20,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        return False, err
    return True, ""


def write_smart_gateway_config(private_key, servers_by_country):
    youtube_domains = [
        "youtube.com", "googlevideo.com", "youtu.be",
        "ytimg.com", "youtube-nocookie.com",
        "youtubei.googleapis.com", "yt3.ggpht.com",
        "yt3.googleusercontent.com", "googleads.g.doubleclick.net",
    ]
    svt_domains = ["svt.se", "svtplay.se", "svtstatic.se", "svtid.se"]
    svt_keywords = ["svt-live", "svt-vod"]
    dk_domains = [
        "dr.dk", "dr-massive.com", "tv2.dk", "tv2api.dk",
        "tv2a.dk", "tv2i.dk", "tv2s.dk",
    ]
    dk_keywords = ["drlive", "drod", "dr1syn", "dr2syn"]

    endpoints = []
    outbounds = [{"type": "direct", "tag": "direct"}]

    for country_name in COUNTRIES:
        country_servers = servers_by_country[country_name]
        member_tags = []
        for idx, server in enumerate(country_servers, start=1):
            tag = f"{country_name}-{idx}"
            endpoints.append(make_wireguard_endpoint(tag, private_key, server))
            member_tags.append(tag)
        outbounds.append(make_urltest_outbound(country_name, member_tags))

    cfg = {
        "log": {"level": "info", "timestamp": True},
        "dns": {
            "servers": [
                {"tag": "dns-direct", "type": "udp", "server": "1.1.1.1", "server_port": 53},
                {"tag": "dns-albanien", "type": "udp", "server": "103.86.96.100", "server_port": 53, "detour": "albanien"},
                {"tag": "dns-danmark", "type": "udp", "server": "103.86.96.100", "server_port": 53, "detour": "danmark"},
                {"tag": "dns-sverige", "type": "udp", "server": "103.86.96.100", "server_port": 53, "detour": "sverige"},
            ],
            "rules": [
                {"domain_suffix": youtube_domains, "server": "dns-albanien"},
                {"domain_suffix": svt_domains, "server": "dns-sverige"},
                {"domain_keyword": svt_keywords, "server": "dns-sverige"},
                {"domain_suffix": dk_domains, "server": "dns-danmark"},
                {"domain_keyword": dk_keywords, "server": "dns-danmark"},
            ],
            "final": "dns-direct",
            "strategy": "ipv4_only",
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": "tun0",
                "address": ["172.19.0.1/30"],
                "auto_route": True,
                "auto_redirect": True,
                "strict_route": False,
                "route_exclude_address": ["100.64.0.0/10"],
                "stack": "mixed",
            }
        ],
        "endpoints": endpoints,
        "outbounds": outbounds,
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "dns-direct",
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": True, "outbound": "direct"},
                {"network": "udp", "port": 443, "action": "reject"},
                {"domain_suffix": youtube_domains, "outbound": "albanien"},
                {"domain_suffix": svt_domains, "outbound": "sverige"},
                {"domain_keyword": svt_keywords, "outbound": "sverige"},
                {"domain_suffix": dk_domains, "outbound": "danmark"},
                {"domain_keyword": dk_keywords, "outbound": "danmark"},
            ],
            "final": "direct",
        },
    }
    atomic_write_config(cfg)
    print(f"\n[OK] Oprettede Smart Gateway konfiguration: {CONFIG_PATH}")


def _country_for_tag(tag):
    for country_name in COUNTRIES:
        if tag == country_name or tag.startswith(f"{country_name}-"):
            return country_name
    return None


def refresh_config(force=False, restart=False):
    if not os.path.exists(CONFIG_PATH):
        print(f"Fejl: {CONFIG_PATH} findes ikke.", file=sys.stderr)
        return 1

    with open(CONFIG_PATH, "r") as f:
        orig_cfg = json.load(f)

    new_cfg = copy.deepcopy(orig_cfg)
    orig_endpoints = orig_cfg.get("endpoints", [])

    private_key = None
    for ep in orig_endpoints:
        if ep.get("type") == "wireguard" and ep.get("private_key"):
            private_key = ep["private_key"]
            break

    if not private_key:
        print(f"Fejl: Kunne ikke finde WireGuard private_key i {CONFIG_PATH}.", file=sys.stderr)
        return 1

    existing_by_country = {c: [] for c in COUNTRIES}
    other_endpoints = []
    for ep in orig_endpoints:
        country = _country_for_tag(ep.get("tag", ""))
        if country:
            existing_by_country[country].append(ep)
        else:
            other_endpoints.append(ep)

    existing_outbounds = orig_cfg.get("outbounds", [])
    other_outbounds = [
        ob for ob in existing_outbounds if ob.get("tag") not in COUNTRIES
    ]
    existing_country_outbounds = {
        ob["tag"]: ob for ob in existing_outbounds if ob.get("tag") in COUNTRIES
    }

    new_endpoints = []
    new_country_outbounds = []
    api_failures = 0

    for country_name, country_id in COUNTRIES.items():
        current_eps = existing_by_country[country_name]
        try:
            active_map = get_active_servers_map(country_id)
            if not active_map:
                raise ValueError("tom liste fra NordVPN API")
        except Exception as e:
            api_failures += 1
            print(
                f"[ADVARSEL] Kunne ikke hente aktive servere for {country_name}: {e}. "
                "Beholder eksisterende konfiguration.",
                file=sys.stderr,
            )
            new_endpoints.extend(copy.deepcopy(current_eps))
            if country_name in existing_country_outbounds:
                new_country_outbounds.append(
                    copy.deepcopy(existing_country_outbounds[country_name])
                )
            continue

        kept_servers = []
        seen_ips = set()

        if not force:
            for ep in current_eps:
                peers = ep.get("peers", [])
                if not peers:
                    continue
                peer = peers[0]
                ip = peer.get("address")
                if not ip or ip in seen_ips:
                    continue
                if ip in active_map:
                    seen_ips.add(ip)
                    active_info = active_map[ip]
                    if peer.get("public_key") != active_info["pubkey"]:
                        print(
                            f"[OPDATER] {country_name}: public_key roteret for "
                            f"{active_info['hostname']} ({ip})"
                        )
                    if len(kept_servers) < SERVERS_PER_COUNTRY:
                        kept_servers.append(active_info)
                else:
                    print(
                        f"[OFFLINE] {country_name}: eksisterende server {ip} "
                        "er ikke længere online — udskiftes."
                    )

        needed = SERVERS_PER_COUNTRY - len(kept_servers)
        added_servers = []
        if needed > 0:
            exclude_ips = {s["station"] for s in kept_servers}
            avoid_subnets = {_subnet_24(s["station"]) for s in kept_servers}
            try:
                added_servers = get_recommended_servers(
                    country_id,
                    count=needed,
                    exclude_ips=exclude_ips,
                    avoid_subnets=avoid_subnets,
                )
            except Exception as e:
                print(
                    f"[ADVARSEL] Kunne ikke hente anbefalede servere for {country_name}: {e}.",
                    file=sys.stderr,
                )
                if not kept_servers:
                    api_failures += 1
                    new_endpoints.extend(copy.deepcopy(current_eps))
                    if country_name in existing_country_outbounds:
                        new_country_outbounds.append(
                            copy.deepcopy(existing_country_outbounds[country_name])
                        )
                    continue

            for s in added_servers:
                print(f"[TILFØJ] {country_name}: {s['name']} ({s['hostname']}, {s['station']})")

        final_servers = kept_servers + added_servers
        if not final_servers:
            api_failures += 1
            print(
                f"[ADVARSEL] Ingen servere fundet for {country_name}. Beholder eksisterende.",
                file=sys.stderr,
            )
            new_endpoints.extend(copy.deepcopy(current_eps))
            if country_name in existing_country_outbounds:
                new_country_outbounds.append(
                    copy.deepcopy(existing_country_outbounds[country_name])
                )
            continue

        member_tags = []
        for idx, server in enumerate(final_servers, start=1):
            tag = f"{country_name}-{idx}"
            new_endpoints.append(make_wireguard_endpoint(tag, private_key, server))
            member_tags.append(tag)
        new_country_outbounds.append(make_urltest_outbound(country_name, member_tags))

    if api_failures == len(COUNTRIES):
        print("Fejl: Alle NordVPN API-opslag fejlede.", file=sys.stderr)
        return 1

    new_endpoints.extend(copy.deepcopy(other_endpoints))
    new_cfg["endpoints"] = new_endpoints
    new_cfg["outbounds"] = copy.deepcopy(other_outbounds) + new_country_outbounds

    if new_cfg == orig_cfg:
        print(
            "[OK] Alle konfigurerede VPN-servere (albanien, danmark, sverige) "
            "er online — ingen ændringer nødvendige."
        )
        return 0

    ok, err = validate_config_with_sing_box(new_cfg)
    if not ok:
        print(f"Fejl: sing-box check fejlede:\n{err}", file=sys.stderr)
        return 1

    atomic_write_config(new_cfg)
    print(f"[OK] Opdaterede {CONFIG_PATH} med valideret failover-konfiguration.")

    if restart:
        print(f"Genstarter {CONTAINER_NAME} via docker compose...")
        proc = subprocess.run(
            ["docker", "compose", "restart"],
            cwd=SCRIPT_DIR,
            text=True,
            capture_output=True,
        )
        if proc.returncode != 0:
            print(
                f"Fejl ved genstart af {CONTAINER_NAME}:\n{proc.stderr or proc.stdout}",
                file=sys.stderr,
            )
            return proc.returncode
        print(f"[OK] {CONTAINER_NAME} genstartet.")

    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Generér eller opdatér NordVPN WireGuard-konfiguration til Smart VPN Gateway."
    )
    parser.add_argument(
        "token_or_key",
        nargs="?",
        help="NordVPN Access Token eller direkte NordLynx Private Key.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Tjek eksisterende servere i config.json mod NordVPN API og udskift døde servere.",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Brug sammen med --refresh for at vælge helt nye anbefalede servere pr. land.",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="Brug sammen med --refresh for at genstarte containeren, kun hvis config.json ændres.",
    )
    args = parser.parse_args()

    if args.refresh:
        sys.exit(refresh_config(force=args.force_refresh, restart=args.restart))

    token_or_key = args.token_or_key.strip() if args.token_or_key else None
    if not token_or_key:
        token_or_key = input(
            "Indtast dit NordVPN Access Token (eller direkte din NordLynx Private Key): "
        ).strip()

    if not token_or_key:
        print("Ingen token eller nøgle angivet.", file=sys.stderr)
        sys.exit(1)

    if len(token_or_key) == 44 and token_or_key.endswith("="):
        private_key = token_or_key
        print("Modtog direkte NordLynx Private Key.")
    else:
        print("Henter privat nøgle via dit NordVPN Access Token...")
        private_key = get_private_key_from_token(token_or_key)
        if not private_key:
            print(
                "Kunne ikke hente din private nøgle. Kontrollér om dit token er gyldigt.",
                file=sys.stderr,
            )
            sys.exit(1)
        print("Privat nøgle hentet med succes!")

    servers_by_country = {}
    for country_name, country_id in COUNTRIES.items():
        print(f"Finder {SERVERS_PER_COUNTRY} WireGuard-servere for {country_name.capitalize()}...")
        servers = get_recommended_servers(country_id, count=SERVERS_PER_COUNTRY)
        if not servers:
            print(f"Fejl: Kunne ikke finde WireGuard-servere for {country_name}", file=sys.stderr)
            continue
        for s in servers:
            print(f"  -> {s['name']} ({s['hostname']}, {s['station']})")
        servers_by_country[country_name] = servers

    if len(servers_by_country) == len(COUNTRIES):
        write_smart_gateway_config(private_key, servers_by_country)
    else:
        print("Fejl: Kunne ikke finde servere for alle lande.", file=sys.stderr)
        sys.exit(1)

    print("\nFærdig! Du kan nu starte/genstarte gatewayen:")
    print("  docker compose restart (eller docker compose up -d)")


if __name__ == "__main__":
    main()
