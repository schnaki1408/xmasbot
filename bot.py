#!/usr/bin/env python3
"""
Amazon-Aktions-Bot fuer Pterodactyl.

Ablauf:
  1. Startet Chromium (sichtbar im virtuellen Desktop, per noVNC beobachtbar)
     mit dauerhaftem Profil -> einmal manuell bei Amazon einloggen genuegt.
  2. Wartet bis START_TIME (Europe/Berlin).
  3. Laedt die Produktseite in zufaelligen Abstaenden (RELOAD_MIN-RELOAD_MAX) neu, bis der Artikel
     zum Preis <= MAX_ITEM_PRICE kaufbar ist.
  4. Klickt "Jetzt kaufen" (oder Warenkorb -> Kasse), prueft die Gesamtsumme
     gegen MAX_TOTAL und schickt die Bestellung ab (wenn AUTO_ORDER=true).

Konsolenbefehle (Pterodactyl-Konsole):  start | status
"""
import os
import random
import re
import sys
import threading
import time
import datetime as dt
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright, Error as PWError

TZ = ZoneInfo("Europe/Berlin")
HOME = "/home/container"


def env(name, default):
    v = os.environ.get(name, "").strip()
    return v if v else default


def env_float(name, default):
    return float(env(name, str(default)).replace(",", "."))


def env_bool(name, default):
    return env(name, "true" if default else "false").lower() in ("1", "true", "yes", "ja")


def normalize_url(raw):
    """Akzeptiert beliebig lange Amazon-Links oder nur die ASIN und macht daraus
    https://www.amazon.de/dp/<ASIN> (ohne Tracking-Parameter)."""
    raw = raw.strip()
    if re.fullmatch(r"[A-Z0-9]{10}", raw, re.I):
        return f"https://www.amazon.de/dp/{raw.upper()}"
    m = re.search(r"/(?:dp|gp/product|gp/aw/d|product)/([A-Z0-9]{10})", raw, re.I)
    if m:
        host = re.search(r"https?://([^/]+)", raw)
        host = host.group(1) if host and "amazon." in host.group(1) else "www.amazon.de"
        return f"https://{host}/dp/{m.group(1).upper()}"
    return raw


URL_RAW = env("PRODUCT_URL", "https://www.amazon.de/dp/B0HQJZBMJ1")
URL = normalize_url(URL_RAW)
START_TIME = env("START_TIME", "13:59:00")
STOP_TIME = env("STOP_TIME", "14:20:00")
MAX_ITEM = env_float("MAX_ITEM_PRICE", 1.00)
MAX_TOTAL = env_float("MAX_TOTAL", 5.00)
AUTO_ORDER = env_bool("AUTO_ORDER", True)
SALE_TIME = env("SALE_TIME", "14:00:00")
RELOAD_MIN = env_float("RELOAD_MIN", 2.0)
RELOAD_MAX = max(RELOAD_MIN, env_float("RELOAD_MAX", 4.5))
PROFILE = os.path.join(HOME, "chrome-profile")
SHOTS = os.path.join(HOME, "screenshots")

force_start = threading.Event()
_last_status = None


# ---------------------------------------------------------------- Helfer
def now():
    return dt.datetime.now(TZ)


def log(msg):
    print(f"[{now():%H:%M:%S}] {msg}", flush=True)


def log_change(msg):
    """Nur loggen, wenn sich der Status geaendert hat (kein Spam beim Reload)."""
    global _last_status
    if msg != _last_status:
        _last_status = msg
        log(msg)


def next_delay():
    """Zufaellige Wartezeit bis zum naechsten Neuladen.

    - Vor SALE_TIME: doppelt so lange Pausen (Vorlauf, spart Anfragen).
    - Grundwert: Dreiecksverteilung zwischen RELOAD_MIN und RELOAD_MAX,
      Haeufung im unteren Drittel -> kein festes Raster.
    - Ca. jedes 8. Mal eine zusaetzliche "Denkpause" von 3-8 s.
    """
    lo, hi = RELOAD_MIN, RELOAD_MAX
    if now() < at_today(SALE_TIME):
        lo, hi = lo * 2, hi * 2
    d = random.triangular(lo, hi, lo + (hi - lo) / 3)
    if random.random() < 0.12:
        d += random.uniform(3, 8)
    return d


