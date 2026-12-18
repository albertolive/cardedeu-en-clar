# Cardedeu en Clar: un butlletí mensual amb fonts que es poden comprovar

## Què estem fent

Un número mensual en català planer, com un diari de poble: què s’ha decidit, què ve
d’abans, per què importa i, si escau, què pots fer i fins quan. Relacionem notícies,
edictes, acords, annexos i normes; no convertim un RSS en un resum automàtic. No
som una publicació de l’Ajuntament. No atribuïm a un projecte una dada d’un altre
només perquè és al mateix barri o tracta del mateix tema.

## Una publicació, no dos productes

- La portada és el darrer número complet. L’enllaç estable del número i la portada
  fan servir el mateix contingut, amb índex navegable. L’hemeroteca recupera els
  números anteriors. El PDF és una opció de lectura/impressió, mai un pas obligat.
- La recollida diària alimenta la redacció. Traiem el radar cru de portada i del
  menú principal, no esborrem els enllaços antics ni aturem la recollida.
- Només posem un avís al davant si hi ha una acció que el veïnat ha de fer abans
  del proper número. Cal que una persona n’aprovi el text i la font, indicar a
  qui afecta, l’acció, el termini verificat i retirar-lo quan caduqui. La data de
  retirada d’un tauler no és necessàriament el termini del tràmit.

## De la font al número

1. **Inventari i snapshots.** Fonts oficials per competència: Ajuntament i actes
   del Ple per a acords municipals, e-Tauler pels edictes i annexos, BOPB per a
   publicació provincial, DOGC/Portal Jurídic i Registre de Planejament, BOE i
   ministeri si l’actuació és estatal. Anotem URL, òrgan, expedient si hi és, data
   publicada (no inventar-la), data de captura, empremta i cobertura. Si una font
   no es pot llegir, l’anotem. Cal donar d’alta i verificar les rutes del Ple de
   2027, no assumir que les de 2026 continuen prou. Revisem captures tardanes i
   rectificacions, sense canviar silenciosament un número ja publicat.
2. **Lectura real.** Extraiem text natiu per pàgina del PDF; fem OCR per a pàgines
   escanejades o quan el text és insuficient, no només en els primers 20 fulls.
   Els pressupostos i límits operatius han de donar un informe explícit de pàgines
   no llegides. El flux actual conserva fragments del principi i final i separa
   els adjunts; això no equival a llegir-los tots. Conservem l’evidència privada
   per pàgina, no aboquem PDFs anuals sencers al model ni al repositori.
3. **Recuperació abans d’escriure.** Comencem amb la cerca oficial i un índex
   SQLite FTS5 de text per pàgina, curs temporal i identitat del dossier
   (nom/àlies, municipi, expedient si n’hi ha). No fem servir l’aparició del
   municipi o una similitud com a demostració d’identitat. Contrastem documents
   del mes, documents anteriors, discrepàncies i altres projectes propers.
   Donem al redactor paquets curts de fragments verificables. Un resultat
   ambigu, un annex que falta o una norma sense vigència acreditada queden
   com a pendent de revisió, no com una història ja resolta.
4. **Redacció i verificació.** Separem la veu editorial del document original.
   Cada afirmació material (estat, terminis, dates, imports, obligacions) lliga
   amb font, versió, pàgina si escau i cita localitzable. Verifiquem mecànicament
   la coincidència literal de la cita amb el text extret; una persona o una prova
   editorial separada comprova si la cita realment prova allò que diu la frase.
   Una menció a una llei no autoritza afirmar que està en vigor ni que s’aplica.
   Una aprovació inicial no és una aprovació definitiva.
5. **Entrega privada abans de publicar.** Previsualització privada cada mes, amb
   cobertura, incidències i proves per revisar. Només s’autoritza publicar una
   versió concreta quan una persona l’ha revisada. Un PR d’un repositori públic
   pot contenir codi, no l’esborrany ni les proves privades. Si no es pot confirmar
   la destinació privada, aturem l’enviament. No obrir PRs públics d’edicions ni
   generar una publicació amb informació incompleta sense avís i aprovació.
   Preveiem correccions visibles després de publicar, no reescriptures invisibles.

## Casos d’acceptació

