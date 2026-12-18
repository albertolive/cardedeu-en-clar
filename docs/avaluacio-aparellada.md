# L’àudio ens ajuda o ens fa equivocar?

Laboratori local i opcional. **No** modifica el redactor mensual, el web ni els crons. El vídeo pot explicar un argument, però no substitueix un acord. La pregunta no és si l’article és més llarg: és si aporta un matís útil verificable sense empitjorar la resta.

## Protocol abans de mirar les sortides

1. Tria diversos assumptes nous, en més d’una sessió. Inclou decisions denegades, una acta tardana o una dada absent quan les fonts permetin verificar-ho. No triïs només passatges on el debat promet donar més informació. Declara tant els documents disponibles aquell dia com les omissions; no donis a cap braç una resolució publicada més tard.
2. Una persona que no redactarà els textos fixa la referència: què es **va decidir** (pàgina de l'acord), quin **matís** és útil (minut i font), què és **desconegut** i quina cerca ho delimita. Predefineix criteris i límit de feina acceptable, conserva el hash que imprimeix `prepare` abans d’encarregar les redaccions. Una referència feta per una IA es declara com a tal.
3. Mateixa data de tall, prompt, model/revisió, idioma, límit de sortida i configuració. A = documents. B = els **mateixos** documents més transcripció. El volum d’entrada pot augmentar expressament; si vols separar l’efecte de més tokens del de l’àudio, fes un control addicional amb pressupost igualat. No donis referència, sortida de l’altre braç ni historial previ als redactors. Conserva els fracassos i les abstencions, no regeneris una resposta fins que quedi bé.
4. Dona al revisor només `review/packet.json` i `review/blank.json`, no la carpeta mare. Registra cada afirmació: justificada, sense prova, contradita o ambigua; indica la font que ho explica. Una cita literal no demostra que la conclusió sigui certa. Les etiquetes X/Y són aleatòries; un revisor pot endevinar l’origen per les cites. Mesura els minuts reals per peça (i, amb avaluadors múltiples, desacords). `null` significa **no mesurat**, mai zero.
5. Compara parells, no només mitjanes: suportades/total, objectius coberts/registrats, matisos nous, omissions noves, atribucions/negacions/xifres/decisions falses, cost directe i temps. Amb un sol error crític del candidat, frena. Un sol cas sense errors tampoc valida una implantació. Per a una primera prova amb veïns, proposaríem ≥1 matís justificat en almenys dos assumptes independents, cap error crític ni pèrdua material i, com a pressupost **proposat**, no més de 15 minuts extra de revisió per peça. No és una llei estadística: acorda els llindars abans de fer la prova, repeteix-la en casos reservats. `suite` mai activa res.

## Passar pels punts d’entrada

Instal·la el projecte amb `uv sync --frozen`. Treballa en un directori privat **fora de qualsevol checkout** (`umask 077; LAB=$(cd "$(mktemp -d)" && pwd -P)`); cada execució necessita una carpeta de sortida nova. No posis referències, transcripcions ni redaccions reals a GitHub, CI, serveis de tercers, artefactes públics o missatges de log. La CLI de l’experiment no fa peticions de xarxa, ni crida cap proveïdor ni comprova llicències. Un enllaç de vídeo o subtítols no autoritza una descàrrega. Per a un esborrany, usa un escriptor local o un flux autoritzat per a aquell material.

Crea `$LAB/case.json` amb aquest format (dades **inventades**, no són un resultat):

```json
{
  "id": "test-sitting-1",
  "setting": {"place":"Municipi d’exemple", "timezone":"Europe/Madrid", "language":"ca"},
  "config": "model local X@revisió; temperatura i llavor fixades; prompt v1",
  "clearance": "Dades fictícies autoritzades per a aquesta prova",
  "reference_by": "human",
  "sources": [
    {"id":"s1", "kind":"record", "locator":"Acta p. 2", "text":"La proposta es rebutja."},
    {"id":"s2", "kind":"transcript", "locator":"Enregistrament, minut 2",
     "window":{"start_s":120,"end_s":129,"turn_id":"t18"}, "text":"Ens falta el plànol."}
  ],
  "reference": [
    {"id":"r1","kind":"decision","check":"El ple rebutja la proposta","locator":"Acta p. 2"},
    {"id":"r2","kind":"context","check":"Durant el debat es diu que falta el plànol","locator":"Enregistrament, minut 2"}
  ]
}
```

`setting` i `window` són metadades opcionals. Altres pobles, idiomes, àmbits i fusos entren pel mateix format; el prompt és un fitxer editable. La font `record` acredita un resultat; `document` és un altre document disponible; `transcript` és el material addicional. Si no hi ha text o no hi ha permís **no substitueixis** la transcripció per l’índex, ni una proposta per un acord. Sense els dos braços no hi ha parell: registra el bloqueig i mesura també quantes sessions queden fora.

```sh
REG=$(uv run --frozen python -m pipeline.paired_eval prepare \
  "$LAB/case.json" "$LAB/run" --prompt docs/paired-prompt.ca.txt)
# Desa REG abans d'entregar cap paquet. Només un paquet per redactor independent:
# "$LAB/run/documents.json" i "$LAB/run/plus.json".
# Desa les dues respostes com "$LAB/a.json" i "$LAB/b.json".
uv run --frozen python -m pipeline.paired_eval blind "$LAB/run" \
  --registration "$REG" "$LAB/a.json" "$LAB/b.json"
# El revisor omple blank.json i retorna grade.json sense consultar key.json.
uv run --frozen python -m pipeline.paired_eval score "$LAB/run" "$LAB/grade.json"
uv run --frozen python -m pipeline.paired_eval suite --pair "$LAB/run" "$LAB/grade.json"
# Repeteix --pair RUN GRADE per a altres casos amb ID independent.
```

Resposta per braç: `{"packet_sha256":"<del paquet>","actual_config":"<config comprovada>","latency_s":null,"direct_cost_eur":null,"claims":[{"text":"…","kind":"context","cites":[{"source":"s2","quote":"Ens falta el plànol."}]}]}`. Separa afirmacions; una abstenció explícita i justificada és `unknown`, sense material justificable `claims: []`. Els hash detecten canvis accidentals; no són una certificació de com es va executar un model. Un operador encara ha de comprovar el model/configuració i els permisos. Ni el codi ni el recompte substitueixen una segona lectura del contingut.

## Mesurar el reconeixement de veu, separadament

Amb un fitxer **ja autoritzat** i un punt amb marques verificades, retalla'l localment. Exemple de conversió (accepta també un WAV float com a entrada):

```sh
ffmpeg -nostdin -loglevel error -n -i "$SOURCE" -ss "$START" -t "$DURATION" \
  -ac 1 -ar 16000 -c:a pcm_s16le "$LAB/punt.wav"
```

Els fitxers dels models CTranslate2 s’instal·len prèviament a local; fixa la seva revisió i el hash de la mostra abans de provar. Són dependències de laboratori, no de producció. A l’experiment: faster-whisper 1.2.1, CTranslate2 4.9.4 i PyAV 16.0.1. No envia ni àudio ni text a fora. `--offset-ms` restitueix la posició del vídeo original.

```sh
HF_HUB_OFFLINE=1 uv run --frozen --with faster-whisper==1.2.1 --with ctranslate2==4.9.4 --with av==16.0.1 \
  python -m pipeline.local_transcript --wav "$LAB/punt.wav" --model "$LOCAL_MODEL" \
  --language ca --origin "$URL_I_PUNT" --clearance "$BASE_AUTORITZACIO" \
  --offset-ms "$START_MS" --output "$LAB/model-a"
# Repeteix canviant només el model i el destí. Guarda les sortides en privat.
uv run --frozen --with jiwer==4.0.0 python -m pipeline.transcript_score "$LAB/pairs.json"
```

`pairs.json`: llista de `{"reference":"text humà escoltat","reference_locator":"font, pàgina o minut de l'anotació","audio_sha256":"<mateix hash PCM>","baseline_model_sha256":"<hash de model.bin A>","candidate_model_sha256":"<hash de model.bin B>","baseline":"model-a/segments.json","candidate":"model-b/segments.json"}`. Els fragments sense paraules de referència no són vàlids per a aquesta WER; registra el silenci per separat per detectar al·lucinacions. El còmput agrega substitucions, omissions i insercions sobre el total de paraules, **no** mitjanes de percentatges per tall. La normalització comuna conserva negacions i dígits; no normalitza números a paraules. La transcripció buida d’un tall amb parla compta com a omissions, no es descarta.

La WER no comprova qui parla, on comença cada torn ni si s’ha invertit una negació. Per a una mostra reservada amb permís, compara manualment marques inici/final amb un minut verificat, compta torns atribuïbles/total i els errors en noms, negacions, imports i canvis de llengua **només on hi hagi referència**. No identifiquis veus biomètricament. L’índex del ple pot donar possibles torns, però no valida un tall que travessa dos oradors. Sense referència humana per a aquest marcador: `no mesurat`.

Resultats i limitacions del primer pilot: [mesures reals](pilot-ple-resultats.md).