def at_today(hms):
    parts = [int(x) for x in hms.split(":")] + [0, 0]
    return now().replace(hour=parts[0], minute=parts[1], second=parts[2], microsecond=0)


PRICE_RE = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+),(\d{2})")


def parse_price(text):
    if not text:
        return None
    m = PRICE_RE.search(text.replace("\xa0", " "))
    if not m:
        return None
    return float(m.group(1).replace(".", "") + "." + m.group(2))


def read_total(text):
    text = (text or "").replace("\xa0", " ")
    for kw in ("Gesamtsumme", "Gesamtbetrag", "Zahlungsbetrag", "Bestellsumme"):
        m = re.search(kw + r".{0,80}?(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})", text, re.I | re.S)
        if m:
            return parse_price(m.group(1))
    return None


def visible(loc):
    try:
        return loc.count() > 0 and loc.first.is_visible()
    except PWError:
        return False


def shot(page, name):
    try:
        os.makedirs(SHOTS, exist_ok=True)
        path = os.path.join(SHOTS, f"{now():%Y%m%d-%H%M%S}-{name}.png")
        page.screenshot(path=path)
        log(f"Screenshot gespeichert: {path}")
    except PWError:
        pass


def stdin_reader():
    try:
        for line in sys.stdin:
            cmd = line.strip().lower()
            if cmd in ("start", "jetzt"):
                force_start.set()
                log("Startsignal erhalten - Bot legt sofort los.")
            elif cmd == "status":
                log(f"Ziel: {URL} | Start {START_TIME} | Stop {STOP_TIME} | "
                    f"max. Artikel {MAX_ITEM:.2f} EUR | max. Gesamt {MAX_TOTAL:.2f} EUR | "
                    f"AUTO_ORDER={AUTO_ORDER} | Neuladen {RELOAD_MIN}-{RELOAD_MAX}s (vor {SALE_TIME} doppelt)")
            elif cmd:
                log("Befehle: start | status")
    except Exception:
        pass


# ---------------------------------------------------------- Amazon-Logik
PRICE_SELECTORS = [
    "#corePrice_feature_div .a-offscreen",
    "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
    "#apex_desktop .a-price .a-offscreen",
    "#buybox .a-price .a-offscreen",
    "#price_inside_buybox",
    "#newBuyBoxPrice",
]


def login_state(page):
    try:
        if "amazon." not in page.url:
            return None
        t = page.locator("#nav-link-accountList-nav-line-1").first.text_content(timeout=1500) or ""
        return "anmelden" not in t.lower()
    except PWError:
        return None


def is_captcha(page):
    try:
        return ("validatecaptcha" in page.url.lower()
                or page.locator("form[action*='validateCaptcha']").count() > 0)
    except PWError:
        return False


def item_price(page):
    for sel in PRICE_SELECTORS:
        try:
            loc = page.locator(sel)
            if loc.count():
                p = parse_price(loc.first.text_content(timeout=500))
                if p is not None:
                    return p
        except PWError:
            continue
    return None


def place_order_button(page):
    for sel in ("#submitOrderButtonId input", "#bottomSubmitOrderButtonId input",
                "input[name='placeYourOrder1']", "#placeYourOrder input", "#placeOrder"):
        loc = page.locator(sel)
        if visible(loc):
            return loc.first
    loc = page.get_by_role("button", name=re.compile(
        r"Jetzt kaufen|Bestellung aufgeben|Zahlungspflichtig bestellen", re.I))
    if visible(loc):
        return loc.first
    return None


