# Amazon-Aktions-Bot – Pterodactyl-Egg

## 1. Image
GitHub Actions baut bei jedem Push auf `docker/` das Image `ghcr.io/schnaki1408/xmasbot:latest`.
Das Paket muss unter *Packages → xmasbot → Package settings* auf **Public** stehen, damit Wings es ohne Zugangsdaten ziehen kann.

## 2. Egg importieren
Admin → Nests → Import Egg → `egg/egg-amazon-aktions-bot.json`

## 3. Server anlegen
- 1 Allocation (Port = noVNC-Webzugang), RAM mind. 2 GB, Disk 2 GB
- VNC-Passwort setzen (6–8 Zeichen)
- Produkt-URL: beliebig langer Amazon-Link oder nur die ASIN (z. B. `B0HQJZBMJ1`)
- Server starten, dann im Browser öffnen: `http://<Server-IP>:<Port>/vnc.html?autoconnect=1&resize=scale`

## 4. Vor 13:59 Uhr erledigen
1. Im noVNC-Browser bei Amazon **einloggen** (inkl. 2FA). Das Profil bleibt in `chrome-profile/` gespeichert.
2. Unter „Mein Konto“ eine **Standardadresse und Standardzahlungsart** hinterlegen – sonst klappt „Jetzt kaufen“ nicht in einem Schritt.
3. Uhrzeit des Hosts prüfen (`timedatectl` → NTP synchronized: yes).

## Neuladen
- Zufaellige Pausen zwischen `RELOAD_MIN` und `RELOAD_MAX` (Standard 2,0–4,5 s), gelegentlich 3–8 s extra
- Vor `SALE_TIME` (14:00:00) doppelt so lange Pausen

## Konsolenbefehle
- `status` – zeigt die Konfiguration
- `start` – legt sofort los (20 Min. Laufzeit), z. B. zum Testen mit einem anderen Produkt und `AUTO_ORDER=false`

## Sicherheitsnetze
- Kauf nur, wenn der Preis auf der Produktseite ≤ `MAX_ITEM_PRICE` ist
- Bestellung nur, wenn die Gesamtsumme an der Kasse ≤ `MAX_TOTAL` ist
- `AUTO_ORDER=false` hält an der Kasse an, du klickst selbst
- Screenshots jedes Schritts liegen in `screenshots/`

## Hinweis
noVNC läuft unverschlüsselt und schützt nur mit dem VNC-Passwort. Den Port per Firewall auf deine IP beschränken
oder einen Apache/Nginx-Reverse-Proxy mit TLS und Basic Auth davorsetzen.
