# Handleiding beheerder

De beheerder richt het portaal in en houdt het gezond. Alles staat onder **Beheer** (alleen zichtbaar voor beheerders). Een beheerder kan daarnaast alles wat een coördinator kan.

## Inloggen en account
- Je logt in met naam, wachtwoord en een code uit je authenticator-app (2FA).
- Onder **Mijn account** wijzig je je wachtwoord, e-mailadres (nodig voor "wachtwoord vergeten") en 2FA. Je kunt jezelf daar ook op andere apparaten uitloggen.
- Raak je je telefoon kwijt: gebruik een van de 8 herstelcodes. Elke code werkt één keer. Een andere beheerder kan je 2FA resetten.

## Aantal routes
Stel het aantal routes in. Een route die nog stembureaus of openstaande berichten heeft, kun je niet weghalen.

## Stembureaus
- *Beheer → Stembureaus*: handmatig toevoegen, verwijderen of wijzigen. Met het potloodje (✎) achter een stembureau pas je nummer, naam, adres, telefoon en route aan, ook na importeren; bestaande berichten en aantallen blijven bij het stembureau horen.
- **Importeren**: sleep een `.csv`, `.xlsx` of `.ods` in het scherm. Een kopregel is verplicht. Herkende kolommen: `nummer` (of `sbNummers`), `naam` (of `locatie`), `adres` (of straat/huisnummer/toevoeging/postcode/plaats), `telefoon`, `route`. Je ziet eerst een voorbeeld. Bestaande stembureaus worden bijgewerkt; je kunt eerst alles wissen. Op de importpagina kun je een **leeg sjabloon** of een **voorbeeld met verzonnen gegevens** downloaden (Excel, met een tabblad Uitleg).
- Controleer na de import adressen en telefoonnummers steekproefsgewijs.

## Gebruikers
- *Beheer → Gebruikers*: rollen zijn **beheerder**, **coördinator** en **chauffeur** (gekoppeld aan één route) en eventueel **ontvanger** (alleen de pagina Ontvangst). De rol van een bestaande gebruiker wijzig je in de lijst met de keuzelijst en *Wijzig*; kies bij chauffeur ook de route. Je eigen rol en die van de enige beheerder kun je niet wijzigen.
- **In bulk chauffeursaccounts maken**: één per route (`route1`, `route2`, …) met een tijdelijk wachtwoord. Bij de eerste keer inloggen moet het wachtwoord gewijzigd worden. Download de lijst met tijdelijke wachtwoorden als Excel om per persoon uit te delen.
- **Selectie**: vink gebruikers aan en kies een actie: nieuw tijdelijk wachtwoord, 2FA resetten, route wijzigen of verwijderen.
- Een wachtwoordwijziging of reset beëindigt alle lopende sessies van die gebruiker.
- Bij een blokkade na te veel inlogpogingen: wacht 15 minuten.

## Werkwijze
*Beheer → Chauffeurs*:
- **Acceptatie door chauffeur**: aan = de chauffeur moet een toegewezen stembureau eerst accepteren ("ik ga erheen"). Zolang dat niet is gebeurd kan de coördinator het naar een andere route verplaatsen; de oude route krijgt daarvan een melding. Een instelbare waarschuwing kleurt niet-geaccepteerde opdrachten oranje en later rood.
- **Rijvolgorde**: aan = de chauffeur en de coördinator kunnen opdrachten onderweg met ▲ en ▼ eerder of later in de rij zetten. De volgorde is voor beiden zichtbaar ("Volgorde 1, 2, …"). Uit = opdrachten staan op volgorde van acceptatie.
- **Geluid bij nieuw bericht** voor coördinatoren, en **melding voor chauffeurs** (pop-up, geluid, trillen). Beide kun je uitzetten.

## Sms-ontvangst en bewaking
- Hier staan de **webhook-** en **heartbeat-URL** met de geheime sleutel, en de status van de gateway: verbonden, storing of nog geen heartbeat, met de tijd van de laatste heartbeat en sms.
- **Storing na** … seconden: aanbevolen 300 tot 600 bij een ping per minuut.
- **Meldings-URL**: bijvoorbeeld een geheime ntfy-topic. Je krijgt een pushbericht bij een storing en bij herstel.
- **Webhook-sleutel**: kies *huidige behouden*, *nieuwe veilige sleutel* of *zelf invullen*. Een zelfgekozen sleutel is makkelijk te raden; gebruik die alleen om te testen. Na het wijzigen moet de sleutel ook in de gateway aangepast worden.

