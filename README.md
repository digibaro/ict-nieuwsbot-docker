# ict-nieuwsbot

Haalt dagelijks of wekelijks ICT-nieuws op uit RSS/Atom-feeds, laat Claude er
een Nederlands overzicht van schrijven en plaatst dat als bericht op WordPress.

- **Dagoverzicht**: hoogstens 8 onderwerpen uit de afgelopen 24 uur.
- **Weekoverzicht**: hoogstens 12 onderwerpen uit de afgelopen 7 dagen; de
  belangrijkste 5 uitgebreid, de rest kort onder "Verder in het nieuws".
- Nieuws dat meerdere bronnen brengen, ook Nederlands en Engels door elkaar,
  wordt samengevoegd tot één onderwerp met alle bronnen erbij.
- Titels als *Dagoverzicht 21/12: Nederland wil KYC-plicht voor hosters, …*

## Hoe het werkt

```
feeds ─▶ fetch ─▶ select ─▶ group ─▶ summarize ─▶ linkcheck ─▶ render ─▶ publish
                    │                    │                                 │
                 geheugen            Claude API                      WordPress REST API
               (SQLite)
```

| Stap | Wat er gebeurt |
|---|---|
| **fetch** | Alle feeds uit `config/sources.yaml` ophalen; een falende feed wordt overgeslagen. |
| **select** | Al geplaatste artikelen overslaan; artikelen over hetzelfde nieuws samenvoegen (fuzzy titelvergelijking); scoren op bronweging en aantal bronnen; kandidaten verdelen over de bronnen. |
| **group** | Claude groepeert op titel artikelen over hetzelfde nieuwsfeit, ook over talen heen. Faalt dit, dan gaat de run door zonder. |
| **summarize** | Eén Claude-aanroep schrijft het overzicht als JSON (gevalideerd). Controles: alleen bronlinks uit de invoer, hoogstens de helft security-nieuws, geen lange letterlijk overgenomen passages, tags uit een vaste lijst. |
| **linkcheck** | Dode bronlinks (404/410) eruit. |
| **render** | HTML met inhoudsopgave, kop per onderwerp en bronlinks eronder. |
| **publish** | Bericht plaatsen via de WordPress REST API, met categorie, tags, slug en uittreksel. |

Een artikel wordt pas als verwerkt onthouden na een geslaagde publicatie.
Dag- en weekoverzicht hebben elk een eigen geheugen, en per soort wordt er
hoogstens één bericht per dag geplaatst.

### Bronnen

Tweakers, Computable, Security.NL, The Register, Ars Technica, The Verge,
Bleeping Computer en The Hacker News. Toevoegen of wegen in
`config/sources.yaml`.

## Wat je nodig hebt

