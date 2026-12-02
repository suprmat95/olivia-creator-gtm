# M2 — Prefilter e filtro agenzia

Data: 2026-12-02 · Branch: `feat/m2` · Dati: `data/leads.db`, `data/raw/2026-12-02/` · Revisione a mano: `data/m2_review.csv` (non in git: contiene handle e bio)

## In breve

- **Funnel sui 326 creator scoperti in M1:**
  - il filtro lingua sulla caption ne toglie 194 senza pagare nulla;
  - 132 arrivano al prefilter e **29 passano**;
  - 29 vengono arricchiti;
  - all'agency check: **5 `independent`, 24 `unknown`**. In questa fase non si esclude nessuno: l'unico creator in un roster era già stato escluso, gratis, dal prefilter.
- **Costo M2: 2,01 USD** (profili 0,67, post 1,32, account menzionati 0,01). LLM: 0 USD, perché nessun dominio andava classificato. I run Apify coincidono al centesimo con la billing.
- **Roster:** 204 talent da 9 agenzie, più 7 account delle agenzie stesse.
- **Tutti i 29 creator arrivati in fondo vengono da #ricettefit** (uno anche da #deficitcalorico): conferma la decisione di M1 sugli hashtag solo italiani.
- **L'83% resta `unknown`.** L'email del creator non si trova quasi mai:
  - Linktree blocca le nostre richieste (4 su 4);
  - l'actor non restituisce l'email del pulsante contatti di Instagram.

  Come previsto dalla spec, gli `unknown` restano nei risultati e la bozza chiede del management.

## Funnel

| Passo | In | Out | Esclusi | Costo USD |
|---|---|---|---|---|
| Filtro lingua sulle caption M1, retroattivo (vedi sotto) | 276 senza profilo | 82 | 194 tolti | 0 |
| `gtm roster` | 9 agenzie | 204 talent | — | 0 |
| `gtm prefilter` | 132 | 29 | 103 | 0,672 |
| `gtm enrich` | 29 | 29 | — | 1,325 |
| `gtm agency` | 29 | 29 | 0 | 0,009 |

## Filtro lingua in discovery

Con le soglie in `filters.yaml` (30 lettere, probabilità 0,85), sulle caption dei dump M1:

| Fonte | Caption italiane | Incerte | Straniere |
|---|---|---|---|
| #ricettefit | 100 | 0 | 0 |
| #deficitcalorico | 5 | 12 | 83 (spagnolo, portoghese) |
| #mealprep | 0 | 10 | 90 |
| @yazio / @myfitnesspal | 2 / 0 | 6 / 13 | 92 / 87 |

Una caption incerta non esclude mai.

I 276 autori M1 ancora senza profilo sono stati ripassati con lo stesso filtro: 194 avevano solo caption straniere e sono stati tolti dal DB, perché il `discover` di M2 non li avrebbe mai inseriti. Così il prefilter ha pagato 81 profili invece di 276.

## Roster delle agenzie

| Agenzia | Talent letti | Come |
|---|---|---|
| Show Reel Factory | 47 | pagine dei singoli talent |
| Stardust | 32 | pagine dei singoli talent |
| Hoopygang | 30 | handle nella pagina roster |
| Zenzero | 26 | pagine dei singoli talent |
| Amagency | 25 | handle nella pagina roster |
| DDF | 22 | handle nella pagina roster |
| Power Talent Agency | 16 | pagine dei singoli talent |
| mm studio | 4 | handle nella pagina roster |
| Gotha | 2 | in pagina ci sono solo 2 handle su 8 talent |

- Gli account delle agenzie (`power_talent_agency`, `showreel_factory`…) sono in `accounts` come agenzia: una loro menzione in bio esclude.
- Tra i creator scoperti, **1 era in un roster (Zenzero)** ed è stato escluso dal prefilter senza pagarne il profilo.
- Non coperte: le agenzie con roster in JavaScript o in PDF, elencate in `agency.yaml`.

## Prefilter