## Koppeling voor een leverancier (API)
Op de kaart staan twee gegevens om bij de leverancier in te vullen: de **URL** en de **API-key** (met een knop Kopieer). De leverancier voegt zelf de rest toe. Optioneel vul je de **afzender** in zoals de leverancier die meestuurt (bijvoorbeeld de naam van je gemeente); dan worden alleen berichten met die afzender aangenomen.

Kan de leverancier alleen een verzoek in het formaat van een sms-gateway sturen (`POST …/api/v1/berichten/url?sender=…&receiver=<sleutel>&content=<stembureaunummer>`, zonder header of JSON), gebruik dan dat adres met dezelfde API-sleutel. Het staat op dezelfde kaart. De sleutel staat dan in de URL; zie de privacytekst.

Voor een softwareleverancier die zelf berichten wil aanleveren: *Beheer → Koppelingen → Koppeling voor een softwareleverancier → API-koppeling aanzetten*. Je krijgt een eigen sleutel en het adres `…/api/v1/berichten`. Geef beide aan de leverancier, bij voorkeur via een veilig kanaal. De leverancier meldt een stembureaunummer met een JSON-verzoek (zie de README voor het voorbeeld). Het bericht verschijnt dan net als een sms in het portaal. Heb je de sleutel gedeeld met de verkeerde, of is de samenwerking voorbij: *Nieuwe sleutel genereren* of *Uitzetten* maakt de oude sleutel meteen ongeldig. De sms-gateway merkt daar niets van.

## Overzichtsscherm
`/scherm` toont op een grote monitor per route het aantal open opdrachten (kleur op wachttijd), wachtende berichten, klaar vandaag en een storingsbalk. Ingelogd werkt het meteen. Voor een scherm dat niet ingelogd hoeft te zijn maak je een **geheime link**. Die toont alleen nummers, namen en wachttijden, geen adressen of telefoonnummers. Wie de link heeft kan meekijken: deel hem niet en trek hem in als hij uitlekt. Instelbaar is de wachttijd waarna een route oranje en rood wordt.

## E-mail
*Beheer → Koppelingen → E-mail*: SMTP-server, poort, beveiliging, eventueel gebruiker en wachtwoord, afzender en webadres van de site. *Opslaan en testmail* controleert de instellingen. Zonder mail is er geen "wachtwoord vergeten"; de beheerder reset dan wachtwoorden.

## Back-up en herstel
*Beheer → Back-up en opruimen*:
- Elke nacht vanaf 03:00 wordt automatisch een back-up gemaakt; je stelt in hoeveel er bewaard blijven.
- **Download** af en toe een back-up en bewaar die op een andere plek. Een back-up bevat wachtwoord-hashes en 2FA-sleutels, dus bewaar hem veilig.
- **Herstellen** vervangt alle gegevens door die uit het bestand. Doe dat alleen bewust.

## Stembescheiden (optionele module)
*Beheer → Stembescheiden*. Standaard staat de module uit en verandert er niets. Zet je hem aan, dan geeft de chauffeur bij **Klaar** aan wat hij meeneemt, per verkiezing.
1. **Soorten:** bepaal zelf wat jullie gebruiken, bijvoorbeeld transportbox, stembus, tas of krat. Met *Voorbeelden toevoegen* krijg je een startlijst. Per soort stel je een categorie (transportbox/stembus, envelop met proces-verbaal of overig), een standaardaantal, de volgorde en actief/inactief in. Een soort die al is ingevuld kun je niet verwijderen, wel uitzetten.
2. **Verkiezingen van de dag:** maak per verkiezing een regel (naam en datum) en kies welke soorten erbij horen. Zijn er meerdere verkiezingen op één dag, dan ziet de chauffeur een blok per verkiezing. Alleen actieve verkiezingen verschijnen.
   Is niet elke verkiezing op elk stembureau, kies dan bij de verkiezing *Geldt voor → alleen geselecteerde* en vink onder *Stembureaus kiezen* de stembureaus aan (met *alles aan* en *alles uit* als hulp). Een nieuwe verkiezing geldt voor alle stembureaus. De chauffeur en de ontvanger zien dan per stembureau alleen de verkiezingen die daar gelden; aantallen die al zijn ingevuld blijven zichtbaar. Bij het importeren van stembureaus kun je dit ook regelen met de optionele kolom **verkiezingen** (namen gescheiden door een puntkomma, bijvoorbeeld `Gemeenteraad; Referendum`): een genoemde verkiezing geldt daarna alleen nog voor de stembureaus die hem noemen. Zie het sjabloon op de importpagina.
