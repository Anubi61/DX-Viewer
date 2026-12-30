# DX Viewer — Client Web & System Controller per DX Cluster

[Read this document in English](README.md)

**DX Viewer (v1.6)** è una piattaforma integrata per ambiente Linux progettata per il monitoraggio, l'archiviazione e l'utilizzo interattivo in tempo reale degli spot provenienti da un nodo DXSpider (DX Cluster). Il sistema unisce un backend modulare in Python, un database relazionale MariaDB, un reverse proxy Nginx, una Single Page Application reattiva in Bootstrap 5 e un Bot Telegram per la gestione remota da parte dei Sysop.

---

## Funzionalità Principali

- **Stream Spot in Tempo Reale**: acquisisce continuamente gli spot da un nodo DXSpider remoto via Telnet e mostra gli ultimi 50 avvistamenti con filtri istantanei lato client per banda radioamatoriale (dai 160m fino ai 3cm) e modo di trasmissione (CW, SSB, FM, FT8, FT4, RTTY, PSK, WSPR, JS8CALL, SSTV, MSK144, EME e altri).
- **Ticker Propagazione Solare**: recupera periodicamente gli indici solari (Solar Flux, Sunspots, Solar Wind e condizioni HF diurne/notturne) e li visualizza in un ticker animato insieme agli eventuali annunci del Sysop.
- **Ricerca Storica**: interroga l'archivio MariaDB per nominativo DX, parole chiave nei commenti, banda o modo, con pulsanti di filtro rapido per le bande e i modi più usati.
- **Stazioni Collegate**: interroga il cluster DXSpider su richiesta per mostrare l'elenco di utenti e nodi attualmente connessi con i relativi valori di RTT e media.
- **Strumenti per Operatori Autenticati (v1.6)**: gli operatori registrati — previa approvazione di un Sysop via Telegram — possono effettuare il login per inviare spot direttamente al cluster tramite sessione Telnet dedicata e scambiare messaggi diretti in tempo reale con gli altri operatori online sul sito.
- **Bot Telegram & Console Multi-Sysop**: offre comandi pubblici di consultazione (`/solar`, `/dx`, `/users`, `/statc`) e comandi amministrativi riservati ai Sysop (`/pending`, `/approve`, `/reject`, `/ban`, `/unban`, `/broadcast`, `/clearticker`, `/status`).

---

## Panoramica dell'Architettura

La piattaforma si articola in cinque componenti principali:

1. **Collector Daemon (`collector.py`)**: mantiene la connessione Telnet continua verso il nodo DXSpider, normalizza e classifica gli spot tramite `bands.json` e `modes.json`, applica i filtri sugli spotter bannati (`banned.json`), aggiorna il buffer live `spots.json` e salva lo storico su MariaDB.
2. **REST API Server (`api_server.py`)**: microservizio HTTP multi-thread sulla porta `8080` che gestisce le ricerche storiche, l'interrogazione degli utenti del cluster, il conteggio anonimo delle visite mensili, l'autenticazione degli operatori, le sessioni Telnet persistenti per l'invio degli spot e la chat interna.
3. **Solar & Announcement Ticker (`soltick.py`)**: script periodico che scarica i dati XML sulla propagazione solare, gestisce la scadenza degli annunci (`message.txt`) e genera `ticker.txt`.
4. **Telegram Bot (`telegram_bot.py`)**: bot autonomo in long polling che espone i comandi di consultazione per gli utenti e gli strumenti di amministrazione per i Sysop.
5. **Web Frontend (`resources/index.html`)**: SPA in Bootstrap 5 con tema scuro servita da Nginx, che aggiorna lo stream live e il ticker solare e inoltra le chiamate `/api/` al backend.

---

## Documentazione

Per le istruzioni di installazione, la configurazione dell'ambiente virtuale Python, gli schemi MariaDB, i servizi systemd, Nginx e la creazione del Bot Telegram con BotFather, consulta la documentazione tecnica nella cartella `docs/`:

- **Italiano**: [Guida Tecnica e di Installazione (v1.6)](docs/technical-doc-v1.6.it.md)
- **English**: [Technical & Setup Guide (v1.6)](docs/technical-doc-v1.6.md)

---

## Licenza

DX Viewer è software libero distribuito sotto licenza **GNU General Public License v3.0 (GNU GPLv3)**. Copyright © 2026 IU4QTF. È garantita la libertà di utilizzare, modificare e ridistribuire il software a condizione che il codice sorgente rimanga aperto sotto la medesima licenza.
