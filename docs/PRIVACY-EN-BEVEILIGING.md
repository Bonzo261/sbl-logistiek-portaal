# Privacy en beveiliging

Dit document beschrijft welke gegevens het portaal verwerkt en hoe het die beschermt. Het is geen juridisch advies. De gemeente (of organisatie) die het portaal draait is zelf de verwerkingsverantwoordelijke en beoordeelt zelf of een verwerkingsregister, een DPIA en een verwerkersovereenkomst met de hostingpartij nodig zijn.

## Welke gegevens
| Gegevens | Waar | Opmerking |
|---|---|---|
| Naam, adres en telefoonnummer van stembureaus en voorzitters | tabel `stembureau` | Komt uit je eigen import. Telefoonnummers van voorzitters kunnen persoonsgegevens zijn |
| Inhoud en tijdstip van binnengekomen sms'jes (max. 500 tekens) | tabel `bericht` | Hoort alleen het stembureaunummer te bevatten; een voorzitter kan meer schrijven |
| Accountnaam, rol, route, optioneel e-mailadres, wachtwoord-hash, 2FA-sleutel | tabel `gebruiker` | Wachtwoorden worden gehasht opgeslagen; herstelcodes als HMAC |
| Vastgelegde rapportages: stembureaunummer en -naam, route, tijdstippen van ontvangst, toewijzing en afronden | tabellen `verkiezing` en `verkiezing_regel` | Bewust zonder sms-tekst, adres en telefoonnummer. Blijft bewaard na opruimen; verwijder een rapportage onder *Rapportage* |
| Stembescheiden (optioneel): aantallen per opdracht, verkiezing en soort | tabellen `bescheiden_*` | Alleen aantallen, geen persoonsgegevens. Verdwijnt met het bericht bij *Opruimen* |
| Logboek: tijdstip, gebruiker, actie | tabel `audit` | Bevat geen telefoonnummers of sms-inhoud |
| Mislukte inlogpogingen en foute sleutels (IP-adres of naam, tijdstip) | tabel `login_poging` | Wordt na 15 minuten opgeruimd |
| Chauffeur-telefoonnummer (alleen als *Sms versturen* aan staat en je het invult) | tabel `gebruiker` | Alleen voor de sms "nieuwe opdracht"; leeg laten = geen sms |
| Uitgaande sms (nummer en tekst) | tabel `sms_uit` | Alleen kort, tot de gateway hem heeft verstuurd; daarna gewist (bij een mislukte sms direct gewist, alleen de status blijft kort staan). Het logboek bevat geen nummers of teksten |
| Instellingen, o.a. de webhook-sleutel, de schermsleutel en eventueel het SMTP-wachtwoord | tabel `instelling` | Staan dus ook in back-ups |

De app gebruikt geen externe diensten, trackers of lettertype-servers. Verkeer naar buiten gaat alleen naar de meldings-URL (bijv. ntfy) en de SMTP-server die de beheerder zelf instelt. De melding bij een storing bevat geen persoonsgegevens.

## Toegang
- Vier rollen: beheerder, coördinator, chauffeur en (optioneel) ontvanger. Een chauffeur ziet alleen de opdrachten van zijn eigen route. Een ontvanger (balie op de centrale locatie) ziet alleen de pagina Ontvangst: stembureaunummers, namen en aantallen, geen adressen of telefoonnummers.
- Beheerders en coördinatoren moeten tweestapsverificatie gebruiken (standaard).
- Na 10 mislukte inlogpogingen in 15 minuten volgt een blokkade. Foute sleutels op de webhook en heartbeat worden per IP-adres begrensd (30 per 15 minuten).
- Sessies vervallen bij een wachtwoordwijziging, reset of 2FA-reset. Cookies zijn `HttpOnly`, `SameSite=Lax` en bij HTTPS `Secure`. Formulieren zijn beschermd tegen CSRF.
- Het overzichtsscherm via de geheime link toont alleen stembureaunummers, namen en wachttijden. Geen adressen, telefoonnummers of sms-teksten. Wie de link heeft kan meekijken: trek hem in als hij uitlekt.

