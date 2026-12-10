# Handleiding coördinator

De coördinator ontvangt de meldingen van de stembureaus, wijst ze toe aan een route en houdt het overzicht. Je werkt in het **Portaal**. De pagina ververst zichzelf; je hoeft niet te herladen.

## Inloggen
Log in met je naam, wachtwoord en de code uit je authenticator-app. Bij de eerste keer stel je 2FA in en bewaar je de 8 herstelcodes veilig. Onder **Mijn account** wijzig je je wachtwoord en e-mailadres.

## Het portaal
Het portaal bestaat uit vier lijsten:
1. **Nieuw**: berichten die nog geen route hebben.
2. **Wacht op acceptatie**: toegewezen, maar de chauffeur heeft nog niet bevestigd. Deze lijst zie je alleen als de beheerder acceptatie heeft aangezet.
3. **Onderweg**: de chauffeur is onderweg.
4. **Klaar (laatste 20)**: afgeronde opdrachten.

Bij een nieuw bericht hoor je een geluid, als de beheerder dat heeft aangezet. Je kunt het geluid met het luidsprekertje in de kop aan- of uitzetten. Browsers eisen dat je eenmaal op de pagina klikt voordat geluid werkt.

## Een bericht afhandelen
Elk bericht toont het stembureau met adres, voorzitter, telefoonnummer en de ontvangen tekst.
1. Het portaal adviseert een route. Klik op de oranje knop **Advies: route X** om die te kiezen.
2. Wil je een andere route, klik dan op **Andere route** en kies er een.
3. Het bericht gaat naar **Onderweg** (of naar *Wacht op acceptatie*) en verschijnt bij de chauffeur van die route.
4. De chauffeur belt de voorzitter en rondt af. Het bericht komt in **Klaar**.
5. Met **Klaar** kun je een bericht ook zelf afronden, bijvoorbeeld als de chauffeur dat vergeten is.

### Als acceptatie aan staat
- **Namens chauffeur accepteren**: als de chauffeur niet kan klikken maar wel onderweg is.
- **Verplaatsen**: zolang de chauffeur nog niet heeft geaccepteerd, kun je het stembureau naar een andere route verplaatsen. De oude route krijgt een melding dat het stembureau is toegewezen aan een andere route.
- Opdrachten die te lang niet zijn geaccepteerd worden oranje en daarna rood. Bel de chauffeur of verplaats de opdracht.

### Overig
- **Verwijderen**: bijvoorbeeld bij een foutieve of dubbele sms. Een verwijderd bericht kun je niet terughalen.
- Berichten van een nummer dat niet in de lijst staat komen als niet herkend binnen. Zoek het stembureau op of vraag de beheerder het toe te voegen.

## Routes
De pagina **Routes** toont per route wat er speelt: wacht op acceptatie, onderweg en klaar vandaag, met de stembureaunummers tussen haakjes. Klik op een route om te zien wat de chauffeur ziet.

## Rijvolgorde
Staat de rijvolgorde aan (Beheer → Chauffeurs), dan kun je op de routepagina de opdrachten onderweg met ▲ en ▼ eerder of later zetten. De chauffeur ziet de nieuwe volgorde meteen en kan zelf ook wisselen. Opdrachten die net zijn geaccepteerd komen onderaan.

## Stembescheiden
Staat de module Stembescheiden aan (Beheer), dan geeft de chauffeur bij **Klaar** aan wat hij meeneemt. Jij kunt een opdracht ook afronden zonder aantallen. In het menu staat dan **Stembescheiden**: daar zie je de totalen per verkiezing en soort, de totalen per route en alle afgeronde opdrachten met hun aantallen. Met *Toon alleen zonder aantallen* zie je wat nog ontbreekt. Via **Invullen** of **Wijzigen** (ook in de lijst met afgeronde opdrachten op het portaal) vul je aantallen aan of corrigeer je ze. De totalen komen ook in de rapportage en in de Excel-download.

## Rapportage
Onder **Rapportage** zie je het huidige rapport en de vastgelegde verkiezingen: aantallen, doorlooptijden, welke stembureaus als eerste en als laatste klaar waren, per route en per uur. Je kunt het als Excel downloaden. Vastleggen en verwijderen doet de beheerder.

## Overzichtsscherm
`/scherm` is bedoeld voor een grote monitor. Je ziet per route het aantal open opdrachten (kleur naar wachttijd), de wachtende berichten, hoeveel er vandaag klaar zijn en een storingsbalk. Een kleine knop rechtsonder zet het scherm op volledig scherm.

## Storingsmelding
Een rode balk "Storing: de sms-gateway heeft zich al lang niet gemeld" betekent dat er mogelijk sms'jes niet binnenkomen. Controleer de gateway-telefoon (stroom, bereik, app) of waarschuw de beheerder. Binnenkomende sms'jes blijven dan mogelijk onderweg; vraag de voorzitters zo nodig om te bellen.

## Tips
- Houd het portaal open in één browservenster; laat het scherm niet in slaapstand gaan.
- Controleer bij twijfel het adres en bel de voorzitter, vooral bij een niet herkend nummer.
- Log uit op gedeelde computers.

## Ontvangst op de centrale locatie
Staat de controle op de centrale locatie aan, dan heb je in het menu ook **Ontvangst**. Kies bovenaan een **route** om in één keer te zien wat uit één busje komt (de totalen gelden dan voor die route). Zoek een stembureau op nummer, druk op **Klopt** als alles is zoals de chauffeur opgaf, of kies **Aantallen** om de ontvangen aantallen in te voeren, met een opmerking bij een afwijking. Standaard zie je wat nog moet binnenkomen; met de keuzelijst bekijk je ook de afwijkingen en alles wat al is ontvangen.

## Een stembureau handmatig toevoegen
Boven de lijst op het portaal staat een kleine **+**. Tik erop, vul het stembureaunummer in en kies *Toevoegen*: er komt een nieuwe opdracht, alsof het bericht per sms binnenkwam. Staat het nummer niet in de stembureaus, dan verschijnt het als onbekend bericht.

## Tijden en dagen
Bij berichten van een eerdere dag staat de dag erbij ("gisteren 21:14"). Een dag loopt tot 4 uur 's nachts: een bericht van 00:30 hoort nog bij dezelfde verkiezingsdag en de teller "klaar vandaag" telt dan gewoon door.

## Voortgangstellers
Onderaan het portaal en het grote scherm staan drie kleine tellers: **Gemeld** (stembureaus die een bericht hebben gestuurd), **Opgehaald** (stembureaus waarvan de chauffeur klaar heeft gemeld) en **Aangekomen op centrale locatie** (stembureaus waarvan de ontvangst is gecontroleerd; alleen zichtbaar als die controle is aangezet). Een stembureau telt per teller één keer, ook als het meerdere berichten stuurt. De tellers gelden voor alle gegevens sinds de laatste opruiming (*Beheer → Opruimen*), niet per dag. Klik op een teller om te zien welke stembureaus al geteld zijn en welke nog niet.