- Een **Claude API-sleutel** ([console.anthropic.com](https://console.anthropic.com)).
- Een **WordPress-site** met de REST API aan, en een gebruiker met:
  - de rol **Redacteur** (Editor) of hoger: een Auteur mag geen nieuwe tags of
    categorieën aanmaken;
  - een **applicatiewachtwoord** (Gebruikers → Profiel → Applicatiewachtwoorden;
    24 tekens).
- **Python 3.11+** of **Docker**.

## Installeren

```bash
git clone https://github.com/digibaro/ict-nieuwsbot-docker.git
cd ict-nieuwsbot-docker
cp .env.example .env      # vul ANTHROPIC_API_KEY, WP_URL, WP_USER, WP_APP_PASSWORD in
```

`.env` staat in `.gitignore` en `.dockerignore` en komt nooit in git of in de
image.

### Als Python-script

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock .
.venv/bin/nieuwsbot run --dry-run          # proef: HTML naar output/, niets geplaatst
```

### Met Docker Compose

```bash
docker compose build daily
docker compose run --rm daily run --frequency daily --dry-run   # proef
docker compose run --rm daily                                   # dagoverzicht plaatsen
docker compose run --rm weekly                                  # weekoverzicht plaatsen
```

Geheugen en logs staan in de volumes `nieuwsbot-data` en `nieuwsbot-logs`.
`config/` en `prompts/` worden read-only gekoppeld: aanpassen kan zonder
opnieuw te bouwen. `docker compose up` start bewust niets.

Zonder Compose:

```bash
docker build -t ict-nieuwsbot .
docker run --rm --env-file .env \
  -v nieuwsbot-data:/app/data -v nieuwsbot-logs:/app/logs \
  ict-nieuwsbot run --frequency daily
```

## Gebruik

```bash
nieuwsbot run                         # volgens config.yaml (standaard: daily)
nieuwsbot run --frequency weekly      # weekoverzicht
nieuwsbot run --dry-run               # niets plaatsen, HTML naar output/
nieuwsbot run --status draft          # deze keer als concept plaatsen
nieuwsbot run --force                 # ook als er vandaag al een bericht is
nieuwsbot reset --frequency daily     # geheugen wissen (daily | weekly | all)
nieuwsbot media-upload logo.jpg       # uitgelichte afbeelding uploaden
```

Bij het script: `.venv/bin/nieuwsbot …`; bij Compose:
`docker compose run --rm daily …`.

Exitcodes: `0` gelukt (of niets te doen), `1` run mislukt, `2` configuratiefout
(bijv. ontbrekende sleutel).

### Inplannen met cron

```cron
# Script
0 7 * * *  cd /pad/naar/ict-nieuwsbot && .venv/bin/nieuwsbot run --frequency daily  >> logs/cron.log 2>&1
0 8 * * 1  cd /pad/naar/ict-nieuwsbot && .venv/bin/nieuwsbot run --frequency weekly >> logs/cron.log 2>&1

# Docker Compose
0 7 * * *  cd /pad/naar/ict-nieuwsbot && docker compose run --rm -T daily
0 8 * * 1  cd /pad/naar/ict-nieuwsbot && docker compose run --rm -T weekly
```

Laat de bot maar op één machine draaien: de controle op één bericht per dag
werkt alleen binnen één database.

## Instellingen

`config/config.yaml` (belangrijkste):

| Instelling | Standaard | Betekenis |
|---|---|---|
| `frequency` | `daily` | Standaardsoort als `--frequency` ontbreekt |
| `max_items` | 8 / 12 | Hoogstens zoveel onderwerpen (daily / weekly) |
| `claude.model` | `claude-opus-5-5` | Model voor het overzicht |
| `grouping.enabled` | `true` | Titelgroepering met Claude |
| `selection.max_security_share` | `0.5` | Hoogstens dit deel security-nieuws |
| `selection.max_copied_words` | `20` | Langste toegestane letterlijk overgenomen reeks |
| `layout.title_labels` | Dagoverzicht / Weekoverzicht | Begin van de titel |
| `wordpress.status` | `publish` | `draft` om eerst zelf te controleren |
| `wordpress.category`, `tags` | ICT-nieuws; ICT, nieuws | Vaste categorie en tags |
| `wordpress.featured_media` | leeg | Id van een uitgelichte afbeelding (via `media-upload`) |
| `allowed_tags` | 24 tags | Claude kiest extra tags alleen hieruit; leeg = vrij |
| `keep_english_terms` | lijst | Vaktermen die niet vertaald worden |
| `retention_days` | `30` | Geheugen van verwerkte artikelen |

De instructies voor Claude staan in `prompts/samenvatting.md` en
`prompts/groeperen.md`.

## Problemen oplossen

| Melding | Oorzaak |
|---|---|
| `Ontbrekende sleutel(s) in .env` | `.env` ontbreekt of is niet volledig ingevuld. |
| `401 incorrect_password` | Applicatiewachtwoord hoort niet bij `WP_USER`, of is geen 24 tekens. |
| `403 rest_cannot_create` | De gebruiker mag geen tags/categorieën aanmaken: geef de rol Redacteur, of maak ze zelf aan. |
| `geblokkeerd door de firewall van de webserver` | Een firewall op de host (bijv. ModSecurity) keurt de inhoud af. De HTML staat in `output/…-niet-gepubliceerd.html`. |
| `Er is vandaag al een … bericht geplaatst` | Bedoeld; gebruik `--force` om toch te plaatsen. |

Logs staan in `logs/nieuwsbot.log` (geroteerd, maximaal ~6 MB), inclusief het
tokengebruik per Claude-aanroep. Sleutels worden in de logs gemaskeerd.

## Ontwikkelen

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Tests gebruiken opgenomen voorbeeldfeeds en een nagebootste Claude- en
WordPress-API; echte netwerkverbindingen zijn in de tests geblokkeerd. Zie
`CLAUDE.md` voor de projectregels en hoe je `requirements.lock` bijwerkt.
