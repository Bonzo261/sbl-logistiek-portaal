import io
import re

import pytest

from sbl import create_app

CSV = "Nummer;Locatie;Adres;Telefoon;Route\n1;School A;Dorpsstraat 1;0612345678;1\n2;Hal B;Kerklaan 2;0687654321;2\n"


@pytest.fixture()
def client(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "TWEEFA_VERPLICHT": False})
    return app.test_client()


def token(c, url="/login"):
    return re.search(r'name="csrf" value="(\w+)"', c.get(url).get_data(as_text=True)).group(1)


def post(c, url, data=None, tokenurl="/login", **kw):
    d = dict(data or {})
    d["csrf"] = token(c, tokenurl)
    return c.post(url, data=d, **kw)


def maak_admin(c):
    assert c.get("/", follow_redirects=False).headers["Location"].endswith("/setup")
    post(c, "/setup", {"naam": "admin", "wachtwoord": "langwachtwoord1"}, "/setup")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})


def sleutel(c):
    return re.search(r"sleutel=([\w-]+)", c.get("/beheer/koppelingen").get_data(as_text=True)).group(1)


def test_volledige_flow(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "3"}, "/beheer/koppelingen")
    r = post(c, "/beheer/import", {"bestand": (io.BytesIO(CSV.encode()), "x.csv")}, "/beheer/import",
             content_type="multipart/form-data")
    assert "2 stembureaus gevonden" in r.get_data(as_text=True)
    data = re.search(r'name="data" value="([^"]+)"', r.get_data(as_text=True)).group(1).replace("&#34;", '"')
    post(c, "/beheer/import", {"data": data}, "/beheer/import")
    assert "School A" in c.get("/beheer/stembureaus").get_data(as_text=True)

    k = sleutel(c)
    assert c.post("/api/sms", json={"message": "1"}).status_code == 403
    resp = c.post(f"/api/sms?sleutel={k}", json={"message": "stembureau 1"})
    assert resp.status_code == 201 and resp.get_json()["herkend"]
    assert "Advies: route 1" in c.get("/portaal").get_data(as_text=True)

    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert "Bel voorzitter stembureau-1" in c.get("/route/1").get_data(as_text=True)
    post(c, "/bericht/1/klaar", tokenurl="/portaal")
    assert "Bel voorzitter" not in c.get("/route/1").get_data(as_text=True)


def test_chauffeur_ziet_alleen_eigen_route(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/gebruikers/nieuw",
         {"naam": "chauf1", "wachtwoord": "langwachtwoord2", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    post(c, "/login", {"naam": "chauf1", "wachtwoord": "langwachtwoord2"})
    assert c.get("/route/1").status_code == 200
    assert c.get("/route/2").status_code == 403
    assert c.get("/beheer/koppelingen").status_code == 403
    assert c.get("/portaal").status_code == 403


def test_csrf_vereist(client):
    assert client.post("/login", data={"naam": "a", "wachtwoord": "b"}).status_code == 400


def test_heartbeat(client):
    maak_admin(client)
    k = sleutel(client)
    assert client.get(f"/api/heartbeat?sleutel={k}").get_json()["ok"]


def test_import_formaten():
    import os
    from sbl import importer
    pad = os.path.join(os.path.dirname(__file__), "voorbeeld.ods")
    items, fouten = importer.verwerk(importer.lees_rijen("v.ods", open(pad, "rb").read()))
    assert not fouten
    assert items == [{"nummer": 5, "naam": "School A", "adres": "Dorpsstraat 1a, 1234 AB Dorp",
                      "telefoon": "0612345678", "route": 2, "verkiezingen": []}]
    csv_items, _ = importer.verwerk(importer.lees_rijen("v.csv", "Locatie,Staat,Huisnummer,Toevoeging,Postcode,Plaats,sbNummers,telefoonnummer,route\nSchool  A,Dorpsstraat,1,a,1234 AB,Dorp,5,0612345678,2\n".encode()))
    assert csv_items == items


def test_login_geblokkeerd_na_tien_pogingen(client):
    maak_admin(client)
    post(client, "/logout", tokenurl="/beheer/koppelingen")
    for _ in range(10):
        post(client, "/login", {"naam": "admin", "wachtwoord": "fout"})
    r = post(client, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert r.status_code == 429


def test_tweefa_verplicht_en_login(tmp_path):
    import time
    from sbl import totp
    c = create_app({"DATABASE": str(tmp_path / "2.db"), "TESTING": True}).test_client()
    post(c, "/setup", {"naam": "admin", "wachtwoord": "langwachtwoord1"}, "/setup")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert c.get("/portaal").headers["Location"].endswith("/account")  # verplicht instellen
    post(c, "/account/2fa/start", tokenurl="/account")
    geheim = re.search(r"<code[^>]*>(\w+)</code>", c.get("/account").get_data(as_text=True)).group(1)
    teller = int(time.time() // 30)
    assert "onjuist" in post(c, "/account/2fa/bevestig", {"code": "000000"}, "/account", follow_redirects=True).get_data(as_text=True)
    post(c, "/account/2fa/bevestig", {"code": totp.code(geheim, teller)}, "/account")
    assert c.get("/portaal").status_code == 200
    post(c, "/logout", tokenurl="/portaal")
    r = post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert r.headers["Location"].endswith("/login/2fa")
    assert c.get("/portaal", follow_redirects=False).status_code == 302  # nog niet ingelogd
    # dezelfde code mag niet nogmaals (replay) ...
    post(c, "/login/2fa", {"code": totp.code(geheim, teller)}, "/login/2fa")
    assert c.get("/portaal").status_code == 302
    # ... een nieuwe wel
    post(c, "/login/2fa", {"code": totp.code(geheim, teller + 1)}, "/login/2fa")
    assert c.get("/portaal").status_code == 200


def test_totp_rfc6238_vector():
    from sbl import totp
    import base64
    geheim = base64.b32encode(b"12345678901234567890").decode()
    assert totp.code(geheim, 59 // 30) == "287082"


def test_storing_bewaking_meldt_een_keer(tmp_path, monkeypatch):
    import sqlite3
    app = create_app({"DATABASE": str(tmp_path / "s.db"), "TESTING": True, "TWEEFA_VERPLICHT": False})
    verzonden = []
    monkeypatch.setenv("SBL_MELDING_INTERN", "1")  # test-URL hoeft niet te resolven
    monkeypatch.setattr("urllib.request.OpenerDirector.open", lambda self, req, data=None, timeout=0: verzonden.append(req.full_url) or io.BytesIO(b""))
    with sqlite3.connect(str(tmp_path / "s.db")) as c:
        c.execute("INSERT INTO instelling VALUES ('notificatie_url','https://ntfy.example/topic')")
        c.execute("INSERT INTO instelling VALUES ('laatste_ping','2020-01-01 00:00:00')")
    app.bewaak_gateway(); app.bewaak_gateway()
    assert len(verzonden) == 1  # storing maar één keer gemeld
    with sqlite3.connect(str(tmp_path / "s.db")) as c:
        c.execute("UPDATE instelling SET value='2999-01-01 00:00:00' WHERE key='laatste_ping'")
    app.bewaak_gateway()
    assert len(verzonden) == 2  # herstel gemeld


def test_qr_code():
    pytest.importorskip("segno")
    from sbl import totp
    assert totp.qr_svg("otpauth://totp/x?secret=ABC").startswith("data:image/svg+xml")


def test_wachtwoord_wijzigen_en_reset(client):
    c = client
    maak_admin(c)
    assert "klopt niet" in post(c, "/account/wachtwoord", {"huidig": "fout", "nieuw": "nieuwwachtwoord1", "nieuw2": "nieuwwachtwoord1"},
                                "/account", follow_redirects=True).get_data(as_text=True)
    post(c, "/account/wachtwoord", {"huidig": "langwachtwoord1", "nieuw": "nieuwwachtwoord1", "nieuw2": "nieuwwachtwoord1"}, "/account")
    post(c, "/logout", tokenurl="/account")
    post(c, "/login", {"naam": "admin", "wachtwoord": "nieuwwachtwoord1"})
    assert c.get("/beheer/koppelingen").status_code == 200
    # beheerder reset wachtwoord van een andere gebruiker
    post(c, "/beheer/gebruikers/nieuw", {"naam": "co", "wachtwoord": "coordinator123", "rol": "coordinator"}, "/beheer/gebruikers")
    uid = re.findall(r"/beheer/gebruikers/(\d+)/wachtwoord", c.get("/beheer/gebruikers").get_data(as_text=True))[-1]
    post(c, f"/beheer/gebruikers/{uid}/wachtwoord", {"nieuw": "weergewijzigd99"}, "/beheer/gebruikers")
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    r = post(c, "/login", {"naam": "co", "wachtwoord": "weergewijzigd99"})
    assert r.status_code == 302


def test_backup_en_herstel(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "7", "naam": "Test", "adres": "x", "telefoon": "0611111111", "route_id": ""}, "/beheer/stembureaus")
    bk = post(c, "/beheer/backup/download", tokenurl="/beheer/backup")
    assert bk.status_code == 200 and bk.data[:15] == b"SQLite format 3"
    post(c, "/beheer/stembureaus/1/verwijder", tokenurl="/beheer/stembureaus")
    assert "Test" not in c.get("/beheer/stembureaus").get_data(as_text=True)
    # ongeldig bestand wordt geweigerd
    r = post(c, "/beheer/backup/herstel", {"bestand": (io.BytesIO(b"geen database"), "x.db"), "bevestig": "HERSTEL"},
             "/beheer/backup", content_type="multipart/form-data", follow_redirects=True)
    assert "geen geldig" in r.get_data(as_text=True)
    # zonder bevestiging gebeurt er niets
    r = post(c, "/beheer/backup/herstel", {"bestand": (io.BytesIO(bk.data), "x.db"), "bevestig": "nee"},
             "/beheer/backup", content_type="multipart/form-data", follow_redirects=True)
    assert "typ HERSTEL" in r.get_data(as_text=True)
    post(c, "/beheer/backup/herstel", {"bestand": (io.BytesIO(bk.data), "x.db"), "bevestig": "herstel"},
         "/beheer/backup", content_type="multipart/form-data")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert "Test" in c.get("/beheer/stembureaus").get_data(as_text=True)


def test_herstelcode_werkt_een_keer(tmp_path):
    import time
    from sbl import totp
    c = create_app({"DATABASE": str(tmp_path / "h.db"), "TESTING": True}).test_client()
    post(c, "/setup", {"naam": "admin", "wachtwoord": "langwachtwoord1"}, "/setup")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    post(c, "/account/2fa/start", tokenurl="/account")
    geheim = re.search(r"<code[^>]*>(\w+)</code>", c.get("/account").get_data(as_text=True)).group(1)
    r = post(c, "/account/2fa/bevestig", {"code": totp.code(geheim, int(time.time() // 30))}, "/account")
    codes = re.findall(r"[A-Z0-9]{5}-[A-Z0-9]{5}", r.get_data(as_text=True))
    assert len(codes) == 8
    post(c, "/logout", tokenurl="/portaal")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    post(c, "/login/2fa", {"code": codes[0].lower()}, "/login/2fa")
    assert c.get("/portaal").status_code == 200
    post(c, "/logout", tokenurl="/portaal")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    post(c, "/login/2fa", {"code": codes[0]}, "/login/2fa")  # hergebruik
    assert c.get("/portaal").status_code == 302


def test_bulk_accounts_en_verplichte_wijziging(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "3"}, "/beheer/koppelingen")
    r = post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "route", "route_id": ["1", "2", "3"]}, "/beheer/gebruikers/bulk")
    html = r.get_data(as_text=True)
    assert "3 accounts aangemaakt" in html
    rijen = re.findall(r"<td>(route\d)</td><td><code>(\w{12})</code>", html)
    assert [n for n, _ in rijen] == ["route1", "route2", "route3"]
    assert len({w for _, w in rijen}) == 3  # uniek per account
    # opnieuw: bestaande worden overgeslagen
    r2 = post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "route", "route_id": ["1"]}, "/beheer/gebruikers/bulk")
    assert "0 accounts aangemaakt" in r2.get_data(as_text=True)
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    naam, tijdelijk = rijen[1]
    post(c, "/login", {"naam": naam, "wachtwoord": tijdelijk})
    # alles wordt omgeleid naar wachtwoord kiezen
    assert c.get("/route/2").headers["Location"].endswith("/account/nieuw-wachtwoord")
    assert c.get("/account/nieuw-wachtwoord").status_code == 200
    # zelfde wachtwoord wordt geweigerd
    post(c, "/account/wachtwoord", {"huidig": tijdelijk, "nieuw": tijdelijk, "nieuw2": tijdelijk}, "/account/nieuw-wachtwoord")
    assert c.get("/route/2").status_code == 302
    post(c, "/account/wachtwoord", {"huidig": tijdelijk, "nieuw": "eigenwachtwoord12", "nieuw2": "eigenwachtwoord12"}, "/account/nieuw-wachtwoord")
    assert c.get("/route/2").status_code == 200
    assert c.get("/route/1").status_code == 403
    post(c, "/logout", tokenurl="/route/2")
    assert post(c, "/login", {"naam": naam, "wachtwoord": tijdelijk}).get_data(as_text=True).count("Onjuiste") == 1


def test_selectie_acties(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "3"}, "/beheer/koppelingen")
    post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "route", "route_id": ["1", "2", "3"]}, "/beheer/gebruikers/bulk")
    html = c.get("/beheer/gebruikers").get_data(as_text=True)
    ids = re.findall(r'class="sel" name="uid" value="(\d+)"', html)
    assert len(ids) == 3 and html.count('name="uid"') == 3  # admin zelf niet selecteerbaar
    # nieuwe wachtwoorden voor selectie
    r = post(c, "/beheer/gebruikers/selectie", {"actie": "wachtwoord", "uid": ids[:2]}, "/beheer/gebruikers")
    assert "2 nieuwe tijdelijke wachtwoorden" in r.get_data(as_text=True)
    assert len(re.findall(r"<code>\w{12}</code>", r.get_data(as_text=True))) == 2
    # route wijzigen
    post(c, "/beheer/gebruikers/selectie", {"actie": "route", "uid": [ids[0]], "route_id": "3"}, "/beheer/gebruikers")
    assert "Route wijzigen" in c.get("/beheer/gebruikers").get_data(as_text=True)
    # zonder selectie: melding
    r = post(c, "/beheer/gebruikers/selectie", {"actie": "verwijder"}, "/beheer/gebruikers", follow_redirects=True)
    assert "Selecteer eerst" in r.get_data(as_text=True)
    # onbekende actie
    assert post(c, "/beheer/gebruikers/selectie", {"actie": "boem", "uid": ids}, "/beheer/gebruikers").status_code == 400
    # verwijderen
    post(c, "/beheer/gebruikers/selectie", {"actie": "verwijder", "uid": ids}, "/beheer/gebruikers")
    assert 'name="uid"' not in c.get("/beheer/gebruikers").get_data(as_text=True)


