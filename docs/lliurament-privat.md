# Lliurament mensual, només per a revisió

El primer dia de cada mes a les **07:05 UTC** GitHub Actions intenta generar el número del mes natural anterior segons la zona del municipi. Un cron pot començar tard; no és una garantia de lliurament a una hora exacta. Si el mes ja té un JSON publicat, el flux programat el salta abans de la consulta de fonts, la redacció o el correu. Amb el número 00 de desembre, l’1 de gener no es genera cap duplicat. Una prova manual continua disponible i no envia correu. El dossier brut només viu al directori temporal del runner. L’edició validada per a revisió (que inclou cites) i un manifest d’integritat arriben a la bústia privada configurada si el servidor accepta el missatge. Un fitxer mensual ja publicat no es modifica.

## Activació després de revisar i fusionar el codi

1. Confirma quina **única bústia privada de revisió** pot rebre l’edició per revisar. No hi posis una llista, el públic del butlletí ni l’adreça d’un servei de tiquets. El SMTP i la bústia tractaran contingut no publicat; TLS és xifrat en trànsit, no de cap a cap.
2. No activis el correu amb secrets de repositori. Abans d'activar-lo, el job que usa SMTP ha de referenciar un entorn GitHub `monthly-review` que admeti explícitament només la branca `main` amb «Selected branches and tags». Mentre el workflow no referenciï aquest entorn restringit, deixa el correu sense configurar. Un cop fet, desa com a secrets d’aquest entorn `REVIEW_SMTP_HOST`, `REVIEW_SMTP_PORT` (normalment `465`), `REVIEW_SMTP_USER`, `REVIEW_SMTP_PASSWORD`, `REVIEW_SMTP_FROM` i `REVIEW_SMTP_TO`. Cal SMTP autenticat sobre TLS implícit amb certificat vàlid. No es pot enviar sense credencials, per SMTP en clar ni a més d’un destinatari. No es pressuposa cap proveïdor ni cap adreça del mantenidor.
3. Configura un **sol** proveïdor d’IA permès per a aquests documents amb la variable de repositori `AI_PROVIDER` (exactament `gemini`, `openrouter` o `cloudflare`), el seu secret i, opcionalment, la variable `AI_MODEL`. Gemini: `GEMINI_API_KEY`; OpenRouter: `OPENROUTER_API_KEY`; Workers AI: `AI_TOKEN` i la variable `CF_ACCOUNT_ID`. El valor del model i els crèdits s’han de validar al compte real. Si no es pot redactar o validar, no s’envia cap extracte fent-lo passar pel número.
4. Per llegir l’històric diari configura **`D1_READ_TOKEN` de només lectura** i les variables `CF_ACCOUNT_ID` i `D1_DATABASE_ID`. No reutilitzis el token d’escriptura de la recollida. Sense l’històric, la recuperació en directe no pot demostrar que cobreixi tot el mes.
5. Revisa l’abast de les fonts i els documents que es poden enviar a aquest proveïdor: a la variable de repositori `REVIEW_SOURCE_URLS` (no és un secret), posa una llista JSON de les URL oficials exactes o de prefixos de camí que acaben en `/`, sense arrels d’un domini ni comodins. No autoritzis directoris amb actes generals, expedients personals o dades que no es puguin enviar. Les fonts fora d’aquesta política no entren al model; el flux manté la limitació de cobertura. Revisa què poden conservar el proveïdor i la bústia. Només després d’aquesta aprovació explícita configura `REVIEW_POLICY_APPROVED=yes` com a variable de repositori. No és una garantia d’anonimització ni d’absència de dades personals en documents que has autoritzat.
6. Les credencials només pertoquen a la branca de confiança. No les copiïs a un fork, no les injectis en codi d’una PR i no pugis esborranys als artifacts d’un repositori públic. Cap canvi a una branca de treball activa el cron d’aquesta branca.

## Proves i observació

