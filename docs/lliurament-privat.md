# Lliurament mensual, només per a revisió

El primer dia de cada mes a les **07:05 UTC** GitHub Actions intenta generar el número del mes natural anterior segons la zona del municipi. Un cron pot començar tard; no és una garantia de lliurament a una hora exacta. La data de publicació de l’edició pilot no controla la generació. El dossier i el text només viuen al directori temporal del runner i, si el servidor accepta el missatge, a la bústia privada configurada. Un fitxer mensual ja publicat no es modifica.

## Activació després de revisar i fusionar el codi

1. Confirma quina **única bústia privada de revisió** pot rebre l’informe i el dossier. No hi posis una llista, el públic del butlletí ni l’adreça d’un servei de tiquets. El SMTP i la bústia tractaran contingut no publicat; TLS és xifrat en trànsit, no de cap a cap.
2. Configura els secrets `REVIEW_SMTP_HOST`, `REVIEW_SMTP_PORT` (normalment `465`), `REVIEW_SMTP_USER`, `REVIEW_SMTP_PASSWORD`, `REVIEW_SMTP_FROM` i `REVIEW_SMTP_TO`. Cal SMTP autenticat sobre TLS implícit amb certificat vàlid. No es pot enviar sense credencials, per SMTP en clar ni a més d’un destinatari. No es pressuposa cap proveïdor ni cap adreça del mantenidor.
3. Configura un **sol** proveïdor d’IA permès per a aquests documents a `AI_PROVIDER`, el seu secret i, opcionalment, `AI_MODEL`. Gemini: `GEMINI_API_KEY`; OpenRouter: `OPENROUTER_API_KEY`; Workers AI: `AI_TOKEN` i la variable `CF_ACCOUNT_ID`. El valor del model i els crèdits s’han de validar al compte real. Si no es pot redactar o validar, no s’envia cap extracte fent-lo passar pel número.
4. Per llegir l’històric diari configura **`D1_READ_TOKEN` de només lectura** i les variables `CF_ACCOUNT_ID` i `D1_DATABASE_ID`. No reutilitzis el token d’escriptura de la recollida. Sense l’històric, la recuperació en directe no pot demostrar que cobreixi tot el mes.
5. Les credencials només pertoquen a la branca de confiança. No les copiïs a un fork, no les injectis en codi d’una PR i no pugis esborranys als artifacts d’un repositori públic. Cap canvi a una branca de treball activa el cron d’aquesta branca.

## Proves i observació

- **Prova aïllada sense cap destinatari extern:** `uv run --frozen python -m unittest discover -s tests -p test_private_delivery.py -v`. El test crea un servidor SMTP real de loopback, amb TLS i autenticació. Comprova l’envolupant, la lectura HTML, el dossier ZIP i els seus hashes, el rebuig per credencials errònies i que un avís de fallada no contingui l’edició. No prova la bústia de producció.
- **Preflight del flux real:** a la branca de confiança, l’acció manual «Informe mensual privat» (mes opcional) consulta dades i el proveïdor real configurat, però **no envia** cap correu ni puja cap fitxer. Pot consumir quota del model. Sense aquestes credencials no es pot validar aquest tram en viu.
- El cron lliura l’HTML per llegir i el ZIP privat amb `edition.html`, `edition.json`, `writer-status.json` i `evidence.json`. Es valida el mes, el municipi, l’estat del redactor i el SHA-256 exacte dels fitxers. La cobertura incompleta s’identifica com a tal. Un dossier sense redacció vàlida no és una edició.
- El workflow té `contents: read`, no fa push/deploy i no desa el directori privat com a artifact o cache. Una fallada de dossier/redacció manté el workflow en vermell i, si hi ha una ruta SMTP configurada, prova un avís genèric sense dades. Una fallada del mateix SMTP no es pot comunicar per aquest canal.
- «Acceptat per SMTP» **no acredita recepció**. Confirma el primer correu a la bústia. Si el servidor ha acceptat el missatge però la connexió s’ha perdut, no se sap si arribarà: no hi ha reenviament automàtic. Un reintent d’una execució programada s’atura per no duplicar-lo. El mantenidor comprova primer la bústia i el registre del proveïdor; si confirma que no ha arribat, pot repetir el procés **en privat** i usar expressament `python -m pipeline.private_delivery prepare <vila> <mes> <directori-dossier> --send`. No es conserva cap còpia al runner per a un reenviament posterior.

## Publicació després de revisió humana (mai automàtica)

El revisor obre l’HTML, contrasta cada data, import i estat amb el passatge citat, resol els punts pendents i prepara en privat un fitxer JSON **en el format públic de les edicions**. No copiïs `edition.json` del ZIP directament: conté informació privada de revisió. Registra el SHA-256 del fitxer públic exactament **després de l’aprovació**. En un checkout net:

```sh
uv run --frozen python -m pipeline.private_delivery stage-reviewed cardedeu AAAA-MM /ruta/privada/numero-aprovat.json --approved-sha256 HASH_APROVAT
npm run check && npm run build
```

L’ordre prepara únicament el fitxer públic local i rebutja el hash incorrecte, camps privats, un número pilot o un mes ja ocupat. No fa commit, push ni deploy. La decisió de fer públic aquest fitxer en una PR posterior és humana; la suma comprova que són els mateixos bytes, **no** que el contingut sigui cert, que algú l’hagi revisat de debò, o que se’n tingui autorització per publicar. No hi ha excepció per sobreescriure el número 00.