def test_laatste_beheerder_niet_verwijderen(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/gebruikers/nieuw", {"naam": "b2", "wachtwoord": "langwachtwoord2", "rol": "beheerder"}, "/beheer/gebruikers")
    ids = re.findall(r'class="sel" name="uid" value="(\d+)"', c.get("/beheer/gebruikers").get_data(as_text=True))
    # admin (ikzelf) blijft altijd over; b2 mag dus weg
    post(c, "/beheer/gebruikers/selectie", {"actie": "verwijder", "uid": ids}, "/beheer/gebruikers")
    assert 'name="uid"' not in c.get("/beheer/gebruikers").get_data(as_text=True)


def test_wachtwoorden_excel(client):
    import html as _html
    from openpyxl import load_workbook
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    r = post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "route", "route_id": ["1", "2"]}, "/beheer/gebruikers/bulk")
    pagina = r.get_data(as_text=True)
    data = _html.unescape(re.search(r'name="data" value="([^"]*)"', pagina).group(1))
    x = post(c, "/beheer/gebruikers/wachtwoorden.xlsx", {"data": data}, "/beheer/gebruikers/bulk")
    assert x.status_code == 200 and x.headers["Cache-Control"] == "no-store"
    ws = load_workbook(io.BytesIO(x.data)).active
    rijen = list(ws.iter_rows(values_only=True))
    assert rijen[0][:3] == ("Route", "Gebruikersnaam", "Tijdelijk wachtwoord")
    assert [r[1] for r in rijen[1:]] == ["route1", "route2"]
    for r_, (naam, ww) in zip(rijen[1:], re.findall(r"<td>(route\d)</td><td><code>(\w{12})</code>", pagina)):
        assert r_[2] == ww and r_[3].endswith("/login")
    assert post(c, "/beheer/gebruikers/wachtwoorden.xlsx", {"data": "kapot"}, "/beheer/gebruikers/bulk").status_code == 400


def test_email_instellen(client):
    c = client
    c.get("/setup")
    post(c, "/setup", {"naam": "admin", "wachtwoord": "langwachtwoord1", "email": "Beheer@Voorbeeld.NL"}, "/setup")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert 'value="beheer@voorbeeld.nl"' in c.get("/account").get_data(as_text=True)  # kleine letters
    r = post(c, "/account/email", {"email": "geen-adres"}, "/account", follow_redirects=True)
    assert "geen geldig" in r.get_data(as_text=True)
    post(c, "/beheer/gebruikers/nieuw", {"naam": "co", "wachtwoord": "coordinator123", "rol": "coordinator",
                                          "email": "co@voorbeeld.nl"}, "/beheer/gebruikers")
    assert "co@voorbeeld.nl" in c.get("/beheer/gebruikers").get_data(as_text=True)
    # hetzelfde adres bij een andere gebruiker wordt geweigerd
    r = post(c, "/account/email", {"email": "co@voorbeeld.nl"}, "/account", follow_redirects=True)
    assert "al in gebruik" in r.get_data(as_text=True)
    # leegmaken kan
    post(c, "/account/email", {"email": ""}, "/account")
    assert 'value="beheer@' not in c.get("/account").get_data(as_text=True)


class NepSMTP:
    verzonden = []
    fout = None

    def __init__(self, host, poort, timeout=0, context=None):
        self.host, self.poort = host, poort

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self): pass
    def starttls(self, context=None): pass

    def login(self, g, w):
        if NepSMTP.fout:
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"nee")

    def send_message(self, m):
        NepSMTP.verzonden.append(m)


def mail_setup(c, monkeypatch):
    import smtplib
    NepSMTP.verzonden, NepSMTP.fout = [], None
    monkeypatch.setattr(smtplib, "SMTP", NepSMTP)
    c.get("/setup")
    post(c, "/setup", {"naam": "admin", "wachtwoord": "langwachtwoord1", "email": "admin@voorbeeld.nl"}, "/setup")
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})


MAILFORM = {"host": "mail.test", "poort": "587", "beveiliging": "starttls", "gebruiker": "u", "wachtwoord": "w",
            "van": "noreply@voorbeeld.nl", "publieke_url": "https://portaal.voorbeeld.nl"}


def test_wachtwoord_vergeten_flow(client, monkeypatch):
    c = client
    mail_setup(c, monkeypatch)
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    assert c.get("/wachtwoord-vergeten").status_code == 404  # nog geen mail ingesteld
    assert "vergeten" not in c.get("/login").get_data(as_text=True)
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    post(c, "/beheer/mail", MAILFORM, "/beheer/koppelingen")
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    assert "Wachtwoord vergeten?" in c.get("/login").get_data(as_text=True)
    # onbekend adres: zelfde antwoord, geen mail
    r = post(c, "/wachtwoord-vergeten", {"email": "niemand@voorbeeld.nl"}, "/wachtwoord-vergeten")
    assert "Als dit e-mailadres" in r.get_data(as_text=True) and not NepSMTP.verzonden
    r = post(c, "/wachtwoord-vergeten", {"email": "ADMIN@voorbeeld.nl"}, "/wachtwoord-vergeten")
    assert "Als dit e-mailadres" in r.get_data(as_text=True) and len(NepSMTP.verzonden) == 1
    tekst = NepSMTP.verzonden[0].get_content()
    link = re.search(r"https://portaal\.voorbeeld\.nl(/wachtwoord-herstel/[\w-]+)", tekst).group(1)  # vaste, geconfigureerde host
    assert c.get(link).status_code == 200
    assert "Minimaal" in post(c, link, {"nieuw": "kort", "nieuw2": "kort"}, link, follow_redirects=True).get_data(as_text=True)
    post(c, link, {"nieuw": "herstelwachtwoord1", "nieuw2": "herstelwachtwoord1"}, link)
    assert c.get(link).status_code == 410  # token is één keer bruikbaar
    post(c, "/login", {"naam": "admin", "wachtwoord": "herstelwachtwoord1"})
    assert c.get("/beheer/koppelingen").status_code == 200


def test_herstel_token_verloopt_en_ratelimit(client, monkeypatch):
    import sqlite3
    c = client
    mail_setup(c, monkeypatch)
    post(c, "/beheer/mail", MAILFORM, "/beheer/koppelingen")
    post(c, "/logout", tokenurl="/beheer/koppelingen")
    post(c, "/wachtwoord-vergeten", {"email": "admin@voorbeeld.nl"}, "/wachtwoord-vergeten")
    link = re.search(r"(/wachtwoord-herstel/[\w-]+)", NepSMTP.verzonden[0].get_content()).group(1)
    with sqlite3.connect(c.application.config["DATABASE"]) as d:
        d.execute("UPDATE herstel_token SET verloopt=1")
    assert c.get(link).status_code == 410
    for _ in range(6):
        r = post(c, "/wachtwoord-vergeten", {"email": "admin@voorbeeld.nl"}, "/wachtwoord-vergeten")
    assert r.status_code == 429


def test_testmail_en_fouten(client, monkeypatch):
    c = client
    mail_setup(c, monkeypatch)
    r = post(c, "/beheer/mail", dict(MAILFORM, testmail="1"), "/beheer/koppelingen", follow_redirects=True)
    assert "Testmail verstuurd naar admin@voorbeeld.nl" in r.get_data(as_text=True)
    NepSMTP.fout = True
    r = post(c, "/beheer/mail", dict(MAILFORM, testmail="1"), "/beheer/koppelingen", follow_redirects=True)
    assert "controleer gebruiker en wachtwoord" in r.get_data(as_text=True)
    r = post(c, "/beheer/mail", dict(MAILFORM, poort="99999"), "/beheer/koppelingen", follow_redirects=True)
    assert "Controleer de mailinstellingen" in r.get_data(as_text=True)
    # wachtwoord blijft behouden als het veld leeg is
    post(c, "/beheer/mail", dict(MAILFORM, wachtwoord=""), "/beheer/koppelingen")
    assert "ingesteld – leeg laten" in c.get("/beheer/koppelingen").get_data(as_text=True)


