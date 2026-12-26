# Smart VPN Gateway til Apple TV

Dette repository indeholder en transparent, intelligent VPN-gateway til Raspberry Pi (og andre Linux-enheder) med NordVPN WireGuard (NordLynx).

Opsætningen gør, at dit Apple TV automatisk dirigerer specifikke streamingtjenester gennem relevante lande via VPN – **helt uden brug af apps på Apple TV'et**, og uden at påvirke almindelig streaming.

---

## 1. Sådan fungerer det (Trafikflow)

Der kører **én enkelt Docker-container** (`smart-gateway` baseret på `sing-box`), som fungerer som en intelligent trafikbetjent for dit Apple TV:

```mermaid
flowchart TD
    AppleTV["Apple TV"] -->|Gateway & DNS: 192.168.68.136| RPi["Raspberry Pi (Smart Gateway)<br/>sing-box container"]
    
    RPi -->|"youtube.com, googlevideo.com, youtu.be"| Albanien["NordVPN WireGuard (Albanien)<br/>- Reklamefrit YouTube"]
    RPi -->|"svt.se, svtplay.se, svtid.se"| Sverige["NordVPN WireGuard (Sverige)<br/>- SVT Play omgår geoblokering"]
    RPi -->|"dr.dk, tv2.dk, tv2api.dk, m.fl."| Danmark["NordVPN WireGuard (Danmark)"]
    RPi -->|"AirPlay, HomeKit (Privat IP)"| LAN["Lokalt netværk (Direkte)"]
    RPi -->|"Netflix, Disney+, Apple TV+, øvrigt"| WAN["Direkte internet<br/>- Fuld hastighed, ingen VPN-blokering"]
```

---

## 2. Projektstruktur

Projektet er helt simpelt og består af få filer:

```text
├── docker-compose.yml              # Starter Smart Gateway containeren (sing-box)
├── config.example.json             # Skabelon for konfigurationen (uden private nøgler)
├── config.json                     # Din aktive konfiguration (bliver genereret, udeladt fra git)
├── generate-nordvpn-configs.py     # Henter NordVPN nøgler og opretter config.json automatisk
├── setup.sh                        # 1-klik installationsscript til nye enheder
└── README.md                       # Denne vejledning
```

---

## 3. Hurtig installation på en ny enhed (f.eks. Pi 3 eller Pi 4)

Kør blot følgende 3 kommandoer i terminalen:

```bash
git clone https://github.com/cccp200/smart-vpn-gateway.git
cd smart-vpn-gateway
./setup.sh
```

Scriptet:
1. Installerer automatisk Docker og Docker Compose, hvis det mangler.
2. Aktiverer permanent IP-forwarding i Linux-kernen.
3. Beder om dit NordVPN Access Token og genererer automatisk `config.json`.
4. Starter gatewayen via `docker compose up -d`.

---

## 4. Konfiguration af dit Apple TV

På dit Apple TV skal du **ikke** installere nogen apps. Du ændrer blot netværksindstillingerne én gang:

1. Åbn **Indstillinger** (*Settings*) på Apple TV.
2. Gå til **Netværk** (*Network*) $\rightarrow$ Vælg dit netværk (**Wi-Fi** eller **Ethernet**).
3. Vælg **Konfigurer IP** (*Configure IP*) $\rightarrow$ Skift fra *Automatisk* til **Manuelt**:
   - **IP-adresse:** Behold Apple TV'ets nuværende IP (f.eks. `192.168.68.xxx`).
   - **Undernetmaske:** `255.255.255.0`
   - **Router (Gateway):** Din Raspberry Pi's IP-adresse (f.eks. `192.168.68.136`).
4. Vælg **Konfigurer DNS** (*Configure DNS*) $\rightarrow$ Skift fra *Automatisk* til **Manuelt**:
   - **DNS-server:** Din Raspberry Pi's IP-adresse (f.eks. `192.168.68.136`).
5. Gem og afslut.

---

## 5. Vigtig anbefaling: Faste IP-adresser på Routeren

Da Apple TV har Raspberry Pi'ens IP-adresse indtastet som fast gateway:

> [!IMPORTANT]
> **Reserver Raspberry Pi'ens IP-adresse i din router:**
> Hvis routeren genstarter og giver Raspberry Pi'en en anden IP, mister dit Apple TV internetforbindelsen.
>
> **Reserver også Apple TV'ets IP-adresse i routeren:**
> Da Apple TV nu kører med manuel IP, forhindrer en DHCP-reservation, at routeren ved en fejl tildeler samme IP-adresse til en anden enhed på netværket.

*Tip for TP-Link Deco brugere:*
- Åbn **Deco-appen** $\rightarrow$ **Mere** (*More*) $\rightarrow$ **Avanceret** (*Advanced*) $\rightarrow$ **Adressedefinition / Reservation** (*Address Reservation*).
- Tilføj både **Raspberry Pi** og **Apple TV**.

---

## 6. Daglige kommandoer

### Se live trafiklogs (her kan du se, hvilken VPN der vælges i realtid):
```bash
docker compose logs -f
```

### Genstart gatewayen:
```bash
docker compose restart
```

### Stop gatewayen:
```bash
docker compose down
```

### Tilføj et nyt domæne eller streamingtjeneste:
1. Rediger `config.json`.
2. Tilføj domænet under `domain_suffix` for det ønskede land under `rules`.
3. Genstart containeren: `docker compose restart`.

---

## 7. Automatisk failover og daglig opdatering af VPN-servere

Alle tre VPN-forbindelser (`albanien`, `danmark` og `sverige`) kører med **3 forskellige WireGuard-servere pr. land** (helst fra forskellige `/24`-subnæt) bag en `sing-box` `urltest`-outbound. Hvis en server bliver langsom eller falder ud, skifter `sing-box` automatisk til den næste (tjekkes hvert 3. minut).

Derudover kører der en daglig `systemd --user` timer (`smart-vpn-refresh.timer`, kl. `04:00` + op til 15 min. tilfældig forsinkelse), som automatisk tjekker alle konfigurerede servere mod NordVPN's API, udskifter døde servere, validerer konfigurationen med `sing-box check`, og kun genstarter `smart-gateway`, hvis der faktisk er ændringer.

### Nyttige kommandoer til timeren og manuel opdatering:
```bash
# Se hvornår timeren kører næste gang
systemctl --user list-timers smart-vpn-refresh.timer

# Se logs fra seneste kørsel
journalctl --user -u smart-vpn-refresh.service -n 30

# Kør et manuelt tjek/opdatering (genstarter kun hvis noget ændres)
python3 generate-nordvpn-configs.py --refresh --restart
```