3. **Module aan** en eventueel **Invullen verplicht voor chauffeurs**. Bij verplicht kan de chauffeur pas afronden als de aantallen zijn ingevuld; ze staan voorgevuld met het standaardaantal. Bij niet verplicht kan hij ook kiezen voor *Alleen klaar, zonder aantallen*.

Coördinatoren en beheerders kunnen afronden zonder aantallen en de aantallen later aanvullen of corrigeren via dezelfde pagina. Elke wijziging komt in het logboek (type *Stembescheiden*). Zet je de module weer uit, dan blijven de ingevulde aantallen bewaard.

## Rapportage
Onder **Rapportage** (ook zichtbaar voor coördinatoren) staat een managementrapport:
- cijfers in het kort: berichten, afgerond, nog open, looptijd, gateway-storingen;
- doorlooptijden: gemiddeld, mediaan, langste en kortste, van toegewezen tot klaar, van ontvangen tot klaar en van ontvangen tot toegewezen;
- welke stembureaus als eerste en als laatste klaar waren, en welke het langst of het kortst bij een route lagen;
- per route en drukte per uur;
- een lijst van alle stembureaus, en een download als Excel.

*Rapport bekijken* toont de huidige gegevens. Met **Verkiezing vastleggen** (alleen beheerders) bewaar je een kopie met alleen cijfers: stembureaunummer en -naam, route en tijdstippen. Sms-teksten, adressen en telefoonnummers worden niet bewaard. Een vastgelegd rapport blijft staan als je daarna opruimt. Bij *Opruimen* kun je de berichten ook meteen laten vastleggen onder een naam. Bij een stembureau dat meerdere keren meldt, tellen de tijden van de eerste melding.

## Opruimen na de verkiezing
*Beheer → Back-up en opruimen → Opruimen*: leg eventueel eerst de rapportage vast, en wis daarna berichten, chauffeursaccounts, stembureaus (adressen en telefoonnummers), het logboek en de automatische back-ups. Je kiest zelf wat en typt ter bevestiging OPRUIMEN. Wissen kan niet ongedaan worden gemaakt. Als je de back-ups niet mee wist, maakt de app eerst een back-up; die bevat dan nog de gegevens en moet je later zelf verwijderen. Gedownloade back-ups buiten de server ruim je zelf op. Beheerders- en coördinatoraccounts blijven bestaan.

## Logboek
*Beheer → Logboek* toont de laatste 200 acties (inloggen, wachtwoorden, toewijzingen, gateway-storingen en herstel, instellingen). Filter op type met de keuzelijst bovenaan. Handig om storingen en wijzigingen na te gaan.

## Dagelijks en tijdens de verkiezing
Vóór de verkiezingsdag: stembureaus gecontroleerd, accounts uitgedeeld, testsms gestuurd, gateway "verbonden", back-up gedownload.
Op de dag: houd het overzichtsscherm of **Beheer** in de gaten voor storingen; controleer de gateway-telefoon bij een storingsmelding (stroom, bereik, app actief).
Daarna: eventueel een back-up downloaden voor je archief, daarna *Beheer → Back-up en opruimen → Opruimen*.

## Problemen
| Probleem | Oplossing |
|---|---|
| Sms komt niet binnen | Controleer de webhook-URL en sleutel in de gateway; kijk bij *Gateway* of de sleutel klopt |
| Storing terwijl de gateway werkt | Storingstijd te laag; verhoog naar 300–600 s. Zet batterij-optimalisatie uit |
| Gebruiker kan niet inloggen | Wachtwoord resetten via Gebruikers; bij 2FA-probleem 2FA resetten |
| Bericht zonder stembureau | Nummer staat niet in de lijst; het bericht komt als niet herkend binnen. Wijs handmatig toe of voeg het stembureau toe |
| Database kwijt na herstart | Volume stond niet op `/data` (zie de installatiehandleiding) |

## Controle op de centrale locatie
Onder *Beheer → Stembescheiden* kun je naast de module ook **Controle op de centrale locatie** aanzetten (alleen mogelijk als Stembescheiden aan staat). Er verschijnt dan een pagina **Ontvangst**. Daar staat per afgerond stembureau wat de chauffeur opgaf; de ontvanger bevestigt met **Klopt** of voert de ontvangen aantallen in, eventueel met een opmerking, of kiest **Niets ontvangen**. Afwijkingen zijn direct zichtbaar, de totalen laten zien wat nog moet binnenkomen, je kunt de pagina filteren op route (handig om één busje in één keer af te handelen), en met *Excel downloaden* haal je alles op (met hetzelfde routefilter) (bijvoorbeeld als invoer voor het overdrachtsdocument).