def test_automatische_backup_bewaren_en_herstellen(client):
    import os
    import sqlite3
    c = client
    maak_admin(c)
    app = c.application
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "7", "naam": "Eerste", "adres": "x", "telefoon": "061", "route_id": ""}, "/beheer/stembureaus")
    naam = app.auto_backup(forceer=True)
    assert naam and re.fullmatch(r"sbl-auto-\d{8}-\d{6}\.db", naam)
    assert app.auto_backup() is None  # niet nogmaals op dezelfde dag
    mapje = os.path.join(os.path.dirname(app.config["DATABASE"]), "backups")
    assert oct(os.stat(os.path.join(mapje, naam)).st_mode)[-3:] == "600"
    with sqlite3.connect(os.path.join(mapje, naam)) as d:
        assert d.execute("SELECT naam FROM stembureau").fetchone()[0] == "Eerste"
    assert naam in c.get("/beheer/backup").get_data(as_text=True)
    # retentie: oude bestanden worden opgeruimd
    post(c, "/beheer/backup/instellingen", {"auto": "1", "bewaar": "2"}, "/beheer/backup")
    for oud in ("20200101-000000", "20200102-000000", "20200103-000000"):
        open(os.path.join(mapje, f"sbl-auto-{oud}.db"), "wb").close()
    app.auto_backup(forceer=True)
    over = sorted(os.listdir(mapje))
    assert len(over) == 2 and "sbl-auto-20200101-000000.db" not in over
    # wijzig gegevens en herstel vanaf de opgeslagen back-up
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "8", "naam": "Tweede", "adres": "y", "telefoon": "062", "route_id": ""}, "/beheer/stembureaus")
    nieuwste = [n for n in over if not n.startswith("sbl-auto-2020")][-1]
    # alleen een back-up waar 'Tweede' nog niet in zit: de eerste
    post(c, "/beheer/backup/herstel", {"opgeslagen": naam, "bevestig": "HERSTEL"}, "/beheer/backup")
    assert c.get("/beheer/koppelingen").status_code == 302  # alle sessies vervallen
    post(c, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    pagina = c.get("/beheer/stembureaus").get_data(as_text=True)
    assert "Eerste" in pagina and "Tweede" not in pagina


def test_backupbestand_download_beveiligd(client):
    c = client
    maak_admin(c)
    naam = c.application.auto_backup(forceer=True)
    assert post(c, f"/beheer/backup/bestand/{naam}", tokenurl="/beheer/backup").data[:15] == b"SQLite format 3"
    assert post(c, "/beheer/backup/bestand/..%2Fsbl.db", tokenurl="/beheer/backup").status_code == 404
    assert post(c, "/beheer/backup/bestand/passwd", tokenurl="/beheer/backup").status_code == 404


def test_sessies_vervallen_bij_wachtwoordwijziging(client):
    c1 = client
    maak_admin(c1)
    c2 = c1.application.test_client()
    post(c2, "/login", {"naam": "admin", "wachtwoord": "langwachtwoord1"})
    assert c2.get("/beheer/koppelingen").status_code == 200
    # wachtwoord wijzigen op apparaat 1: apparaat 1 blijft ingelogd, apparaat 2 niet
    post(c1, "/account/wachtwoord", {"huidig": "langwachtwoord1", "nieuw": "nieuwwachtwoord99", "nieuw2": "nieuwwachtwoord99"}, "/account")
    assert c1.get("/beheer/koppelingen").status_code == 200
    assert c2.get("/beheer/koppelingen").status_code == 302
    # 'uitloggen op andere apparaten'
    c3 = c1.application.test_client()
    post(c3, "/login", {"naam": "admin", "wachtwoord": "nieuwwachtwoord99"})
    assert c3.get("/beheer/koppelingen").status_code == 200
    post(c1, "/account/uitloggen-elders", tokenurl="/account")
    assert c1.get("/beheer/koppelingen").status_code == 200 and c3.get("/beheer/koppelingen").status_code == 302


def test_sessie_vervalt_bij_reset_door_beheerder(client):
    adm = client
    maak_admin(adm)
    post(adm, "/beheer/gebruikers/nieuw", {"naam": "co", "wachtwoord": "coordinator123", "rol": "coordinator"}, "/beheer/gebruikers")
    co = adm.application.test_client()
    post(co, "/login", {"naam": "co", "wachtwoord": "coordinator123"})
    assert co.get("/portaal").status_code == 200
    uid = re.findall(r"/beheer/gebruikers/(\d+)/wachtwoord", adm.get("/beheer/gebruikers").get_data(as_text=True))[-1]
    post(adm, f"/beheer/gebruikers/{uid}/wachtwoord", {"nieuw": "nieuwwachtwoord77"}, "/beheer/gebruikers")
    assert co.get("/portaal").status_code == 302  # opnieuw inloggen nodig


def test_overzichtsscherm(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "Geheimstraat 1", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    d = c.get("/scherm/data.json").get_json()
    assert [n["nr"] for n in d["nieuw"]] == [5] and len(d["routes"]) == 2 and d["klaar_vandaag"] == 0
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    d = c.get("/scherm/data.json").get_json()
    assert d["nieuw"] == [] and d["routes"][0]["open"][0]["nr"] == 5 and d["routes"][0]["niveau"] == "groen"
    # zonder login en zonder sleutel: geen toegang
    anon = c.application.test_client()
    assert anon.get("/scherm/data.json").status_code == 403
    assert anon.get("/scherm").status_code == 302
    # met geheime sleutel: toegang, maar zonder adres en telefoon
    post(c, "/beheer/scherm", {"actie": "nieuw", "drempel": "10"}, "/beheer/koppelingen")
    sl = re.search(r"scherm\?sleutel=([\w-]+)", c.get("/beheer/koppelingen").get_data(as_text=True)).group(1)
    r = anon.get(f"/scherm/data.json?sleutel={sl}")
    assert r.status_code == 200 and "Geheimstraat" not in r.get_data(as_text=True) and "0611111111" not in r.get_data(as_text=True)
    assert anon.get("/scherm/data.json?sleutel=fout").status_code == 403
    assert anon.get(f"/scherm?sleutel={sl}").status_code == 200
    post(c, "/beheer/scherm", {"actie": "uit"}, "/beheer/koppelingen")
    assert anon.get(f"/scherm/data.json?sleutel={sl}").status_code == 403
    # chauffeurs hebben geen toegang
    post(c, "/beheer/gebruikers/nieuw", {"naam": "ch", "wachtwoord": "chauffeur1234", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    ch = c.application.test_client()
    post(ch, "/login", {"naam": "ch", "wachtwoord": "chauffeur1234"})
    assert ch.get("/scherm/data.json").status_code == 403


def test_acceptatie_door_chauffeur_en_verplaatsen(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "Dorpsstraat 1", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "r", "route_id": ["1", "2"]}, "/beheer/gebruikers/bulk")
    # zet tijdelijke wachtwoorden om naar bruikbare accounts via admin-reset
    ids = re.findall(r'class="sel" name="uid" value="(\d+)"', c.get("/beheer/gebruikers").get_data(as_text=True))
    for i, uid in enumerate(ids):
        post(c, f"/beheer/gebruikers/{uid}/wachtwoord", {"nieuw": f"chauffeur-wachtwoord{i}"}, "/beheer/gebruikers")

    def chauffeur(naam, ww):
        k = c.application.test_client()
        post(k, "/login", {"naam": naam, "wachtwoord": ww})
        post(k, "/account/wachtwoord", {"huidig": ww, "nieuw": ww + "x", "nieuw2": ww + "x"}, "/account/nieuw-wachtwoord")
        return k
    ch1, ch2 = chauffeur("r1", "chauffeur-wachtwoord0"), chauffeur("r2", "chauffeur-wachtwoord1")

    # uit (standaard): direct onderweg, geen acceptatie nodig
    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert "Bel voorzitter" in ch1.get("/route/1").get_data(as_text=True)
    post(c, "/bericht/1/klaar", tokenurl="/portaal")

    # aan: eerst toegewezen
    post(c, "/beheer/werkwijze", {"accepteren_verplicht": "1"}, "/beheer/koppelingen")
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal")
    pagina = ch1.get("/route/1").get_data(as_text=True)
    assert "Accepteren" in pagina and "Bel voorzitter" not in pagina
    assert "Wacht op acceptatie (1)" in c.get("/portaal").get_data(as_text=True)
    # klaarmelden zonder acceptatie kan niet
    post(ch1, "/bericht/2/klaar", tokenurl="/route/1")
    assert "Accepteren" in ch1.get("/route/1").get_data(as_text=True)
    # coördinator verplaatst naar route 2
    post(c, "/bericht/2/route", {"route_id": "2"}, "/portaal")
    assert "Accepteren" not in ch1.get("/route/1").get_data(as_text=True)
    assert "Accepteren" in ch2.get("/route/2").get_data(as_text=True)
    # chauffeur van de verkeerde route mag niet accepteren
    assert post(ch1, "/bericht/2/accepteer", tokenurl="/route/1").status_code == 403
    # juiste chauffeur accepteert: nu onderweg met bel-knop
    post(ch2, "/bericht/2/accepteer", tokenurl="/route/2")
    pagina = ch2.get("/route/2").get_data(as_text=True)
    assert "Bel voorzitter stembureau-5" in pagina
    # geaccepteerd: verplaatsen niet meer mogelijk
    r = post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal", follow_redirects=True)
    assert "al geaccepteerd" in r.get_data(as_text=True)
    assert "Bel voorzitter" in ch2.get("/route/2").get_data(as_text=True)
    # uitzetten: wachtende opdrachten gaan direct onderweg
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/3/route", {"route_id": "1"}, "/portaal")
    post(c, "/beheer/werkwijze", {}, "/beheer/koppelingen")
    assert "Bel voorzitter" in ch1.get("/route/1").get_data(as_text=True)


def test_waarschuwing_niet_geaccepteerd(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "A", "adres": "x", "telefoon": "061", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/werkwijze", {"accepteren_verplicht": "1", "accepteer_drempel": "5"}, "/beheer/koppelingen")
    c.post(f"/api/sms?sleutel={sleutel(c)}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert "Nog niet geaccepteerd" not in c.get("/portaal").get_data(as_text=True)
    assert c.get("/scherm/data.json").get_json()["routes"][0]["niveau"] == "groen"

    def oud_maken(minuten):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        t = (datetime.now(ZoneInfo("Europe/Amsterdam")) - timedelta(minutes=minuten)).strftime("%Y-%m-%d %H:%M:%S")
        with sqlite3.connect(c.application.config["DATABASE"]) as d:
            d.execute("UPDATE bericht SET onderweg_op=? WHERE id=1", (t,))
    oud_maken(6)
    assert "Nog niet geaccepteerd na 6 min" in c.get("/portaal").get_data(as_text=True)
    assert c.get("/scherm/data.json").get_json()["routes"][0]["niveau"] == "oranje"
    oud_maken(11)
    assert c.get("/scherm/data.json").get_json()["routes"][0]["niveau"] == "rood"
    post(c, "/bericht/1/accepteer", tokenurl="/portaal")
    assert "Nog niet geaccepteerd" not in c.get("/portaal").get_data(as_text=True)


def test_portaal_status_en_geluidinstelling(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "A", "adres": "x", "telefoon": "061", "route_id": "1"}, "/beheer/stembureaus")
    s0 = c.get("/portaal/status.json").get_json()
    assert s0["geluid"] is True and s0["nieuwste"] == 0  # standaard aan
    c.post(f"/api/sms?sleutel={sleutel(c)}", json={"message": "5"})
    s1 = c.get("/portaal/status.json").get_json()
    assert s1["nieuwste"] == 1 and s1["handtekening"] != s0["handtekening"]
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    s2 = c.get("/portaal/status.json").get_json()
    assert s2["handtekening"] != s1["handtekening"] and s2["nieuwste"] == 1  # wijziging, maar geen nieuw bericht
    assert c.get("/portaal/status.json").get_json()["handtekening"] == s2["handtekening"]  # stabiel
    # uitschakelen in beheer
    post(c, "/beheer/werkwijze", {"accepteer_drempel": "5"}, "/beheer/koppelingen")
    assert c.get("/portaal/status.json").get_json()["geluid"] is False
    assert "geluidknop" in c.get("/portaal").get_data(as_text=True)  # knop blijft in pagina, JS verbergt hem
    post(c, "/beheer/werkwijze", {"geluid_nieuw": "1"}, "/beheer/koppelingen")
    assert c.get("/portaal/status.json").get_json()["geluid"] is True
    # alleen voor coördinator/beheerder
    assert c.application.test_client().get("/portaal/status.json").status_code == 302


def test_chauffeur_melding_status_en_instelling(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "x", "telefoon": "061", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "ch1", "wachtwoord": "chauffeur1234", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    ch = c.application.test_client()
    post(ch, "/login", {"naam": "ch1", "wachtwoord": "chauffeur1234"})
    s0 = ch.get("/route/1/status.json").get_json()
    assert s0["items"] == [] and s0["melding"] is True
    assert ch.get("/route/2/status.json").status_code == 403  # alleen eigen route
    c.post(f"/api/sms?sleutel={sleutel(c)}", json={"message": "5"})
    assert ch.get("/route/1/status.json").get_json()["items"] == []  # nog niet toegewezen
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    s1 = ch.get("/route/1/status.json").get_json()
    assert s1["items"][0]["nr"] == 5 and s1["items"][0]["naam"] == "School A" and s1["handtekening"] != s0["handtekening"]
    assert 'id="geluidknop"' in ch.get("/route/1").get_data(as_text=True)  # knop in de header
    # beheerder zet de melding uit
    post(c, "/beheer/werkwijze", {"geluid_nieuw": "1"}, "/beheer/koppelingen")
    assert ch.get("/route/1/status.json").get_json()["melding"] is False
    # overzichtsscherm krijgt ook de gegevens voor het geluid
    d = c.get("/scherm/data.json").get_json()
    assert d["nieuwste"] == 1 and d["geluid"] is True
    assert "geluid.js" in c.get("/scherm").get_data(as_text=True)
    assert c.get("/static/geluid.js").status_code == 200


def test_oude_route_krijgt_melding_bij_verplaatsen(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "x", "telefoon": "061", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "ch1", "wachtwoord": "chauffeur1234", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "ch2", "wachtwoord": "chauffeur5678", "rol": "chauffeur", "route_id": "2"}, "/beheer/gebruikers")
    ch1, ch2 = c.application.test_client(), c.application.test_client()
    post(ch1, "/login", {"naam": "ch1", "wachtwoord": "chauffeur1234"})
    post(ch2, "/login", {"naam": "ch2", "wachtwoord": "chauffeur5678"})
    post(c, "/beheer/werkwijze", {"accepteren_verplicht": "1", "melding_chauffeur": "1", "geluid_nieuw": "1"}, "/beheer/koppelingen")
    c.post(f"/api/sms?sleutel={sleutel(c)}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert ch1.get("/route/1/status.json").get_json()["meldingen"] == []  # eerste toewijzing: geen verplaatsmelding
    post(c, "/bericht/1/route", {"route_id": "2"}, "/portaal")
    m = ch1.get("/route/1/status.json?na=0").get_json()["meldingen"]
    assert len(m) == 1 and "Stembureau 5 – School A" in m[0]["tekst"] and "route 2" in m[0]["tekst"]
    assert ch1.get(f"/route/1/status.json?na={m[0]['id']}").get_json()["meldingen"] == []  # maar één keer
    assert ch2.get("/route/2/status.json").get_json()["meldingen"] == []  # nieuwe route krijgt gewone opdracht-melding
    assert ch2.get("/route/2/status.json").get_json()["items"][0]["nr"] == 5
    # pagina begint na de laatste melding, zodat oude meldingen niet opnieuw getoond worden
    assert f"laatsteMelding={m[0]['id']}" in ch1.get("/route/1").get_data(as_text=True).replace(" ", "")


def test_logo_en_favicon(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.data[:4] == b"\x00\x00\x01\x00"
    for f in ("favicon.svg", "logo.svg", "logo-licht.svg", "icon.svg", "apple-touch-icon.png", "icon-192.png", "icon-512.png"):
        assert client.get("/static/" + f).status_code == 200
    login = client.get("/login").get_data(as_text=True)
    assert "favicon.svg" in login and "logo.svg" in login and "StemBureauLogistiek" in login


def test_huisstijl_bestanden(client):
    css = client.get("/static/stijl.css").get_data(as_text=True)
    assert "--marine:#0b2a5b" in css and "--oranje:#ff7a1a" in css
    fonts = client.get("/static/fonts.css").get_data(as_text=True)
    assert "FiraSans-Regular.woff" in fonts
    for f in ("FiraSans-Regular.woff", "FiraSans-Medium.woff", "FiraSans-Bold.woff", "OFL-FiraSans.txt"):
        assert client.get("/static/fonts/" + f).status_code == 200
    assert "stijl.css" in client.get("/login").get_data(as_text=True) and "fonts.css" in client.get("/login").get_data(as_text=True)


def test_eigen_webhooksleutel(client):
    maak_admin(client)
    t = token(client)
    post(client, "/beheer/instellingen", {"csrf": t, "sleutel_modus": "eigen", "eigen_sleutel": "test123"})
    assert client.post("/api/sms?sleutel=test123", data={"message": "1"}).status_code != 403
    post(client, "/beheer/instellingen", {"csrf": t, "sleutel_modus": "eigen", "eigen_sleutel": "a b!"})
    assert client.post("/api/sms?sleutel=a b!", data={"message": "1"}).status_code == 403
    post(client, "/beheer/instellingen", {"csrf": t, "sleutel_modus": "veilig"})
    assert client.post("/api/sms?sleutel=test123", data={"message": "1"}).status_code == 403


def test_routes_pagina_stadia(client):
    maak_admin(client)
    r = client.get("/routes")
    assert r.status_code == 200
    t = r.get_data(as_text=True)
    assert "Onderweg" in t and "Klaar vandaag" in t


def test_gateway_status_en_routes_nummers(client):
    maak_admin(client)
    assert "nog geen heartbeat" in client.get("/beheer/koppelingen").get_data(as_text=True)
    sl = sleutel(client)
    client.get("/api/heartbeat?sleutel=" + sl)
    assert "verbonden" in client.get("/beheer/koppelingen").get_data(as_text=True)
    assert client.get("/routes").status_code == 200


def test_routes_toont_stembureaunummers(client):
    import sqlite3
    maak_admin(client)
    from flask import current_app
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute("INSERT INTO stembureau (nummer, naam) VALUES (77, 'Test')")
    sid = con.execute("SELECT id FROM stembureau WHERE nummer=77").fetchone()[0]
    rid = con.execute("SELECT id FROM route ORDER BY nummer LIMIT 1").fetchone()
    if rid is None:
        con.execute("INSERT INTO route (nummer) VALUES (1)")
        rid = con.execute("SELECT id FROM route LIMIT 1").fetchone()
    con.execute("INSERT INTO bericht (stembureau_id, tekst, status, route_id, ontvangen, onderweg_op) VALUES (?, '77', 'onderweg', ?, '2026-01-01 10:00:00', '2026-01-01 10:01:00')", (sid, rid[0]))
    con.commit(); con.close()
    assert "(77)" in client.get("/routes").get_data(as_text=True)


def test_logboek_filter(client):
    from sbl.app import audit_type
    assert audit_type("gateway-storing") == "Gateway"
    assert audit_type("bericht 3 klaar") == "Berichten"
    assert audit_type("wachtwoordenlijst gedownload (3 rijen)") == "Gebruikers"
    assert audit_type("sms-sleutel vernieuwd") == "Instellingen"
    assert audit_type("inloggen") == "Inloggen en account"
    maak_admin(client)
    t = client.get("/beheer/audit?type=Gateway").get_data(as_text=True)
    assert "Gateway" in t and "inloggen" not in t.split("<table>")[1]


def test_sms_nummer_en_robuustheid(client):
    maak_admin(client)
    sl = sleutel(client)
    for tekst in ("²", "9" * 5000, "stembureau ²12", ""):
        r = client.post("/api/sms?sleutel=" + sl, data={"message": tekst})
        assert r.status_code == 201, tekst


def test_api_sleutel_throttle(client):
    maak_admin(client)
    codes = [client.post("/api/sms?sleutel=fout", data={"message": "1"}).status_code for _ in range(32)]
    assert codes[0] == 403 and codes[-1] == 429
    assert client.post("/api/sms?sleutel=" + sleutel(client), data={"message": "1"}).status_code == 429


def test_beveiligingsheaders(client):
    r = client.get("/login")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"
    assert client.get("/static/stijl.css").headers.get("Cache-Control") != "no-store"


def test_opruimen(client):
    maak_admin(client)
    t = token(client)
    sl = sleutel(client)
    client.post("/api/sms?sleutel=" + sl, data={"message": "5"})
    r = client.post("/beheer/opruimen", data={"csrf": t, "berichten": "1", "bevestig": "nee"}, follow_redirects=True)
    assert "Er is niets gewist" in r.get_data(as_text=True)
    assert client.get("/beheer/opruimen").status_code == 200
    r = client.post("/beheer/opruimen", data={"csrf": t, "berichten": "1", "logboek": "1", "bevestig": "OPRUIMEN"}, follow_redirects=True)
    assert "Opgeruimd" in r.get_data(as_text=True)
    import sqlite3
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute("SELECT COUNT(*) FROM bericht").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM gebruiker WHERE rol='beheerder'").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM audit WHERE actie LIKE 'opgeruimd%'").fetchone()[0] == 1


def test_opruimen_backups_en_chauffeurs(client):
    maak_admin(client)
    t = token(client)
    client.post("/beheer/backup/nu", data={"csrf": t})
    assert "1</" in client.get("/beheer/opruimen").get_data(as_text=True)
    r = client.post("/beheer/opruimen", data={"csrf": t, "backups": "1", "chauffeurs": "1", "bevestig": "OPRUIMEN"}, follow_redirects=True)
    assert "Opgeruimd" in r.get_data(as_text=True) and "1 backups" in r.get_data(as_text=True)


def test_api_v1_leverancier(client):
    import sqlite3
    maak_admin(client)
    t = token(client)
    kop = {"Content-Type": "application/json"}
    # uit: alles geweigerd, ook een lege sleutel
    assert client.post("/api/v1/berichten", json={"stembureau": 1}).status_code == 403
    assert client.post("/api/v1/berichten", json={"stembureau": 1}, headers={"X-API-Key": ""}).status_code == 403
    client.post("/beheer/api-sleutel", data={"csrf": t, "actie": "nieuw"})
    con = sqlite3.connect(client.application.config["DATABASE"])
    key = con.execute("SELECT value FROM instelling WHERE key='api_sleutel'").fetchone()[0]
    con.execute("INSERT INTO stembureau (nummer, naam) VALUES (42, 'Test')"); con.commit(); con.close()
    h = {"Authorization": "Bearer " + key}
    r = client.post("/api/v1/berichten", json={"stembureau": 42}, headers=h)
    assert r.status_code == 201 and r.get_json()["herkend"] and r.get_json()["stembureau"]["nummer"] == 42
    assert client.post("/api/v1/berichten", json={"tekst": "99"}, headers={"X-API-Key": key}).get_json()["herkend"] is False
    assert client.post("/api/v1/berichten", json={"stembureau": "abc"}, headers=h).status_code == 400
    assert client.post("/api/v1/berichten", json={}, headers=h).status_code == 400
    assert client.post("/api/v1/berichten", data="x", headers=h).status_code == 400
    assert client.post("/api/v1/berichten", json={"stembureau": 42}, headers={"Authorization": "Bearer fout"}).status_code == 403
    # de sms-sleutel werkt niet voor de API en andersom
    assert client.post("/api/v1/berichten?sleutel=" + sleutel(client), json={"stembureau": 42}).status_code == 403
    assert client.post("/api/sms?sleutel=" + key, data={"message": "1"}).status_code == 403
    client.post("/beheer/api-sleutel", data={"csrf": t, "actie": "uit"})
    assert client.post("/api/v1/berichten", json={"stembureau": 42}, headers=h).status_code == 403


def test_rijvolgorde(client):
    import sqlite3
    maak_admin(client)
    t = token(client)
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute("INSERT INTO route (nummer) VALUES (1)") if con.execute("SELECT COUNT(*) FROM route").fetchone()[0] == 0 else None
    rid = con.execute("SELECT id FROM route ORDER BY nummer LIMIT 1").fetchone()[0]
    ids = []
    for n in (11, 12, 13):
        con.execute("INSERT INTO stembureau (nummer, naam) VALUES (?, ?)", (n, f"SB{n}"))
        sid = con.execute("SELECT id FROM stembureau WHERE nummer=?", (n,)).fetchone()[0]
        cur = con.execute("INSERT INTO bericht (stembureau_id, tekst, status, route_id, ontvangen, onderweg_op, geaccepteerd_op) "
                          "VALUES (?, ?, 'onderweg', ?, '2026-01-01 10:00:00', '2026-01-01 10:00:00', ?)",
                          (sid, str(n), rid, f"2026-01-01 10:0{len(ids)}:00"))
        ids.append(cur.lastrowid)
    con.commit()

    def volgorde():
        h = client.get(f"/route/{rid}").get_data(as_text=True)
        return [h.index(f"SB{n}") for n in (11, 12, 13)]

    assert "Eerder" not in client.get(f"/route/{rid}").get_data(as_text=True)  # uit: geen knoppen
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "op"})
    assert volgorde() == sorted(volgorde())  # uit: niets veranderd
    client.post("/beheer/werkwijze", data={"csrf": t, "rijvolgorde": "1", "geluid_nieuw": "1", "melding_chauffeur": "1"})
    assert "Eerder" in client.get(f"/route/{rid}").get_data(as_text=True)
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "op"})  # 13 voor 12
    v = volgorde()
    assert v[0] < v[2] < v[1]
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "op"})  # 13 voor 11
    v = volgorde()
    assert v[2] < v[0] < v[1]
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "op"})  # al bovenaan
    assert volgorde()[2] < volgorde()[0]
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "neer"})
    v = volgorde()
    assert v[0] < v[2] < v[1]
    # signatuur van de pollingstatus verandert bij een nieuwe volgorde
    h1 = client.get(f"/route/{rid}/status.json").get_json()["handtekening"]
    client.post(f"/bericht/{ids[2]}/verplaats", data={"csrf": t, "richting": "neer"})
    assert client.get(f"/route/{rid}/status.json").get_json()["handtekening"] != h1