def submit(page, btn, total, verified_item):
    """Gibt True zurueck, wenn der Bot fertig ist, False fuer einen neuen Versuch."""
    if total is not None:
        log(f"Gesamtsumme an der Kasse: {total:.2f} EUR")
        if total > MAX_TOTAL + 0.001:
            log(f"Keine Bestellung: Gesamtsumme liegt ueber MAX_TOTAL ({MAX_TOTAL:.2f} EUR).")
            shot(page, "summe-zu-hoch")
            return False
    elif not verified_item:
        log("Keine Bestellung: Gesamtsumme nicht lesbar und Artikelpreis ungeprueft.")
        shot(page, "summe-unbekannt")
        return False
    else:
        log("Gesamtsumme nicht lesbar, Artikelpreis war aber geprueft - fahre fort.")

    if not AUTO_ORDER:
        log("AUTO_ORDER=false: Kasse erreicht. Bitte jetzt selbst im Browser (noVNC) bestellen!")
        shot(page, "kasse-erreicht")
        return True

    btn.click(timeout=5000)
    log("Bestellung abgeschickt - warte auf Bestaetigung ...")
    confirm = re.compile(r"Bestellung (wurde )?aufgegeben|Vielen Dank,? Ihre Bestellung|Danke,? Ihre Bestellung", re.I)
    for _ in range(40):
        u = page.url.lower()
        if "thankyou" in u or "thank-you" in u:
            break
        try:
            if page.get_by_text(confirm).count():
                break
        except PWError:
            pass
        page.wait_for_timeout(500)
    else:
        log("Keine eindeutige Bestaetigung erkannt - bitte im Browser bzw. unter 'Meine Bestellungen' pruefen.")
        shot(page, "nach-bestellung")
        return True
    log("ERFOLG: Bestellung bestaetigt!")
    shot(page, "bestaetigt")
    return True


def finish_order(page, verified_item):
    deadline = time.time() + 25
    decline = re.compile(r"^\s*(Nein,? danke|Nicht jetzt|Ohne Prime fortfahren)\s*$", re.I)
    while time.time() < deadline:
        if is_captcha(page):
            log_change("CAPTCHA an der Kasse - bitte im Browser loesen.")
            page.wait_for_timeout(1000)
            deadline += 1
            continue
        url = page.url.lower()
        if "/ap/signin" in url:
            log("Amazon verlangt eine (erneute) Anmeldung - bitte im Browser einloggen.")
            shot(page, "login-noetig")
            return False

        # Turbo-Checkout (Overlay nach "Jetzt kaufen")
        if visible(page.locator("#turbo-checkout-iframe")):
            frame = page.frame_locator("#turbo-checkout-iframe")
            btn = frame.locator("#turbo-checkout-pyo-button")
            if visible(btn):
                try:
                    text = frame.locator("body").inner_text(timeout=3000)
                except PWError:
                    text = ""
                return submit(page, btn, read_total(text), verified_item)

        # Klassische Kasse
        elif "/checkout/" in url or "/gp/buy/" in url:
            btn = place_order_button(page)
            if btn is not None:
                try:
                    text = page.locator("body").inner_text(timeout=3000)
                except PWError:
                    text = ""
                return submit(page, btn, read_total(text), verified_item)

        # Prime-Werbung o. Ae. wegklicken (nur Ablehnen-Buttons)
        try:
            d = page.get_by_text(decline)
            if visible(d):
                d.first.click(timeout=2000)
        except PWError:
            pass
        page.wait_for_timeout(300)

    log("Kasse nicht rechtzeitig erreicht - neuer Versuch.")
    shot(page, "kasse-timeout")
    return False