| Motivo | Creator | Evidenza |
|---|---|---|
| `followers` | 72 | 35 sotto 4k, 37 sopra 120k |
| `not_italian` | 27 | sempre paese e lingua stranieri insieme (Cile, USA, Argentina, Brasile, Germania…) |
| `inactive` | 2 | ultimo post a ottobre/inizio novembre |
| `agency_roster` | 1 | roster Zenzero |
| `not_found` | 1 | profilo non più esistente (addebitato comunque) |
| **passano** | **29** | 27 in Italia, 1 dall'Australia e 1 dagli USA che scrivono in italiano (regola "paese **o** lingua") |

Follower dei 29: da 4,6k a 117k, media 39k.

**Minimizzazione:** i 103 esclusi conservano solo handle, id IG, motivo, evidenza e date. Nessun post rimasto. Il trigger di V2 lo garantisce per qualunque percorso di esclusione.

## Enrich

- **Post:** 24 creator × 24 post `detailedData`, 1,32 USD. I 5 creator già arricchiti in M1 non sono stati ripagati.
- **Link in bio:** 19 creator ne hanno uno. 15 pagine lette, 4 bloccate da Linktree con 403. Email trovate nella pagina: 2.
- **Bug trovato e corretto:** l'actor restituisce `""` per "nessun link", e 2 profili risultavano "url non valido". Ora `""` vale "nessun link" (test aggiunto).

## Agency check

| Esito | Creator | Fonte |
|---|---|---|
| `independent` | 5 | email su provider personale: 3 dalla bio, 2 dal link in bio |
| `unknown` | 24 | nessun segnale |
| `represented` | 0 in questa fase | (1 già escluso al prefilter via roster) |

- **Account menzionati in bio:** 4 controllati (2 brand, 2 persone), nessuno è un'agenzia. L'actor non ha restituito la categoria Instagram per nessuno dei 4, nemmeno per il brand. Contano quindi soprattutto le parole chiave nella bio.
- **Domini classificati con l'LLM:** 0. Tutte le email trovate erano su provider personali, quindi la chiave Anthropic non è ancora servita.