def test_rapportage(client):
    import sqlite3
    from sbl.rapport import maak_rapport, duur
    r = maak_rapport([
        {"nummer": 1, "naam": "A", "route_nummer": 1, "ontvangen": "2026-03-18 20:00:00", "toegewezen": "2026-03-18 20:02:00", "geaccepteerd": None, "klaar": "2026-03-18 20:32:00"},
        {"nummer": 2, "naam": "B", "route_nummer": 1, "ontvangen": "2026-03-18 20:05:00", "toegewezen": "2026-03-18 20:06:00", "geaccepteerd": None, "klaar": "2026-03-18 20:16:00"},
        {"nummer": 3, "naam": "C", "route_nummer": None, "ontvangen": "2026-03-18 21:00:00", "toegewezen": None, "geaccepteerd": None, "klaar": None},
        {"nummer": None, "naam": "", "route_nummer": None, "ontvangen": "2026-03-18 21:30:00", "toegewezen": None, "geaccepteerd": None, "klaar": None}])
    assert r["berichten"] == 4 and r["onbekend"] == 1 and r["klaar"] == 2 and r["open"] == 2
    assert r["rit"]["gem"] == 1200 and duur(r["rit"]["gem"]) == "20 min"
    assert [s["nummer"] for s in r["eerst_klaar"]] == [2, 1] and [s["nummer"] for s in r["laatst_klaar"]] == [1, 2]
    assert [s["nummer"] for s in r["nog_open"]] == [3]
    assert duur(3900) == "1 u 05 min" and duur(None) == "–"

    maak_admin(client)
    t = token(client)
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute("INSERT INTO stembureau (nummer, naam) VALUES (31, 'Rapport-test')")
    sid = con.execute("SELECT id FROM stembureau WHERE nummer=31").fetchone()[0]
    con.execute("INSERT INTO bericht (stembureau_id, tekst, status, ontvangen, onderweg_op, klaar_op) VALUES (?, 'GEHEIM 06-12345678', 'klaar', "
                "'2026-03-18 20:00:00', '2026-03-18 20:01:00', '2026-03-18 20:21:00')", (sid,))
    con.commit(); con.close()
    assert "Rapport-test" in client.get("/rapportage/huidig").get_data(as_text=True)
    assert client.get("/rapportage/huidig/excel").status_code == 200
    r = client.post("/rapportage/vastleggen", data={"csrf": t, "naam": "Test 2026", "datum": "2026-03-18"}, follow_redirects=True)
    assert "Test 2026" in r.get_data(as_text=True) and "20 min" in r.get_data(as_text=True)
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert "GEHEIM" not in str(con.execute("SELECT * FROM verkiezing_regel").fetchall())
    con.close()
    # opruimen met vastleggen: berichten weg, rapport blijft
    client.post("/beheer/opruimen", data={"csrf": t, "berichten": "1", "vastleg_naam": "Tweede", "bevestig": "OPRUIMEN"})
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute("SELECT COUNT(*) FROM bericht").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM verkiezing").fetchone()[0] == 2
    con.close()
    assert client.get("/rapportage/999").status_code == 404
    client.post("/rapportage/1/verwijder", data={"csrf": t})
    assert "Test 2026" not in client.get("/rapportage").get_data(as_text=True)


