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
  menú principal sense retirar la ruta antiga ni aturar la recollida. La llista
  pública és rotativa: fins a 45 entrades recents dels darrers 60 dies, més els
  avisos amb termini vigent. L’històric recollit queda al registre privat.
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
   Si una pàgina presenta una capçalera nativa prou llarga i un cos escanejat,
   el cos pot quedar sense OCR. El dossier assenyala que només s’ha verificat
   la capa de text i cal obrir les pàgines decisives abans de publicar.

3. **Recuperació abans d’escriure.** Comencem amb la cerca oficial i un índex
   SQLite FTS5 de títols i passatges. Les pàgines i les dates es conserven al
   dossier; el filtre temporal s’aplica abans de cercar-hi. Les coincidències
   de nom/àlies són candidates a revisar, no identificacions d’expedient. No fem servir l’aparició del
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
   versió concreta quan una persona l’ha revisada. Un PR públic pot contenir codi
   i, després de l’aprovació, només el JSON públic del número. Mai hi posem
   l’esborrany, el dossier, les proves privades ni el manifest intern. Si no es
   pot confirmar la destinació privada, aturem l’enviament. Si la cobertura és
   incompleta, cal un avís abans de publicar i l’aprovació explícita.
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
3. Pilot privat d’una edició amb control humà. El cron del dia 1 omet un mes
   ja publicat abans de consultar fonts, IA o SMTP, inclòs desembre mentre
   hi hagi el número 00. La prova manual encara pot generar un dossier en
   privat sense enviar-lo; cap dels dos casos sobreescriu el pilot.
4. Activar l’entrega només amb permisos i formulari de revisió verificats.
   Desplegar la vista pública només després d’aprovar; continuar verificant
   cobertura de les fonts i caducitat dels avisos.
5. Si el primer pilot falla, mantenir el número publicat i la recollida diària,
   desactivar l’entrega nova i tornar a la redacció manual amb el dossier. Si el
   canvi visual confon, revertir la plantilla, no destruir les rutes d’edicions.

## Què implementa aquest PR i què cal validar

- **Portada i publicació:** darrer número complet a portada, permalink del número,
  índex, arxiu, impressió i PDF quan existeix. L’antic radar conserva l’enllaç, però
  queda fora de la portada i del menú principal. El paquet privat no genera cap
  commit públic; el pas de publicació és una acció posterior, manual i revisada.
- **Fonts i dossier:** es pot llegir l’inventari acumulat de D1 amb un token
  [D1 Read](https://developers.cloudflare.com/api/d1/methods/query/) o una còpia
  SQLite de només lectura, i fer una repassada als portals oficials. La data de
  captura i l’empremta dels bytes recuperats són diferents del \`seen\` i el digest
  del fragment antic de D1. Quan no podem recuperar el document complet, anotem
  què falta: no promovem un fragment antic a prova completa. Les crides a les
  fonts tenen límits visibles; no prometen un arxiu històric íntegre.
- **Dossiers generals:** els candidats es calculen amb frases repetides en
  títols i es contrasten amb FTS5 i la cerca municipal. Una notícia única també
  entra al dossier mensual, sense necessitat de tenir una etiqueta recurrent.
  Incloure una pàgina com a context no certifica que sigui el mateix expedient.
  Les etiquetes publicades del pilot es conserven, però el radar només vincula
  un dossier si l’URL consta en una edició revisada. Una pàgina del mateix barri
  no hereta l’etiqueta. Les fonts que requereixen comprovació manual apareixen
  com a pendents.
- **Redacció i entrega:** el redactor separa novetat, impacte, acció i antecedent,
  valida la cita literal i les dades numèriques, i deixa buits explícits.
  L’entrega només s’executa amb el proveïdor d’IA configurat de manera explícita
  i una ruta SMTP privada. Cal aprovar expressament la política; només arriben
  al proveïdor els fragments de les rutes autoritzades, tant l'original com
  la final si hi ha redirecció. El correu només porta la lectura i el manifest,
  no el dossier cru ni els originals. Un filtre de patrons no garanteix
  anonimització. Vegeu [lliurament privat](lliurament-privat.md).
  L’aprovació comprova l’empremta de la proposta revisada; la publicació efectiva
  encara requereix revisar la versió i lliurar-la per la via habitual.
- **Proves reals aïllades:** la cerca nativa de l’Ajuntament, a partir de
  l’anunci de La Granada publicat el 17/12/2026, va recuperar l’acord municipal
  de juliol de 2024, la primera pedra de novembre de 2025 i l’actualització de
  setembre de 2026 sense introduir els antecedents com a URLs de llavor. També
  es van extreure PDFs municipals reals. Una redacció d’IA sobre aquest dossier
  va passar el validador i es va poder lliurar via SMTP TLS de loopback. A la
  prova de lliurament reforçada es van rebre l’HTML i el manifest, sense traces
  crues ni el dossier complet. Això no prova que la programació d’un compte real
  tingui els secrets, permisos o proveïdor necessaris. No s’ha enviat res a
  ningú ni s’ha modificat el número 00.
- **Exemple nou per provar:** l’inventari municipal del [Can Diumer (p. 60 del
  PDF)](https://www.cardedeu.cat/media/repository/mediambient/0212141209_ipvcjardinsprivatsenzonaurbanaiarbressingularsinclosos1999antic.pdf#page=60)
  és una font per identificar l’element. En una prova real, l’índex va
  recuperar la fitxa 9041 amb OCR a la pàgina 60, sense regles per a aquest
  tema. No es va donar per confirmat automàticament ni el nom científic a partir
  de l’OCR local ni que una actuació actual hagi rebut autorització o s’hagi
  executat. Els avisos del mateix sector no demostren identitat.

Fem servir els patrons de [CivicCast Brief](https://github.com/scottconverse/civiccast-brief)
i [Plens.Barcelona](https://plens.barcelona/about/) com a referents, no com a
dependències: cal conservar l’original, l’instrument de verificació i l’estat de
les etapes, i separar el fragment verificat de la interpretació.

**Abans d’activar-ho:** prova programada amb credencials i una bústia pròpies,
lectura de D1 i cobertura local revisada, i revisió humana d’una edició. No
s’ha acreditat una vinculació AP-7 concreta, no s’ha verificat una execució de
gener a producció, ni s’ha configurat la selecció de proveïdor o la bústia del
projecte en aquesta branca. La migració a un índex D1 persistent, l’export PDF
automàtic, la cerca híbrida i l’extracció específica de tots els annexos de
portals que no els ofereixen com a enllaços web no formen part d’aquesta versió.