def try_buy(page):
    """None = nicht kaufbar, True = fertig, False = Versuch fehlgeschlagen."""
    buy = page.locator("#buy-now-button")
    cart = page.locator("#add-to-cart-button")
    can_buy, can_cart = visible(buy), visible(cart)
    price = item_price(page)
    ptxt = f"{price:.2f} EUR" if price is not None else "unbekannt"

    if not (can_buy or can_cart):
        log_change(f"Noch nicht kaufbar (Preis: {ptxt}) - lade weiter neu ...")
        return None
    if price is not None and price > MAX_ITEM + 0.001:
        log_change(f"Kaufbar, aber Preis {ptxt} > MAX_ITEM_PRICE - warte weiter ...")
        return None

    log(f"KAUFBAR! Preis: {ptxt} - starte Kauf ...")
    if can_buy:
        buy.first.click(timeout=5000)
    else:
        cart.first.click(timeout=5000)
        page.wait_for_timeout(1500)
        page.goto("https://www.amazon.de/gp/cart/view.html", wait_until="domcontentloaded")
        page.locator("input[name='proceedToRetailCheckout']").first.click(timeout=8000)
    return finish_order(page, price is not None)


def run_window(ctx, page, until):
    log(f"Aktionsfenster aktiv bis {until:%H:%M:%S} - lade zufaellig alle {RELOAD_MIN}-{RELOAD_MAX}s neu "
        f"(vor {SALE_TIME} doppelt so langsam, gelegentlich laengere Pausen).")
    while now() < until:
        try:
            if page.is_closed():
                page = ctx.new_page()
            page.goto(URL, wait_until="domcontentloaded", timeout=20000)
            if is_captcha(page):
                log("CAPTCHA erkannt - bitte im Browser (noVNC) loesen, Bot wartet.")
                while is_captcha(page) and now() < until:
                    time.sleep(1)
                continue
            if try_buy(page) is True:
                return page
        except PWError as e:
            log(f"Fehler: {str(e).splitlines()[0][:160]}")
        time.sleep(next_delay())
    log("Zeitfenster abgelaufen ohne abgeschlossene Bestellung.")
    shot(page, "ende")
    return page


# ------------------------------------------------------------------ Main
def main():
    log("Amazon-Aktions-Bot gestartet.")
    log(f"Ziel: {URL}")
    log(f"Start {START_TIME}, Stop {STOP_TIME} (Europe/Berlin), max. Artikelpreis {MAX_ITEM:.2f} EUR, "
        f"max. Gesamtsumme {MAX_TOTAL:.2f} EUR, AUTO_ORDER={AUTO_ORDER}")
    threading.Thread(target=stdin_reader, daemon=True).start()

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE,
            headless=False,
            no_viewport=True,
            locale="de-DE",
            timezone_id="Europe/Berlin",
            args=["--start-maximized", "--disable-dev-shm-usage", "--no-first-run",
                  "--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        except PWError as e:
            log(f"Produktseite konnte nicht geladen werden: {str(e).splitlines()[0]}")

        state = login_state(page)
        if state is False:
            log("NICHT bei Amazon angemeldet -> bitte jetzt per noVNC im Browser einloggen!")
        elif state:
            log("Bei Amazon angemeldet.")

        start, stop = at_today(START_TIME), at_today(STOP_TIME)
        if now() >= stop:
            log("Das heutige Zeitfenster ist vorbei. Mit 'start' in der Konsole sofort loslegen.")

        last_note = None
        while not force_start.is_set():
            n = now()
            if start <= n < stop:
                break
            if n < start:
                mins = int((start - n).total_seconds() // 60)
                step = 1 if mins < 10 else 15
                if mins % step == 0 and mins != last_note:
                    last_note = mins
                    st = login_state(page) if not page.is_closed() else None
                    hint = " | Login: OK" if st else (" | Login: FEHLT!" if st is False else "")
                    log(f"Noch {mins} Min. bis zum Start um {START_TIME}{hint}")
            time.sleep(0.5)

        until = stop if not force_start.is_set() else now() + dt.timedelta(minutes=20)
        page = run_window(ctx, page, until)

        log("Bot fertig. Browser bleibt offen - Server in Pterodactyl stoppen, wenn du fertig bist.")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Beendet.")