def test_stembescheiden_module(client):
    import sqlite3
    maak_admin(client)
    t = token(client)
    con = sqlite3.connect(client.application.config["DATABASE"])
    if con.execute("SELECT COUNT(*) FROM route").fetchone()[0] == 0:
        con.execute("INSERT INTO route (nummer) VALUES (1)")
    rid = con.execute("SELECT id FROM route ORDER BY nummer LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO stembureau (nummer, naam) VALUES (51, 'Bescheiden-test')")
    sid = con.execute("SELECT id FROM stembureau WHERE nummer=51").fetchone()[0]
    bids = []
    for _ in range(3):
        cur = con.execute("INSERT INTO bericht (stembureau_id, tekst, status, route_id, ontvangen, onderweg_op) VALUES (?, '51', 'onderweg', ?, "
                          "'2026-01-01 10:00:00', '2026-01-01 10:01:00')", (sid, rid))
        bids.append(cur.lastrowid)
    con.commit(); con.close()

    def status(b):
        c = sqlite3.connect(client.application.config["DATABASE"]); r = c.execute("SELECT status FROM bericht WHERE id=?", (b,)).fetchone()[0]; c.close(); return r

    # module uit: oude gedrag, geen extra stap
    assert "/bescheiden" not in client.get(f"/route/{rid}").get_data(as_text=True)
    client.post(f"/bericht/{bids[0]}/klaar", data={"csrf": t})
    assert status(bids[0]) == "klaar"

    # beheer: voorbeelden, verkiezing, module aan + verplicht
    client.post("/beheer/bescheiden", data={"csrf": t, "actie": "voorbeelden"})
    page = client.get("/beheer/bescheiden").get_data(as_text=True)
    assert "Transportbox" in page and "Stembus" in page
    client.post("/beheer/bescheiden", data={"csrf": t, "actie": "soort_toevoegen", "naam": "Tas", "categorie": "overig", "standaard": "2"})
    con = sqlite3.connect(client.application.config["DATABASE"])
    soorten = [r[0] for r in con.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    con.close()
    client.post("/beheer/bescheiden", data={"csrf": t, "actie": "verkiezing_toevoegen", "naam": "Gemeenteraad", "datum": "2026-03-18",
                                            "soort": [str(x) for x in soorten]})
    client.post("/beheer/bescheiden", data={"csrf": t, "actie": "instellingen", "module": "1", "verplicht": "1"})
    assert f"/bericht/{bids[1]}/bescheiden" in client.get(f"/route/{rid}").get_data(as_text=True)
    form = client.get(f"/bericht/{bids[1]}/bescheiden").get_data(as_text=True)
    assert "Gemeenteraad" in form and "Transportbox" in form and 'value="2"' in form  # standaard Tas = 2

    # verplicht: afronden zonder aantallen kan niet
    client.post(f"/bericht/{bids[1]}/klaar", data={"csrf": t})  # beheerder mag direct
    assert status(bids[1]) == "klaar"
    r = client.post(f"/bericht/{bids[2]}/bescheiden", data={"csrf": t, "actie": "klaar"}, follow_redirects=True)
    assert status(bids[2]) == "klaar"  # beheerder is niet verplicht
    # ongeldige invoer
    con = sqlite3.connect(client.application.config["DATABASE"])
    cur = con.execute("INSERT INTO bericht (stembureau_id, tekst, status, route_id, ontvangen, onderweg_op) VALUES (?, '51', 'onderweg', ?, "
                      "'2026-01-01 10:00:00', '2026-01-01 10:01:00')", (sid, rid)); nieuw = cur.lastrowid; con.commit(); con.close()
    vid = sqlite3.connect(client.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]
    client.post(f"/bericht/{nieuw}/bescheiden", data={"csrf": t, "actie": "klaar", f"a_{vid}_{soorten[0]}": "abc"})
    assert status(nieuw) == "onderweg"
    client.post(f"/bericht/{nieuw}/bescheiden", data={"csrf": t, "actie": "klaar", f"a_{vid}_{soorten[0]}": "3", f"a_{vid}_{soorten[1]}": "1"})
    assert status(nieuw) == "klaar"
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert sorted(r[0] for r in con.execute("SELECT aantal FROM bescheiden_aantal WHERE bericht_id=?", (nieuw,))) == [1, 3]
    # in gebruikte soort en verkiezing kunnen niet worden verwijderd
    client.post("/beheer/bescheiden", data={"csrf": t, "actie": "soort_verwijder", "id": str(soorten[0])})
    assert con.execute("SELECT COUNT(*) FROM bescheiden_soort WHERE id=?", (soorten[0],)).fetchone()[0] == 1
    # bericht verwijderen ruimt de aantallen op
    client.post(f"/bericht/{nieuw}/verwijder", data={"csrf": t})
    assert con.execute("SELECT COUNT(*) FROM bescheiden_aantal WHERE bericht_id=?", (nieuw,)).fetchone()[0] == 0


def test_stembescheiden_als_chauffeur(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "Dorpsstraat 1", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/bulk", {"voorvoegsel": "r", "route_id": ["1", "2"]}, "/beheer/gebruikers/bulk")
    ids = re.findall(r'class="sel" name="uid" value="(\d+)"', c.get("/beheer/gebruikers").get_data(as_text=True))
    for i, uid in enumerate(ids):
        post(c, f"/beheer/gebruikers/{uid}/wachtwoord", {"nieuw": f"chauffeur-wachtwoord{i}"}, "/beheer/gebruikers")

    def chauffeur(naam, ww):
        k = c.application.test_client()
        post(k, "/login", {"naam": naam, "wachtwoord": ww})
        post(k, "/account/wachtwoord", {"huidig": ww, "nieuw": ww + "x", "nieuw2": ww + "x"}, "/account/nieuw-wachtwoord")
        return k
    ch1, ch2 = chauffeur("r1", "chauffeur-wachtwoord0"), chauffeur("r2", "chauffeur-wachtwoord1")
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    import sqlite3
    con = sqlite3.connect(c.application.config["DATABASE"])
    soorten = [r[0] for r in con.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    con.close()
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": "Raad", "datum": "2026-03-18", "soort": [str(x) for x in soorten]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "verplicht": "1"}, "/beheer/bescheiden")
    vid = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]

    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")

    def status():
        d = sqlite3.connect(c.application.config["DATABASE"]); r = d.execute("SELECT status FROM bericht WHERE id=1").fetchone()[0]; d.close(); return r

    assert 'href="/bericht/1/bescheiden"' in ch1.get("/route/1").get_data(as_text=True)
    assert ch2.get("/bericht/1/bescheiden").status_code == 403           # andere route
    assert "Transportbox" in ch1.get("/bericht/1/bescheiden").get_data(as_text=True)
    # directe Klaar-aanroep wordt omgeleid naar het invulscherm
    r = post(ch1, "/bericht/1/klaar", tokenurl="/route/1")
    assert status() == "onderweg"
    # verplicht: overslaan en lege velden worden geweigerd
    post(ch1, "/bericht/1/bescheiden", {"actie": "overslaan"}, "/bericht/1/bescheiden")
    assert status() == "onderweg"
    post(ch1, "/bericht/1/bescheiden", {"actie": "klaar", f"a_{vid}_{soorten[0]}": ""}, "/bericht/1/bescheiden")
    assert status() == "onderweg"
    post(ch1, "/bericht/1/bescheiden", {"actie": "klaar", f"a_{vid}_{soorten[0]}": "4", f"a_{vid}_{soorten[1]}": "2"}, "/bericht/1/bescheiden")
    assert status() == "klaar"
    # niet verplicht: overslaan mag
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1"}, "/beheer/bescheiden")
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal")
    post(ch1, "/bericht/2/bescheiden", {"actie": "overslaan"}, "/bericht/2/bescheiden")
    d = sqlite3.connect(c.application.config["DATABASE"])
    assert d.execute("SELECT status FROM bericht WHERE id=2").fetchone()[0] == "klaar"


def test_stembescheiden_overzicht_rapport_en_excel(client):
    import sqlite3, io
    c = client
    maak_admin(c)
    t = token(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "6", "naam": "School B", "adres": "y", "telefoon": "0611111112", "route_id": "1"}, "/beheer/stembureaus")
    # module uit: pagina bestaat, nav-link niet
    assert "/stembescheiden" not in c.get("/portaal").get_data(as_text=True)
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    d = sqlite3.connect(c.application.config["DATABASE"])
    soorten = [r[0] for r in d.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    d.close()
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": "Raad", "datum": "2026-03-18", "soort": [str(x) for x in soorten]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1"}, "/beheer/bescheiden")
    vid = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]
    k = sleutel(c)
    for n in ("5", "6"):
        c.post(f"/api/sms?sleutel={k}", json={"message": n})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal")
    post(c, "/bericht/1/bescheiden", {"actie": "klaar", f"a_{vid}_{soorten[0]}": "4", f"a_{vid}_{soorten[1]}": "2"}, "/bericht/1/bescheiden")
    post(c, "/bericht/2/klaar", {}, "/portaal")  # zonder aantallen
    assert "/stembescheiden" in c.get("/portaal").get_data(as_text=True)
    ov = c.get("/stembescheiden").get_data(as_text=True)
    assert "Transportbox" in ov and "<b>4</b>" in ov and "Invullen" in ov and "Wijzigen" in ov
    assert "School B" not in c.get("/stembescheiden?zonder=1").get_data(as_text=True) or "Invullen" in c.get("/stembescheiden?zonder=1").get_data(as_text=True)
    # coordinator corrigeert
    post(c, "/bericht/1/bescheiden", {"actie": "opslaan", f"a_{vid}_{soorten[0]}": "5", f"a_{vid}_{soorten[1]}": "2"}, "/bericht/1/bescheiden")
    assert "<b>5</b>" in c.get("/stembescheiden").get_data(as_text=True)
    assert "Rapportage" in c.get("/rapportage").get_data(as_text=True) and "Stembescheiden" in c.get("/rapportage").get_data(as_text=True)
    # vastleggen + archief + Excel
    post(c, "/rapportage/vastleggen", {"naam": "Raad 2026", "datum": "2026-03-18"}, "/rapportage")
    d = sqlite3.connect(c.application.config["DATABASE"])
    assert d.execute("SELECT COUNT(*) FROM verkiezing_bescheiden").fetchone()[0] == 2
    ver = d.execute("SELECT id FROM verkiezing").fetchone()[0]
    d.close()
    r = c.get(f"/rapportage/{ver}")
    assert r.status_code == 200 and "Transportbox" in r.get_data(as_text=True)
    x = c.get(f"/rapportage/{ver}/excel")
    assert x.status_code == 200
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(x.data))
    assert "Stembescheiden totaal" in wb.sheetnames and "Stembescheiden per stembureau" in wb.sheetnames
    assert wb["Stembescheiden totaal"]["D2"].value in (5, 2)


def test_ontvangst_centrale_locatie(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    for n in ("5", "6"):
        post(c, "/beheer/stembureaus/opslaan", {"nummer": n, "naam": f"School {n}", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    d = sqlite3.connect(c.application.config["DATABASE"])
    soorten = [r[0] for r in d.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    d.close()
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": "Raad", "datum": "2026-03-18", "soort": [str(x) for x in soorten]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1"}, "/beheer/bescheiden")
    vid = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]
    post(c, "/beheer/gebruikers/nieuw", {"naam": "balie", "wachtwoord": "ontvanger-ww-123", "rol": "ontvanger"}, "/beheer/gebruikers")
    ok = c.application.test_client()
    post(ok, "/login", {"naam": "balie", "wachtwoord": "ontvanger-ww-123"})
    # optie uit: niets te zien
    assert "te ontvangen" not in ok.get("/ontvangst", follow_redirects=True).get_data(as_text=True)
    assert c.get("/bericht/1/ontvangst").status_code == 404
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "ontvangst": "1"}, "/beheer/bescheiden")
    k = sleutel(c)
    for n in ("5", "6"):
        c.post(f"/api/sms?sleutel={k}", json={"message": n})
        post(c, f"/bericht/{n and (1 if n == '5' else 2)}/route", {"route_id": "1"}, "/portaal")
    post(c, "/bericht/1/bescheiden", {"actie": "klaar", f"a_{vid}_{soorten[0]}": "4", f"a_{vid}_{soorten[1]}": "2"}, "/bericht/1/bescheiden")
    post(c, "/bericht/2/klaar", {}, "/portaal")  # zonder aantallen
    # ontvanger ziet alleen de ontvangstpagina
    assert ok.get("/", follow_redirects=False).headers["Location"].endswith("/ontvangst")
    assert ok.get("/portaal").status_code == 403 and ok.get("/stembescheiden").status_code == 403
    assert ok.get("/ontvangst/excel").status_code == 403
    pagina = ok.get("/ontvangst").get_data(as_text=True)
    assert "School 5" in pagina and "Transportbox 4" in pagina and ">2<" in pagina
    # zonder opgave kan niet "klopt"
    post(ok, "/bericht/2/ontvangst", {"actie": "klopt"}, "/ontvangst")
    assert "School 6" in ok.get("/ontvangst").get_data(as_text=True)
    # klopt
    post(ok, "/bericht/1/ontvangst", {"actie": "klopt"}, "/ontvangst")
    assert "School 5" not in ok.get("/ontvangst").get_data(as_text=True)
    assert "✓ klopt" in ok.get("/ontvangst?toon=ontvangen").get_data(as_text=True)
    # afwijking met opmerking
    post(ok, "/bericht/1/ontvangst", {"actie": "opslaan", f"a_{vid}_{soorten[0]}": "3", f"a_{vid}_{soorten[1]}": "2", "opmerking": "zegel stuk"}, "/ontvangst")
    af = ok.get("/ontvangst?toon=afwijking").get_data(as_text=True)
    assert "afwijking" in af and "zegel stuk" in af
    post(ok, "/bericht/1/ontvangst", {"actie": "opslaan", f"a_{vid}_{soorten[0]}": "abc"}, "/ontvangst")
    assert "zegel stuk" in ok.get("/ontvangst?toon=afwijking").get_data(as_text=True)  # ongeldige invoer verandert niets
    # zonder opgave: alles invullen telt niet als afwijking
    post(ok, "/bericht/2/ontvangst", {"actie": "opslaan", f"a_{vid}_{soorten[0]}": "1", f"a_{vid}_{soorten[1]}": "1"}, "/ontvangst")
    assert "School 6" not in ok.get("/ontvangst?toon=afwijking").get_data(as_text=True)
    # ongedaan maken
    post(ok, "/bericht/2/ontvangst", {"actie": "ongedaan"}, "/ontvangst")
    assert "School 6" in ok.get("/ontvangst").get_data(as_text=True)
    # Excel voor coördinator/beheerder
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/ontvangst/excel").data))
    assert wb.sheetnames == ["Per stembureau", "Totaal"]
    # verwijderen van een gebruikte soort kan niet
    post(c, "/beheer/bescheiden", {"actie": "soort_verwijder", "id": str(soorten[0])}, "/beheer/bescheiden")
    assert sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT COUNT(*) FROM bescheiden_soort WHERE id=?", (soorten[0],)).fetchone()[0] == 1