## Technische maatregelen
- Beveiligingsheaders: `Content-Security-Policy` (alleen eigen bronnen), `X-Frame-Options: DENY`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` en bij HTTPS `Strict-Transport-Security`.
- Pagina's worden niet in de browsercache bewaard (`Cache-Control: no-store`), zodat gegevens niet via de terugknop of een gedeelde computer zichtbaar blijven.
- Gebruikersinvoer wordt in de pagina's ge-escaped.

## Aandachtspunten voor wie het draait
1. **HTTPS is verplicht.** Zet `SBL_HTTPS=1` en `SBL_PROXY=1` achter een proxy.
2. **De webhook-sleutel staat in de URL.** (De leveranciers-API gebruikt bij voorkeur een header; alleen het alternatieve adres `/api/v1/berichten/url` voor systemen die niets anders kunnen sturen heeft de API-sleutel ook in de URL.) Die kan terechtkomen in toegangslogs van de proxy. De app accepteert de sleutel ook in de header `X-SBL-Sleutel`; gebruik die als je forwarder dat kan. Gebruik een gegenereerde sleutel, geen zelfgekozen testsleutel.
   Houd de sleutel uit je logs door in de reverse proxy de querystring van deze paden niet te loggen. Nginx: `location /api/ { access_log off; proxy_pass …; }`. Apache: `SetEnvIf Request_URI "^/api/" nolog` en daarna `CustomLog … combined env=!nolog`. Is een sleutel al in een log terechtgekomen, vernieuw hem dan onder *Beheer → Koppelingen*.
3. **Back-ups** bevatten wachtwoord-hashes, 2FA-sleutels en alle stembureau- en berichtgegevens. Bewaar ze versleuteld of op een afgeschermde plek en ruim oude kopieën op.
4. **Bewaartermijn.** Berichten, het logboek en accounts blijven bewaard tot je ze verwijdert. Wis na de verkiezing de berichten, tijdelijke chauffeursaccounts, stembureaugegevens en oude back-ups met *Beheer → Back-up en opruimen → Opruimen*. Back-ups die je naar je eigen computer hebt gedownload, ruim je zelf op.
5. **Het sms-nummer van de gateway** en de gateway-telefoon bevatten ook persoonsgegevens (berichten). Beveilig de telefoon met een schermvergrendeling en wis berichten na afloop.
6. **Meldings-URL**: een ntfy-topic is voor iedereen leesbaar die de naam weet. Kies een lange, willekeurige naam of host je eigen ntfy-server.
7. **Updates**: werk regelmatig bij naar de nieuwste image; zie `CHANGELOG.md`.
8. De beheerder kan een meldings-URL instellen waar de app naartoe verbindt. Geef de beheerdersrol daarom alleen aan vertrouwde personen.

## Een kwetsbaarheid melden
Zie [`SECURITY.md`](../SECURITY.md).

## Ontvangstbevestiging aan de voorzitter
Bij de optie *Ontvangstbevestiging mailen* wordt het door de chauffeur ingevulde e-mailadres van de voorzitter alleen gebruikt om één bevestiging te versturen. Het wordt niet in de database, het logboek of de serverlog opgeslagen. De mail zelf gaat via de ingestelde mailserver van de gemeente, en blijft daar onder de gewone bewaarregels van die server staan. Alleen het stembureaunummer, de naam van het stembureau en de aantallen staan in de mail.

## Aanvullende maatregelen
- **Eerste installatie.** Zolang er nog geen account bestaat is `/setup` bereikbaar. Het aanmaken van de eerste beheerder gebeurt atomair (er kan er maar één ontstaan). Wil je dat alleen jij dit kunt doen, zet dan de omgevingsvariabele `SBL_SETUP_SLEUTEL`; het formulier vraagt dan om die sleutel.
- **Poort en reverse proxy.** Publiceer de poort alleen op de lokale machine (`-p 127.0.0.1:8000:8000`) en zet `SBL_PROXY=1` alleen als de proxy zelf de `X-Forwarded-*`-headers overschrijft in plaats van doorgeeft. Anders kan iemand zijn eigen IP-adres of protocol opgeven.
- **Meldings-URL.** Het adres voor storingsmeldingen moet een openbaar http(s)-adres zijn: adressen naar het interne netwerk (localhost, privé-ranges, link-local) worden geweigerd en omleidingen worden niet gevolgd. Wil je bewust een intern adres gebruiken, zet dan `SBL_MELDING_INTERN=1`.
- **Sms versturen is optioneel en staat standaard uit.** Zet je het aan, dan ben jij als organisatie verantwoordelijk voor de grondslag en voor het informeren van betrokkenen (voorzitters, chauffeurs). Kies per soort (voorzitter, chauffeur) of je het wilt. De sms'jes bevatten zo weinig mogelijk (bij de chauffeur geen stembureaugegevens) en gaan via jouw eigen gateway en jouw eigen sim-kaart. De gateway-sleutel is een aparte sleutel, los van die van de leveranciers-API.
