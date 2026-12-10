# Changelog

Alle noemenswaardige wijzigingen worden hier bijgehouden. Opzet volgens [Keep a Changelog](https://keepachangelog.com/nl/); versies worden als git-tag (`v1.0.0`) en als Docker-image met dezelfde tag gepubliceerd.

## [Niet uitgebracht]

## [1.7.0] – 2026-12-10
### Gewijzigd
- De dag-grens (dagwissel om 04:00) is verwijderd: er verspringt niets meer 's nachts. Tijden zijn een label op de kalenderdag: vandaag alleen de tijd, "gisteren 21:14", eerder "05-03 08:01"; de tellers *Klaar* en *Routes* gelden voor alle gegevens sinds de laatste opruiming. Het rapport per uur blijft chronologisch vanaf 04:00 staan.
### Toegevoegd
- Voortgangstellers onderaan het grote scherm en het portaal: hoeveel stembureaus zich hebben gemeld, zijn opgehaald en (als de controle op de centrale locatie aan staat) zijn aangekomen, "x van x" over alle gegevens sinds de laatste opruiming; klik op een teller voor de lijst met stembureaus die al geteld zijn en die nog niet.
- Stembureaus kunnen na het invoeren of importeren worden gewijzigd (nummer, naam, adres, telefoon, route) via het potloodje bij Beheer → Stembureaus. Bestaande berichten en aantallen blijven bij het stembureau horen.

## [1.6.1] – 2026-12-09
### Toegevoegd
- Sms versturen: de wachtrij is te zien onder *Beheer → Koppelingen*, met per sms de ontvanger, de tekst en de status (wacht, onderweg of mislukt). Nummers zijn half afgeschermd. Je kunt een sms of de hele wachtrij verwijderen; dat komt in het auditlog.
- Mislukte sms'jes tonen de reden die de gateway terugmeldt (veld `fout` bij `POST /api/v1/gateway/uitgaand/<id>`).

## [1.6.0] – 2026-12-07
### Toegevoegd
- Optioneel (standaard uit): sms versturen via je eigen sms-gateway. De voorzitter krijgt een sms als de chauffeur accepteert en de chauffeur bij een nieuwe opdracht, ieder apart aan te zetten. Het portaal heeft een wachtrij en aparte gateway-sleutel; de gateway haalt de berichten op. Nummers en teksten worden na verzending gewist. Chauffeurs kunnen hun eigen nummer invullen op hun accountpagina. Met een testsms controleer je de koppeling.
- Stembescheiden: een verkiezing kan voor alle of alleen voor geselecteerde stembureaus gelden (vinkjes onder Beheer → Stembescheiden, of via de optionele kolom `verkiezingen` bij het importeren van stembureaus; ook in het sjabloon).
- Ontvangst op de centrale locatie: filter op route, zodat je de inhoud van één busje in één keer ziet en afhandelt; de totalen en de Excel volgen het filter.
### Gewijzigd
- De binnenkomsttijd van een stembureaunummer blijft tijdens het hele proces zichtbaar: bij toegewezen, onderweg en klaar in het portaal, op de routepagina van de chauffeur en op de pagina Ontvangst.
### Opgelost
- Sms versturen: een nieuw bericht in de wachtrij kreeg hetzelfde id als een eerder verstuurd bericht, waardoor een gateway het als "al verstuurd" kon overslaan. Id's worden nu nooit meer hergebruikt.

## [1.5.0] – 2026-12-03
### Beveiliging
- De eerste beheerder wordt atomair aangemaakt; optionele installatiesleutel `SBL_SETUP_SLEUTEL` voor het setupformulier.
- Meldings-URL: adressen naar het interne netwerk worden geweigerd (bij opslaan en bij versturen), omleidingen worden niet gevolgd; uitzetten kan met `SBL_MELDING_INTERN=1`.
- Documentatie: poort alleen op 127.0.0.1 publiceren, proxy-header-advies, sleutels uit proxylogs houden.
### Toegevoegd
- Importpagina: download een leeg Excel-sjabloon of een voorbeeld met verzonnen gegevens, met uitleg per kolom.
### Gewijzigd
- Tijden in het portaal, op de routepagina en in de overzichten tonen bij berichten van een eerdere dag ook de dag ("gisteren 21:14" of "30-11 21:14"); berichten van vandaag blijven alleen de tijd tonen. Een dag wisselt pas om 4 uur 's nachts, omdat een verkiezingsdag na middernacht kan doorlopen: 00:30 hoort nog bij de dag ervoor. Dit geldt ook voor de teller "klaar vandaag" op het scherm en de routepagina, en in de rapportage staan de uren nu chronologisch vanaf 4 uur (dus 22, 23, 0, 1…).

## [1.4.0] – 2026-12-01
### Toegevoegd
- Koppeling voor leveranciers die alleen een sms-gateway-achtig verzoek kunnen sturen: `POST /api/v1/berichten/url?sender=…&receiver=<API-sleutel>&content=<stembureaunummer>`, met dezelfde API-sleutel als de bestaande leveranciers-API.
### Gewijzigd
- De kaart voor de softwareleverancier toont nu in de eerste plaats de URL en de API-key om in te vullen (met kopieerknop); de technische uitleg staat uitklapbaar. Optioneel afzenderfilter voor de aanlevering met parameters in de URL.

## [1.3.0] – 2026-11-30
### Toegevoegd
- Portaal: een kleine **+** om een stembureau handmatig toe te voegen met alleen het nummer (bijvoorbeeld na een telefoontje). Een onbekend nummer komt als onbekend bericht in de lijst.
- Beheer → Stembureaus: optie om de telefoonnummers van voorzitters niet te tonen (portaal, lijsten en importvoorbeeld). De knop *Bel voorzitter* bij de chauffeur blijft werken.
- De tekst van de ontvangstbevestiging is aan te passen (Beheer → Stembescheiden): onderwerp, tekst en gemeentenaam met invulvelden, testmail naar jezelf en herstel van de standaardtekst. De zin dat het adres niet is opgeslagen blijft altijd onderaan staan.
### Gewijzigd
- Routepagina: de knoppen *Bel voorzitter* en *Navigeer* verschijnen alleen als het stembureau een telefoonnummer respectievelijk adres heeft.
- E-mail: het bericht-ID gebruikt nu het domein van het afzenderadres en de mail is gemarkeerd als automatisch bericht; dit verkleint de kans op spam. De installatiehandleiding beschrijft wat te controleren bij mail die in de spam belandt.
### Opgelost
- Een nieuwe beheerder of coördinator die bij de eerste keer inloggen zijn wachtwoord moet wijzigen, kwam bij verplichte tweestapsverificatie in een omleidingslus ("te vaak omgeleid"). Eerst wordt nu het wachtwoord gewijzigd en daarna de 2FA ingesteld.

## [1.2.0] – 2026-11-30
### Toegevoegd
- Optionele ontvangstbevestiging per e-mail aan de voorzitter (Beheer → Stembescheiden): de chauffeur kan bij Klaar een e-mailadres invullen; de voorzitter krijgt een mail met de meegenomen aantallen. Het adres wordt alleen voor het verzenden gebruikt en niet opgeslagen of gelogd. Vereist ingestelde e-mail.
- Beheer → Gebruikers: de rol van een gebruiker kan worden gewijzigd (bij chauffeur met route). Je eigen rol en die van de enige beheerder kunnen niet worden gewijzigd; de gebruiker moet daarna opnieuw inloggen.

## [1.1.0] – 2026-11-28
### Toegevoegd
- Beheer is opgedeeld in tabbladen: Stembureaus (met import), Gebruikers, Chauffeurs (routes, acceptatie, rijvolgorde, meldingen), Koppelingen (sms-gateway, API, scherm, e-mail), Back-up en opruimen, Stembescheiden en Logboek; menu: Portaal, Routes, Scherm, Stembescheiden, Rapportage
- Controle op de centrale locatie (aparte optie binnen Stembescheiden): pagina Ontvangst met opgegeven en ontvangen aantallen per stembureau, snel bevestigen, afwijkingen met opmerking, totalen en Excel-download; nieuwe rol *ontvanger* die alleen deze pagina ziet
- Optionele module Stembescheiden (Beheer → Stembescheiden, standaard uit): eigen soorten (transportbox, stembus, tas, krat, enz.) en verkiezingen van de dag; de chauffeur geeft bij Klaar per verkiezing aan wat hij meeneemt (invullen verplicht of niet); coördinator en beheerder kunnen aantallen aanvullen en corrigeren (overzichtspagina Stembescheiden met totalen per verkiezing, soort en route); de totalen staan ook in de rapportage, de Excel-download en het vastgelegde archief

## [1.0.1] – 2026-11-27
### Gewijzigd
- Docker: gunicorn draait met threads (2 werkers × 4 threads), zodat een traag of leeg verzoek de app niet blokkeert
- `docker-compose.yml` publiceert poort 8000 alleen op 127.0.0.1; de installatiehandleiding waarschuwt dat de poort niet open naar het internet mag staan (scanners, omzeilen van HTTPS en van de inlogblokkade via `X-Forwarded-For`)

> Bijwerken: geen aanpassingen nodig. Controleer wel dat poort 8000 van je container alleen op `127.0.0.1` is gepubliceerd.

## [1.0.0] – 2026-11-26
Eerste versie, losgemaakt van Home Assistant.

> Let op bij bijwerken: iedereen moet na deze update één keer opnieuw inloggen.

### Toegevoegd
- Database: WAL-modus en langere wachttijd bij gelijktijdige toegang, zodat veel verversende schermen schrijfacties niet vertragen
- Rapportage (managementrapport): doorlooptijden (gemiddeld, mediaan, langste), welke stembureaus als eerste en laatste klaar waren, per route en per uur, download als Excel; per verkiezing vast te leggen als cijfers zonder persoonsgegevens, ook vanuit Opruimen
- De knop "Print" is uit het portaal gehaald; de afdrukpagina zelf blijft in de code voor later printen
- Rijvolgorde (aan/uit onder Beheer → Werkwijze): chauffeur en coördinator zetten opdrachten onderweg met ▲ en ▼ eerder of later; de nieuwe volgorde verschijnt vanzelf bij de ander
- API voor een softwareleverancier: `POST /api/v1/berichten` met een eigen sleutel (Bearer of `X-API-Key`), los van de sms-gateway; aan te zetten, te vernieuwen en in te trekken in Beheer
- Beheer → Opruimen: na de verkiezing berichten, chauffeursaccounts, stembureaus, logboek en automatische back-ups wissen (met bevestiging en een back-up vooraf)
- Beveiliging: Content-Security-Policy, Permissions-Policy, HSTS en `no-store` op alle pagina's; begrenzing van foute webhook-sleutels per IP-adres; document `docs/PRIVACY-EN-BEVEILIGING.md`
- Fout opgelost: een sms met bijzondere cijfertekens (zoals ²) of een zeer lange reeks cijfers kon een serverfout geven; het stembureaunummer is nu het eerste getal in de sms
- Routepagina: opdrachten onderweg staan op volgorde van acceptatie, met "Volgorde 1, 2, …" en het tijdstip van acceptatie
- Handleidingen in `docs/`: installatie, beheerder, coördinator en chauffeur
- Logboek: filteren op type (gateway, berichten, inloggen en account, gebruikers, stembureaus en routes, instellingen, back-up)
- Beheer: gateway-status (verbonden, storing of nog geen heartbeat) met tijdstip van laatste heartbeat en laatste sms
- Routes-overzicht toont ook de stembureaunummers per stadium
- Routes-overzicht toont per route de stadia: wacht op acceptatie (alleen als acceptatie aan staat), onderweg en klaar vandaag, plus het aantal nieuwe berichten zonder route
- Beheer: webhook-sleutel zelf kunnen invullen (met waarschuwing) naast het genereren van een veilige sleutel
- Huisstijl: marine en oranje met Fira Sans (zelf gehost), nieuw logo en favicon (route met vinkje) in de kop, op de inlog- en instelpagina, het overzichtsscherm en in de README; alle pagina's, knoppen, tabellen en het overzichtsscherm in de nieuwe stijl; beschrijving in `docs/HUISSTIJL.md`
- Melding voor chauffeurs bij een nieuwe opdracht op de routepagina: pop-up, geluid, trillen en het scherm blijft aan (aan/uit in *Beheer → Werkwijze*). Als een nog niet geaccepteerde opdracht naar een andere route wordt verplaatst, krijgt de oude route een oranje melding. De routepagina ververst nu zonder te herladen
- Geluidssignaal bij een nieuw bericht in het portaal en op het overzichtsscherm (aan/uit in *Beheer → Werkwijze*); compacte geluidsknop (alleen icoon) in de kop, per apparaat aan/uit. Het portaal ververst nu zonder de pagina te herladen
- Optionele acceptatie door de chauffeur (*Beheer → Werkwijze*): toegewezen opdrachten wachten op acceptatie en kunnen tot dat moment door de coördinator naar een andere route verplaatst worden; ook zichtbaar op het overzichtsscherm; waarschuwing (oranje/rood, instelbaar) als een opdracht te lang niet geaccepteerd is, in het portaal en op het overzichtsscherm
- Overzichtsscherm voor de wand (`/scherm`) met kleurcodering op wachttijd, instelbare drempel en optionele geheime link zonder login (zonder adressen en telefoonnummers)
- Automatische dagelijkse back-up (vanaf 03:00) met bewaartermijn, lijst, download en herstel vanuit het scherm; mislukte back-ups worden gemeld
- Sessies vervallen bij wachtwoordwijziging/-reset en 2FA-reset; knop "Uitloggen op alle andere apparaten"
- "Wachtwoord vergeten" per e-mail via een instelbare SMTP-server (*Beheer → E-mail*, met testmail); herstellink een uur geldig en eenmalig, begrensd aantal aanvragen, 2FA blijft gelden
- E-mailadres per gebruiker (bij installatie, aanmaken, op de accountpagina en door de beheerder; uniek, kleine letters)
- Lijst met tijdelijke wachtwoorden downloaden als Excel (route, gebruikersnaam, wachtwoord, inlog-URL)
- Acties op een selectie gebruikers: nieuw tijdelijk wachtwoord (printbare lijst), wachtwoordwijziging afdwingen, 2FA resetten, route wijzigen en verwijderen
- Bulk aanmaken van chauffeursaccounts per route (`route1`, `route2`, …) met een uniek tijdelijk wachtwoord; printbare lijst die één keer getoond wordt
- Verplichte wachtwoordwijziging bij de eerste login voor bulk-accounts en na een wachtwoordreset door de beheerder
- Back-up downloaden en herstellen vanuit de webinterface
- Herstelcodes (8, eenmalig) voor tweestapsverificatie
- Wachtwoord wijzigen door de gebruiker; wachtwoord resetten door de beheerder
- Terugknoppen in het beheer en slepen-en-neerzetten bij het importeren
- Optie `SBL_PROXY` voor gebruik achter een reverse proxy
- GitHub Action die na geslaagde tests een Docker-image naar Docker Hub publiceert
- QR-code bij het instellen van 2FA (`segno`)

### Basis
- Datamodel voor stembureaus, routes, berichten, gebruikers en instellingen (SQLite)
- Rollen beheerder, coördinator en chauffeur; chauffeur gekoppeld aan één route
- Sms-webhook, route-advies, portaal (Nieuw → Onderweg → Klaar) en routepagina met bel- en navigatieknop
- Beheer: aantal routes, stembureaus en gebruikers, logboek
- Import van stembureaus uit `.csv`, `.xlsx` en `.ods` met voorbeeld en validatie
- Bon afdrukken via de browser
- Tweestapsverificatie (TOTP), verplicht voor beheerder en coördinator; inlogblokkade na 10 mislukte pogingen
- Gateway-heartbeat met storingsbalk en melding via een meldings-URL (bijv. ntfy)
- Dockerfile, docker-compose, testset en GitHub Actions
- Licentie AGPL-3.0-or-later