def test_migratie_rol_ontvanger_in_oude_database(tmp_path):
    import sqlite3
    from sbl.app import migreer
    con = sqlite3.connect(tmp_path / "oud.db")
    con.executescript("""CREATE TABLE gebruiker (id INTEGER PRIMARY KEY, naam TEXT UNIQUE NOT NULL, hash TEXT NOT NULL,
        rol TEXT NOT NULL CHECK (rol IN ('beheerder','coordinator','chauffeur')), route_id INTEGER);
        INSERT INTO gebruiker (naam, hash, rol) VALUES ('a','h','beheerder');""")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO gebruiker (naam, hash, rol) VALUES ('o','h','ontvanger')")
    con.rollback()
    migreer(con)
    migreer(con)  # herhaald uitvoeren kan geen kwaad
    con.execute("INSERT INTO gebruiker (naam, hash, rol) VALUES ('o','h','ontvanger')")
    assert con.execute("SELECT COUNT(*) FROM gebruiker").fetchone()[0] == 2
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_rol_wijzigen(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "tweede", "wachtwoord": "langwachtwoord2", "rol": "beheerder"}, "/beheer/gebruikers")
    d = lambda: sqlite3.connect(c.application.config["DATABASE"])
    uid = d().execute("SELECT id FROM gebruiker WHERE naam='tweede'").fetchone()[0]
    mij = d().execute("SELECT id FROM gebruiker WHERE naam='admin'").fetchone()[0]
    rol = lambda i: d().execute("SELECT rol, route_id FROM gebruiker WHERE id=?", (i,)).fetchone()
    post(c, f"/beheer/gebruikers/{mij}/rol", {"rol": "ontvanger"}, "/beheer/gebruikers")
    assert rol(mij)[0] == "beheerder"                       # eigen rol niet
    post(c, f"/beheer/gebruikers/{uid}/rol", {"rol": "chauffeur"}, "/beheer/gebruikers")
    assert rol(uid)[0] == "beheerder"                       # chauffeur zonder route kan niet
    post(c, f"/beheer/gebruikers/{uid}/rol", {"rol": "chauffeur", "route_id": "2"}, "/beheer/gebruikers")
    assert rol(uid) == ("chauffeur", 2)
    post(c, f"/beheer/gebruikers/{uid}/rol", {"rol": "ontvanger", "route_id": "2"}, "/beheer/gebruikers")
    assert rol(uid) == ("ontvanger", None)                  # route wordt losgekoppeld
    post(c, f"/beheer/gebruikers/{uid}/rol", {"rol": "beheerder"}, "/beheer/gebruikers")
    assert rol(uid)[0] == "beheerder"
    post(c, f"/beheer/gebruikers/{uid}/rol", {"rol": "bestaatniet"}, "/beheer/gebruikers")
    assert rol(uid)[0] == "beheerder"
    # laatste beheerder kan niet worden gedegradeerd (via de tweede beheerder, terwijl de eerste de enige andere is)
    k = c.application.test_client()
    post(k, "/login", {"naam": "tweede", "wachtwoord": "langwachtwoord2"})
    con = d(); con.execute("UPDATE gebruiker SET rol='coordinator' WHERE id=?", (mij,)); con.commit(); con.close()
    post(k, f"/beheer/gebruikers/{mij}/rol", {"rol": "beheerder"}, "/beheer/gebruikers")
    assert rol(mij)[0] == "beheerder"


def test_ontvangstbevestiging_voorzitter(client, monkeypatch):
    import sqlite3
    from sbl import mail as mailmod
    verstuurd = []
    monkeypatch.setattr(mailmod, "stuur", lambda cfg, aan, onderwerp, tekst: verstuurd.append((aan, onderwerp, tekst)))
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    d = sqlite3.connect(c.application.config["DATABASE"])
    soorten = [r[0] for r in d.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    for k, v in (("smtp_host", "mail.test"), ("smtp_van", "a@b.nl"), ("smtp_publieke_url", "https://x.nl")):
        d.execute("INSERT OR REPLACE INTO instelling (key, value) VALUES (?,?)", (k, v))
    d.commit(); d.close()
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": "Raad", "datum": "2026-03-18", "soort": [str(x) for x in soorten]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1"}, "/beheer/bescheiden")
    vid = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]
    k = sleutel(c)

    def opdracht(n):
        c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
        post(c, f"/bericht/{n}/route", {"route_id": "1"}, "/portaal")
    form = {"actie": "klaar", f"a_{vid}_{soorten[0]}": "4", f"a_{vid}_{soorten[1]}": "2"}
    # optie uit: geen veld, geen mail
    opdracht(1)
    assert "voorzitter_email" not in c.get("/bericht/1/bescheiden").get_data(as_text=True)
    post(c, "/bericht/1/bescheiden", dict(form, voorzitter_email="voorzitter@voorbeeld.nl"), "/bericht/1/bescheiden")
    assert verstuurd == []
    # optie aan
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "bevestiging": "1"}, "/beheer/bescheiden")
    opdracht(2)
    assert "voorzitter_email" in c.get("/bericht/2/bescheiden").get_data(as_text=True)
    post(c, "/bericht/2/bescheiden", dict(form, voorzitter_email="Voorzitter@Voorbeeld.nl"), "/bericht/2/bescheiden")
    assert len(verstuurd) == 1
    aan, onderwerp, tekst = verstuurd[0]
    assert aan == "voorzitter@voorbeeld.nl" and "stembureau 5" in onderwerp and "Raad" in tekst and "4" in tekst and "niet opgeslagen" in tekst
    # adres staat nergens in de database
    d = sqlite3.connect(c.application.config["DATABASE"])
    dump = "\n".join(d.iterdump())
    assert "voorbeeld.nl" not in dump.replace("mail.test", "").replace("a@b.nl", "").replace("https://x.nl", "") 
    # leeg of ongeldig adres: geen mail, wel klaar
    opdracht(3)
    post(c, "/bericht/3/bescheiden", dict(form, voorzitter_email=""), "/bericht/3/bescheiden")
    opdracht(4)
    post(c, "/bericht/4/bescheiden", dict(form, voorzitter_email="geen-adres"), "/bericht/4/bescheiden")
    assert len(verstuurd) == 1
    assert d.execute("SELECT COUNT(*) FROM bericht WHERE status='klaar'").fetchone()[0] == 4
    # corrigeren achteraf mailt niet
    post(c, "/bericht/2/bescheiden", dict(form, actie="opslaan", voorzitter_email="voorzitter@voorbeeld.nl"), "/bericht/2/bescheiden")
    assert len(verstuurd) == 1


def test_ontvangstbevestiging_tekst_aanpassen(client, monkeypatch):
    import sqlite3
    from sbl import mail as mailmod
    verstuurd = []
    monkeypatch.setattr(mailmod, "stuur", lambda cfg, aan, onderwerp, tekst: verstuurd.append((aan, onderwerp, tekst)))
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School A", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    d = sqlite3.connect(c.application.config["DATABASE"])
    soorten = [r[0] for r in d.execute("SELECT id FROM bescheiden_soort WHERE naam IN ('Transportbox','Tas') ORDER BY id")]
    for k, v in (("smtp_host", "mail.test"), ("smtp_van", "a@b.nl"), ("smtp_publieke_url", "https://x.nl")):
        d.execute("INSERT OR REPLACE INTO instelling (key, value) VALUES (?,?)", (k, v))
    d.execute("UPDATE gebruiker SET email='admin@gemeente.nl'")
    d.commit(); d.close()
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": "Raad", "datum": "2026-03-18", "soort": [str(x) for x in soorten]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "bevestiging": "1"}, "/beheer/bescheiden")
    vid = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_verkiezing").fetchone()[0]
    assert "Tekst van de ontvangstbevestiging" in c.get("/beheer/bescheiden").get_data(as_text=True)
    post(c, "/beheer/bescheiden", {"actie": "bevestiging_tekst", "onderwerp": "Bevestiging SB {nummer} – {gemeente}",
         "tekst": "Hoi {naam}!\n{aantallen}\nOm {tijd} op {datum}. {onbekend} {x", "gemeente": "Gemeente Voorbeeld"}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "bevestiging_test"}, "/beheer/bescheiden")
    aan, onderwerp, tekst = verstuurd[-1]
    assert aan == "admin@gemeente.nl" and onderwerp.startswith("[TEST] Bevestiging SB 12 – Gemeente Voorbeeld")
    assert "Hoi Voorbeeldschool!" in tekst and "{onbekend} {x" in tekst and tekst.rstrip().endswith("niet opgeslagen.")
    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    post(c, "/bericht/1/bescheiden", {"actie": "klaar", f"a_{vid}_{soorten[0]}": "4", f"a_{vid}_{soorten[1]}": "2", "voorzitter_email": "v@voorbeeld.nl"}, "/bericht/1/bescheiden")
    aan, onderwerp, tekst = verstuurd[-1]
    assert aan == "v@voorbeeld.nl" and onderwerp == "Bevestiging SB 5 – Gemeente Voorbeeld" and "Hoi School A!" in tekst and "Transportbox: 4" in tekst
    # herstellen
    post(c, "/beheer/bescheiden", {"actie": "bevestiging_herstel"}, "/beheer/bescheiden")
    assert "Geachte voorzitter" in c.get("/beheer/bescheiden").get_data(as_text=True)


def test_handmatig_toevoegen_en_telefoon_verbergen(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "7", "naam": "School Z", "adres": "Straat 1", "telefoon": "0612345678", "route_id": "1"}, "/beheer/stembureaus")
    pagina = c.get("/portaal").get_data(as_text=True)
    assert 'class="plus"' in pagina and "School Z" not in pagina.split("voortgang.js")[0]  # (de voortgangslijst bevat alle stembureaus)
    post(c, "/bericht/nieuw", {"nummer": "7"}, "/portaal")
    pagina = c.get("/portaal").get_data(as_text=True)
    assert "School Z" in pagina and "0612345678" in pagina
    post(c, "/bericht/nieuw", {"nummer": "999"}, "/portaal")
    assert "Onbekend bericht" in c.get("/portaal").get_data(as_text=True)
    post(c, "/bericht/nieuw", {"nummer": "abc"}, "/portaal")
    assert c.get("/portaal").get_data(as_text=True).count("Onbekend bericht") == 1
    # telefoonnummers verbergen
    post(c, "/beheer/telefoon", {}, "/beheer/stembureaus")
    assert "0612345678" not in c.get("/portaal").get_data(as_text=True)
    assert "0612345678" not in c.get("/beheer/stembureaus").get_data(as_text=True)
    post(c, "/beheer/telefoon", {"telefoon_tonen": "1"}, "/beheer/stembureaus")
    assert "0612345678" in c.get("/portaal").get_data(as_text=True)


