# En clar · Cardedeu

Mitjà veïnal estàtic i eines de redacció. La mostra del 17 de desembre de 2026 conté dotze articles, set dates, un PDF revisat i il·lustracions conceptuals generades amb IA. No és una publicació municipal. El número zero només és una selecció. Les dates es filtren segons el fus horari de la vila, amb el dia final inclòs. L’hora exacta, si n’hi ha, s’ha de comprovar a la convocatòria.

## Prova local sense claus

Cal Node 24, npm i, per a la redacció i les proves, Python 3.12, uv i Poppler. A Debian o Ubuntu, els paquets de sistema són `poppler-utils tesseract-ocr tesseract-ocr-cat`. No cal engegar cap servidor de base de dades.

```sh
npm ci
npm run dev
```

Per reproduir les comprovacions i construir la web:

```sh
uv sync --frozen
npm run check
npm test
uv run --frozen python scripts/test_town.py
npm run build
uv run --frozen python scripts/check_site.py
npm run preview
```

La prova de dos municipis introdueix una vila fictícia en un directori temporal. Cal tornar a executar `npm run build` després de la prova perquè `dist/` només contingui les dades reals. El test no toca els articles de Cardedeu.

## Què és públic i què és privat

- `municipis/<vila>/` és el contracte editorial. Només s’hi incorpora informació revisada. Les edicions són fitxers JSON versionables. Els terminis es poden actualitzar entre números. Els esquemes de `src/lib/catalog.ts` rebutgen enllaços no HTTPS, dates impossibles, articles inexistents i PDF absents.
- `src/` genera HTML estàtic amb Astro, tipografies locals i CSS. Només s’executa JavaScript per a la cerca, el selector de dates, la impressió i petits controls. L’índex JSON es descarrega quan s’obre el cercador. Si la cerca creix, es pot substituir per Pagefind sense canviar els articles.
- `public/` conté recursos públics i PDF revisats. Només `dist/` s’ha de desplegar. La versió que rep cada lector funciona sense base de dades, clau, IA, galetes de seguiment ni biblioteques externes.
- `pipeline/` és la redacció. Escriu per defecte a `var/ledger.sqlite` i `var/<vila>/`. Aquest directori i tots els secrets s’exclouen de Git i del paquet públic. Tracta els extractes i els dossiers com a privats. Poden contenir dades de persones encara que els originals siguin públics.
- El dossier assistit i el web tenen cicles de vida separats. Cap text extret, ni de la IA ni de les fonts, pot substituir automàticament els articles revisats.

## Recollida i revisió

```sh
uv run --frozen python -m pipeline collect cardedeu --ocr
uv run --frozen python -m pipeline status cardedeu
uv run --frozen python -m pipeline draft cardedeu --month 2026-12
```

