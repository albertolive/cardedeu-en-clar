# Proves del laboratori · 18 de desembre de 2026

**Conclusió:** la transcripció pot aportar un argument útil **i** induir una afirmació no demostrada sobre el contingut d’una votació. No hi ha cap base per activar transcripcions o publicar un número automàticament. Les tres proves següents responen a preguntes diferents.

## 1. Cardedeu: què podem verificar al punt complet?

[Videoacta oficial SPL2026/13](https://actes.cardedeu.cat/session/sessionDetail/8a818085a2063ee401a207b41dcd0000?startAt=5140.0), expedient 2026/2615. L’índex situa el punt 6 de **1:25:40 fins a 1:40:02** (inici del punt 7): **14 min 22 s**. Les 15 entrades de l’índex inclouen la **votació** a 1:39:57; no són 15 veus identificades. [L’anunci municipal signat, p. 1](https://www.cardedeu.cat/media/repository/Urbanisme/POUM_EN_TRaMIT/ANUNCI.pdf#page=1) acredita l’aprovació del programa de participació de l’avanç, no pas del POUM.

S’ha inspeccionat l’índex del punt i el document. **No** s’ha escoltat/transcrit el debat complet ni comprovat paraula per paraula el que va dir cada regidor. No s’ha acreditat una transcripció reutilitzable ni un permís específic per processar una còpia del vídeo en aquesta prova. No s’ha baixat el vídeo ni s’han extret subtítols de YouTube. Els enllaços a la videoacta i a l’emissió que difongui la televisió local poden apuntar a la mateixa sessió però tenir talls o marques de temps diferents. Cal justificar l’ús de cada pista i alinear el minut amb la gravació correcta. L’índex, tot sol, no afegeix arguments nous.

## 2. A/B editorial sobre documents públics reals (Regne Unit, no Cardedeu)

**Fonts:** [Votes and Proceedings del 26/03/2024, punts 6–8](https://commonsbusiness.parliament.uk/Document/86532/Html?subType=Standard) i [Hansard, Pedicabs (London) Bill, tercera lectura, intervenció de les 16:05](https://hansard.parliament.uk/commons/2024-03-26/debates/AA58F6F7-6C72-4525-83D4-9165DBC8067F/Pedicabs%28London%29Bill%28Lords%29). Contains Parliamentary information licensed under the [Open Parliament Licence v3.0](https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/). S’han usat un extracte de l’acta i dos extractes curts del debat editat, no gravacions ni reconeixement de veu.

**Disseny:** un cas triat, quatre objectius fixats abans de generar res (una decisió, dos matisos possibles i un desconegut). Registre SHA-256 `6d70fd5e6f6da10fb01a248278fc9893f9496e4050119d5b3dfc5e00dc2ec823`. Dos redactors nadius independents GPT-6.2 Astra Ultra, mateix prompt català, mateix màxim de quatre afirmacions, contextos nous i sense web. No hi havia control exposat de temperatura ni llavor. Un tercer agent va rebre les dues respostes barrejades, la referència i les fonts; no la clau X/Y. El tipus de cites facilita intuir l’origen. Tant la referència com la revisió són d’IA, **no humanes**. S’han executat `prepare → dues redaccions → blind → revisió → score`. El flux final ha repetit l’ocultació amb l’ordre invertit i un altre revisor independent: mateix error crític i mateix recompte. No és una execució del redactor ni del correu de producció.

| Indicador | Acta sola | Mateixa acta + debat |
|---|---:|---:|
| Afirmacions justificades / totals | 2/2 | 3/4 |
| Objectius diferents coberts / registrats | 1/4 | 3/4 |
| Matisos justificats / dos predefinits | 0/2 | 1/2 |
| Desconeguts específics ben delimitats / registrats | 0/1 | 1/1 |
| Afirmacions crítiques sense prova | 0 | **1** |
| Cost marginal, latència comparable i minuts de revisió humana | No mesurat | No mesurat |

**Què ensenya l’error?** El debat permet saber que es va defensar una reforma del transport més àmplia. Però la resposta amb debat també va atribuir una disposició sobre el soroll **a l’esmena concreta aprovada aquell dia**. El passatge descrivia una disposició ja incorporada; no avalava aquell vincle. La cita literal va passar i la comprovació de significat la va rebutjar. El resultat automàtic és `block_candidate`, no «la transcripció és dolenta» ni una estimació de la taxa real. Els extractes curts escollits i el traduir a català limiten l’abast. Repetir amb textos complets, temes no vistos i una persona que revisi sense saber quin és quin.

## 3. Reconeixement de veu en català (no atribuïm veus)

Font: [ParlamentParla v3, Projecte AINA/BSC](https://huggingface.co/datasets/projecte-aina/parlament_parla_v3), [fitxa del conjunt de dades](https://dataverse.bsc.es/dataset.xhtml?persistentId=perma:BSC/RBGNSJ), CC BY 4.0. SHA del dataset `10743b326fd465ce3a5f38b17a0131d3b63a46b0`; `clean_test_parlament_long.csv` i el primer paquet `clean_test_long_1.tar.gz`. Es van fixar els primers quatre WAV de 5–45 s amb fila de referència, per ordre d’arxiu i abans de veure les sortides. **4 gravacions, 142,489 s, 340 paraules**. Empremta de la selecció: `338db8a38ec2e2917c2bd12e92141165d24c4dc694080224585073cf002a552a`.

Model multilingüe [Systran/faster-whisper-base](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66) i català [BSC-LT/faster-whisper-bsc-large-v3-cat](https://huggingface.co/BSC-LT/faster-whisper-bsc-large-v3-cat/tree/c4e916a9cad855254f77217134fea602cfcc199f). CPU, 2 fils, int8, català fixat, beam 1 i temperatura zero, sense VAD ni condicionament pel text previ. El model del BSC és també molt més gran: no és un experiment que aïlli la variable llengua. La seva fitxa declara entrenament amb una versió del mateix corpus: la partició de prova no garanteix independència del model.

| Mateixos quatre àudios i 340 mots de referència | Whisper base | BSC català large v3 |
|---|---:|---:|
| Edicions de paraules / 340 | 306 / 340 | 19 / 340 |
| WER agregada | 90,00 % | 5,59 % |
| Càrrega + descodificació (segons paret) | 0,48 + 15,99 | 12,74 + 234,96 |
| Pic RSS | 345.072 KiB | 3.111.244 KiB |

Dades de mesura directa en CPU EPYC 9V74, sobre els WAV originals amb una càrrega del model seguida de quatre descodificacions (no compta baixar els pesos). El català especialitzat va fer menys errors **en aquests quatre clips**, però va trigar unes 15 vegades més a descodificar-los. No és una comparació de dos models de mida equivalent, ni una mesura vàlida d'errors futurs a Cardedeu. Cal comparar-los en material municipal reservat amb referència humana independent.

**Prova integral sobre el punt d’entrada d’aquesta PR:** el primer WAV float es rebutja explícitament. Convertit a PCM16, s’han executat les dues transcripcions locals i el comparador JiWER sobre exactament el mateix àudio de **34,98 s / 97 mots**, amb la mateixa configuració i les empremtes dels pesos verificades. Base: 55 substitucions + 7 omissions + 8 insercions = **70/97 (72,16 %)**, 10 segments, 7,08 s. BSC: 2 + 2 + 0 = **4/97 (4,12 %)**, 2 segments, 76,68 s. Els temps inclouen càrrega i procés, no hash ni descàrrega. S’han verificat els límits dels segments i el mode privat 0600; no les paraules ni l’atribució humana. Aquesta és una comprovació del motor de la PR sobre un dels quatre clips anteriors, **no** una cinquena observació independent.

El corpus no demostra qui parla en un ple municipal. No s’ha mesurat el canvi català/castellà, solapaments, desviació del minut, noms, negacions ni cost de revisió humana sobre el vídeo de Cardedeu. No s’han publicat fitxers d’àudio, transcripcions ni esborranys.