Voor de balie op de centrale locatie kun je een gebruiker met de rol **ontvanger** aanmaken (*Beheer → Gebruikers*). Die ziet alleen de pagina Ontvangst, zonder telefoonnummers, adressen of instellingen. Coördinatoren en beheerders hebben de pagina ook.

## Ontvangstbevestiging aan de voorzitter
Onder *Beheer → Stembescheiden* kun je **Ontvangstbevestiging mailen naar de voorzitter** aanzetten. Dat werkt alleen als e-mail is ingesteld (*Beheer → Koppelingen → E-mail*). De chauffeur ziet dan bij het invullen van de aantallen een optioneel veld voor het e-mailadres van de voorzitter. Na **Opslaan en klaar** krijgt de voorzitter een mail met de meegenomen aantallen. Het adres wordt nergens opgeslagen en komt niet in het logboek; het logboek vermeldt alleen dat er een bevestiging is verstuurd. Mislukt het versturen (bijvoorbeeld een typfout in het adres of een storing bij de mailserver), dan krijgt de chauffeur dat niet te zien en kan het niet opnieuw worden verstuurd, omdat het adres niet bewaard wordt. Er wordt per opdracht maximaal één mail verstuurd, en niet bij een latere correctie.

De tekst van de bevestiging pas je aan op dezelfde pagina, in de kaart *Tekst van de ontvangstbevestiging*. Je kunt de velden `{nummer}`, `{naam}`, `{datum}`, `{tijd}`, `{aantallen}` en `{gemeente}` gebruiken; ze worden bij het versturen ingevuld. Zet in de afsluiting bijvoorbeeld de naam en het telefoonnummer van de coördinator. Met *Testmail naar mezelf* ontvang je een voorbeeld op het e-mailadres van je eigen account (Account), en *Standaardtekst herstellen* zet de oorspronkelijke tekst terug. De vaste zin dat het adres niet is opgeslagen wordt altijd onder de tekst gezet.

## Telefoonnummers van voorzitters verbergen
Onder *Beheer → Stembureaus* kun je **Telefoonnummers van voorzitters tonen** uitzetten. De nummers staan dan niet meer in beeld op het portaal en in de lijsten. De knop *Bel voorzitter* bij de chauffeur blijft werken, zodat de chauffeur nog wel kan bellen; het nummer zelf staat dan alleen in de link van de knop.

## Sms versturen (optioneel)
Onder *Beheer → Koppelingen → Sms versturen* zet je deze functie aan. Standaard staat hij uit. Je kiest apart of de **voorzitter** een sms krijgt zodra de chauffeur de opdracht accepteert (of, als acceptatie niet verplicht is, zodra de opdracht is toegewezen), en of de **chauffeur** een sms krijgt bij een nieuwe opdracht. De teksten kun je aanpassen; voor de voorzitter kun je `{nummer}` en `{naam}` gebruiken. Het nummer van de voorzitter komt uit het stembureau; de nummers van chauffeurs vul je in onder *Beheer → Chauffeurs → Telefoonnummers voor sms*, alleen met hun toestemming. Chauffeurs kunnen het nummer ook zelf invullen of wissen op hun accountpagina (klik op de naam rechtsboven), zodra de sms voor chauffeurs aan staat.

Onder het kopje **Wachtrij** zie je welke sms'jes nog klaarstaan: *wacht* (nog niet opgehaald), *onderweg* (de gateway verstuurt hem) of *mislukt* (met de reden van de gateway). Verstuurde sms'jes verdwijnen meteen uit de lijst. Met *Verwijderen* haal je één sms weg, met *Wachtrij legen* alle; ze worden dan niet meer verstuurd.

Het portaal verstuurt zelf niets. Het zet de sms in een wachtrij en jouw sms-gateway (de Android-app of de Raspberry Pi-gateway) haalt die op en verstuurt hem. Vul in de gateway de URL en de sleutel in die onder de kaart staan; naast *Laatst gezien* zie je of de gateway verbonden is. Met **Testsms versturen** stuur je een testbericht naar een nummer dat je invult; daarnaast zie je of de gateway hem heeft verstuurd. Met *Nieuwe sleutel* maak je een nieuwe sleutel; de gateway moet die dan krijgen. Gebruik je dit niet, laat de optie dan uit.
