# Cardedeu en clar

Mitjà veïnal independent i canal automàtic de seguiment oficial per a Cardedeu. Combina un butlletí mensual revisat en català planer amb un radar diari de publicacions oficials de l’Ajuntament, l’e-Tauler i el BOPB. No és una publicació municipal.

## Prova local

Cal Node 24, npm, Python 3.12, uv i Poppler (`poppler-utils`). Per a l’OCR de PDF escanejats cal també `tesseract-ocr` i `tesseract-ocr-cat`.

```sh
npm ci
uv sync --frozen
npm run dev
```

Per executar totes les comprovacions i compilar el web estàtic:

```sh
uv run --frozen ruff check pipeline tests scripts
npm run check
npm test
uv run --frozen python scripts/test_town.py
SITE_URL=https://cardedeu-en-clar.albertolivecorbella.workers.dev npm run build
uv run --frozen python scripts/check_site.py
npm run preview
```

## Com funciona

- `municipis/<vila>/` conté les dades públiques versionades en Git:
  - `municipi.json`: configuració de la vila, fonts oficials (`rss`, `page`, `etauler`, `bopb` i `manual`) i correccions verificades opcionals (`corrections`) per qualificar títols oficials erronis sense alterar l’enllaç original.
  - `edicions/AAAA-MM.json`: números mensuals editats i revisats manualment. Cap procés automàtic els sobreescriu.
  - `terminis.json`: dates clau verificades manualment.
  - `novetats.json`: activitat oficial recent publicada automàticament pel cron diari (`pipeline publish`). Només inclou metadades oficials (títols, enllaços HTTPS, dates, seccions, dossiers i notes factuals, mai textos generats per IA) i filtra pel filtre de privadesa (`pipeline/taxonomy.py`) avisos amb patrons de dades personals (llistes nominals de processos selectius o nínxols) tant al títol com al text recollit.
- `src/` genera HTML estàtic amb Astro, tipografies locals (només jocs `latin` i `latin-ext`), imatges WebP responsives, dades estructurades JSON-LD, `sitemap.xml`, `robots.txt`, `rss.xml`, cercador client-side (`cerca.json`) i capçaleres de seguretat (`public/_headers`).
- `pipeline/` recull les fonts oficials, detecta canvis per empremta SHA-256, classifica per secció i tema (`pipeline/taxonomy.py`), publica `novetats.json` de manera idempotent i prepara dossiers privats de revisió a `var/` (exclòs de Git).

## Recollida, publicació i redacció

```sh
uv run --frozen python -m pipeline collect cardedeu --ocr
uv run --frozen python -m pipeline publish cardedeu
uv run --frozen python -m pipeline status cardedeu
uv run --frozen python -m pipeline draft cardedeu --month 2026-12
```

1. `collect` consulta les fonts configurades a `municipi.json`: els tres canals RSS municipals, les pàgines clau (POUM, ordenances i actes del Ple), l’API i RSS oficial de l’e-Tauler (amb dates de retirada oficials) i el cercador del BOPB. Desa els textos i annexos PDF en privat (`var/ledger.sqlite` o Cloudflare D1). El codi de sortida `2` indica cobertura parcial.
2. `publish` classifica les novetats públiques dels darrers 60 dies per secció i tema, aplica el filtre de patrons de privadesa al títol i al text recollit i actualitza `municipis/<vila>/novetats.json` només amb metadades oficials. Si no hi ha canvis, manté el fitxer intacte.
3. Les novetats oficials apareixen automàticament a la portada, a `/cardedeu/actualitat/` (amb filtres per font i secció), dins cada dossier temàtic (`/cardedeu/temes/<tema>/`), als terminis quan tenen data oficial de retirada a l’e-Tauler i al cercador.
4. `draft` genera un dossier privat Markdown i un `.draft.json` preclassificat per preparar el número mensual revisat.
5. IA opcional: defineix `CF_ACCOUNT_ID`, `AI_TOKEN` i `ENABLE_AI=yes` per executar `uv run --frozen python -m pipeline enrich cardedeu` (límit de 8 crides UTC al dia i validació estricta de cita literal abans d’acceptar cap nota).

## Automatització i allotjament

- `.github/workflows/check.yml`: executa Ruff, `astro check`, proves unitàries, prova de dos municipis, compilació i verificació completa d’HTML, SEO, capçaleres, enllaços, imatges, RSS i sitemap.
- `.github/workflows/sync.yml`: cron diari a les 05:17 UTC (i execució manual). Requereix emmagatzematge persistent Cloudflare D1 (`D1_TOKEN`, `CF_ACCOUNT_ID` i `D1_DATABASE_ID`) per recollir fonts oficials, conservar l’històric davant caigudes parcials, actualitzar `novetats.json`, validar la compilació i fer `commit` a `main` només quan hi ha novetats.
- `.github/workflows/deploy.yml`: compila el web estàtic i el desplega a Cloudflare Workers Static Assets (`wrangler.jsonc`) en cada actualització de `main` o després del cron diari quan `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` i la variable de repositori `SITE_URL` (origen HTTPS de producció) són configurats. Sense credencials de Cloudflare, només executa les comprovacions (`astro check`, compilació i `check_site.py`).

## Mailrelay

Quan el formulari de subscripció de Mailrelay estigui actiu, afegeix-ne l’URL HTTPS al camp `newsletter` de `municipis/cardedeu/municipi.json`. Per generar el fragment HTML d’un número aprovat:

```sh
SITE_URL=https://cardedeu-en-clar.albertolivecorbella.workers.dev uv run --frozen python -m pipeline email cardedeu --month 2026-12
```

## Còpia de seguretat i nous municipis

- `uv run --frozen python -m pipeline.backup` exporta totes les taules privades (`versions`, `summaries`, `checks`, `quota`, `rejected_notes`, `metadata`) a un fitxer SQLite amb comprovació d’integritat.
- Per afegir un altre municipi, crea `municipis/<slug>/` amb `municipi.json`, `terminis.json` i una edició a `edicions/`. La prova `scripts/test_town.py` verifica l’aïllament de rutes i cercadors.
