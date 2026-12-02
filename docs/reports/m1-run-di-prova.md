# M1 — Run di prova Apify

Data: 2026-12-02 · Branch: `feat/m1` · Dati grezzi: `data/raw/2026-12-02/` (non in git) · DB: `data/leads.db`

## In breve

- **Costo totale: 6,09 USD**, di cui 0,07 USD di sonde. È la somma esatta dei run sul conto Apify e coincide con la billing del ciclo.
- **Discovery: 500 post → 326 creator unici, 1,15 USD.** Hashtag e menzioni non restituiscono follower né bio, quindi il prefilter ha bisogno di uno scrape del profilo.
- **Mancano due campi su cui la spec contava:** l'**email business** (0/50 profili) e i **related profiles**. Vedi le domande in fondo.
- **Solo #ricettefit porta creator italiani.** #deficitcalorico porta Spagna e America Latina, #mealprep è internazionale, gli account globali di Yazio e MyFitnessPal non danno nessun italiano. Sul campione di 50, solo 4 superano Italia + 4k–120k follower + attività recente, tutti da #ricettefit (4 su 10).
- **Il costo dominante è l'enrich dei post** (2,30 USD ogni 1.000 post con il dettaglio necessario per le view dei reel). Ai volumi della spec la stima è di circa 260 USD al mese, circa 135 USD con le leve indicate sotto.

## Cosa è stato lanciato

| Passo | Input | Note |
|---|---|---|
| Sonde | 6 run da 2–7 item | Servivano a vedere i campi reali prima di scrivere i parser |
| `gtm discover` | 3 hashtag (`ricettefit`, `mealprep`, `deficitcalorico`) + 2 brand (`yazio`, `myfitnesspal`), 100 post per query | Hashtag Scraper per gli hashtag, Mentions Scraper per i post che taggano il brand |
| `gtm enrich --handles` | 50 creator: 10 per query, estratti a caso (`random.Random(42)`) | Profilo con sezione "about" + ultimi 40 post con `detailedData` |

Lo status dei creator non è cambiato: restano tutti `discovered` (come previsto per M1).

## Costi

I prezzi sono quelli del tier BRONZE (piano STARTER). Tutti gli actor sono pay-per-event: il compute è incluso nel prezzo, e lo storage del ciclo vale meno di 0,002 USD.

