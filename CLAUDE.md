# ict-nieuwsbot

Python-tool die dagelijks of wekelijks ICT-nieuws ophaalt uit RSS/Atom-feeds,
het met de Claude API samenvat en vertaalt naar het Nederlands, en als bericht
op WordPress plaatst.

## Projectregels

### Werkwijze
- Grotere wijzigingen: eerst een plan, laten goedkeuren, dan pas code.
- Stap voor stap bouwen; na elke stap `pytest` draaien.

### Techniek
- Python 3.11+, `pyproject.toml`, src-layout (`src/nieuwsbot/`), pytest.
- Toegestane bibliotheken: feedparser, httpx, anthropic, pydantic, pyyaml,
  python-dotenv, rapidfuzz (en pytest voor tests). **Geen andere zonder overleg.**
- Instellingen uit `config/config.yaml` en `config/sources.yaml`;
  geheimen uitsluitend uit `.env` (sjabloon: `.env.example`).
- `.env`, `data/`, `logs/` en `output/` staan in `.gitignore`.

### Pijplijn (elke stap een eigen module in `src/nieuwsbot/`)
1. `fetch.py`: alle feeds uit `sources.yaml`; alleen items binnen
   `lookback_hours` (24 bij daily, 168 bij weekly). Een falende feed wordt
   gelogd en overgeslagen; de run gaat door.
2. `store.py`: SQLite in `data/nieuwsbot.db` met verwerkte URL's en runs.
   URL's worden pas als verwerkt opgeslagen na een geslaagde publicatie.
3. `select.py`: bekende URL's overslaan, items over hetzelfde onderwerp
   samenvoegen (rapidfuzz op titel), scoren op bronweging en aantal bronnen,
   `max_items × candidate_factor` kandidaten kiezen, verdeeld over de bronnen.
   - `group.py` (tussen fuzzy match en scoren): alleen titels naar Claude
     (effort low), dat groepeert artikelen over hetzelfde nieuwsfeit, ook NL+EN
     (`prompts/groeperen.md`). Optioneel (`grouping.enabled`); bij een fout gaat
     de run verder met alleen de fuzzy-groepen.
4. `summarize.py`: één call naar de Claude API met `prompts/samenvatting.md`;
   Claude voegt waar nodig verder samen en kiest maximaal `max_items` onderwerpen.
   Antwoord als JSON, gevalideerd met pydantic (`models.Samenvatting`:
   titel, inleiding, onderwerpen [kop, samenvatting, bronlinks], tags).
   Bij ongeldige JSON één keer opnieuw proberen. Bronlinks moeten in de invoer
   voorkomen.
   Controles na ontvangst: hoogstens `max_security_share` security-onderwerpen
   (veld `security` in het schema) en geen letterlijk overgenomen reeksen van meer
   dan `max_copied_words` woorden (`quality.py`; eerst opnieuw proberen, daarna
   onderwerp weglaten).
   - `linkcheck.py`: bronlinks controleren; alleen 404/410 telt als dood.
5. `render.py`: JSON naar WordPress-HTML (`<h2 id=…>` per onderwerp, bronlinks
   onder elk onderwerp, inhoudsopgave vanaf `layout.toc_min_topics`). Weekly:
   `layout.weekly_highlights` uitgebreid, de rest kort onder "Verder in het
   nieuws". Alle tekst escapen.
6. `publish.py`: `POST /wp-json/wp/v2/posts` met applicatiewachtwoord
   (basic auth); status, categorie en tags uit config; categorie en tags
   zoeken of aanmaken via de REST API. Ook slug, excerpt en (optioneel)
   `featured_media`.
7. `main.py`: CLI
   - `nieuwsbot run [--dry-run] [--frequency daily|weekly] [--status …] [--force]`:
     `--dry-run` post niets en schrijft de HTML naar `output/`; zonder `--force`
     wordt er per frequentie hoogstens één bericht per dag geplaatst.
   - `nieuwsbot reset --frequency daily|weekly|all [--yes]`: geheugen wissen.
   - `nieuwsbot media-upload <bestand>`: afbeelding uploaden voor `featured_media`.
   Verwerkte URL's ouder dan `retention_days` worden bij elke run opgeruimd.

