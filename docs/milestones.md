# Milestone

Una milestone per branch (`feat/mN`). Una milestone è chiusa quando: test verdi, `ruff` pulito, `--dry-run` funziona sugli stage nuovi, il risultato verificabile è dimostrato, `docs/` aggiornati (vedi CLAUDE.md § Come lavorare).

I test non chiamano mai servizi esterni. La status machine di riferimento è in CLAUDE.md § Modello degli stage.

---

## M0 — Scheletro

**Obiettivo.** Repo installabile ed eseguibile, senza logica di stage. Contiene la CLI con tutti i comandi, la config validata, lo schema DB completo e un wrapper Apify che non permette chiamate senza limiti.

**File/moduli.**
- `pyproject.toml` (uv, Python 3.12, config di `ruff` e `pytest`), `uv.lock`, `.python-version`
- `.gitignore` (aggiunge `data/`, `.venv/` e le cache, con un'eccezione per `.env.example`), `.env.example`
- `gtm/cli.py`, `gtm/config.py`, `gtm/db.py`, `gtm/apify.py`
- `config/sources.yaml`, `filters.yaml`, `agency.yaml`, `scoring.yaml`, `llm.yaml`
- `docs/spec.md` (spostato da `01-spec-tecnica.md`)
- `tests/test_config.py`, `test_db.py`, `test_apify.py`, `test_cli.py`

**Test richiesti.**
- config: i file reali si caricano. Un actor senza `max_items`, `max_total_charge_usd` o `timeout_secs` dà errore. Una chiave sconosciuta dà errore. Pesi di scoring che non sommano a 100 danno errore.
- db: crea tutte le tabelle e una seconda init non cambia nulla. Il DB accetta una transizione prevista e rifiuta una non prevista. Il DB rifiuta `excluded` senza `exclude_reason` o `exclude_evidence`. Avanzare un creator da uno status sbagliato non fa nulla.
- apify (client finto): ogni chiamata riceve i limiti. Un limite richiesto più alto di quello in config viene ridotto. Il dataset grezzo è scritto in `data/raw/` prima del ritorno. `--dry-run` non chiama il client e restituisce la stima. Nessun modulo fuori da `gtm/apify.py` importa `apify_client`.
- cli: `--help` elenca tutti gli stage e ogni stage accetta `--limit` e `--dry-run`.

**Risultato verificabile.**
- `uv sync && uv run gtm --help` mostra tutti gli stage.
- `uv run pytest` è verde.
- `uv run ruff check . && uv run ruff format --check .` è pulito.
- Il DB creato da `db.connect()` contiene tutte le tabelle (`sqlite3 data/leads.db .tables`).

**Cosa NON fa.**
- Nessuna chiamata Apify reale, quindi non serve `APIFY_TOKEN`.
- Nessuna logica di stage: i comandi rispondono "non implementato".
- Nessun prompt e nessuna fixture da dati reali.

---

## M1 — Run di prova

**Obiettivo.** Verificare con dati veri quali campi restituiscono gli actor e quanto costano, prima di scrivere prefiltri e metriche. `discover` diventa uno stage reale per hashtag e concorrenti.

**File/moduli.**
- `gtm/sources/hashtag.py`, `gtm/sources/competitor.py`: chiamano il wrapper e scrivono `creators` (status `discovered`) e `source_hits`
- `gtm/enrich/profile.py`, `gtm/enrich/posts.py`: scrivono profilo e ultimi 40 post in `creators` e `posts`
- `gtm/db.py`: scrive la riga in `runs`
- `gtm/cli.py`: `discover` e `enrich --handles <file>` (solo per la prova)
- `config/sources.yaml`: 3 hashtag, 2 concorrenti, limiti della prova
- `tests/fixtures/`: estratti ridotti dei dump in `data/raw/`, con nomi ed email sostituiti, perché il repo è su GitHub
- `docs/reports/m1-run-di-prova.md`

**Test richiesti.**
- Parser di ogni actor sulle fixture: le righe attese finiscono in `creators`, `source_hits` e `posts`.
- Idempotenza: dopo due `discover` di fila non ci sono righe duplicate e la seconda esecuzione fa zero chiamate al wrapper (una query già scaricata ha una riga in `source_cursors` e non si riscarica). Lo stesso vale per `enrich` sugli handle già arricchiti.
- `runs`: una riga per esecuzione, con volumi e costo.
- `--dry-run`: zero chiamate, zero scritture, stima stampata.

**Risultato verificabile.** Un report con:
- per ogni actor: id del run Apify, item restituiti, costo reale confrontato con la billing console, costo per 1.000 item;
- per i 50 profili, la % di valori presenti per ogni campo: follower, bio, categoria, email business, link esterno, account business, related profiles, tipo di post/reel, view dei reel, flag di sponsorizzazione/paid partnership, tag, menzioni, data;
- la risposta a questa domanda: la discovery da hashtag restituisce già follower e bio, che servono al prefilter, o serve uno scrape del profilo prima del prefilter?
- la stima del costo mensile ai volumi della spec §1;
- i campi che la spec dà per scontati ma non arrivano, con una domanda aperta per ciascuno.

**Cosa NON fa.**
- Niente prefilter, agenzia o metriche.
- L'enrich dei 50 profili non fa avanzare lo status: la catena `discovered → prefiltered → enriched` parte in M2.
- Non scava verso i post più vecchi (M6).
- Tetto di spesa della prova: 10 USD (speso 6,09 USD).

**Esito (2026-12-02).** Vedi `docs/reports/m1-run-di-prova.md`. Il report risponde anche alla domanda sul prefilter: serve uno scrape del profilo prima del prefilter. Le 5 domande aperte sono chiuse: vedi "Decisioni" nel report.

---

## M2 — Prefilter e filtro agenzia

**Prerequisito.** Una lista iniziale delle agenzie talent italiane con l'URL del roster in `config/agency.yaml` (spec §15.2).

**Obiettivo.** Implementare `discovered → prefiltered | excluded`, `prefiltered → enriched` e `enriched → agency_checked | excluded`. Ogni creator riceve un `agency_status` con evidenza. L'esclusione richiede un segnale forte.

**Decisioni da M1** (`docs/reports/m1-run-di-prova.md`):
- `discover` scarta gratis gli autori con caption non italiana.
- `prefilter` scarica il profilo con la sezione about (paese).
- `enrich` scarica solo i post (24, `detailedData`) e fa il crawl del link in bio.
- L'"email business" è quella trovata in bio o nel link in bio.

**File/moduli.**
- `gtm/sources/__init__.py`: filtro lingua sulla caption del post di discovery (`langdetect`)
- `gtm/prefilter.py`: scrape del profilo (con about), poi follower 4k–120k, Italia (paese, o lingua di bio + `latestPosts`), ultimo post ≤ 30 giorni, roster, segnale forte in bio
- `gtm/agency/bio_rules.py`, `check.py`
- `gtm/agency/roster.py`: legge le pagine roster elencate in `agency.yaml` e scrive `agency_roster`
- `gtm/agency/domains.py`: crawl della homepage + LLM, risultato in cache in `domains`
- `gtm/agency/linkinbio.py`
- `gtm/enrich/bio_crawler.py`: Linktree o sito del link in bio, anche per trovare l'email
- `gtm/cli.py`: `prefilter`, `enrich` (ora sui `prefiltered`, solo post + link in bio; `--handles` resta per i controlli a mano), `agency`, `roster`
- `config/filters.yaml`, `config/agency.yaml`, `config/llm.yaml`, `config/prompts/domain_v1.md`
- dipendenze: `httpx`, `selectolax`, `langdetect`, `openai` (inizialmente `anthropic`, sostituito su richiesta di Matteo)
- minimizzazione degli esclusi: restano solo handle, motivo, evidenza e data; i loro post si cancellano

**Test richiesti.**
- Regex di management, di provider email personali e di contatto "non del creator": almeno 3 casi positivi e 3 negativi ciascuna.
- Parola di management senza contatto → non `represented`.
- "Per collaborazioni scrivi a …@gmail.com" → `independent`.
- Molte sponsorizzazioni → mai escluso.
- Email sul dominio del creator → `independent`. Dominio marcato come agenzia in `domains` → `represented`.
- Dominio già classificato → zero chiamate LLM (contatore). Errore di crawl → niente cache.
- Roster: estrazione degli handle da un HTML di fixture.
- Esclusi: nessun campo oltre quelli ammessi, post cancellati.
- Idempotenza di `prefilter`, `enrich` e `agency` (contatori su wrapper Apify e LLM).

**Risultato verificabile.** Un report sui creator di M1 con:
- conteggi per motivo di esclusione;
- l'elenco dei `represented` con la loro evidenza;
- un controllo a mano di almeno 10 casi, o di `tests/golden/` se è già pronto;
- la quota di `unknown`.

**Cosa NON fa.**
- Niente metriche e niente classificazione dei contenuti.
- Non ripete il controllo agenzia quando cambia la bio (M3).
- Non legge le risposte dallo Sheet (M5).
- Le pagine roster generate con JavaScript non vengono lette: le elenco nel report, senza browser headless.

**Esito (2026-12-02).** Vedi `docs/reports/m2-prefilter-agenzia.md`:
- 29 creator su 132 passano il prefilter; all'agency check sono 5 `independent` e 24 `unknown`, con 1 escluso via roster;
- costo 2,01 USD;
- resta aperta una domanda (Linktree).

---

## M3 — Metriche e snapshot

**Obiettivo.** Implementare `agency_checked → measured`. Il codice calcola le metriche sui post salvati e scrive uno snapshot a ogni lettura del profilo.

**File/moduli.**
- `gtm/metrics.py`: ER mediano, view mediane dei reel / follower, post a settimana, giorni dall'ultimo post, ER sponsorizzati / organici, quota di sponsorizzati, crescita follower a 30 giorni
- `gtm/enrich/profile.py`: scrive uno snapshot (follower, seguiti, post, hash di bio + email + link) a ogni lettura del profilo
- ricontrollo agenzia quando l'hash cambia (la transizione `agency_checked → enriched` e `gtm agency --recheck` esistono già, dal follow-up di M2)
- `gtm/purge.py` e comando `purge`: esclusi dopo 6 mesi, post di chi non è in shortlist dopo 30 giorni
- `config/filters.yaml`: marcatori di sponsorizzazione (`#adv`, `codice`, `sconto`…)

**Test richiesti.**
- Ogni metrica su fixture con valori calcolati a mano, inclusi i reel senza view.
- Con meno di 2 snapshot la crescita vale null, non zero.
- Marcatori di sponsorizzazione: almeno 3 casi positivi e 3 negativi.
- Hash cambiato → il creator torna al controllo agenzia. Hash invariato → nessuna azione.
- Purge: cancella solo le righe scadute e mai un creator con un codice assegnato.
- Idempotenza di `metrics`.

**Risultato verificabile.** La tabella delle metriche per i creator di M2, con 5 creator ricontrollati a mano su Instagram.

**Cosa NON fa.** Niente LLM, niente score e niente commenti (i commenti servono solo alla shortlist, M4).

---

## M4 — Classificazione LLM e score

**Prerequisito.** `tests/golden/`: circa 30 profili etichettati a mano (fit sì/no, agenzia sì/no), spec §15.3.

**Obiettivo.** Implementare `measured → classified → scored → shortlisted | parked`. L'LLM restituisce campi con citazioni verificate e il codice calcola lo score.

**File/moduli.**
- `gtm/classify/llm.py` e `config/prompts/classify_v1.md`: `niche_fit`, `topics`, `brand_safety`, `competitor_promos`, `accepts_collabs`, `format_fit`, ognuno con `post_id` ed estratto
- validazione pydantic dell'output: un estratto che non si trova nell'input (confronto che ignora maiuscole e accenti) rende il campo non provato
- `gtm/score.py` e `config/scoring.yaml`: pesi, penalità, recenza delle promo dei concorrenti, ER normalizzato per fascia di follower, taglio della shortlist
- `gtm/enrich/comments.py`: circa 50 commenti per ogni creator in shortlist (decisione M1, per costo), salvati in `comments_sample` solo come aggregati
- `scores` salva la versione di config e prompt; `runs` salva il costo LLM

**Test richiesti.**
- Citazione assente o inventata → campo scartato. Citazione con maiuscole o accenti diversi → accettata.
- Score: pesi e penalità; brand safety a rischio fuori dalla shortlist; a parità di score `independent` prima di `unknown`.
- Commenti: nessun autore e nessun testo salvato, solo aggregati.
- Idempotenza: rilanciare `classify` o `score` non richiama l'LLM e non duplica righe. Una modifica a `scoring.yaml` produce una nuova riga di score senza riclassificare.
- Prefiltri e filtro agenzia misurati su `tests/golden/` dentro pytest (sono deterministici).

**Risultato verificabile.** Un report su `tests/golden/` con:
- la matrice di confusione per fit e agenzia;
- la precisione della shortlist;
- il costo LLM per creator.

La classificazione gira con chiamate reali; il suo output viene salvato come fixture per i test di regressione dello score.

**Cosa NON fa.** Niente Sheet e niente bozze.

---

## M5 — Sync Sheet e bozze del primo messaggio

**Obiettivo.** Generare una bozza per ogni creator in shortlist e implementare `shortlisted → synced` verso lo Sheet. Lo script non modifica mai le colonne umane e non invia nulla.

**File/moduli.**
- `gtm/outreach/draft.py` e `config/prompts/draft_v1.md`: bozza salvata in `outreach`. Requisiti:
  - 3–4 righe;
  - cita un post reale, con citazione verificata;
  - niente link;
  - proposta di codice sconto + commissione;
  - domanda sul management per gli `unknown`.
- `gtm/sheet/sync.py`: upsert per `creator_id`, colonne dello script A–P, colonne umane da Q in poi, tab `Shortlist`, `In corso`, `Attivi`, `Run log`
- una risposta "ha agenzia" letta dallo Sheet porta il creator a `excluded` (richiede una transizione nuova)
- `gtm/cli.py`: `draft`, `sync`
- dipendenza `gspread`
- `.env.example`: credenziali Google e id dello Sheet

**Test richiesti.** Con un foglio finto in memoria:
- Una seconda sync non duplica righe.
- Una modifica a una colonna umana sopravvive alla sync.
- "Ha agenzia" nello Sheet → il creator diventa `excluded` nel DB, con evidenza.
- Bozza senza URL, con una citazione presente nei post del creator, con la domanda sul management solo per gli `unknown`.
- Bozza già generata → nessuna nuova chiamata LLM.

**Risultato verificabile.** Uno Sheet di test popolato. Dopo una modifica manuale a una colonna umana e una nuova sync, la modifica è ancora lì.

**Cosa NON fa.** Non invia DM, email o follow. Non programma follow-up. Non gestisce i codici (M7).

---

## M6 — Discovery a cursori, espansione da profili simili

**Obiettivo.** Scoperta continua senza ripagare gli stessi post: un cursore per hashtag scava verso i post più vecchi, l'espansione parte da shortlist e attivi.

**File/moduli.**
- `gtm/sources/hashtag.py`: cursore in `source_cursors`
- `gtm/sources/related.py`, con tre fonti:
  - coautori delle collab (`coauthorProducers`): il profile scraper non dà i related profiles (M1), niente actor dedicato;
  - account taggati e menzionati nei post;
  - commentatori ricorrenti che sono a loro volta creator.
- `report`: rendimento per fonte (`source_hits` → shortlist → attivi)

**Test richiesti.**
- Il cursore avanza e riprende dopo un'interruzione.
- Un hashtag esaurito non viene richiamato.
- L'espansione non crea duplicati.
- Due run consecutivi non ripetono chiamate (contatore).

**Risultato verificabile.**
- Due `discover` consecutivi sullo stesso hashtag, con la % di post nuovi.

**Cosa NON fa.** Non programma esecuzioni automatiche: ogni stage lo lanci tu a mano. Non cambia score né filtri. Non salva i commentatori sotto la soglia follower.

---

## M7 — Report codici creator

**Bloccata** finché non verifichi cosa supportano backend e paywall: serve la catena `creator → codice → riscatti → abbonamenti → rinnovi/rimborsi` (spec §11, §15.4).

**Obiettivo.** Un report mensile per creator con riscatti, trial, abbonati paganti, revenue netta, retention a 30 e 60 giorni e commissione dovuta. I creator che convertono diventano seed per l'espansione.

**File/moduli.**
- `gtm/report.py`
- import in sola lettura da file o API verso `conversions`
- lettura della colonna "codice" dallo Sheet verso `codes`
- revisione dello schema di `conversions` (in M0 è una bozza)

**Test richiesti.**
- Import idempotente: lo stesso file importato due volte non crea duplicati.
- Commissione calcolata tenendo conto dei rimborsi.
- Retention su dati di fixture.

**Risultato verificabile.** Il report di un mese su un export reale.

**Cosa NON fa.** Non importa codice e non accede al DB di Olivia. Non esegue pagamenti.