| Actor | Run | Item | Costo finale | USD / 1.000 item |
|---|---|---|---|---|
| `apify/instagram-hashtag-scraper` | 3 | 300 | 0,690 | 2,30 |
| `apify/instagram-tagged-scraper` (Mentions) | 2 | 200 | 0,460 | 2,30 |
| `apify/instagram-profile-scraper` + about | 1 | 50 | 0,415 | 8,30 (2,30 + 6,00 per l'about) |
| `apify/instagram-post-scraper` `detailedData` | 1 | 1.937 (1.933 post + 4 errori) | 4,455 | 2,30 (1,50 + 0,80 per il dettaglio) |
| Sonde | 6 | 25 | 0,067 | — |
| **Totale** | **13** | | **6,087** | |

**Verifica contro la billing.** Il totale del ciclo Apify (`PAID_ACTORS_PER_EVENT`) vale 6,0872 USD, cioè la somma esatta dei 13 run.

**Bug trovato e corretto nel wrapper.** In `runs` erano registrati 5,99 USD, lo 0,7% in meno della billing. A fine run Apify addebita gli eventi a rate: quattro run sono stati letti a 90 eventi su 100, o a 49 su 50. Ora il wrapper aspetta un evento addebitato per ogni item, contando anche gli item di errore, che vengono addebitati. Commit `c47be2a`, coperto da test.

**Da sapere:** i profili non trovati e le pagine private si pagano come item normali.

## Campi restituiti

### Discovery (hashtag + menzioni, 500 post)

Ogni post ha `ownerUsername`, `ownerId`, `caption`, `timestamp`, `hashtags`, `likesCount`, `commentsCount`, `productType` (`clips` = reel), `paidPartnership` e `videoPlayCount` (sui reel).

**Non ci sono follower, bio o categoria dell'autore**, quindi il prefilter non si può fare con i soli dati della discovery.

### Profilo (50 su 50 trovati)

| Campo | Presente |
|---|---|
| `followersCount`, `followsCount`, `postsCount` | 50/50 (100%) |
| `biography` | 49/50 (98%) |
| `externalUrl` (link in bio) | 37/50 (74%) |
| `businessCategoryName` | 23/50 (46%) |
| `isBusinessAccount` = true | 7/50 (14%) |
| `verified` = true | 20/50 (40%), probabilmente Meta Verified a pagamento: non indica la dimensione |
| `private` = true | 0/50 |
| `latestPosts` (12 post: data, caption, like, commenti; **senza view**) | 50/50 (100%) |
| `about.country` (solo con l'about, +0,006 USD a profilo) | 50/50 (100%), di cui 3 "Not shared" |
| **Email business** | **0/50: il campo non esiste nell'output** |
| Email scritta nella bio (regex) | 10/50 (20%) |
| **Related profiles** | **assente dall'output** |

Distribuzione dei follower: mediana 27k; 12 sotto i 4k, 24 tra 4k e 120k, 14 sopra i 120k. Attivi (ultimo post da 30 giorni o meno): 48/50.

### Post (1.933 su 50 creator)

| Campo | Presente |
|---|---|
| `productType` | 100%: reel 62%, caroselli 26%, foto 12% |
| `videoPlayCount` sui reel | **1.206/1.206 (100%)**: la metrica principale della spec è disponibile |
| `likesCount` ≥ 0 | 89%. **11% vale -1 (like nascosti)**: salvato come NULL, non come zero |
| `commentsCount` ≥ 0 | 100% |
| `caption`, `timestamp` | 100% |
| `hashtags` / `mentions` / `taggedUsers` | 74% / 27% / 31% |
| `paidPartnership` | presente sul 100% dei post, vero solo sull'1,2% (23) |
| Marcatori `#adv` / `codice` / `sconto` in caption | 1,8% (35) |
| Post in collab (`coauthorProducers`, owner diverso) | 2,9% (56) |

Post per creator: mediana 40, minimo 6 (5 creator ne hanno meno di 40).

**Bug trovato e corretto nel parser.** I 56 post in collab venivano scartati, perché `ownerUsername` è il coautore, e sono proprio quelli con i brand. Ora si attribuiscono al profilo richiesto (`inputUrl`). Commit `8aa134f`. I post sono stati ricaricati dal dump senza ripagarli: ora sono 1.933 in DB.

## Rendimento per fonte

Campione di 10 creator per query:

| Query | Post | Autori unici | Caption in italiano (proxy) | In Italia | 4k–120k | Passano tutti e tre i filtri |
|---|---|---|---|---|---|---|
| #ricettefit | 100 | 60 | 89% | 8/10 | 5/10 | **4/10** |
| #deficitcalorico | 100 | 90 | 21% | 0/10 (Spagna, Brasile, Cile) | 5/10 | 0/10 |
| #mealprep | 100 | 88 | 2% | 0/10 (USA in testa) | 7/10 | 0/10 |
| @yazio | 100 | 31 | 2% | 0/10 (Germania in testa) | 5/10 | 0/10 |
| @myfitnesspal | 100 | 59 | 1% | 0/10 (USA, UK) | 2/10 | 0/10 |

"Tutti e tre" significa in Italia, tra 4k e 120k follower, e attivo negli ultimi 30 giorni. Il proxy della lingua è grezzo: conta le caption con almeno 3 parole italiane comuni.

Quello che emerge:
- Contano gli hashtag in **italiano non condiviso** con altre lingue. "deficitcalorico" è identico allo spagnolo "déficit calórico".
- I brand esistono solo come account globali: niente `yazio_it` o `myfitnesspal_it`. I loro tag non portano italiani. Non conviene scavarli senza un filtro per lingua.
- La lingua della caption del post di discovery predice bene il paese (89% contro 8/10 su #ricettefit) ed è **gratis**, perché il dato è già scaricato. Filtrare lì, prima di pagare lo scrape del profilo, evita di spendere sugli stranieri.

## Risposta: dove fare il prefilter

La discovery non dà follower né bio, quindi serve uno scrape del profilo prima del prefilter. Propongo:

1. **`discover`**: come ora, con in più un filtro gratuito per lingua sulla caption del post (`langdetect`, previsto in M2). Chi non passa non viene mai pagato.
2. **`prefilter`**: scrape del profilo (2,30 USD ogni 1.000) e poi i filtri:
   - follower;
   - ultimo post e lingua di bio + 12 `latestPosts`, che sono gratis con il profilo;
   - paese, se si tiene la sezione about;
   - roster e regex della bio.
3. **`enrich`**: solo i 40 post `detailedData` + il crawler del link in bio.

La status machine non cambia.

## Stima del costo mensile (volumi della spec §1)

| Voce | Volume | Ipotesi | USD / mese |
|---|---|---|---|
| Discovery | ~7.700 post | 0,65 creator nuovi per post, come in M1 (calerà con le sovrapposizioni) | ~18 |
| Profili prima del prefilter | 5.000 | senza about (con about: ~42) | ~12 |
| Post per l'enrich | 1.500 creator × 40 | `detailedData` | ~138 |
| Commenti della shortlist | 200 creator × 200 commenti | 2,30 USD ogni 1.000 commenti | ~92 |
| **Totale** | | | **~260** (~290 con about) |

Le leve, ognuna con il suo effetto:
- **24 post invece di 40:** l'enrich passa da 138 a ~83.
- **50 commenti invece di 200:** i commenti passano da 92 a ~23.
- **Filtro lingua sulla caption prima del profilo:** si pagano meno profili.

Con le prime due leve si arriva a **~135 USD al mese**.

La resa italiana pesa più del prezzo. Con hashtag misti, 1 creator su 12 supera i filtri di base; con soli hashtag italiani, 4 su 10 sul nostro campione. Quindi a parità di creator utili la discovery deve puntare su hashtag italiani, non su un volume più alto.

## Note per le prossime milestone

- **M2:** il roster e la regex della bio funzionano: la bio c'è al 98%. Per il controllo "email su dominio di agenzia" serve una fonte di email: vedi la domanda 1.
- **M3, post fissati:** `skipPinnedPosts` non li esclude tutti (9 su 1.933 hanno `isPinned`). Serve una colonna `is_pinned`, da ricavare dal dump senza ripagare, per escluderli dalle metriche.
- **M3, ER:** con l'11% di like nascosti va calcolato solo sui post con like visibili.
- **M4:** `paidPartnership` (1,2%) e i marcatori in caption (1,8%) sono rari. `accepts_collabs` si deve basare anche su caption, menzioni e collab con i brand.
- **M6:** mancano i related profiles. Si possono usare i coautori delle collab, i tag (31% dei post) e le menzioni (27%).

## Domande aperte

1. **Email business.** L'actor non la restituisce. Proposta: usare come "email business" quella trovata nella bio (20% dei profili) o nel link in bio (crawler di M2), con le stesse regole di dominio della spec. In alternativa si valuta un actor che la estragga (costo da verificare).
2. **Related profiles.** Non ci sono. Proposta per M6: espansione da coautori delle collab, account taggati e menzionati, senza un actor dedicato.
3. **Discovery in italiano.**
   - Proposta: tenere solo hashtag in italiano non condiviso con lo spagnolo. Togliere #deficitcalorico e #mealprep e ricontrollare il resto della lista (#dietaflessibile, #nutrizione…).
   - Aggiungere il filtro lingua gratuito sulla caption.
   - Per i concorrenti: tenerli solo con il filtro lingua, oppure sospenderli finché non si trova un segnale italiano.
4. **Prefilter con scrape del profilo**, come descritto sopra. Va bene? La sezione about (paese) si tiene? Costa +0,006 USD a profilo, circa +30 USD al mese, ed è l'unico segnale diretto di paese.
5. **Leve di costo:** 40 o 24 post per creator? 200 o 50 commenti per la shortlist?

## Decisioni (2026-12-02)

Matteo ha accettato tutte le proposte. Spec, CLAUDE.md, milestone e config sono aggiornati di conseguenza.

1. **Email business** = quella trovata in bio o nel link in bio, con le regole di dominio della spec.
2. **Related profiles (M6)**: espansione da coautori delle collab, account taggati e account menzionati. Niente actor dedicato.
3. **Discovery**:
   - restano solo gli hashtag in italiano non condiviso (`ricettefit`, `ricetteproteiche`, `colazionefit`, `dietaflessibile`, `nutrizione`);
   - filtro lingua gratuito sulla caption in M2;
   - i concorrenti restano, filtrati per lingua.
4. **Prefilter** con scrape del profilo e sezione about (paese).
5. **Leve di costo**: 24 post per creator, 50 commenti per la shortlist. Stima: ~135 USD al mese, ~165 con l'about.