**Controllo a mano, 30 casi** (i 29 arrivati in fondo più l'escluso per roster):
- Nessuna esclusione sbagliata. L'escluso è davvero nel roster Zenzero.
- I 5 `independent` hanno davvero email gmail/hotmail.
- **Nessun segnale perso.** Nessuna bio degli `unknown` contiene management, mgmt, agenzia o booking. Quasi tutte dicono "scrivimi in DM per collab", oppure hanno l'email solo nel pulsante contatti, che l'actor non dà.
- **Per M4:** almeno 5 dei 29 hanno il profilo tipico del network marketing o dei programmi con claim aggressivi ("-14 kg persi", "Partner.Co", "wellness multibrand", "analisi gratuita"). Il `brand_safety` della classificazione li deve intercettare.
- 3 bio riportano "in elenco AGCOM": è il registro AGCOM degli influencer. Non è un segnale di agenzia.

## Costi e billing

| Run | USD |
|---|---|
| Profili prefilter (50 + 31) | 0,672 |
| Post (576) | 1,325 |
| Account menzionati (4) | 0,009 |
| **Totale M2** | **2,006** |

- Eventi actor del ciclo Apify: 8,0935 USD = M1 (6,0872) + M2 (2,0063), al centesimo. Il fix del costo fatto in M1 funziona.
- In più ci sono 0,03 USD di storage Apify (code e dataset lasciati sul conto per qualche giorno). Non è un costo della pipeline. Si può azzerare cancellando lo storage di ogni run dopo averlo salvato in `data/raw/`; non è urgente.

## Limiti noti

1. **Linktree risponde 403** a una richiesta senza browser: non si leggono email e link di chi lo usa. Il blocco non va aggirato. Le alternative sono nelle domande.
2. **L'email del pulsante contatti di Instagram non arriva:** è il motivo principale dell'83% di `unknown`.
3. **Roster parziali:** Gotha pubblica 2 handle su 8; le agenzie in JavaScript o in PDF restano fuori.
4. **Categoria Instagram spesso assente** negli account menzionati.

## Sonda Linktree (2026-12-02, dopo la revisione)

Matteo ha chiesto di provare un actor Apify per Linktree. Scelto `memo23/biolink-scraper`: lavora senza login, legge Linktree, Beacons, Komi, link.me e altri servizi, e addebita a parte le email trovate. È configurato in `sources.yaml` con i suoi tetti.

- **Esito:** 4 pagine Linktree su 4 lette, con titolo e URL di ogni link. Sono le 4 che avevano risposto 403.
- **Costo:** 0,017 USD (0,005 a run + 0,003 a pagina + 0,002 per email trovata). Ai volumi della spec sono circa 300 pagine al mese, meno di 1 USD.
- **Email trovate:** 0 su 4. Nessun link "Management": su queste pagine il buco non nascondeva agenzie.
- **Utile per M4:** i titoli dei link riportano i codici sconto dei brand (Prozis, Women's Best, KoRo, Tsunami…). È un segnale diretto di `competitor_promos` e `accepts_collabs`.

**Integrato in `enrich`** (approvato da Matteo):
- le pagine del link in bio che rispondono 403 passano all'actor in un'unica chiamata per run, nello stesso formato di `link_page`;
- le 4 pagine della sonda sono state ricaricate dal dump senza ripagarle;
- test sul fixture ricavato dal dump reale.

## Sonda email del pulsante contatti (2026-12-02)

Actor `memo23/instagram-email-phone-scraper`. Dichiara "senza login né cookie" e in input non chiede credenziali Instagram, quindi rispetta la regola 2. Configurato con le email dei brand linkati spente (`includeThirdPartyContacts: false`). Eseguito sui 29 creator arrivati all'agency check: i 24 `unknown` più i 5 `independent` come controllo.

- **Costo:** 0,153 USD (0,002 a profilo + 0,005 per contatto trovato).
- **Controllo:** email trovata per 5 `independent` su 5, sempre identica alla nostra. Paese uguale al nostro in 25 casi su 29.
- **Sui 24 `unknown`:** 11 hanno un'email, quasi sempre dal pulsante contatti.
  - 9 sono su provider personale e 1 sul dominio del creator: passerebbero a `independent`.
  - **1 è su `jiffyagency.com`**, che in homepage si dichiara "agenzia di creator specializzata in Content Production e **Talent Management**": con la classificazione LLM il creator verrebbe escluso, correttamente. Jiffy non era nella lista delle agenzie: ora è tra quelle da controllare a mano, perché il roster non è leggibile.
  - 13 restano senza email.
- **Effetto atteso:** `unknown` dall'83% a circa il 45%, e un'agenzia trovata che altrimenti sarebbe passata come "da verificare".
- **Costo a regime:** circa 0,005 USD a creator arricchito, quindi circa 8 USD al mese ai volumi della spec.
- **Per M6:** l'actor ha anche un'opzione per trovare profili "simili" a un creator.

## Integrazione email del pulsante contatti e ricontrollo (2026-12-02)

Approvato da Matteo, insieme al passaggio da Anthropic a OpenAI per l'LLM.
- `enrich` chiede a `memo23/instagram-email-phone-scraper` i contatti di ogni creator che arricchisce. L'email del pulsante finisce in `business_email`, tutte le email con la loro fonte in `creators.contacts`.
- L'agency check le usa come le altre email.
- Schema v3: colonna `contacts`, minimizzazione estesa, transizione `agency_checked → enriched`.
- `gtm agency --recheck` ricontrolla chi è già passato.
- **LLM:** OpenAI `gpt-6-luna` per i domini (0,10 / 0,50 USD per milione di token) e `gpt-6.2-sol` per le bozze di M5. Chiave `OPENAI_API_KEY`.

**Ricontrollo dei 29**, con i contatti della sonda ricaricati dal dump:

| Esito | Prima | Dopo |
|---|---|---|
| `independent` (email personale) | 5 | 14 |
| `independent` (dominio proprio) | 0 | 1 |
| `unknown` | 24 | **13** |
| escluso per agenzia (email del pulsante su `jiffyagency.com`) | 0 | 1 |

`jiffyagency.com` è stato classificato come agenzia da `gpt-6-luna`, con la citazione verificata nel testo della homepage: "Gestiamo e coltiviamo talenti a 360°…". Costo LLM: 0,00014 USD.

**Costo mensile aggiornato:** circa 8 USD per i contatti e meno di 1 USD per Linktree, quindi la stima di M1 passa da circa 165 a circa 175 USD al mese.