def test_geen_belknop_zonder_telefoonnummer(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "8", "naam": "Zonder", "adres": "", "telefoon": "", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "9", "naam": "Met", "adres": "Straat 2", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    k = sleutel(c)
    for n in ("8", "9"):
        c.post(f"/api/sms?sleutel={k}", json={"message": n})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal")
    pagina = c.get("/route/1").get_data(as_text=True)
    assert "Bel voorzitter stembureau-9" in pagina and "Bel voorzitter stembureau-8" not in pagina
    assert pagina.count("Navigeer") == 1


@pytest.mark.parametrize("rol", ["beheerder", "coordinator"])
def test_nieuwe_gebruiker_met_verplichte_2fa_en_wachtwoordwijziging(client, rol):
    """Regressie: een nieuwe beheerder/coördinator met 'wachtwoord wijzigen' én verplichte 2FA kwam in een omleidingslus."""
    c = client
    maak_admin(c)
    post(c, "/beheer/gebruikers/nieuw", {"naam": "nieuw", "wachtwoord": "tijdelijkww123", "rol": rol, "moet_wijzigen": "1"}, "/beheer/gebruikers")
    c.application.config["TWEEFA_VERPLICHT"] = True
    k = c.application.test_client()
    r = k.post("/login", data={"naam": "nieuw", "wachtwoord": "tijdelijkww123", "csrf": token(k, "/login")}, follow_redirects=True)
    assert r.status_code == 200 and "wachtwoord" in r.get_data(as_text=True).lower()
    r = k.post("/account/wachtwoord", data={"huidig": "tijdelijkww123", "nieuw": "heelnieuwww123", "nieuw2": "heelnieuwww123",
                                            "csrf": token(k, "/account/nieuw-wachtwoord")}, follow_redirects=True)
    assert r.status_code == 200 and "2fa" in r.get_data(as_text=True).lower()  # daarna: 2FA instellen


def test_api_v1_berichten_url_formaat_van_leverancier(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "12", "naam": "School", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    assert c.post("/api/v1/berichten/url?sender=sbm&receiver=x&content=12").status_code == 403       # koppeling uit
    post(c, "/beheer/api-sleutel", {"actie": "nieuw"}, "/beheer/koppelingen")
    sl = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT value FROM instelling WHERE key='api_sleutel'").fetchone()[0]
    anon = c.application.test_client()
    assert anon.post(f"/api/v1/berichten/url?sender=sbm&receiver=fout&content=12").status_code == 403
    sms_sleutel = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT value FROM instelling WHERE key='sms_sleutel'").fetchone()[0]
    assert anon.post(f"/api/v1/berichten/url?sender=sbm&receiver={sms_sleutel}&content=12").status_code == 403  # gateway-sleutel werkt hier niet
    r = anon.post(f"/api/v1/berichten/url?sender=sbm&receiver={sl}&content=12")
    assert r.status_code == 201 and r.get_json()["herkend"] is True
    assert anon.post(f"/api/v1/berichten/url?sender=sbm&receiver={sl}&content=").status_code == 400
    assert "School" in c.get("/portaal").get_data(as_text=True)


def test_api_afzenderfilter(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/api-sleutel", {"actie": "nieuw"}, "/beheer/koppelingen")
    sl = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT value FROM instelling WHERE key='api_sleutel'").fetchone()[0]
    pagina = c.get("/beheer/koppelingen").get_data(as_text=True)
    assert "api/v1/berichten/url</code>" in pagina and sl in pagina
    anon = c.application.test_client()
    assert anon.post(f"/api/v1/berichten/url?sender=wie-dan-ook&receiver={sl}&content=5").status_code == 201  # geen filter
    post(c, "/beheer/api-sleutel", {"actie": "afzender", "afzender": "s-hertogenbosch"}, "/beheer/koppelingen")
    assert anon.post(f"/api/v1/berichten/url?sender=anders&receiver={sl}&content=5").status_code == 403
    assert anon.post(f"/api/v1/berichten/url?receiver={sl}&content=5").status_code == 403
    assert anon.post(f"/api/v1/berichten/url?sender='s-Hertogenbosch&receiver={sl}&content=5").status_code == 201
    post(c, "/beheer/api-sleutel", {"actie": "afzender", "afzender": ""}, "/beheer/koppelingen")
    assert anon.post(f"/api/v1/berichten/url?sender=x&receiver={sl}&content=5").status_code == 201


def test_tijdstip_filter_met_datum(client):
    from datetime import datetime, timedelta
    from sbl.app import nu
    from sbl import rapport
    with client.application.app_context(), client.application.test_request_context():
        f = client.application.jinja_env.filters["tijdstip"]
        nu_s = nu(client.application)
        werkdag_nu = (datetime.strptime(nu_s[:16], "%Y-%m-%d %H:%M") - timedelta(hours=4)).strftime("%Y-%m-%d")
        gisteren = (datetime.strptime(werkdag_nu, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        assert f(f"{werkdag_nu} 12:00:00") == "12:00"
        assert f(f"{gisteren} 21:14:00") == "gisteren 21:14"
        assert f("2020-03-05 08:01:00") == "05-03 08:01"
        assert f("") == "" and f(None) == ""
    # na middernacht hoort nog bij dezelfde werkdag: in het rapport staan de uren chronologisch vanaf 4 uur
    regels = [{"nummer": 1, "naam": "a", "route_nummer": 1, "ontvangen": "2026-03-18 22:10:00", "toegewezen": "2026-03-18 22:12:00",
               "geaccepteerd": None, "klaar": "2026-03-19 00:30:00"}]
    uren = [u["uur"] for u in rapport.maak_rapport(regels)["per_uur"]]
    assert uren == [22, 23, 0]


def test_importsjabloon_download_en_import(client):
    import io, openpyxl
    from sbl import importer
    c = client
    maak_admin(c)
    assert "leeg sjabloon" in c.get("/beheer/import").get_data(as_text=True)
    leeg = c.get("/beheer/import/sjabloon.xlsx")
    assert leeg.status_code == 200 and "spreadsheetml" in leeg.mimetype
    assert sum(1 for r in openpyxl.load_workbook(io.BytesIO(leeg.data))["Stembureaus"].iter_rows(values_only=True) if any(r)) == 1  # alleen de kopregel
    voorbeeld = c.get("/beheer/import/sjabloon.xlsx?voorbeeld=1")
    uit, fouten = importer.verwerk(importer.lees_rijen("v.xlsx", voorbeeld.data))
    assert not fouten and len(uit) == 6 and uit[0]["telefoon"] == "0612345678" and uit[1]["adres"].startswith("Marktplein 3A")
    # leeg sjabloon: bestand zonder gegevens wordt netjes geweigerd
    with pytest.raises(importer.ImportFout):
        importer.verwerk(importer.lees_rijen("l.xlsx", leeg.data))


def test_setup_atomair_en_sleutel(tmp_path, monkeypatch):
    monkeypatch.setenv("SBL_SETUP_SLEUTEL", "geheim123")
    app = create_app({"DATABASE": str(tmp_path / "s.db"), "TESTING": True, "TWEEFA_VERPLICHT": False})
    c = app.test_client()
    data = {"naam": "A", "wachtwoord": "langwachtwoord1", "email": ""}
    r = post(c, "/setup", {**data, "setup_sleutel": "fout"}, tokenurl="/setup")
    assert "klopt niet" in r.get_data(as_text=True)
    post(c, "/setup", {**data, "setup_sleutel": "geheim123"}, tokenurl="/setup")
    assert c.get("/setup").status_code == 404
    # tweede poging maakt geen tweede beheerder
    post(c, "/setup", {**data, "naam": "B", "setup_sleutel": "geheim123"}, tokenurl="/login")
    with app.app_context():
        import sqlite3
        n = sqlite3.connect(str(tmp_path / "s.db")).execute("SELECT count(*) FROM gebruiker").fetchone()[0]
    assert n == 1


def test_meldings_url_ssrf(client, monkeypatch):
    monkeypatch.delenv("SBL_MELDING_INTERN", raising=False)
    c = client
    maak_admin(c)
    for slecht in ("http://127.0.0.1:8080/x", "http://localhost/x", "http://169.254.169.254/latest",
                   "http://10.0.0.5/x", "http://[::1]/x", "ftp://example.org/x", "http://user:pw@8.8.8.8/x"):
        r = post(c, "/beheer/instellingen", {"notificatie_url": slecht}, tokenurl="/beheer/koppelingen", follow_redirects=True)
        assert "niet opgeslagen" in r.get_data(as_text=True), slecht
    r = post(c, "/beheer/instellingen", {"notificatie_url": "https://8.8.8.8/topic"}, tokenurl="/beheer/koppelingen", follow_redirects=True)
    assert "niet opgeslagen" not in r.get_data(as_text=True)
    assert "https://8.8.8.8/topic" in r.get_data(as_text=True)


def test_verkiezing_per_stembureau_en_route_filter(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    for n, r in (("5", "1"), ("6", "1"), ("7", "2")):
        post(c, "/beheer/stembureaus/opslaan", {"nummer": n, "naam": f"School {n}", "adres": "x", "telefoon": "0611111111", "route_id": r}, "/beheer/stembureaus")
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    db = c.application.config["DATABASE"]
    soort = sqlite3.connect(db).execute("SELECT id FROM bescheiden_soort WHERE naam='Tas'").fetchone()[0]
    for naam in ("Raad", "Referendum"):
        post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": naam, "datum": "2026-03-18", "soort": [str(soort)]}, "/beheer/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "ontvangst": "1"}, "/beheer/bescheiden")
    d = sqlite3.connect(db)
    v = {n: i for i, n in d.execute("SELECT id, naam FROM bescheiden_verkiezing")}
    sb = {n: i for i, n in d.execute("SELECT id, nummer FROM stembureau")}
    k = sleutel(c)
    for n in ("5", "6", "7"):
        c.post(f"/api/sms?sleutel={k}", json={"message": n})
    for bid, r in ((1, "1"), (2, "1"), (3, "2")):
        post(c, f"/bericht/{bid}/route", {"route_id": r}, "/portaal")
    # standaard: beide verkiezingen bij elk stembureau
    assert "Referendum" in c.get("/bericht/1/bescheiden").get_data(as_text=True)
    # Referendum alleen voor stembureau 6
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_opslaan", "id": str(v["Referendum"]), "naam": "Referendum", "datum": "2026-03-18",
                                   "actief": "1", "bereik": "selectie", "bureau": [str(sb[6])], "soort": [str(soort)]}, "/beheer/bescheiden")
    assert "Referendum" not in c.get("/bericht/1/bescheiden").get_data(as_text=True)
    assert "Raad" in c.get("/bericht/1/bescheiden").get_data(as_text=True)
    assert "Referendum" in c.get("/bericht/2/bescheiden").get_data(as_text=True)
    # al ingevulde aantallen blijven zichtbaar, ook als de selectie later verandert
    post(c, "/bericht/2/bescheiden", {"actie": "klaar", f"a_{v['Referendum']}_{soort}": "3", f"a_{v['Raad']}_{soort}": "1"}, "/bericht/2/bescheiden")
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_opslaan", "id": str(v["Referendum"]), "naam": "Referendum", "datum": "2026-03-18",
                                   "actief": "1", "bereik": "selectie", "soort": [str(soort)]}, "/beheer/bescheiden")
    assert "Referendum" in c.get("/bericht/2/ontvangst", follow_redirects=True).get_data(as_text=True)
    # terug naar alle stembureaus
    post(c, "/beheer/bescheiden", {"actie": "verkiezing_opslaan", "id": str(v["Referendum"]), "naam": "Referendum", "datum": "2026-03-18",
                                   "actief": "1", "bereik": "alle", "soort": [str(soort)]}, "/beheer/bescheiden")
    assert "Referendum" in c.get("/bericht/1/bescheiden").get_data(as_text=True)
    # routefilter op de ontvangstpagina
    for bid in (1, 3):
        post(c, f"/bericht/{bid}/klaar", {}, "/portaal")
    alles = c.get("/ontvangst").get_data(as_text=True)
    assert "School 5" in alles and "School 7" in alles and "Alle routes" in alles
    r1 = c.get("/ontvangst?route=1").get_data(as_text=True)
    assert "School 5" in r1 and "School 7" not in r1
    r2 = c.get("/ontvangst?route=2").get_data(as_text=True)
    assert "School 7" in r2 and "School 5" not in r2
    # teruglink behoudt het filter, en een externe terug-waarde wordt genegeerd
    assert "terug=/ontvangst?route=1" in c.get("/ontvangst?route=1").get_data(as_text=True).replace("%3F", "?").replace("%3D", "=")
    assert c.get("/bericht/1/ontvangst?terug=//evil.example").get_data(as_text=True).count("evil.example") == 0
    assert c.get("/ontvangst/excel?route=1").status_code == 200


def test_import_verkiezingen_kolom(client):
    import sqlite3
    from sbl import importer
    csvtekst = ("nummer,naam,adres,route,verkiezingen\n"
           "5,A,x,1,Raad; Referendum\n6,B,x,1,Raad\n7,C,x,,\n").encode()
    items, fouten = importer.verwerk(importer.lees_rijen("v.csv", csvtekst))
    assert items[0]["verkiezingen"] == ["Raad", "Referendum"] and items[2]["verkiezingen"] == []
    c = client
    maak_admin(c)
    post(c, "/beheer/bescheiden", {"actie": "voorbeelden"}, "/beheer/bescheiden")
    soort = sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT id FROM bescheiden_soort").fetchone()[0]
    for naam in ("Raad", "Referendum", "Provincie"):
        post(c, "/beheer/bescheiden", {"actie": "verkiezing_toevoegen", "naam": naam, "datum": "2026-03-18", "soort": [str(soort)]}, "/beheer/bescheiden")
    csv2 = csvtekst.replace(b"7,C,x,,\n", b"7,C,x,,Onbekend\n")
    pagina = c.post("/beheer/import", data={"csrf": token(c, "/beheer/import"), "bestand": (__import__("io").BytesIO(csv2), "v.csv")},
                    content_type="multipart/form-data").get_data(as_text=True)
    assert "bestaat nog niet" in pagina and "Onbekend" in pagina
    import json
    post(c, "/beheer/import", {"data": json.dumps(items)}, "/beheer/import")
    d = sqlite3.connect(c.application.config["DATABASE"])
    v = {n: (i, a) for i, n, a in d.execute("SELECT id, naam, alle_stembureaus FROM bescheiden_verkiezing")}
    assert v["Raad"][1] == 0 and v["Referendum"][1] == 0 and v["Provincie"][1] == 1  # niet genoemd: ongewijzigd
    leden = lambda n: {r[0] for r in d.execute("SELECT s.nummer FROM bescheiden_verkiezing_stembureau k JOIN stembureau s ON s.id=k.stembureau_id WHERE k.verkiezing_id=?", (v[n][0],))}
    assert leden("Raad") == {5, 6} and leden("Referendum") == {5}


