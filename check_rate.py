"""
Controllo cambio CHF -> EUR.

Ogni volta che viene eseguito (da GitHub Actions, ogni 5 minuti):
  1. legge il cambio di mercato attuale franco -> euro
  2. lo confronta con l'andamento degli ultimi GIORNI giorni
  3. se il cambio e' nel 10% migliore del periodo, manda una notifica
     sul telefono tramite l'app ntfy

Usa solo Python standard: non serve installare niente.
"""

import datetime
import json
import os
import statistics
import sys
import urllib.request
from zoneinfo import ZoneInfo

# --- Impostazioni (modificabili dalle "Variables" di GitHub) ------------------
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
GIORNI = int(os.environ.get("GIORNI") or 30)             # periodo di riferimento
PERCENTILE = float(os.environ.get("PERCENTILE") or 90)   # 90 = 10% migliore
IMPORTO_CHF = float(os.environ.get("IMPORTO_CHF") or 0)  # facoltativo
TEST = (os.environ.get("FORCE_TEST") or "").lower() == "true"

# Dopo un avviso, ne arriva un altro lo stesso giorno solo se il cambio
# migliora ancora di almeno questo valore (0.001 = 1 euro ogni 1000 franchi).
MIGLIORAMENTO_MINIMO = 0.001

ROMA = ZoneInfo("Europe/Rome")
STATE_FILE = "state.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}


def scarica_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def dati_yahoo():
    """Cambio attuale e storico orario degli ultimi 3 mesi (CHF -> EUR)."""
    ultimo_errore = None
    for host in ("query1", "query2"):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/CHFEUR=X"
               "?range=3mo&interval=1h")
        try:
            return scarica_json(url)["chart"]["result"][0]
        except Exception as e:  # prova il server alternativo
            ultimo_errore = e
    raise ultimo_errore


def carica_stato():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def salva_stato(stato):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(stato, f, indent=2)
        f.write("\n")


def notifica(titolo, testo):
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=testo.encode("utf-8"),
        headers={
            "Title": titolo,  # solo caratteri semplici nel titolo
            "Priority": "high",
            "Tags": "moneybag",
            "Click": "https://cambiavalute.ch",
        },
        method="POST",
    )
    urllib.request.urlopen(req, timeout=20).read()


def fmt(x, dec=4):
    return f"{x:.{dec}f}".replace(".", ",")


def main():
    if not TOPIC:
        sys.exit("Manca il segreto NTFY_TOPIC: vedi la guida, passo 4.")

    try:
        dati = dati_yahoo()
    except Exception as e:
        # Errore temporaneo: nessun problema, riprova tra 5 minuti.
        print(f"Impossibile leggere il cambio adesso ({e}). Riprovo al prossimo giro.")
        return

    meta = dati["meta"]
    attuale = float(meta["regularMarketPrice"])
    ora_dato = datetime.datetime.fromtimestamp(meta["regularMarketTime"], datetime.timezone.utc)
    adesso = datetime.datetime.now(datetime.timezone.utc)

    # Storico: solo i valori degli ultimi GIORNI giorni
    limite = adesso.timestamp() - GIORNI * 86400
    chiusure = dati["indicators"]["quote"][0]["close"]
    storico = [c for t, c in zip(dati["timestamp"], chiusure)
               if c is not None and t >= limite]
    if len(storico) < 50:
        print(f"Storico troppo corto ({len(storico)} valori), riprovo dopo.")
        return

    soglia = statistics.quantiles(storico, n=100)[int(PERCENTILE) - 1]
    media = statistics.mean(storico)
    massimo = max(storico)
    meglio_di = 100 * sum(1 for c in storico if c < attuale) / len(storico)

    print(f"Cambio attuale: 1 CHF = {attuale:.4f} EUR "
          f"(dato delle {ora_dato.astimezone(ROMA):%d/%m %H:%M} ora italiana)")
    print(f"Ultimi {GIORNI} giorni: media {media:.4f}, massimo {massimo:.4f}, "
          f"soglia 10% migliore {soglia:.4f}. Meglio del {meglio_di:.0f}% del periodo.")

    testo = (f"1 CHF = {fmt(attuale)} EUR\n"
             f"Meglio del {meglio_di:.0f}% degli ultimi {GIORNI} giorni.\n"
             f"Media periodo {fmt(media)} - massimo {fmt(massimo)}.")
    if IMPORTO_CHF:
        diff = IMPORTO_CHF * (attuale - media)
        testo += (f"\nSu {IMPORTO_CHF:.0f} CHF: {fmt(IMPORTO_CHF * attuale, 2)} EUR "
                  f"({'+' if diff >= 0 else ''}{fmt(diff, 2)} EUR rispetto alla media).")
    testo += "\nTasso di mercato: cambiavalute.ch applica il suo margine."

    if TEST:
        notifica("PROVA - Cambio CHF-EUR", testo)
        print("Notifica di prova inviata.")
        return

    # Mercato fermo (weekend/festivi): il dato e' vecchio, non avvisare.
    if (adesso - ora_dato).total_seconds() > 30 * 60:
        print("Il dato non e' aggiornato (mercato chiuso?): nessun avviso.")
        return

    if attuale < soglia:
        print("Cambio non abbastanza favorevole: nessun avviso.")
        return

    stato = carica_stato()
    oggi = adesso.astimezone(ROMA).date().isoformat()
    if (stato.get("ultimo_giorno") == oggi
            and attuale < stato.get("ultimo_cambio", 0) + MIGLIORAMENTO_MINIMO):
        print("Gia' avvisato oggi e il cambio non e' migliorato abbastanza.")
        return

    notifica("Cambio CHF-EUR favorevole", testo)
    salva_stato({"ultimo_giorno": oggi, "ultimo_cambio": round(attuale, 5)})
    print("Avviso inviato.")


if __name__ == "__main__":
    main()