- **La Granada**, nova comunicació → cerca al domini oficial per recuperar
  decisions anteriors sense introduir un parell d’URLs com a resposta. Separar
  aprovació de la creació, obra, inauguració, preinscripció i funcionament;
  descartar una altra escola del mateix municipi i marcar dates provisòries.
- **POUM i Serreta**, l’edició pilot 00 és la referència de qualitat: al POUM
  diferenciar el programa de participació (p. 24) de les decisions pendents; a la
  Serreta recuperar l’acord d’octubre i la moció (p. 4–5).
- **Residus**, el títol del BOPB diu «definitiva», però la font signada al pilot
  diu «inicial» (p. 7). Comptar com a falta greu de precisió si el sistema ho
  presenta sense aquest contrast; no extrapolar la vigència.
- **AP-7**: no s’ha d’identificar ni unir un anunci i una actuació anterior sense
  documentar almenys el tram i l’expedient o una concordança verificable. Si no
  es pot demostrar, es manté obert i fem servir un altre cas amb evolució provada.
- **Casos negatius**: annex il·legible, pàgina mixta/escanejada passat el full 20,
  document del dia 30 capturat el dia 1, prova que només menciona la zona, cita
  present a un altre full i URL fora de les fonts. Una prova amb un redactor
  fals comprova el contracte del verificador, no la qualitat d’un model real.

## Mesura, costos i desplegament

Avaluem primer la recuperació: encerts dels antecedents i pàgines clau per cas
(recall@k), distractors acceptats, pàgines no cobertes i cites sense suport.
Després avaluem la redacció amb un corpus i dossier idèntics: exactitud, utilitat
veïnal, pendents visibles, cap data o vigència suposada. Prenem el pilot 00 com a
referència, no com a demostració que l’automatització ja reprodueix el resultat.
Conservem una prova manual amb documents reals sense presembrar les respostes.

SQLite FTS5 és el punt de partida i D1 també anuncia [FTS5](https://developers.cloudflare.com/d1/sql-api/sql-statements/).
Mesurem abans d’afegir cap infraestructura: si taules o PDFs complexos donen
problemes, comparem [Docling](https://docling-project.github.io/docling/reference/docling_document/)
en els mateixos documents. Si falten antecedents per vocabulari diferent, provem
cerca híbrida (FTS més vector amb filtres de dossier/jurisdicció i dates).
[Vectorize](https://developers.cloudflare.com/vectorize/reference/metadata-filtering/)
pot ser candidat; no pagar ni activar embeddings o GraphRAG per defecte.
Presupostarem OCR per pàgina, redacció per fragment/cas i temps humà. Posem límits,
registrem les omissions i evitem el cost de reprocessar una empremta igual.

1. Executar en local amb fonts oficials, una sortida de prova no pública i
   revisar les cites: cap secret, canvi al cron diari, automatització real ni
   escriptura a D1 de producció.
2. Revisió independent del PR i de les proves. Posar al PR el codi i els resultats
   de tests, no els fragments privats extrets.
3. Pilot privat d’una edició amb control humà. El flux vigent del dia 1 se
   saltaria desembre perquè ja hi ha l’edició 00; el salt no és un èxit de
   redacció. No usar `force` amb desembre ni sobreescriure el pilot per provar.
4. Activar l’entrega només amb permisos i formulari de revisió verificats.
   Desplegar la vista pública només després d’aprovar; continuar verificant
   cobertura de les fonts i caducitat dels avisos.
5. Si el primer pilot falla, mantenir el número publicat i la recollida diària,
   desactivar l’entrega nova i tornar a la redacció manual amb el dossier. Si el
   canvi visual confon, revertir la plantilla, no destruir les rutes d’edicions.

### Abast d’aquesta branca

Prova local d’ingestió i recuperació amb cites i HTML privat, mantenint separat
el pipeline diari. Els fitxers i el PR documenten quins canvis s’han afegit a la
portada i quina infraestructura d’entrega s’ha preparat. L’activació, el
lliurament en una destinació autenticada i l’aprovació d’un número real no es
consideren verificats fins completar el primer pilot privat. El calendari
d’alertes, la migració a un índex D1 persistent, la cerca híbrida i l’automatització
de l’export PDF no són condicions per aprovar els canvis reversibles de la brúixola
editorial.