- **Prova aïllada sense cap destinatari extern:** `uv run --frozen python -m unittest discover -s tests -p test_private_delivery.py -v`. El test crea un servidor SMTP real de loopback, amb TLS i autenticació. Comprova l’envolupant, la lectura HTML, el manifest amb els seus hashes, l’absència de contingut del dossier brut i el bloqueig si la política no s’ha aprovat, el rebuig per credencials errònies i que un avís de fallada no contingui l’edició. No prova la bústia de producció.
- **Preflight del flux real:** a la branca de confiança, l’acció manual «Informe mensual privat» (mes opcional) consulta dades i el proveïdor real configurat, però **no envia** cap correu ni puja cap fitxer. Pot consumir quota del model. Sense aquestes credencials no es pot validar aquest tram en viu.
- El cron adjunta l’HTML de l’edició per llegir i el JSON d’integritat amb mes, municipi, estat de cobertura i sumes SHA-256. No hi adjunta `evidence.json`, ni la previsualització tècnica, ni les sortides JSON del redactor. El dossier brut es llegeix només dins del runner per comprovar que l’edició correspon als documents previstos. Per verificar les cites, segueix els enllaços oficials de l’HTML. La cobertura incompleta s’identifica com a tal. Un dossier sense redacció vàlida no és una edició.
- El workflow té `contents: read`, no fa push/deploy i no desa el directori privat com a artifact o cache. Una fallada de dossier/redacció manté el workflow en vermell i, si hi ha una ruta SMTP configurada i aprovada, prova un avís genèric sense dades. Una fallada del mateix SMTP no es pot comunicar per aquest canal.
- «Acceptat per SMTP» **no acredita recepció**. Confirma el primer correu a la bústia. Si el servidor ha acceptat el missatge però la connexió s’ha perdut, no se sap si arribarà: no hi ha reenviament automàtic. Un reintent d’una execució programada s’atura per no duplicar-lo. El mantenidor comprova primer la bústia i el registre del proveïdor; si confirma que no ha arribat, ha de regenerar **en privat** el dossier i la redacció en un directori nou, i només llavors usar expressament `uv run --frozen python -m pipeline.private_delivery prepare <vila> <mes> <directori-dossier> --send`. No es conserva cap còpia al runner per a un reenviament posterior.
  Per regenerar un mes que no s’ha rebut, en un entorn privat amb la política i
  les credencials aprovades, executa aquest bloc. Si falla el dossier o la redacció,
  s’atura abans del pas que envia correu:

```sh
(
  umask 077 || exit "$?"
  vila=cardedeu
  mes=2027-01 # Canvia’l pel mes que vols regenerar.
  directori="var/private/$vila/reintent-$mes-$(date +%Y%m%d-%H%M%S)" || exit "$?"
  uv run --frozen python -m pipeline.evidence "$vila" --month "$mes" --output "$directori" || exit "$?"
  uv run --frozen python -m pipeline.evidence_writer "$directori/evidence.json" --out-dir "$directori/redaccio" || exit "$?"
  uv run --frozen python -m pipeline.private_delivery prepare "$vila" "$mes" "$directori" --send
)
```


## Publicació després de revisió humana (mai automàtica)

El revisor obre l’HTML, contrasta cada data, import i estat amb el passatge citat, resol els punts pendents i prepara en privat un fitxer JSON **en el format públic de les edicions**. No copiïs mai la sortida interna `edition.json` del redactor: no té l’esquema públic i conté informació privada de revisió. Registra el SHA-256 del fitxer públic exactament **després de l’aprovació**. En un checkout net:

```sh
npm ci
uv run --frozen python -m pipeline.private_delivery stage-reviewed cardedeu AAAA-MM /ruta/privada/numero-aprovat.json --approved-sha256 HASH_APROVAT
npm run check && npm run build
```

L’ordre prepara únicament el fitxer públic local i rebutja el hash incorrecte, camps privats, un número pilot o un mes ja ocupat. No fa commit, push ni deploy. La decisió de fer públic aquest fitxer en una PR posterior és humana; la suma comprova que són els mateixos bytes, **no** que el contingut sigui cert, que algú l’hagi revisat de debò, o que se’n tingui autorització per publicar. No hi ha excepció per sobreescriure el número 00.

La política autoritza tant l’URL original com la final després d’una redirecció. Indica l’URL exacta si conté una consulta; un prefix no autoritza una consulta arbitrària.