### Prompt-eisen (prompts/samenvatting.md)
Nederlands, zakelijke toon, eigen woorden, geen letterlijke citaten langer dan
één zin, altijd bronvermelding met link, vaktermen uit `keep_english_terms`
niet vertalen. Tags kiest Claude uitsluitend uit `allowed_tags`
(afgedwongen als `enum` in het JSON-schema en nagefilterd); een lege lijst
betekent vrije tags.

### Kwaliteit en veiligheid
- Logging naar `logs/` en console; duidelijke foutmelding als een sleutel
  ontbreekt.
- Tests gebruiken opgenomen voorbeeldfeeds (`tests/fixtures/`) en een
  gemockte Claude- en WordPress-API. **Tests doen nooit echte netwerkcalls**
  (afgedwongen in `tests/conftest.py`).
- Standaard WordPress-status: `publish` (in `config/config.yaml`); berichten
  verschijnen direct op de site. Ontbreekt de instelling, dan valt de code
  terug op `draft`. Voor controle vooraf: `wordpress.status: draft`.
- **Nooit sleutels loggen of committen.** Geheimen als `SecretStr`; de
  logfilter maskeert ze.

## Ontwikkelen

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

## Gebruik

```bash
cp .env.example .env          # en invullen
.venv/bin/nieuwsbot run --dry-run              # HTML naar output/, niets gepost
.venv/bin/nieuwsbot run --frequency weekly     # echt posten (direct gepubliceerd)
```

Cron-voorbeeld (dagelijks 07:00):

```
0 7 * * * cd /pad/naar/ict-nieuwsbot && .venv/bin/nieuwsbot run >> logs/cron.log 2>&1
```

## Docker

Image: `python:3.14-slim`, ~175 MB, draait als gebruiker `bot`, `TZ=Europe/Amsterdam`.
Afhankelijkheden vast in `requirements.lock` (exact geteste versies).

```bash
docker build -t ict-nieuwsbot .
docker run --rm --env-file .env \
  -v nieuwsbot-data:/app/data -v nieuwsbot-logs:/app/logs \
  ict-nieuwsbot run --frequency daily            # of: run --dry-run, reset ..., --help
```

- Geheimen alleen via `--env-file`; `.env` staat in `.dockerignore`.
- `data/` (geheugen, runs, één-post-per-dag-controle) **moet** een volume zijn.
- Config wijzigen zonder rebuild: `-v ./config:/app/config:ro`.
- Planning met cron op de host, bijv.:
  `0 7 * * * docker run --rm --env-file /pad/.env -v nieuwsbot-data:/app/data -v nieuwsbot-logs:/app/logs ict-nieuwsbot run --frequency daily`
- Bestaand geheugen meenemen: `docker run --rm -v nieuwsbot-data:/app/data -v "$PWD/data":/src alpine cp /src/nieuwsbot.db /app/data/`

Met Docker Compose (`docker-compose.yml`): twee eenmalige taken `daily` en
`weekly` onder profiel `jobs` (dus `docker compose up` start niets). Zelfde
volumes als hierboven; `./config` en `./prompts` worden read-only gekoppeld.

```bash
docker compose build daily
docker compose run --rm daily                                   # echt posten
docker compose run --rm daily run --frequency daily --dry-run   # proef
# cron op de host:
0 7 * * *  cd /pad/naar/ict-nieuwsbot && docker compose run --rm -T daily
0 8 * * 1  cd /pad/naar/ict-nieuwsbot && docker compose run --rm -T weekly
```

`requirements.lock` bijwerken (na `pip install -U` en groene tests in `.venv`):

```bash
.venv/bin/pip freeze --exclude-editable | grep -v '^ict-nieuwsbot' > /tmp/tested.txt
python3 -m venv /tmp/lock && /tmp/lock/bin/pip install . -c /tmp/tested.txt
/tmp/lock/bin/pip freeze | grep -v '^ict-nieuwsbot'   # -> requirements.lock (kop behouden)
```