1. El col·lector repassa tres RSS municipals, les pàgines del POUM i de les dues col·leccions d’ordenances, els articles recents i els PDF directament enllaçats al contingut principal. Es poden afegir altres URLs amb `kind: page` per seguir expedients antics. No recorre totes les subpàgines dels índexs. El tauler electrònic, el DOGC, el BOPB, el registre urbanístic i les actes o convocatòries de la llista manual demanen comprovació humana. Actualitza els enllaços anuals cada gener.
2. La finestra normal és de 42 dies amb recuperació des de l’última lectura correcta del canal. Hi ha límits de sis pàgines per RSS, 160 recursos per volta, 25 MiB per resposta i 500 pàgines per PDF. Els límits i errors apareixen a `coverage.json`. El codi de sortida 2 indica cobertura parcial. Les altres lectures es conserven. Revisa els errors i, si un article ha sortit del canal, incorpora’l com a font directa.
3. Es compara el text normalitzat i els enllaços als annexos. Un PDF amb el mateix URL es torna a mirar. Un canvi només al dibuix d’un plànol pot passar desapercebut. L’OCR intenta llegir pàgines sense text de les primeres vint i marca els fragments. Cal inspeccionar plànols, taules i documents incomplets. La base guarda la petjada SHA-256, la referència, la versió i un màxim aproximat de 12.000 caràcters per versió. No és un arxiu legal dels originals.
4. `draft` tria el mes anterior si no s’indica període. Barreja de manera explícita antecedents de la primera càrrega i novetats per data de detecció, conserva la data de publicació disponible, agrupa repeticions exactes i relaciona les fonts amb les edicions anteriors per URL. No assumeix que dos expedients diferents siguin el mateix. Genera un dossier privat Markdown i un `.draft.json` amb els candidats que tenen nota validada. Sense IA el dossier manté els extractes i no s’inventen peces.
5. Contrasta cada canvi amb els originals, especialment dates, imports, annexos i fases administratives. Edita el títol, el resum, els paràgrafs, el tema estable, l’apartat de seguiment i les fonts. Evita dades personals. Crea una edició a `edicions/AAAA-MM.json` amb l’estructura del número zero i afegeix els terminis confirmats. `art` i `pdf` poden valer `null`. La vista completa es pot imprimir en PDF. La versió maquetada del pilot s’ha inclòs com a recurs independent.
6. Repassa l’edició en una proposta de canvi, torna a compilar i publica només quan estigui revisada. Per corregir un article, indica què ha canviat i quan dins la peça, mantén-ne l’URL i conserva l’historial de Git.

### IA opcional

Llegeix `.env.example`. Les variables de Python s’han d’exportar a l’entorn, no es llegeixen automàticament d’un fitxer. `CF_ACCOUNT_ID`, `AI_TOKEN` i `ENABLE_AI=yes` activen la crida explícita següent:

```sh
uv run --frozen python -m pipeline enrich cardedeu
```

Després torna a executar `draft`. La crida envia el títol i l’extracte del document a Workers AI. Verifica abans les condicions del proveïdor i les dades que podrà processar. Pydantic comprova el format de la resposta i la cita ha d’aparèixer literalment a l’extracte. Una cita correcta no garanteix que el resum ho sigui. Les respostes invàlides van a `rejected_notes`. Es poden revisar al dossier. El proveïdor és la funció `infer` a `pipeline/editor.py`. Els tests utilitzen un doble, sense gastar crèdits.

La reserva limita a vuit intents d’IA al dia UTC per base de dades, compartits per les viles. No és un límit monetari ni controla altres projectes. Si el requisit és zero càrrecs, mantén la IA desactivada fins a confirmar el pla, les quotes i l’absència de facturació per excedents. Si comparteixes Cloudflare amb Esdeveniments.cat, comprova l’ús de tot el compte i separa les credencials.

## Automatització privada

- `.github/workflows/check.yml` comprova codi, edicions i enllaços interns. El procés de comprovació no publica. Dependabot té una proposta de revisió mensual de dependències.
- `.github/workflows/collect.yml` requereix un repositori privat, branca predeterminada i `ENABLE_COLLECTION=yes`. Està preparat per a les 05.17 UTC i execució manual. En un repositori privat, els minuts de GitHub Actions són limitats. Bloqueja la despesa extra i mesura la durada abans d’activar-lo. Si la quota no és suficient, fes servir el mateix CLI en un planificador propi.
- Crea una D1 dedicada i buida. Posa `CF_ACCOUNT_ID`, `D1_DATABASE_ID`, `TOWN=cardedeu` a variables de GitHub i `D1_TOKEN` als secrets amb accés limitat a D1. La primera execució inicialitza les taules. Per reproduir-ho localment exporta també `STORAGE=d1`. No comparteixis claus amb el frontend. La IA té una clau separada i és opcional.
- Es conserven informes privats set dies. El dia 1 i en l’execució manual es genera també el dossier del mes anterior. Si hi ha buits, el flux acaba amb incidència i intenta guardar els informes igualment. No hi ha cap pas que enviï correus als veïns.
- Primer prova la recollida manual i revisa els errors. La instal·lació de Python local no necessita D1. La compatibilitat remota, les credencials i el consum efectiu s’han de verificar al compte de destí.