def test_sms_versturen_optioneel(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School 5", "adres": "x", "telefoon": "06 12345678", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "rijder", "wachtwoord": "chauffeur-ww-123", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    db = c.application.config["DATABASE"]
    k = sleutel(c)
    n_sms = lambda: sqlite3.connect(db).execute("SELECT COUNT(*) FROM sms_uit").fetchone()[0]
    # standaard uit: er wordt niets klaargezet en de gateway-API geeft niets
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert n_sms() == 0
    assert c.get("/api/v1/gateway/uitgaand").status_code == 403
    # aanzetten: module + beide soorten
    post(c, "/beheer/sms-uit", {"actie": "opslaan", "module": "1", "voorzitter": "1", "chauffeur": "1",
                                "tekst_voorzitter": "", "tekst_chauffeur": ""}, "/beheer/koppelingen")
    gk = sqlite3.connect(db).execute("SELECT value FROM instelling WHERE key='gateway_sleutel'").fetchone()[0]
    h = {"Authorization": f"Bearer {gk}"}
    assert c.get("/api/v1/gateway/uitgaand", headers={"Authorization": "Bearer fout"}).status_code == 403
    assert c.get("/api/v1/gateway/uitgaand", headers=h).get_json() == {"berichten": []}
    # chauffeurnummer invullen
    uid = sqlite3.connect(db).execute("SELECT id FROM gebruiker WHERE naam='rijder'").fetchone()[0]
    post(c, "/beheer/chauffeurs/telefoon", {f"tel_{uid}": "06-98765432"}, "/beheer/chauffeurs")
    assert sqlite3.connect(db).execute("SELECT telefoon FROM gebruiker WHERE id=?", (uid,)).fetchone()[0] == "+31698765432"
    # nieuwe opdracht (geen acceptatie nodig): chauffeur-sms + voorzitter-sms
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/2/route", {"route_id": "1"}, "/portaal")
    uit = c.get("/api/v1/gateway/uitgaand", headers=h).get_json()["berichten"]
    assert {b["aan"] for b in uit} == {"+31698765432", "+31612345678"}
    assert any("Stembureau 5" in b["tekst"] for b in uit) and any("Open het portaal" in b["tekst"] for b in uit)
    assert "School 5" not in "".join(b["tekst"] for b in uit if "portaal" in b["tekst"])  # chauffeur-sms bevat geen stembureaugegevens
    # al opgehaald en nog niet bevestigd: niet nogmaals uitgeleverd
    assert c.get("/api/v1/gateway/uitgaand", headers=h).get_json()["berichten"] == []
    # terugmelden: verstuurd wist de rij, mislukt wist nummer en tekst
    post_json = lambda sid, st: c.post(f"/api/v1/gateway/uitgaand/{sid}", json={"status": st}, headers=h)
    assert post_json(uit[0]["id"], "verstuurd").status_code == 200
    assert post_json(uit[1]["id"], "mislukt").status_code == 200
    assert post_json(uit[1]["id"], "onzin").status_code == 400
    rest = sqlite3.connect(db).execute("SELECT aan, tekst, status FROM sms_uit").fetchall()
    assert rest == [("", "", "mislukt")]
    # uitzetten leegt de wachtrij en stopt de uitlevering
    post(c, "/beheer/sms-uit", {"actie": "opslaan"}, "/beheer/koppelingen")
    assert n_sms() == 0 and c.get("/api/v1/gateway/uitgaand", headers=h).get_json() == {"berichten": []}


def test_chauffeur_vult_zelf_nummer_in(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "rijder", "wachtwoord": "chauffeur-ww-123", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    ch = c.application.test_client()
    post(ch, "/login", {"naam": "rijder", "wachtwoord": "chauffeur-ww-123"})
    # module uit: geen veld en niet toegestaan
    assert "Sms bij een nieuwe opdracht" not in ch.get("/account").get_data(as_text=True)
    assert post(ch, "/account/telefoon", {"telefoon": "0612345678"}, "/account").status_code == 403
    post(c, "/beheer/sms-uit", {"actie": "opslaan", "module": "1", "chauffeur": "1"}, "/beheer/koppelingen")
    assert "Sms bij een nieuwe opdracht" in ch.get("/account").get_data(as_text=True)
    assert "geen geldig" in post(ch, "/account/telefoon", {"telefoon": "abc"}, "/account", follow_redirects=True).get_data(as_text=True)
    post(ch, "/account/telefoon", {"telefoon": "06 12 34 56 78"}, "/account")
    tel = lambda: sqlite3.connect(c.application.config["DATABASE"]).execute("SELECT telefoon FROM gebruiker WHERE naam='rijder'").fetchone()[0]
    assert tel() == "+31612345678"
    post(ch, "/account/telefoon", {"telefoon": ""}, "/account")
    assert tel() == ""
    # een coördinator/beheerder gebruikt dit niet
    assert post(c, "/account/telefoon", {"telefoon": "0612345678"}, "/account").status_code == 403


def test_testsms(client):
    c = client
    maak_admin(c)
    # module uit: geweigerd
    assert "Zet eerst" in post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "0612345678"}, "/beheer/koppelingen", follow_redirects=True).get_data(as_text=True)
    post(c, "/beheer/sms-uit", {"actie": "opslaan", "module": "1"}, "/beheer/koppelingen")
    import sqlite3
    db = c.application.config["DATABASE"]
    gk = sqlite3.connect(db).execute("SELECT value FROM instelling WHERE key='gateway_sleutel'").fetchone()[0]
    h = {"Authorization": f"Bearer {gk}"}
    assert "geldig" in post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "abc"}, "/beheer/koppelingen", follow_redirects=True).get_data(as_text=True)
    post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "06 12345678"}, "/beheer/koppelingen")
    uit = c.get("/api/v1/gateway/uitgaand", headers=h).get_json()["berichten"]
    assert len(uit) == 1 and uit[0]["aan"] == "+31612345678" and "Testbericht" in uit[0]["tekst"]
    assert "wacht op de gateway" in c.get("/beheer/koppelingen").get_data(as_text=True)
    c.post(f"/api/v1/gateway/uitgaand/{uit[0]['id']}", json={"status": "verstuurd"}, headers=h)
    assert "verstuurd om" in c.get("/beheer/koppelingen").get_data(as_text=True)
    # te snel achter elkaar
    post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "0612345678"}, "/beheer/koppelingen")
    assert "Wacht even" in post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "0612345678"}, "/beheer/koppelingen", follow_redirects=True).get_data(as_text=True)


def test_binnenkomsttijd_blijft_zichtbaar(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    post(c, "/beheer/stembureaus/opslaan", {"nummer": "5", "naam": "School 5", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    post(c, "/beheer/gebruikers/nieuw", {"naam": "rijder", "wachtwoord": "chauffeur-ww-123", "rol": "chauffeur", "route_id": "1"}, "/beheer/gebruikers")
    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, "/bericht/1/route", {"route_id": "1"}, "/portaal")
    assert "binnengekomen" in c.get("/portaal").get_data(as_text=True)   # onderweg
    ch = c.application.test_client()
    post(ch, "/login", {"naam": "rijder", "wachtwoord": "chauffeur-ww-123"})
    assert "binnengekomen" in ch.get("/route/1").get_data(as_text=True)
    post(c, "/bericht/1/klaar", {}, "/portaal")
    assert "binnengekomen" in c.get("/portaal").get_data(as_text=True)   # klaar-tabel


def test_sms_id_wordt_niet_hergebruikt(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/sms-uit", {"actie": "opslaan", "module": "1"}, "/beheer/koppelingen")
    db = c.application.config["DATABASE"]
    gk = sqlite3.connect(db).execute("SELECT value FROM instelling WHERE key='gateway_sleutel'").fetchone()[0]
    h = {"Authorization": f"Bearer {gk}"}
    ids = []
    for _ in range(3):
        sqlite3.connect(db).execute("INSERT INTO sms_uit (aan,tekst,aangemaakt) VALUES ('+31612345678','x',1e12)").connection.commit()
        b = c.get("/api/v1/gateway/uitgaand", headers=h).get_json()["berichten"]
        ids.append(b[0]["id"])
        c.post(f"/api/v1/gateway/uitgaand/{b[0]['id']}", json={"status": "verstuurd"}, headers=h)
    assert len(set(ids)) == 3


def test_sms_wachtrij_in_beheer(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/sms-uit", {"actie": "opslaan", "module": "1"}, "/beheer/koppelingen")
    import sqlite3
    db = c.application.config["DATABASE"]
    gk = sqlite3.connect(db).execute("SELECT value FROM instelling WHERE key='gateway_sleutel'").fetchone()[0]
    h = {"Authorization": f"Bearer {gk}"}
    assert "De wachtrij is leeg" in c.get("/beheer/koppelingen").get_data(as_text=True)
    post(c, "/beheer/sms-uit", {"actie": "test", "nummer": "06 12345678"}, "/beheer/koppelingen")
    html = c.get("/beheer/koppelingen").get_data(as_text=True)
    assert "Wachtrij (1)" in html and "Testsms" in html and "● wacht" in html
    assert "+316 •••• 5678" in html and "+31612345678" not in html  # nummer half afgeschermd
    # opgehaald: onderweg; mislukt met reden: nummer en tekst gewist, reden zichtbaar
    sid = c.get("/api/v1/gateway/uitgaand", headers=h).get_json()["berichten"][0]["id"]
    assert "● onderweg" in c.get("/beheer/koppelingen").get_data(as_text=True)
    c.post(f"/api/v1/gateway/uitgaand/{sid}", json={"status": "mislukt", "fout": "geen netwerk"}, headers=h)
    html = c.get("/beheer/koppelingen").get_data(as_text=True)
    assert "● mislukt" in html and "geen netwerk" in html and "Testbericht" not in html
    # één verwijderen en de wachtrij legen
    post(c, "/beheer/sms-uit", {"actie": "verwijder", "id": str(sid)}, "/beheer/koppelingen")
    assert "De wachtrij is leeg" in c.get("/beheer/koppelingen").get_data(as_text=True)
    for nr in ("0611111111", "0622222222"):
        sqlite3.connect(db).execute("INSERT INTO sms_uit (aan,tekst,soort,aangemaakt) VALUES (?, 'x', 'voorzitter', ?)", (nr, __import__("time").time())).connection.commit()
    assert "Wachtrij (2)" in c.get("/beheer/koppelingen").get_data(as_text=True)
    post(c, "/beheer/sms-uit", {"actie": "legen"}, "/beheer/koppelingen")
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM sms_uit").fetchone()[0] == 0
    assert c.get("/api/v1/gateway/uitgaand", headers=h).get_json() == {"berichten": []}
    assert "sms-wachtrij geleegd (2 berichten)" in c.get("/beheer/audit").get_data(as_text=True)


def test_stembureau_wijzigen(client):
    import sqlite3
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "2"}, "/beheer/koppelingen")
    for n in ("5", "6"):
        post(c, "/beheer/stembureaus/opslaan", {"nummer": n, "naam": f"School {n}", "adres": "x", "telefoon": "0611111111", "route_id": "1"}, "/beheer/stembureaus")
    db = c.application.config["DATABASE"]
    sid = sqlite3.connect(db).execute("SELECT id FROM stembureau WHERE nummer=5").fetchone()[0]
    assert "School 5" in c.get(f"/beheer/stembureaus/{sid}/wijzig").get_data(as_text=True)
    assert "bestaat al" in post(c, f"/beheer/stembureaus/{sid}/wijzig", {"nummer": "6", "naam": "X"}, f"/beheer/stembureaus/{sid}/wijzig", follow_redirects=True).get_data(as_text=True)
    k = sleutel(c)
    c.post(f"/api/sms?sleutel={k}", json={"message": "5"})
    post(c, f"/beheer/stembureaus/{sid}/wijzig", {"nummer": "15", "naam": "Nieuwe naam", "adres": "Nieuwstraat 1", "telefoon": "0622222222", "route_id": "2"}, f"/beheer/stembureaus/{sid}/wijzig")
    r = sqlite3.connect(db).execute("SELECT nummer, naam, adres, telefoon, route_id FROM stembureau WHERE id=?", (sid,)).fetchone()
    assert r == (15, "Nieuwe naam", "Nieuwstraat 1", "0622222222", 2)
    # bestaand bericht blijft aan dit stembureau gekoppeld
    assert "Nieuwe naam" in c.get("/portaal").get_data(as_text=True)
    assert c.get("/beheer/stembureaus/9999/wijzig").status_code == 404


def test_voortgangstellers(client):
    c = client
    maak_admin(c)
    post(c, "/beheer/routes", {"aantal": "1"}, "/beheer/koppelingen")
    for n in ("5", "6", "7", "8"):
        post(c, "/beheer/stembureaus/opslaan", {"nummer": n, "naam": f"S{n}", "adres": "x", "telefoon": "", "route_id": "1"}, "/beheer/stembureaus")
    k = sleutel(c)
    for n in ("5", "5", "6", "7"):          # 5 meldt zich twee keer: telt één keer
        c.post(f"/api/sms?sleutel={k}", json={"message": n})
    d = c.get("/scherm/data.json").get_json()["voortgang"]
    assert {k: d[k] for k in ("totaal", "gemeld", "opgehaald", "aangekomen")} == {"totaal": 4, "gemeld": 3, "opgehaald": 0, "aangekomen": None}
    assert [x["nr"] for x in d["lijsten"]["gemeld"]["gedaan"]] == [5, 6, 7] and [x["nr"] for x in d["lijsten"]["gemeld"]["nog"]] == [8]
    for bid in (1, 3):
        post(c, f"/bericht/{bid}/route", {"route_id": "1"}, "/portaal")
        post(c, f"/bericht/{bid}/klaar", {}, "/portaal")
    assert c.get("/scherm/data.json").get_json()["voortgang"]["opgehaald"] == 2
    assert '"gemeld": 3' in c.get("/portaal").get_data(as_text=True).replace('"gemeld":3','"gemeld": 3')
    assert c.get("/static/voortgang.js").status_code == 200
    # centrale locatie aan: derde teller verschijnt
    post(c, "/beheer/bescheiden", {"actie": "instellingen", "module": "1", "ontvangst": "1"}, "/beheer/bescheiden")
    assert c.get("/scherm/data.json").get_json()["voortgang"]["aangekomen"] == 0
    import sqlite3
    d = sqlite3.connect(c.application.config["DATABASE"])
    d.execute("INSERT INTO ontvangst (bericht_id, ontvangen_op, door) VALUES (1, strftime('%Y-%m-%d %H:%M:%S','now','localtime'), 'x')")
    d.commit()
    assert c.get("/scherm/data.json").get_json()["voortgang"]["aangekomen"] == 1