## Allotjament i Mailrelay

Amb l’arrel HTTPS real a `SITE_URL`, `npm run build` genera també URL canòniques i RSS per vila. Sense domini, el web manté els enllaços interns relatius a l’arrel. Es pot servir `dist/` amb qualsevol allotjament estàtic a l’arrel. Cloudflare Workers Static Assets pot utilitzar `wrangler.jsonc` i un subdomini workers.dev nou, independent dels altres projectes. Si configures Workers Builds, usa `npm ci && npm run build` i `npx wrangler deploy` després de verificar el nom i el compte. No cal D1 per al web. Conserva una còpia del darrer `dist/` per tornar enrere.

Conserva el grup i el consentiment a Mailrelay. Posa l’URL HTTPS del formulari propi de la vila a `newsletter` de `municipi.json`. Amb `null` la pàgina explica que les inscripcions encara no són obertes. Amb `SITE_URL` configurat:

```sh
uv run --frozen python -m pipeline email cardedeu --month 2026-12
```

Importa el fragment HTML de `var/cardedeu/` a la plantilla de Mailrelay. Afegeix el peu legal i l’enllaç de baixa de la plataforma, prova’l amb una adreça interna i revisa la segmentació. No hi ha enviament automàtic ni importació de subscriptors.

## Cinc anys i més municipis

- Cada municipi té un directori amb identificador curt, `municipi.json`, `terminis.json` i una o més edicions. Per provar-ne un segon consulta `scripts/test_town.py`. Assigna un nom, zona horària, fonts, formulari i il·lustracions propis. Deixa `art: null` si no n’hi ha. Les rutes es generen a `/<vila>/`. `DEFAULT_TOWN` decideix la portada de l’arrel. Les claus de versions, resums i controls separen les viles. La tasca privada recull una vila per execució. Per a més viles, afegeix una matriu amb concurrència limitada, informes per vila i pressupost compartit.
- Mensualment comprova buits de cobertura, quotes, errors de dependències i enllaços trencats. Revisa la validesa dels selectors amb documents de prova quan canviï una seu. Cada trimestre fes una restauració de prova.
- Entre execucions, `uv run --frozen python -m pipeline.backup` copia les cinc taules de SQLite o D1 a un fitxer SQLite privat, comprova recomptes i integritat. Desa’l xifrat fora del proveïdor amb una política de retenció. Per restablir localment, atura les escriptures, aparta el fitxer actual i col·loca la còpia a `var/ledger.sqlite` amb `STORAGE=sqlite`. Comprova `status` i regenera un dossier. Les edicions, el codi i els PDF s’han de copiar per separat amb Git.
- En la prova, 89 versions van ocupar uns 620 KiB amb els índexs. Mesura-ho amb dades reals cada trimestre. En arribar al 70% de la quota de D1, separa bases per municipi o exporta a SQLite i substitueix l’adaptador de `pipeline/store.py`. Per passar a PostgreSQL caldrà adaptar sentències, paràmetres i migracions. Una migració de l’arxiu privat no canvia el web.
- Conserva `package-lock.json` i `uv.lock`. Abans de canviar de versions majors, executa les proves i compara PDF, cerca i terminis. Les migracions actuals són idempotents. Els canvis destructius futurs s’han de versionar i provar sobre una còpia abans d’aplicar-los.

## Referències

[Astro a Cloudflare](https://developers.cloudflare.com/workers/framework-guides/web-apps/astro/) · [D1](https://developers.cloudflare.com/d1/platform/limits/) · [Workers AI](https://developers.cloudflare.com/workers-ai/platform/pricing/) · [GitHub Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [Mailrelay](https://mailrelay.com/es/).
