"""SBL Logistiek Portaal - kern van de webapp."""
import io
import json
import hashlib
import re
import os
import secrets
import threading
import time
import ipaddress
import socket
import urllib.request
from urllib.parse import urlsplit
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from werkzeug.middleware.proxy_fix import ProxyFix
from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import importer, mail, rapport, totp

HIER = os.path.dirname(__file__)
ROLLEN = ("beheerder", "coordinator", "chauffeur", "ontvanger")


def nu(app=None):
    tz = ZoneInfo((app or __import__("flask").current_app).config["TIJDZONE"])
    return datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")



AUDIT_TYPES = ["Gateway", "Berichten", "Inloggen en account", "Gebruikers", "Stembureaus en routes", "Instellingen", "Back-up", "Stembescheiden", "Rapportage", "Opruimen", "Overig"]
_AUDIT_REGELS = [
    ("Gateway", ("gateway", "wachtrij")),
    ("Berichten", ("bericht ",)),
    ("Back-up", ("back-up",)),
    ("Stembescheiden", ("stembescheiden", "ontvangst")),
    ("Rapportage", ("rapportage",)),
    ("Opruimen", ("opgeruimd",)),
    ("Gebruikers", ("gebruiker", "bulk:", "selectie:", "wachtwoordenlijst", "wachtwoord gereset", "2fa gereset", "e-mailadres")),
    ("Inloggen en account", ("inloggen", "uitgelogd", "wachtwoord", "2fa", "herstelcode")),
    ("Stembureaus en routes", ("stembureau", "import van", "aantal routes")),
    ("Instellingen", ("sleutel", "acceptatie", "mailinstellingen", "scherm")),
]


def audit_type(actie):
    """Leidt het type van een logboekregel af uit de tekst (de tabel zelf heeft geen typekolom)."""
    a = (actie or "").lower()
    for naam, woorden in _AUDIT_REGELS:
        if any(w in a for w in woorden):
            return naam
    return "Overig"

def migreer(c):
    """Maakt tabellen/kolommen aan; veilig om herhaald uit te voeren (ook na herstel van een oude back-up)."""
    c.executescript(open(os.path.join(HIER, "schema.sql")).read())
    # oudere databases kennen de rol 'ontvanger' nog niet in de CHECK van tabel gebruiker: versoepel die op de aanbevolen manier
    sql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='gebruiker'").fetchone() or [""])[0] or ""
    if "'chauffeur')" in sql and "'ontvanger'" not in sql:
        versie = c.execute("PRAGMA schema_version").fetchone()[0]
        c.execute("PRAGMA writable_schema=ON")
        c.execute("UPDATE sqlite_master SET sql=replace(sql, ?, ?) WHERE type='table' AND name='gebruiker'",
                  ("'chauffeur')", "'chauffeur','ontvanger')"))
        c.execute(f"PRAGMA schema_version={versie + 1}")
        c.execute("PRAGMA writable_schema=OFF")
        c.commit()
    kolommen = {k[1] for k in c.execute("PRAGMA table_info(gebruiker)")}
    for kol, typ in (("totp_geheim", "TEXT"), ("totp_laatst", "INTEGER NOT NULL DEFAULT 0"),
                     ("herstel", "TEXT NOT NULL DEFAULT '[]'"),
                     ("moet_wijzigen", "INTEGER NOT NULL DEFAULT 0"),
                     ("email", "TEXT NOT NULL DEFAULT ''"),
                     ("sessie_versie", "INTEGER NOT NULL DEFAULT 0")):
        if kol not in kolommen:
            c.execute(f"ALTER TABLE gebruiker ADD COLUMN {kol} {typ}")
    if "geaccepteerd_op" not in {k[1] for k in c.execute("PRAGMA table_info(bericht)")}:
        c.execute("ALTER TABLE bericht ADD COLUMN geaccepteerd_op TEXT")
    if "volgorde" not in {k[1] for k in c.execute("PRAGMA table_info(bericht)")}:
        c.execute("ALTER TABLE bericht ADD COLUMN volgorde INTEGER")
    # sms_uit: id's mogen nooit hergebruikt worden (een gateway onthoudt welke id's hij al heeft verstuurd)
    r = c.execute("SELECT sql FROM sqlite_master WHERE name='sms_uit'").fetchone()
    if r and "AUTOINCREMENT" not in r[0]:
        c.execute("DROP TABLE sms_uit")
        c.execute("""CREATE TABLE IF NOT EXISTS sms_uit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, aan TEXT NOT NULL DEFAULT '', tekst TEXT NOT NULL DEFAULT '',
  soort TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'wacht',
  aangemaakt REAL NOT NULL, lease REAL NOT NULL DEFAULT 0, fout TEXT NOT NULL DEFAULT ''
)""")
    if "fout" not in {k[1] for k in c.execute("PRAGMA table_info(sms_uit)")}:
        c.execute("ALTER TABLE sms_uit ADD COLUMN fout TEXT NOT NULL DEFAULT ''")
    if "telefoon" not in {k[1] for k in c.execute("PRAGMA table_info(gebruiker)")}:
        c.execute("ALTER TABLE gebruiker ADD COLUMN telefoon TEXT NOT NULL DEFAULT ''")
    if "alle_stembureaus" not in {k[1] for k in c.execute("PRAGMA table_info(bescheiden_verkiezing)")}:
        c.execute("ALTER TABLE bescheiden_verkiezing ADD COLUMN alle_stembureaus INTEGER NOT NULL DEFAULT 1")
    c.commit()


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.environ.get("SBL_DATABASE", "sbl.db"),
        SECRET_KEY=os.environ.get("SBL_SECRET_KEY", ""),
        TIJDZONE=os.environ.get("SBL_TIJDZONE", "Europe/Amsterdam"),
        TWEEFA_VERPLICHT=os.environ.get("SBL_2FA_VERPLICHT", "1") == "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SBL_HTTPS", "0") == "1",
        MAX_CONTENT_LENGTH=50 * 1024 * 1024,
    )
    if config:
        app.config.update(config)
    if os.environ.get("SBL_PROXY", "0") == "1":  # achter een reverse proxy (nginx, Apache, Caddy)
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    if not app.config["SECRET_KEY"]:
        # Vaste sleutel in de database zodat sessies een herstart overleven.
        app.config["SECRET_KEY"] = "tijdelijk"
    with sqlite3.connect(app.config["DATABASE"]) as c:
        migreer(c)
        r = c.execute("SELECT value FROM instelling WHERE key='secret_key'").fetchone()
        if not r:
            c.execute("INSERT INTO instelling VALUES ('secret_key', ?)", (secrets.token_hex(32),))
            r = c.execute("SELECT value FROM instelling WHERE key='secret_key'").fetchone()
        if app.config["SECRET_KEY"] == "tijdelijk":
            app.config["SECRET_KEY"] = r[0]
        if not c.execute("SELECT value FROM instelling WHERE key='sms_sleutel'").fetchone():
            c.execute("INSERT INTO instelling VALUES ('sms_sleutel', ?)", (secrets.token_urlsafe(24),))

    # ---------- database ----------
    def db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"], timeout=15)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys=ON")
            g.db.execute("PRAGMA journal_mode=WAL")  # lezers (schermen die verversen) blokkeren schrijvers niet
            g.db.execute("PRAGMA synchronous=NORMAL")
        return g.db

    @app.teardown_appcontext
    def sluit(_):
        d = g.pop("db", None)
        if d:
            d.commit()
            d.close()

    def instelling(key, default=""):
        r = db().execute("SELECT value FROM instelling WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def zet_instelling(key, value):
        db().execute("INSERT INTO instelling VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))

    def audit(actie):
        db().execute("INSERT INTO audit (tijd, gebruiker, actie) VALUES (?,?,?)",
                     (nu(app), session.get("naam"), actie))

    # ---------- inloggen, csrf, rollen ----------
    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token

    def dagwissel_uur():
        try:
            return max(0, min(12, int(instelling("dagwissel_uur", "4"))))
        except ValueError:
            return 4

    def werkdag(waarde):
        """De dag waartoe een tijdstip hoort. Een verkiezingsdag kan na middernacht doorlopen: de dag wisselt pas om
        4 uur 's nachts (instelling 'dagwissel_uur'), zodat 00:30 nog bij de dag ervoor hoort."""
        w = waarde or ""
        if len(w) < 16:
            return ""
        try:
            uur = dagwissel_uur()
            return (datetime.strptime(w[:16], "%Y-%m-%d %H:%M") - timedelta(hours=uur)).strftime("%Y-%m-%d")
        except ValueError:
            return w[:10]

    @app.template_filter("tijdstip")
    def tijdstip(waarde):
        """Alleen de tijd voor berichten van de huidige dag; 'gisteren 21:14' of '30-11 21:14' voor eerdere dagen."""
        w = waarde or ""
        if len(w) < 16:
            return w
        dag, vandaag = werkdag(w), werkdag(nu(app))
        if dag == vandaag:
            return w[11:16]
        try:
            gisteren = (datetime.strptime(vandaag, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        except ValueError:
            gisteren = ""
        label = "gisteren" if dag == gisteren else f"{dag[8:10]}-{dag[5:7]}"
        return f"{label} {w[11:16]}"

    @app.before_request
    def csrf_controle():
        if request.method == "POST" and request.endpoint not in ("api_sms", "api_heartbeat", "api_v1_berichten", "api_v1_berichten_url",
                                                                  "api_gateway_uitgaand", "api_gateway_status"):
            if not secrets.compare_digest(request.form.get("csrf", ""), session.get("csrf", "x")):
                abort(400, "Ongeldig formulier (csrf)")

    @app.before_request
    def laad_gebruiker():
        g.gebruiker = None
        if session.get("uid"):
            g.gebruiker = db().execute("SELECT * FROM gebruiker WHERE id=?", (session["uid"],)).fetchone()
            if not g.gebruiker or session.get("sv") != g.gebruiker["sessie_versie"]:
                session.clear()  # gebruiker weg, of wachtwoord/2FA gewijzigd: sessie is niet meer geldig
                g.gebruiker = None
            elif (g.gebruiker["moet_wijzigen"]
                  and request.endpoint not in ("wachtwoord_verplicht", "wachtwoord_wijzigen", "logout", "static")):
                return redirect(url_for("wachtwoord_verplicht"))
            elif (app.config["TWEEFA_VERPLICHT"] and g.gebruiker["rol"] in ("beheerder", "coordinator")
                  and not g.gebruiker["totp_geheim"]
                  and request.endpoint not in ("account", "tweefa_start", "tweefa_bevestig", "wachtwoord_verplicht", "wachtwoord_wijzigen", "logout", "static")):
                return redirect(url_for("account"))

    def ontvangst_aan():
        return instelling("bescheiden_module", "0") == "1" and instelling("ontvangst_module", "0") == "1"

    def rol_vereist(*rollen):
        def deco(f):
            @wraps(f)
            def inner(*a, **k):
                if not g.gebruiker:
                    return redirect(url_for("login", next=request.path))
                if g.gebruiker["rol"] not in rollen:
                    abort(403)
                return f(*a, **k)
            return inner
        return deco

    @app.context_processor
    def sjabloon_context():
        gb = g.get("gebruiker")
        return {"gebruiker": gb, "nu_tijd": nu(app),
                "storing": bool(gb and gb["rol"] in ("beheerder", "coordinator") and storing_nu(db())),
                "telefoon_tonen": instelling("telefoon_tonen", "1") == "1",
                "bescheiden_module": bool(gb and gb["rol"] in ("beheerder", "coordinator") and instelling("bescheiden_module", "0") == "1"),
                "ontvangst_module": bool(gb and gb["rol"] in ("beheerder", "coordinator", "ontvanger") and ontvangst_aan())}

    # ---------- helpers ----------
    def advies_route(bericht):
        if bericht["stembureau_id"]:
            r = db().execute("SELECT route_id FROM stembureau WHERE id=?", (bericht["stembureau_id"],)).fetchone()
            return r["route_id"] if r else None

    def routes():
        return db().execute("SELECT * FROM route ORDER BY nummer").fetchall()

    @app.get("/favicon.ico")
    def favicon():
        from flask import send_from_directory
        return send_from_directory(os.path.join(HIER, "static"), "favicon.ico", max_age=86400)

    # ---------- publiek ----------
    @app.get("/")
    def start():
        if not g.gebruiker:
            if not db().execute("SELECT 1 FROM gebruiker").fetchone():
                return redirect(url_for("setup"))
            return redirect(url_for("login"))
        if g.gebruiker["rol"] == "chauffeur":
            if g.gebruiker["route_id"]:
                return redirect(url_for("route_pagina", route_id=g.gebruiker["route_id"]))
            return render_template("melding.html", tekst="Aan dit account is nog geen route gekoppeld.")
        if g.gebruiker["rol"] == "ontvanger":
            if ontvangst_aan():
                return redirect(url_for("ontvangst_overzicht"))
            return render_template("melding.html", tekst="De controle op de centrale locatie staat niet aan.")
        return redirect(url_for("portaal"))

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if db().execute("SELECT 1 FROM gebruiker").fetchone():
            abort(404)
        sleutel = os.environ.get("SBL_SETUP_SLEUTEL", "")
        if request.method == "POST":
            naam, ww = request.form["naam"].strip(), request.form["wachtwoord"]
            if sleutel and not secrets.compare_digest(request.form.get("setup_sleutel", ""), sleutel):
                flash("De installatiesleutel klopt niet.")
            elif not naam or len(ww) < 10:
                flash("Kies een naam en een wachtwoord van minimaal 10 tekens.")
            else:
                mail = request.form.get("email", "").strip().lower()
                if not geldig_email(mail):
                    flash("Dit is geen geldig e-mailadres.")
                    return render_template("setup.html", sleutel_nodig=bool(sleutel))
                # Eén atomaire opdracht: alleen als er nog geen enkele gebruiker is.
                cur = db().execute(
                    "INSERT INTO gebruiker (naam, hash, rol, email) "
                    "SELECT ?,?,'beheerder',? WHERE NOT EXISTS (SELECT 1 FROM gebruiker)",
                    (naam, generate_password_hash(ww), mail))
                if cur.rowcount != 1:
                    abort(404)
                flash("Beheerder aangemaakt. Log nu in.")
                return redirect(url_for("login"))
        return render_template("setup.html", sleutel_nodig=bool(sleutel))

    def voltooi_login(u, nxt=""):
        session["uid"], session["naam"], session["sv"] = u["id"], u["naam"], u["sessie_versie"]
        audit("inloggen")
        return redirect(nxt or url_for("start"))

    def herstel_hash(code):
        norm = "".join(ch for ch in code.upper() if ch.isalnum())
        import hashlib
        import hmac as _hmac
        return _hmac.new(app.config["SECRET_KEY"].encode(), norm.encode(), hashlib.sha256).hexdigest()

    def nieuwe_herstelcodes(uid):
        codes = ["-".join(("".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(10)))[i:i + 5]
                          for i in (0, 5)) for _ in range(8)]
        db().execute("UPDATE gebruiker SET herstel=? WHERE id=?",
                     (json.dumps([herstel_hash(c) for c in codes]), uid))
        return codes

    @app.route("/login/2fa", methods=["GET", "POST"])
    def login_2fa():
        u = db().execute("SELECT * FROM gebruiker WHERE id=?", (session.get("pre_uid"),)).fetchone()
        if not u or time.time() - session.get("pre_tijd", 0) > 300:
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            nu_ts = time.time()
            sl = "n:" + u["naam"].lower()
            if db().execute("SELECT COUNT(*) c FROM login_poging WHERE sleutel=?", (sl,)).fetchone()["c"] >= 10:
                return render_template("login_2fa.html"), 429
            invoer = request.form.get("code", "")
            teller = totp.controleer(u["totp_geheim"], invoer, u["totp_laatst"])
            hersteld = False
            if not teller:
                lijst = json.loads(u["herstel"] or "[]")
                h = herstel_hash(invoer)
                if h in lijst:
                    lijst.remove(h)
                    db().execute("UPDATE gebruiker SET herstel=? WHERE id=?", (json.dumps(lijst), u["id"]))
                    hersteld = True
                    audit(f"herstelcode gebruikt door {u['naam']}")
            if teller or hersteld:
                if teller:
                    db().execute("UPDATE gebruiker SET totp_laatst=? WHERE id=?", (teller, u["id"]))
                nxt = session.get("pre_next", "")
                session.clear()
                return voltooi_login(u, nxt)
            db().execute("INSERT INTO login_poging (tijd, sleutel) VALUES (?,?)", (nu_ts, sl))
            flash("Onjuiste code.")
        return render_template("login_2fa.html")

    @app.get("/account")
    def account():
        if not g.gebruiker:
            return redirect(url_for("login"))
        geheim = session.get("nieuw_totp")
        n_herstel = len(json.loads(g.gebruiker["herstel"] or "[]"))
        return render_template("account.html", geheim=geheim, n_herstel=n_herstel,
                               uri=totp.uri(geheim, g.gebruiker["naam"]) if geheim else None,
                               qr=totp.qr_svg(totp.uri(geheim, g.gebruiker["naam"])) if geheim else None,
                               verplicht=app.config["TWEEFA_VERPLICHT"] and g.gebruiker["rol"] in ("beheerder", "coordinator"),
                               sms_eigen=g.gebruiker["rol"] == "chauffeur" and sms_uit_aan("chauffeur"))

    @app.post("/account/2fa/start")
    def tweefa_start():
        if not g.gebruiker:
            abort(403)
        session["nieuw_totp"] = totp.nieuw_geheim()
        return redirect(url_for("account"))

    @app.post("/account/2fa/bevestig")
    def tweefa_bevestig():
        if not g.gebruiker or not session.get("nieuw_totp"):
            abort(403)
        teller = totp.controleer(session["nieuw_totp"], request.form.get("code"))
        if not teller:
            flash("Code onjuist. Probeer het opnieuw.")
            return redirect(url_for("account"))
        db().execute("UPDATE gebruiker SET totp_geheim=?, totp_laatst=? WHERE id=?",
                     (session.pop("nieuw_totp"), teller, g.gebruiker["id"]))
        audit("2fa ingeschakeld")
        return render_template("herstelcodes.html", codes=nieuwe_herstelcodes(g.gebruiker["id"]))

    @app.post("/account/2fa/herstelcodes")
    def tweefa_nieuwe_codes():
        if not g.gebruiker or not g.gebruiker["totp_geheim"]:
            abort(403)
        teller = totp.controleer(g.gebruiker["totp_geheim"], request.form.get("code"), g.gebruiker["totp_laatst"])
        if not teller:
            flash("Code onjuist; er zijn geen nieuwe herstelcodes gemaakt.")
            return redirect(url_for("account"))
        db().execute("UPDATE gebruiker SET totp_laatst=? WHERE id=?", (teller, g.gebruiker["id"]))
        audit("nieuwe herstelcodes")
        return render_template("herstelcodes.html", codes=nieuwe_herstelcodes(g.gebruiker["id"]))

    @app.post("/account/wachtwoord")
    def wachtwoord_wijzigen():
        if not g.gebruiker:
            abort(403)
        f = request.form
        if not check_password_hash(g.gebruiker["hash"], f.get("huidig", "")):
            flash("Huidig wachtwoord klopt niet.")
        elif len(f.get("nieuw", "")) < 10 or f.get("nieuw") != f.get("nieuw2"):
            flash("Nieuw wachtwoord: minimaal 10 tekens en beide velden gelijk.")
        elif f["nieuw"] == f.get("huidig"):
            flash("Kies een ander wachtwoord dan het huidige.")
        else:
            db().execute("UPDATE gebruiker SET hash=?, moet_wijzigen=0, sessie_versie=sessie_versie+1 WHERE id=?",
                         (generate_password_hash(f["nieuw"]), g.gebruiker["id"]))
            session["sv"] = db().execute("SELECT sessie_versie FROM gebruiker WHERE id=?", (g.gebruiker["id"],)).fetchone()[0]
            audit("wachtwoord gewijzigd")
            flash("Wachtwoord gewijzigd.")
            return redirect(url_for("start"))
        return redirect(url_for("wachtwoord_verplicht" if g.gebruiker["moet_wijzigen"] else "account"))

    @app.get("/account/nieuw-wachtwoord")
    def wachtwoord_verplicht():
        if not g.gebruiker:
            return redirect(url_for("login"))
        return render_template("wachtwoord_verplicht.html")

    @app.post("/account/uitloggen-elders")
    def uitloggen_elders():
        if not g.gebruiker:
            abort(403)
        db().execute("UPDATE gebruiker SET sessie_versie=sessie_versie+1 WHERE id=?", (g.gebruiker["id"],))
        session["sv"] = db().execute("SELECT sessie_versie FROM gebruiker WHERE id=?", (g.gebruiker["id"],)).fetchone()[0]
        audit("uitgelogd op andere apparaten")
        flash("Je bent op alle andere apparaten uitgelogd.")
        return redirect(url_for("account"))

    @app.post("/beheer/gebruikers/<int:uid>/wachtwoord")
    @rol_vereist("beheerder")
    def gebruiker_wachtwoord(uid):
        nieuw = request.form.get("nieuw", "")
        if len(nieuw) < 10:
            flash("Wachtwoord moet minimaal 10 tekens zijn.")
        else:
            db().execute("UPDATE gebruiker SET hash=?, moet_wijzigen=1, sessie_versie=sessie_versie+1 WHERE id=?", (generate_password_hash(nieuw), uid))
            audit(f"wachtwoord gereset voor gebruiker-id {uid}")
            flash("Wachtwoord ingesteld.")
        return redirect(url_for("beheer_gebruikers"))

    @app.post("/beheer/gebruikers/<int:uid>/rol")
    @rol_vereist("beheerder")
    def gebruiker_rol(uid):
        rol = request.form.get("rol")
        u = db().execute("SELECT * FROM gebruiker WHERE id=?", (uid,)).fetchone()
        if not u or rol not in ROLLEN:
            abort(404)
        if uid == g.gebruiker["id"]:
            flash("Je kunt je eigen rol niet wijzigen; laat dat door een andere beheerder doen.")
            return redirect(url_for("beheer_gebruikers"))
        route_id = request.form.get("route_id", type=int) if rol == "chauffeur" else None
        if rol == "chauffeur" and not db().execute("SELECT 1 FROM route WHERE id=?", (route_id,)).fetchone():
            flash("Kies een route voor een chauffeur.")
            return redirect(url_for("beheer_gebruikers"))
        if rol == u["rol"] and route_id == u["route_id"]:
            return redirect(url_for("beheer_gebruikers"))
        if u["rol"] == "beheerder" and rol != "beheerder" and db().execute("SELECT COUNT(*) n FROM gebruiker WHERE rol='beheerder'").fetchone()["n"] < 2:
            flash("Dit is de enige beheerder; maak eerst een andere beheerder aan.")
            return redirect(url_for("beheer_gebruikers"))
        db().execute("UPDATE gebruiker SET rol=?, route_id=?, sessie_versie=sessie_versie+1 WHERE id=?", (rol, route_id, uid))
        audit(f"gebruiker {u['naam']}: rol gewijzigd van {u['rol']} naar {rol}")
        flash(f"Rol van {u['naam']} is nu {rol}. De gebruiker moet opnieuw inloggen.")
        return redirect(url_for("beheer_gebruikers"))

    @app.post("/beheer/gebruikers/<int:uid>/reset2fa")
    @rol_vereist("beheerder")
    def gebruiker_reset2fa(uid):
        db().execute("UPDATE gebruiker SET totp_geheim=NULL, totp_laatst=0, herstel='[]', sessie_versie=sessie_versie+1 WHERE id=?", (uid,))
        audit(f"2fa gereset voor gebruiker-id {uid}")
        flash("2FA gereset; de gebruiker stelt het bij de volgende keer opnieuw in.")
        return redirect(url_for("beheer_gebruikers"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            naam = request.form["naam"].strip().lower()
            nu_ts = time.time()
            db().execute("DELETE FROM login_poging WHERE tijd<?", (nu_ts - 900,))
            mislukt = db().execute("SELECT COUNT(*) c FROM login_poging WHERE sleutel IN (?,?)",
                                   ("n:" + naam, "ip:" + (request.remote_addr or ""))).fetchone()["c"]
            if mislukt >= 10:
                flash("Te veel mislukte pogingen. Probeer het over 15 minuten opnieuw.")
                return render_template("login.html"), 429
            u = db().execute("SELECT * FROM gebruiker WHERE naam=?", (request.form["naam"].strip(),)).fetchone()
            if not (u and check_password_hash(u["hash"], request.form["wachtwoord"])):
                for k in ("n:" + naam, "ip:" + (request.remote_addr or "")):
                    db().execute("INSERT INTO login_poging (tijd, sleutel) VALUES (?,?)", (nu_ts, k))
            if u and check_password_hash(u["hash"], request.form["wachtwoord"]):
                nxt = request.args.get("next", "")
                nxt = nxt if nxt.startswith("/") and not nxt.startswith("//") else ""
                session.clear()
                if u["totp_geheim"]:
                    session["pre_uid"], session["pre_tijd"], session["pre_next"] = u["id"], time.time(), nxt
                    return redirect(url_for("login_2fa"))
                return voltooi_login(u, nxt)
            flash("Onjuiste naam of wachtwoord.")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---------- api ----------
    def sms_tekst():
        d = request.get_json(silent=True) or {}
        for k in ("message", "text", "body", "tekst", "content"):
            v = d.get(k) or request.values.get(k)
            if v:
                return str(v).strip()
        return ""

    def api_sleutel_controle(verwacht=None, gegeven=None):
        """Controleert een API-sleutel; blokkeert een IP-adres na te veel foute pogingen (raadaanvallen).
        Een lege verwachte sleutel betekent: koppeling uit, alles wordt geweigerd."""
        if verwacht is None:
            verwacht = instelling("sms_sleutel")
        if gegeven is None:
            gegeven = request.headers.get("X-SBL-Sleutel") or request.args.get("sleutel", "")
        k = "api-ip:" + (request.remote_addr or "")
        nu_ts = time.time()
        db().execute("DELETE FROM login_poging WHERE tijd<?", (nu_ts - 900,))
        if db().execute("SELECT COUNT(*) c FROM login_poging WHERE sleutel=?", (k,)).fetchone()["c"] >= 30:
            abort(429)
        if not verwacht or not secrets.compare_digest(gegeven.encode(), verwacht.encode()):
            db().execute("INSERT INTO login_poging (tijd, sleutel) VALUES (?,?)", (nu_ts, k))
            abort(403)

    def bericht_opslaan(tekst, nummer=None):
        """Slaat een binnengekomen bericht op; zoekt het stembureau op nummer (anders het eerste getal in de tekst)."""
        if nummer is None:
            m = re.search(r"[0-9]{1,9}", tekst)
            nummer = int(m.group()) if m else None
        sb = db().execute("SELECT * FROM stembureau WHERE nummer=?", (nummer,)).fetchone() if nummer is not None else None
        cur = db().execute("INSERT INTO bericht (stembureau_id, tekst, ontvangen) VALUES (?,?,?)",
                           (sb["id"] if sb else None, tekst[:500], nu(app)))
        return cur.lastrowid, sb

    @app.post("/api/sms")
    def api_sms():
        api_sleutel_controle()
        bid, sb = bericht_opslaan(sms_tekst())
        return jsonify(ok=True, id=bid, herkend=bool(sb)), 201

    @app.post("/api/v1/berichten")
    def api_v1_berichten():
        """Koppeling voor een softwareleverancier: eigen sleutel, los van de sms-gateway.
        Sleutel in `Authorization: Bearer <sleutel>` of `X-API-Key`. JSON: {"stembureau": 12, "tekst": "..."}."""
        auth = request.headers.get("Authorization", "")
        gegeven = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("X-API-Key", "")
        api_sleutel_controle(instelling("api_sleutel"), gegeven)
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            return jsonify(ok=False, fout="Stuur JSON, bijvoorbeeld {\"stembureau\": 12}"), 400
        tekst = str(d.get("tekst") or d.get("message") or "").strip()
        nummer = d.get("stembureau")
        if nummer is not None:
            if isinstance(nummer, bool) or not re.fullmatch(r"[0-9]{1,9}", str(nummer).strip()):
                return jsonify(ok=False, fout="'stembureau' moet een nummer zijn"), 400
            nummer = int(str(nummer).strip())
            tekst = tekst or str(nummer)
        elif not tekst:
            return jsonify(ok=False, fout="Geef 'stembureau' of 'tekst' mee"), 400
        bid, sb = bericht_opslaan(tekst, nummer)
        return jsonify(ok=True, id=bid, herkend=bool(sb),
                       stembureau={"nummer": sb["nummer"], "naam": sb["naam"]} if sb else None), 201

    @app.post("/api/v1/berichten/url")
    def api_v1_berichten_url():
        """Aanlevering met parameters in de URL voor leveranciers die geen header of JSON kunnen sturen:
        POST /api/v1/berichten/url?sender=<afzender>&receiver=<API-sleutel>&content=<stembureaunummer>
        Gebruikt dezelfde API-sleutel als /api/v1/berichten (los van de sleutel van de eigen sms-gateway)."""
        api_sleutel_controle(instelling("api_sleutel"), request.args.get("receiver", ""))
        verwacht = re.sub(r"[^a-z0-9]", "", instelling("api_afzender").lower())
        if verwacht and re.sub(r"[^a-z0-9]", "", request.args.get("sender", "").lower()) != verwacht:
            return jsonify(ok=False, fout="Onbekende afzender"), 403
        tekst = request.args.get("content", "").strip()[:500]
        if not tekst:
            return jsonify(ok=False, fout="Geef 'content' mee (het stembureaunummer)"), 400
        bid, sb = bericht_opslaan(tekst)
        return jsonify(ok=True, id=bid, herkend=bool(sb)), 201

    @app.route("/api/heartbeat", methods=["GET", "POST"])
    def api_heartbeat():
        api_sleutel_controle()
        zet_instelling("laatste_ping", nu(app))
        return jsonify(ok=True)

    def storing_nu(conn):
        def inst(k, d=""):
            r = conn.execute("SELECT value FROM instelling WHERE key=?", (k,)).fetchone()
            return r[0] if r else d
        p = inst("laatste_ping")
        if not p:
            return False
        tz = ZoneInfo(app.config["TIJDZONE"])
        verschil = datetime.now(tz) - datetime.strptime(p, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
        return verschil.total_seconds() > int(inst("storing_seconden", "600"))

    def gateway_storing():
        return storing_nu(db())

    def gateway_status():
        """Toestand van de sms-gateway voor het beheerscherm."""
        p = instelling("laatste_ping")
        laatste_sms = db().execute("SELECT MAX(ontvangen) m FROM bericht").fetchone()["m"]
        def geleden(t):
            if not t:
                return None
            tz = ZoneInfo(app.config["TIJDZONE"])
            return int((datetime.now(tz) - datetime.strptime(t, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)).total_seconds())
        if not p:
            toestand = "nooit"
        else:
            toestand = "storing" if storing_nu(db()) else "ok"
        return {"toestand": toestand, "ping": p, "ping_s": geleden(p), "sms": laatste_sms, "sms_s": geleden(laatste_sms)}

    def melding_url_veilig(url):
        """Staat alleen http(s)-adressen toe die niet naar het interne netwerk wijzen.
        SBL_MELDING_INTERN=1 zet deze controle uit (bijv. voor een eigen ntfy-server in het lokale netwerk)."""
        if os.environ.get("SBL_MELDING_INTERN", "0") == "1":
            return url.startswith(("https://", "http://"))
        try:
            d = urlsplit(url)
            if d.scheme not in ("http", "https") or not d.hostname or d.username or d.password:
                return False
            for info in socket.getaddrinfo(d.hostname, d.port or (443 if d.scheme == "https" else 80),
                                           type=socket.SOCK_STREAM):
                ip = ipaddress.ip_address(info[4][0])
                if not ip.is_global:
                    return False
            return True
        except (ValueError, OSError):
            return False

    class _GeenRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    def stuur_melding(url, titel, tekst):
        try:
            if not melding_url_veilig(url):
                app.logger.warning("Melding niet verstuurd: adres is niet toegestaan")
                return
            req = urllib.request.Request(url, data=tekst.encode(), method="POST",
                                         headers={"Title": titel.encode("latin-1", "ignore").decode(), "Priority": "high"})
            urllib.request.build_opener(_GeenRedirect).open(req, timeout=10).read()
        except Exception as e:  # melding mag de app nooit laten crashen
            app.logger.warning("Melding versturen mislukt: %s", e)

    def bewaak_gateway():
        """Controleert de heartbeat; meldt storing en herstel precies één keer (ook bij meerdere workers)."""
        with sqlite3.connect(app.config["DATABASE"], timeout=10) as c:
            def inst(k, d=""):
                r = c.execute("SELECT value FROM instelling WHERE key=?", (k,)).fetchone()
                return r[0] if r else d
            url = inst("notificatie_url")
            c.execute("INSERT OR IGNORE INTO instelling VALUES ('storing_gemeld','0')")
            storing = storing_nu(c)
            if storing and c.execute("UPDATE instelling SET value='1' WHERE key='storing_gemeld' AND value='0'").rowcount:
                c.execute("INSERT INTO audit (tijd, gebruiker, actie) VALUES (?,?,?)", (nu(app), None, "gateway-storing"))
                c.commit()
                if url:
                    stuur_melding(url, "SBL Portaal: storing", "De sms-gateway heeft zich niet gemeld. Controleer de gateway-telefoon.")
            elif not storing and c.execute("UPDATE instelling SET value='0' WHERE key='storing_gemeld' AND value='1'").rowcount:
                c.execute("INSERT INTO audit (tijd, gebruiker, actie) VALUES (?,?,?)", (nu(app), None, "gateway hersteld"))
                c.commit()
                if url:
                    stuur_melding(url, "SBL Portaal: hersteld", "De sms-gateway meldt zich weer.")

    app.bewaak_gateway = bewaak_gateway

    def start_bewaking():
        def lus():
            while True:
                time.sleep(30)
                try:
                    bewaak_gateway()
                except Exception as e:
                    app.logger.warning("Bewaking fout: %s", e)
                try:
                    app.auto_backup()
                except Exception as e:
                    app.logger.warning("Back-up fout: %s", e)
        threading.Thread(target=lus, daemon=True).start()

    if not app.config.get("TESTING") and os.environ.get("SBL_BEWAKING", "1") == "1":
        start_bewaking()

    # ---------- portaal (beheerder + coordinator) ----------
    @app.get("/portaal")
    @rol_vereist("beheerder", "coordinator")
    def portaal():
        rows = db().execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam, s.adres, s.telefoon,
                                      s.route_id AS advies, r.nummer AS route_nummer
                               FROM bericht b LEFT JOIN stembureau s ON s.id=b.stembureau_id
                               LEFT JOIN route r ON r.id=b.route_id
                               WHERE b.status!='klaar' ORDER BY b.ontvangen""").fetchall()
        nieuw = [r for r in rows if r["status"] == "nieuw"]
        onderweg = [r for r in rows if r["status"] == "onderweg"]
        drempel_acc = max(1, int(instelling("accepteer_drempel", "5")))
        toegewezen = []
        for r in rows:
            if r["status"] == "toegewezen":
                m = minuten_sinds(r["onderweg_op"])
                toegewezen.append(dict(r, min=m, niveau="rood" if m >= 2 * drempel_acc else "oranje" if m >= drempel_acc else ""))
        klaar = db().execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam, r.nummer AS route_nummer
                                FROM bericht b LEFT JOIN stembureau s ON s.id=b.stembureau_id
                                LEFT JOIN route r ON r.id=b.route_id
                                WHERE b.status='klaar' ORDER BY b.klaar_op DESC LIMIT 20""").fetchall()
        adviesnrs = {r["id"]: r["nummer"] for r in routes()}
        besch = {k: samenvat(v) for k, v in bescheiden_per_bericht().items()} if instelling("bescheiden_module", "0") == "1" else {}
        return render_template("portaal.html", voortgang=voortgang(), besch=besch, nieuw=nieuw, onderweg=onderweg, toegewezen=toegewezen, klaar=klaar,
                               nieuwste=db().execute("SELECT COALESCE(MAX(id),0) m FROM bericht").fetchone()["m"],
                               geluid=instelling("geluid_nieuw", "1") == "1",
                               routes=routes(), adviesnrs=adviesnrs)

    @app.post("/bericht/nieuw")
    @rol_vereist("beheerder", "coordinator")
    def bericht_handmatig():
        """Een opdracht handmatig toevoegen met een stembureaunummer (bijvoorbeeld na een telefoontje)."""
        ruw = request.form.get("nummer", "").strip()
        if not re.fullmatch(r"[0-9]{1,9}", ruw):
            flash("Vul een stembureaunummer in (alleen cijfers).")
            return redirect(url_for("portaal"))
        bid, sb = bericht_opslaan(f"{int(ruw)} (handmatig toegevoegd)", int(ruw))
        audit(f"bericht {bid} handmatig toegevoegd voor nummer {int(ruw)}")
        flash(f"Stembureau {sb['nummer']} – {sb['naam']} toegevoegd." if sb
              else f"Nummer {int(ruw)} komt niet voor in de stembureaus; het staat als onbekend bericht in de lijst.")
        return redirect(url_for("portaal"))

    @app.get("/portaal/status.json")
    @rol_vereist("beheerder", "coordinator")
    def portaal_status():
        rijen = db().execute("SELECT id, status, route_id FROM bericht WHERE status!='klaar' ORDER BY id").fetchall()
        klaar = db().execute("SELECT COUNT(*) c, COALESCE(MAX(id),0) m FROM bericht WHERE status='klaar'").fetchone()
        handtekening = hashlib.sha1(
            (";".join(f"{r['id']}:{r['status']}:{r['route_id']}" for r in rijen) + f"|{klaar['c']}:{klaar['m']}").encode()).hexdigest()
        nieuw_max = db().execute("SELECT COALESCE(MAX(id),0) m FROM bericht").fetchone()["m"]
        resp = jsonify(handtekening=handtekening, nieuwste=nieuw_max, geluid=instelling("geluid_nieuw", "1") == "1",
                       storing=gateway_storing())
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- optionele module: sms versturen (via een eigen gateway die de wachtrij ophaalt) ----------
    SMS_VOORZITTER = "Stembureau {nummer}: de chauffeur heeft de opdracht geaccepteerd en komt de stembescheiden ophalen."
    SMS_CHAUFFEUR = "Nieuwe opdracht. Open het portaal."

    def sms_uit_aan(soort=None):
        if instelling("sms_uit_module", "0") != "1" or not instelling("gateway_sleutel"):
            return False
        return soort is None or instelling("sms_" + soort, "0") == "1"

    def sms_nummer(nr):
        nr = re.sub(r"[\s\-().]", "", nr or "")
        if nr.startswith("00"):
            nr = "+" + nr[2:]
        elif nr.startswith("06") and len(nr) == 10:
            nr = "+31" + nr[1:]
        return nr if re.fullmatch(r"\+?\d{6,15}", nr) else ""

    def sms_klaarzetten(nummer, tekst, soort):
        """Zet een sms in de wachtrij; de gateway haalt hem op. Nummer en tekst worden na verzending gewist."""
        nummer = sms_nummer(nummer)
        if not nummer or not tekst.strip():
            return False
        db().execute("DELETE FROM sms_uit WHERE aangemaakt<?", (time.time() - 86400,))
        if db().execute("SELECT COUNT(*) c FROM sms_uit WHERE status IN ('wacht','onderweg')").fetchone()["c"] >= 200:
            return False  # begrenzing tegen een berichtenstroom
        db().execute("INSERT INTO sms_uit (aan, tekst, soort, aangemaakt) VALUES (?,?,?,?)", (nummer, tekst[:300], soort, time.time()))
        return True

    def sms_na_toewijzing(route_id):
        """Chauffeurs van de route (met opgegeven nummer) krijgen een sms bij een nieuwe opdracht."""
        if not sms_uit_aan("chauffeur"):
            return
        tekst = instelling("sms_tekst_chauffeur", "") or SMS_CHAUFFEUR
        for u in db().execute("SELECT id, telefoon FROM gebruiker WHERE rol='chauffeur' AND route_id=? AND telefoon!=''", (route_id,)):
            if db().execute("SELECT 1 FROM sms_uit WHERE soort=? AND aangemaakt>?", (f"chauffeur:{u['id']}", time.time() - 120)).fetchone():
                continue  # korte tijd na een eerdere sms niet nog eens
            if sms_klaarzetten(u["telefoon"], tekst, f"chauffeur:{u['id']}"):
                audit("sms klaargezet voor een chauffeur (nieuwe opdracht)")

    def sms_na_acceptatie(bid):
        if not sms_uit_aan("voorzitter"):
            return
        r = db().execute("SELECT s.nummer, s.naam, s.telefoon FROM bericht b JOIN stembureau s ON s.id=b.stembureau_id WHERE b.id=?", (bid,)).fetchone()
        if r and r["telefoon"]:
            tekst = vul_in(instelling("sms_tekst_voorzitter", "") or SMS_VOORZITTER, {"nummer": r["nummer"], "naam": r["naam"]})
            if sms_klaarzetten(r["telefoon"], tekst, "voorzitter"):
                audit(f"sms klaargezet voor de voorzitter van stembureau {r['nummer']} (opdracht geaccepteerd)")

    def gateway_sleutel_gegeven():
        h = request.headers.get("Authorization", "")
        return h[7:].strip() if h.lower().startswith("bearer ") else (request.headers.get("X-SBL-Sleutel") or "")

    @app.get("/api/v1/gateway/uitgaand")
    def api_gateway_uitgaand():
        api_sleutel_controle(instelling("gateway_sleutel"), gateway_sleutel_gegeven())
        zet_instelling("gateway_laatst", time.time())
        if not sms_uit_aan():
            return jsonify({"berichten": []})
        nu_ts = time.time()
        rijen = db().execute("SELECT id, aan, tekst FROM sms_uit WHERE status='wacht' OR (status='onderweg' AND lease<?) "
                             "ORDER BY id LIMIT 10", (nu_ts,)).fetchall()
        for r in rijen:
            db().execute("UPDATE sms_uit SET status='onderweg', lease=? WHERE id=?", (nu_ts + 180, r["id"]))
        return jsonify({"berichten": [dict(r) for r in rijen]})

    @app.post("/api/v1/gateway/uitgaand/<int:sid>")
    def api_gateway_status(sid):
        api_sleutel_controle(instelling("gateway_sleutel"), gateway_sleutel_gegeven())
        st = (request.get_json(silent=True) or {}).get("status")
        if st not in ("verstuurd", "mislukt"):
            abort(400)
        r = db().execute("SELECT soort FROM sms_uit WHERE id=?", (sid,)).fetchone()
        if r and r["soort"] == "test":
            zet_instelling("sms_test_resultaat", f"{'verstuurd' if st == 'verstuurd' else 'mislukt'} om {nu(app)[11:16]}")
        if st == "verstuurd":
            db().execute("DELETE FROM sms_uit WHERE id=?", (sid,))
        else:  # nummer en tekst direct wissen; alleen de mislukte status (en de reden) blijft kort staan
            fout = re.sub(r"\s+", " ", str((request.get_json(silent=True) or {}).get("fout") or ""))[:200]
            db().execute("UPDATE sms_uit SET status='mislukt', aan='', tekst='', fout=? WHERE id=?", (fout, sid))
        return jsonify({"ok": True})

    def sms_wachtrij():
        """De sms-wachtrij voor het beheerscherm, nieuwste eerst. Nummers half afgeschermd."""
        tz = ZoneInfo(app.config["TIJDZONE"])
        namen = {f"chauffeur:{u['id']}": u["naam"] for u in db().execute("SELECT id, naam FROM gebruiker WHERE rol='chauffeur'")}
        nu_ts = time.time()
        rijen = []
        for r in db().execute("SELECT * FROM sms_uit ORDER BY id DESC LIMIT 200").fetchall():
            soort = r["soort"] or ""
            ontvanger = ("Chauffeur " + namen[soort]) if soort in namen else (
                "Chauffeur (verwijderd)" if soort.startswith("chauffeur:") else
                {"voorzitter": "Voorzitter", "test": "Testsms"}.get(soort, soort or "–"))
            aan = r["aan"] or ""
            status = r["status"]
            if status == "onderweg" and r["lease"] < nu_ts:
                status = "wacht"  # lease verlopen: wordt opnieuw uitgegeven
            try:
                tijd = datetime.fromtimestamp(r["aangemaakt"], tz).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OverflowError, OSError):
                tijd = ""
            rijen.append({"id": r["id"], "ontvanger": ontvanger, "tekst": r["tekst"], "status": status, "fout": r["fout"],
                          "nummer": (aan[:4] + " •••• " + aan[-4:]) if len(aan) > 8 else aan,
                          "tijd": tijd})
        return rijen

    @app.post("/beheer/sms-uit")
    @rol_vereist("beheerder")
    def beheer_sms_uit():
        f = request.form
        actie = f.get("actie", "opslaan")
        if actie == "sleutel":
            zet_instelling("gateway_sleutel", secrets.token_urlsafe(24))
            audit("sleutel voor sms-gateway vernieuwd")
        elif actie == "verwijder":
            sid = f.get("id", type=int)
            if sid and db().execute("DELETE FROM sms_uit WHERE id=?", (sid,)).rowcount:
                audit(f"sms #{sid} uit de wachtrij verwijderd")
                flash(f"Sms #{sid} is uit de wachtrij verwijderd.")
        elif actie == "legen":
            n = db().execute("DELETE FROM sms_uit").rowcount
            audit(f"sms-wachtrij geleegd ({n} berichten)")
            flash(f"Wachtrij geleegd ({n} berichten).")
        elif actie == "test":
            nr = sms_nummer(f.get("nummer", "").strip())
            if not sms_uit_aan():
                flash("Zet eerst sms versturen aan en sla op.")
            elif not nr:
                flash("Vul een geldig telefoonnummer in.")
            elif db().execute("SELECT 1 FROM sms_uit WHERE soort='test' AND aangemaakt>?", (time.time() - 20,)).fetchone():
                flash("Wacht even met een volgende testsms.")
            else:
                sms_klaarzetten(nr, "Testbericht van het portaal. Sms versturen werkt.", "test")
                zet_instelling("sms_test_resultaat", "klaargezet, wacht op de gateway")
                audit("testsms klaargezet")
                flash("Testsms klaargezet. De gateway verstuurt hem binnen enkele seconden; het resultaat zie je hieronder.")
        elif actie == "opslaan":
            zet_instelling("sms_uit_module", "1" if f.get("module") else "0")
            zet_instelling("sms_voorzitter", "1" if f.get("voorzitter") else "0")
            zet_instelling("sms_chauffeur", "1" if f.get("chauffeur") else "0")
            zet_instelling("sms_tekst_voorzitter", f.get("tekst_voorzitter", "").strip()[:300])
            zet_instelling("sms_tekst_chauffeur", f.get("tekst_chauffeur", "").strip()[:300])
            if f.get("module") and not instelling("gateway_sleutel"):
                zet_instelling("gateway_sleutel", secrets.token_urlsafe(24))
            if not f.get("module"):
                db().execute("DELETE FROM sms_uit")
            audit(f"sms versturen: module {'aan' if f.get('module') else 'uit'}, voorzitter {'ja' if f.get('voorzitter') else 'nee'}, "
                  f"chauffeur {'ja' if f.get('chauffeur') else 'nee'}")
            flash("Instellingen voor sms versturen opgeslagen.")
        return redirect(url_for("beheer_koppelingen"))

    @app.post("/beheer/chauffeurs/telefoon")
    @rol_vereist("beheerder")
    def beheer_chauffeur_telefoon():
        for u in db().execute("SELECT id FROM gebruiker WHERE rol='chauffeur'").fetchall():
            if f"tel_{u['id']}" in request.form:
                ruw = request.form.get(f"tel_{u['id']}", "").strip()
                nr = sms_nummer(ruw) if ruw else ""
                if ruw and not nr:
                    flash(f"'{ruw[:30]}' is geen geldig telefoonnummer en is niet opgeslagen.")
                    continue
                db().execute("UPDATE gebruiker SET telefoon=? WHERE id=?", (nr, u["id"]))
        audit("telefoonnummers voor sms bij chauffeurs bijgewerkt")
        flash("Telefoonnummers opgeslagen.")
        return redirect(url_for("beheer_chauffeurs"))

    @app.post("/bericht/<int:bid>/route")
    @rol_vereist("beheerder", "coordinator")
    def bericht_route(bid):
        route_id = request.form.get("route_id", type=int)
        if not db().execute("SELECT 1 FROM route WHERE id=?", (route_id,)).fetchone():
            abort(400, "Onbekende route")
        oud = db().execute("SELECT b.status, b.route_id, s.nummer, s.naam FROM bericht b "
                           "LEFT JOIN stembureau s ON s.id=b.stembureau_id WHERE b.id=?", (bid,)).fetchone()
        if instelling("accepteren_verplicht", "0") == "1":
            # nieuw of nog niet geaccepteerd: (opnieuw) toewijzen; de chauffeur moet nog accepteren
            n = db().execute("UPDATE bericht SET status='toegewezen', route_id=?, onderweg_op=?, geaccepteerd_op=NULL "
                             "WHERE id=? AND status IN ('nieuw','toegewezen')", (route_id, nu(app), bid)).rowcount
        else:
            n = db().execute("UPDATE bericht SET status='onderweg', route_id=?, onderweg_op=? WHERE id=? AND status='nieuw'",
                             (route_id, nu(app), bid)).rowcount
        if not n:
            flash("Dit bericht kan niet (meer) verplaatst worden: de chauffeur heeft het al geaccepteerd of het is klaar.")
        else:
            audit(f"bericht {bid} naar route-id {route_id}")
            sms_na_toewijzing(route_id)
            if instelling("accepteren_verplicht", "0") != "1":
                sms_na_acceptatie(bid)  # geen acceptatie nodig: de opdracht is direct onderweg
            if oud and oud["status"] == "toegewezen" and oud["route_id"] and oud["route_id"] != route_id:
                nieuw_nr = db().execute("SELECT nummer FROM route WHERE id=?", (route_id,)).fetchone()["nummer"]
                db().execute("DELETE FROM route_melding WHERE tijd<?", (time.time() - 86400,))
                db().execute("INSERT INTO route_melding (route_id, tekst, tijd) VALUES (?,?,?)",
                             (oud["route_id"], f"Stembureau {oud['nummer'] or '?'}{' – ' + oud['naam'] if oud['naam'] else ''} "
                                               f"is toegewezen aan route {nieuw_nr} en vervalt hier.", time.time()))
        return redirect(url_for("portaal"))

    @app.post("/bericht/<int:bid>/accepteer")
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def bericht_accepteer(bid):
        b = db().execute("SELECT * FROM bericht WHERE id=?", (bid,)).fetchone()
        if not b:
            abort(404)
        if g.gebruiker["rol"] == "chauffeur" and b["route_id"] != g.gebruiker["route_id"]:
            abort(403)
        n = db().execute("UPDATE bericht SET status='onderweg', geaccepteerd_op=? WHERE id=? AND status='toegewezen'",
                         (nu(app), bid)).rowcount
        if n:
            audit(f"bericht {bid} geaccepteerd")
            sms_na_acceptatie(bid)
        else:
            flash("Deze opdracht is niet meer beschikbaar om te accepteren (verplaatst of al geaccepteerd).")
        terug = request.form.get("terug", "")
        return redirect(terug if terug.startswith("/") and not terug.startswith("//") else url_for("start"))

    # ---------- optionele module: stembescheiden ----------
    CATEGORIEEN = {"transportbox": "Transportbox/stembus", "envelop": "Envelop met proces-verbaal", "overig": "Overig"}
    VOORBEELDEN = [("Transportbox", "transportbox", 1), ("Stembus", "transportbox", 0), ("Envelop met proces-verbaal", "envelop", 1),
                   ("Tas", "overig", 0), ("Krat", "overig", 0)]

    def bescheiden_blokken(bid=None):
        """Actieve verkiezingen met hun actieve soorten (en, bij een bericht, de al ingevulde aantallen).
        Leeg als de module uit staat of er niets is ingesteld."""
        if instelling("bescheiden_module", "0") != "1":
            return []
        blokken = []
        sb = None
        if bid:
            r = db().execute("SELECT stembureau_id FROM bericht WHERE id=?", (bid,)).fetchone()
            sb = r["stembureau_id"] if r else None
        for v in db().execute("SELECT * FROM bescheiden_verkiezing WHERE actief=1 ORDER BY datum, id"):
            if bid and not v["alle_stembureaus"]:
                # alleen verkiezingen die op dit stembureau gelden (of waar voor dit bericht al iets is ingevuld)
                geldt = sb is not None and db().execute(
                    "SELECT 1 FROM bescheiden_verkiezing_stembureau WHERE verkiezing_id=? AND stembureau_id=?", (v["id"], sb)).fetchone()
                al_ingevuld = db().execute(
                    "SELECT 1 FROM bescheiden_aantal WHERE bericht_id=? AND verkiezing_id=? "
                    "UNION SELECT 1 FROM ontvangst_aantal WHERE bericht_id=? AND verkiezing_id=?", (bid, v["id"], bid, v["id"])).fetchone()
                if not geldt and not al_ingevuld:
                    continue
            soorten = [dict(x) for x in db().execute(
                """SELECT s.* FROM bescheiden_soort s JOIN bescheiden_verkiezing_soort k ON k.soort_id=s.id
                   WHERE k.verkiezing_id=? AND s.actief=1 ORDER BY s.volgorde, s.id""", (v["id"],))]
            if not soorten:
                continue
            for x in soorten:
                row = db().execute("SELECT aantal FROM bescheiden_aantal WHERE bericht_id=? AND verkiezing_id=? AND soort_id=?",
                                   (bid, v["id"], x["id"])).fetchone() if bid else None
                x["waarde"] = row["aantal"] if row else x["standaard"]
                x["ingevuld"] = row is not None
            blokken.append({"id": v["id"], "naam": v["naam"], "datum": v["datum"], "soorten": soorten})
        return blokken

    def bescheiden_verplicht():
        return instelling("bescheiden_verplicht", "0") == "1"

    def markeer_klaar(bid):
        db().execute("UPDATE bericht SET status='klaar', klaar_op=? WHERE id=? AND status='onderweg'", (nu(app), bid))
        audit(f"bericht {bid} klaar")

    @app.get("/stembescheiden")
    @rol_vereist("beheerder", "coordinator")
    def stembescheiden_overzicht():
        regels = huidige_regels()
        r = rapport.maak_rapport([dict(x) for x in regels], dagwissel=dagwissel_uur())
        zonder = request.args.get("zonder") == "1"
        klaar = [x for x in regels if x["status"] == "klaar"]
        rijen = [x for x in reversed(klaar) if not (zonder and x["bescheiden"])]
        return render_template("bescheiden_overzicht.html", b=r["bescheiden"], rijen=rijen, zonder=zonder, samenvat=samenvat,
                               aantal_klaar=len(klaar), module=instelling("bescheiden_module", "0") == "1")

    def bevestiging_aan():
        return instelling("bescheiden_bevestiging", "0") == "1" and mail_ingesteld()

    BEVESTIGING_ONDERWERP = "Ontvangstbevestiging stembescheiden stembureau {nummer}"
    BEVESTIGING_TEKST = ("Geachte voorzitter van stembureau {nummer} ({naam}),\n\n"
                         "Op {datum} om {tijd} uur zijn de volgende stembescheiden van uw stembureau in ontvangst genomen:\n\n{aantallen}\n\n"
                         "Klopt dit? Dan hoeft u niets te doen; deze e-mail is uw bevestiging.\n"
                         "Klopt dit niet? Neem dan direct contact op met de coordinator.\n\n"
                         "Met vriendelijke groet,\n{gemeente}")
    BEVESTIGING_VOET = ("\n\n--\nDit is een automatisch bericht. Uw e-mailadres is alleen gebruikt om deze bevestiging te versturen "
                        "en is niet opgeslagen.\n")
    BEVESTIGING_VELDEN = ("nummer", "naam", "datum", "tijd", "aantallen", "gemeente")

    def vul_in(sjabloon, waarden):
        """Vervangt alleen de bekende {velden}; al het andere (ook losse accolades) blijft staan."""
        return re.sub(r"\{(\w+)\}", lambda m: str(waarden[m.group(1)]) if m.group(1) in waarden else m.group(0), sjabloon)

    def bevestiging_bericht(nummer, naam, aantallen_tekst, tijdstip):
        maanden = ("januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december")
        try:
            datum = f"{int(tijdstip[8:10])} {maanden[int(tijdstip[5:7]) - 1]} {tijdstip[:4]}"
        except (ValueError, IndexError):
            datum = tijdstip[:10]
        w = {"nummer": nummer, "naam": naam, "datum": datum, "tijd": tijdstip[11:16], "aantallen": aantallen_tekst,
             "gemeente": instelling("bevestiging_gemeente", "")}
        onderwerp = vul_in(instelling("bevestiging_onderwerp", "") or BEVESTIGING_ONDERWERP, w).replace("\n", " ").strip()[:200]
        tekst = vul_in(instelling("bevestiging_tekst", "") or BEVESTIGING_TEKST, w).rstrip() + BEVESTIGING_VOET
        return onderwerp, tekst

    def stuur_bevestiging(adres, b, blokken, waarden):
        """Mailt de voorzitter wat er is meegenomen. Het adres wordt nergens opgeslagen of gelogd."""
        namen = {(bl["id"], x["id"]): (bl["naam"], x["naam"]) for bl in blokken for x in bl["soorten"]}
        per = {}
        for (bid_, vid, sid, aantal) in waarden:
            v, sn = namen.get((vid, sid), ("?", "?"))
            per.setdefault(v, []).append(f"  - {sn}: {aantal}")
        regels = "\n\n".join(f"{v}\n" + "\n".join(r) for v, r in per.items())
        onderwerp, tekst = bevestiging_bericht(b["sb_nummer"], b["sb_naam"], regels, nu(app))
        cfg = mail_config()

        def werk():
            try:
                mail.stuur(cfg, adres, onderwerp, tekst)
            except Exception as e:  # geen details loggen: die kunnen het adres bevatten
                app.logger.warning("Ontvangstbevestiging kon niet worden verstuurd (%s)", type(e).__name__)
        if app.config.get("TESTING"):
            werk()
        else:
            threading.Thread(target=werk, daemon=True).start()

    @app.route("/bericht/<int:bid>/bescheiden", methods=["GET", "POST"])
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def bericht_bescheiden(bid):
        b = db().execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam FROM bericht b
                            LEFT JOIN stembureau s ON s.id=b.stembureau_id WHERE b.id=?""", (bid,)).fetchone()
        if not b:
            abort(404)
        if g.gebruiker["rol"] == "chauffeur" and b["route_id"] != g.gebruiker["route_id"]:
            abort(403)
        terug = url_for("route_pagina", route_id=b["route_id"]) if b["route_id"] else url_for("portaal")
        blokken = bescheiden_blokken(bid)
        if not blokken or b["status"] not in ("onderweg", "klaar"):
            return redirect(terug)
        if request.method == "POST":
            actie = request.form.get("actie", "klaar")
            verplicht = bescheiden_verplicht() and g.gebruiker["rol"] == "chauffeur"
            if actie == "overslaan":
                if verplicht:
                    flash("Het invullen van de stembescheiden is verplicht.")
                    return redirect(url_for("bericht_bescheiden", bid=bid))
                markeer_klaar(bid)
                return redirect(terug)
            waarden = []
            for bl in blokken:
                for x in bl["soorten"]:
                    ruw = request.form.get(f"a_{bl['id']}_{x['id']}", "").strip()
                    if ruw == "":
                        if verplicht:
                            flash("Vul alle aantallen in.")
                            return redirect(url_for("bericht_bescheiden", bid=bid))
                        continue
                    if not re.fullmatch(r"[0-9]{1,4}", ruw):
                        flash("Een aantal moet een getal van 0 tot 9999 zijn.")
                        return redirect(url_for("bericht_bescheiden", bid=bid))
                    waarden.append((bid, bl["id"], x["id"], int(ruw)))
            db().execute("DELETE FROM bescheiden_aantal WHERE bericht_id=?", (bid,))
            db().executemany("INSERT INTO bescheiden_aantal (bericht_id, verkiezing_id, soort_id, aantal) VALUES (?,?,?,?)", waarden)
            audit(f"bericht {bid} stembescheiden opgeslagen")
            if actie == "klaar":
                markeer_klaar(bid)
                adres = request.form.get("voorzitter_email", "").strip().lower()
                if adres and bevestiging_aan() and b["status"] == "onderweg" and waarden:
                    if not geldig_email(adres):
                        flash("Het e-mailadres van de voorzitter is ongeldig; er is geen bevestiging verstuurd.")
                    else:
                        stuur_bevestiging(adres, b, blokken, waarden)
                        audit(f"stembescheiden: ontvangstbevestiging verstuurd voor stembureau {b['sb_nummer']} (adres niet opgeslagen)")
                        flash("De ontvangstbevestiging wordt naar de voorzitter gemaild.")
            return redirect(terug)
        return render_template("bescheiden.html", b=b, blokken=blokken, terug=terug, bevestiging=bevestiging_aan(),
                               verplicht=bescheiden_verplicht() and g.gebruiker["rol"] == "chauffeur")

    # ---------- controle op de centrale locatie ----------
    def ontvangst_gegevens(route=None):
        """Alle afgeronde opdrachten met opgegeven en ontvangen aantallen, en de totalen per verkiezing en soort."""
        c = db()
        naam = {(r["vid"], r["sid"]): (r["verkiezing"], r["soort"]) for r in c.execute(
            "SELECT v.id AS vid, v.naam AS verkiezing, s.id AS sid, s.naam AS soort FROM bescheiden_verkiezing v, bescheiden_soort s")}
        volgorde = {(r["verkiezing_id"], r["soort_id"]): i for i, r in enumerate(c.execute(
            """SELECT k.verkiezing_id, k.soort_id FROM bescheiden_verkiezing_soort k JOIN bescheiden_verkiezing v ON v.id=k.verkiezing_id
               JOIN bescheiden_soort s ON s.id=k.soort_id ORDER BY v.datum, v.id, s.volgorde, s.id"""))}
        opgegeven, ontvangen = {}, {}
        for r in c.execute("SELECT * FROM bescheiden_aantal"):
            opgegeven.setdefault(r["bericht_id"], {})[(r["verkiezing_id"], r["soort_id"])] = r["aantal"]
        for r in c.execute("SELECT * FROM ontvangst_aantal"):
            ontvangen.setdefault(r["bericht_id"], {})[(r["verkiezing_id"], r["soort_id"])] = r["aantal"]
        regels, tot = [], {}
        ont = {r["bericht_id"]: r for r in c.execute("SELECT * FROM ontvangst")}
        onderweg = c.execute("""SELECT COUNT(*) n FROM bericht b LEFT JOIN route rt ON rt.id=b.route_id
                                WHERE b.status='onderweg' AND (? IS NULL OR rt.nummer=?)""", (route, route)).fetchone()["n"]
        for r in c.execute("""SELECT b.id, b.ontvangen, b.klaar_op, s.nummer, s.naam, rt.nummer AS route FROM bericht b
                              LEFT JOIN stembureau s ON s.id=b.stembureau_id LEFT JOIN route rt ON rt.id=b.route_id
                              WHERE b.status='klaar' AND (? IS NULL OR rt.nummer=?)
                              ORDER BY b.klaar_op DESC, b.id DESC""", (route, route)):
            op, on = opgegeven.get(r["id"], {}), ontvangen.get(r["id"], {})
            o = ont.get(r["id"])
            if not o:
                status = "open"
            elif op and any(on.get(k, 0) != op.get(k, 0) for k in set(op) | set(on)):
                status = "afwijking"
            else:
                status = "ontvangen"
            regels.append({"id": r["id"], "binnen": r["ontvangen"] or "", "nummer": r["nummer"], "naam": r["naam"] or "", "route": r["route"], "klaar": r["klaar_op"] or "",
                           "status": status, "opgegeven": op, "ontvangen": on, "opmerking": o["opmerking"] if o else "",
                           "door": o["door"] if o else "", "ontvangen_op": o["ontvangen_op"] if o else ""})
            for k, a in op.items():
                t = tot.setdefault(k, {"opgegeven": 0, "ontvangen": 0, "open": 0})
                t["opgegeven"] += a
                if not o:
                    t["open"] += a
            for k, a in on.items():
                tot.setdefault(k, {"opgegeven": 0, "ontvangen": 0, "open": 0})["ontvangen"] += a
        totalen = [{"verkiezing": naam.get(k, ("?", "?"))[0], "soort": naam.get(k, ("?", "?"))[1], **t,
                    "verschil": t["ontvangen"] - (t["opgegeven"] - t["open"])}
                   for k, t in sorted(tot.items(), key=lambda kv: volgorde.get(kv[0], 10**6))]
        return regels, totalen, onderweg, naam

    def ontvangst_tekst(waarden, naam):
        per = {}
        for k in sorted(waarden, key=lambda k: k):
            v, sname = naam.get(k, ("?", "?"))
            per.setdefault(v, []).append(f"{sname} {waarden[k]}")
        if len(per) == 1:
            return ", ".join(next(iter(per.values())))
        return " · ".join(f"{v}: {', '.join(t)}" for v, t in per.items())

    @app.get("/ontvangst")
    @rol_vereist("beheerder", "coordinator", "ontvanger")
    def ontvangst_overzicht():
        if not ontvangst_aan():
            return render_template("melding.html", tekst="De controle op de centrale locatie staat niet aan (Beheer, Stembescheiden).")
        route = request.args.get("route", type=int)
        regels, totalen, onderweg, naam = ontvangst_gegevens(route)
        toon = request.args.get("toon", "open")
        q = request.args.get("q", "").strip().lower()
        telling = {"open": 0, "ontvangen": 0, "afwijking": 0}
        for x in regels:
            telling[x["status"]] += 1
        rijen = [x for x in regels
                 if (toon == "alles" or toon == x["status"] or (toon == "open" and x["status"] == "open"))
                 and (not q or q in str(x["nummer"]).lower() or q in x["naam"].lower())]
        for x in rijen:
            x["tekst_opgegeven"] = ontvangst_tekst(x["opgegeven"], naam)
            x["tekst_ontvangen"] = ontvangst_tekst(x["ontvangen"], naam)
        return render_template("ontvangst.html", rijen=rijen, totalen=totalen, onderweg=onderweg, telling=telling, toon=toon,
                               q=request.args.get("q", ""), totaal_klaar=len(regels),
                               route=route, huidig=request.full_path.rstrip('?'), routelijst=[r["nummer"] for r in db().execute(
                                   "SELECT DISTINCT rt.nummer FROM bericht b JOIN route rt ON rt.id=b.route_id WHERE b.status IN ('onderweg','klaar') ORDER BY rt.nummer")])

    @app.route("/bericht/<int:bid>/ontvangst", methods=["GET", "POST"])
    @rol_vereist("beheerder", "coordinator", "ontvanger")
    def bericht_ontvangst(bid):
        if not ontvangst_aan():
            abort(404)
        c = db()
        b = c.execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam FROM bericht b
                         LEFT JOIN stembureau s ON s.id=b.stembureau_id WHERE b.id=?""", (bid,)).fetchone()
        if not b or b["status"] != "klaar":
            abort(404)
        terug = request.values.get("terug", "")
        if not terug.startswith("/ontvangst") or terug.startswith("//"):
            terug = url_for("ontvangst_overzicht")
        blokken = bescheiden_blokken(bid)
        if not blokken:
            return redirect(terug)
        opgegeven = {(r["verkiezing_id"], r["soort_id"]): r["aantal"] for r in c.execute("SELECT * FROM bescheiden_aantal WHERE bericht_id=?", (bid,))}
        bestaand = c.execute("SELECT * FROM ontvangst WHERE bericht_id=?", (bid,)).fetchone()
        eerder = {(r["verkiezing_id"], r["soort_id"]): r["aantal"] for r in c.execute("SELECT * FROM ontvangst_aantal WHERE bericht_id=?", (bid,))}
        if request.method == "POST":
            actie = request.form.get("actie", "opslaan")
            opm = request.form.get("opmerking", "").strip()[:300]
            if actie == "ongedaan":
                c.execute("DELETE FROM ontvangst WHERE bericht_id=?", (bid,))
                c.execute("DELETE FROM ontvangst_aantal WHERE bericht_id=?", (bid,))
                audit(f"stembescheiden-ontvangst ongedaan gemaakt voor stembureau {b['sb_nummer']}")
                return redirect(terug)
            waarden = {}
            for bl in blokken:
                for x in bl["soorten"]:
                    k = (bl["id"], x["id"])
                    if actie == "klopt":
                        if k in opgegeven:
                            waarden[k] = opgegeven[k]
                    elif actie == "niets":
                        waarden[k] = 0
                    else:
                        ruw = request.form.get(f"a_{k[0]}_{k[1]}", "").strip()
                        if not re.fullmatch(r"[0-9]{1,4}", ruw):
                            flash("Vul bij elke soort het ontvangen aantal in (een getal van 0 tot 9999).")
                            return redirect(url_for("bericht_ontvangst", bid=bid, terug=terug))
                        waarden[k] = int(ruw)
            if actie == "klopt" and not waarden:
                flash("De chauffeur heeft geen aantallen opgegeven. Vul de ontvangen aantallen zelf in.")
                return redirect(url_for("bericht_ontvangst", bid=bid, terug=terug))
            c.execute("DELETE FROM ontvangst_aantal WHERE bericht_id=?", (bid,))
            c.executemany("INSERT INTO ontvangst_aantal (bericht_id, verkiezing_id, soort_id, aantal) VALUES (?,?,?,?)",
                          [(bid, k[0], k[1], a) for k, a in waarden.items()])
            c.execute("""INSERT INTO ontvangst (bericht_id, ontvangen_op, door, opmerking) VALUES (?,?,?,?)
                         ON CONFLICT(bericht_id) DO UPDATE SET ontvangen_op=excluded.ontvangen_op, door=excluded.door, opmerking=excluded.opmerking""",
                      (bid, nu(app), g.gebruiker["naam"], opm))
            afw = bool(opgegeven) and any(waarden.get(k, 0) != opgegeven.get(k, 0) for k in set(opgegeven) | set(waarden))
            audit(f"stembescheiden-ontvangst stembureau {b['sb_nummer']}: {'afwijking' if afw else 'komt overeen'}")
            return redirect(terug)
        return render_template("ontvangst_bericht.html", b=b, blokken=blokken, opgegeven=opgegeven, eerder=eerder, bestaand=bestaand, terug=terug)

    @app.get("/ontvangst/excel")
    @rol_vereist("beheerder", "coordinator")
    def ontvangst_excel():
        if not ontvangst_aan():
            abort(404)
        from flask import send_file
        route = request.args.get("route", type=int)
        regels, totalen, onderweg, naam = ontvangst_gegevens(route)
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Per stembureau"
        ws.append(["Nummer", "Naam", "Route", "Verkiezing", "Soort", "Opgegeven", "Ontvangen", "Verschil", "Status", "Opmerking", "Ontvangen door", "Tijd"])
        status_tekst = {"open": "nog te ontvangen", "ontvangen": "ontvangen", "afwijking": "afwijking"}
        for x in regels:
            for k in sorted(set(x["opgegeven"]) | set(x["ontvangen"])):
                op, on = x["opgegeven"].get(k), x["ontvangen"].get(k)
                klaar = x["status"] != "open"
                ws.append([x["nummer"], x["naam"], x["route"], naam.get(k, ("?", "?"))[0], naam.get(k, ("?", "?"))[1], op,
                           on if klaar else None, (on or 0) - (op or 0) if klaar else None,
                           status_tekst[x["status"]], x["opmerking"], x["door"], x["ontvangen_op"]])
        w2 = wb.create_sheet("Totaal")
        w2.append(["Verkiezing", "Soort", "Opgegeven", "Ontvangen", "Nog te ontvangen", "Verschil (ontvangen t.o.v. opgegeven)"])
        for t in totalen:
            w2.append([t["verkiezing"], t["soort"], t["opgegeven"], t["ontvangen"], t["open"], t["verschil"]])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        audit("stembescheiden-ontvangst gedownload")
        return send_file(buf, as_attachment=True, download_name="ontvangst-centrale-locatie.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.get("/beheer/bescheiden")
    @rol_vereist("beheerder")
    def beheer_bescheiden():
        soorten = db().execute("SELECT * FROM bescheiden_soort ORDER BY volgorde, id").fetchall()
        verk = []
        for v in db().execute("SELECT * FROM bescheiden_verkiezing ORDER BY datum DESC, id DESC"):
            d = dict(v)
            d["soorten"] = {r["soort_id"] for r in db().execute("SELECT soort_id FROM bescheiden_verkiezing_soort WHERE verkiezing_id=?", (v["id"],))}
            d["bureaus"] = {r["stembureau_id"] for r in db().execute(
                "SELECT stembureau_id FROM bescheiden_verkiezing_stembureau WHERE verkiezing_id=?", (v["id"],))}
            verk.append(d)
        return render_template("beheer_bescheiden.html", soorten=soorten, verk=verk,
                               bureaus=db().execute("SELECT id, nummer, naam FROM stembureau ORDER BY nummer").fetchall(), categorieen=CATEGORIEEN,
                               module=instelling("bescheiden_module", "0") == "1", verplicht=bescheiden_verplicht(),
                               ontvangst=instelling("ontvangst_module", "0") == "1", bevestiging=instelling("bescheiden_bevestiging", "0") == "1",
                               b_onderwerp=instelling("bevestiging_onderwerp", "") or BEVESTIGING_ONDERWERP,
                               b_tekst=instelling("bevestiging_tekst", "") or BEVESTIGING_TEKST,
                               b_gemeente=instelling("bevestiging_gemeente", ""), b_velden=BEVESTIGING_VELDEN, vandaag=nu(app)[:10])

    @app.post("/beheer/bescheiden")
    @rol_vereist("beheerder")
    def beheer_bescheiden_opslaan():
        f, c = request.form, db()
        actie = f.get("actie", "")
        sid = f.get("id", "")
        sid = int(sid) if sid.isdigit() else None
        getal = lambda k, m=9999: min(int(f.get(k, "0")), m) if re.fullmatch(r"[0-9]{1,6}", f.get(k, "0") or "0") else 0
        if actie == "instellingen":
            zet_instelling("bescheiden_module", "1" if f.get("module") else "0")
            zet_instelling("bescheiden_verplicht", "1" if f.get("verplicht") else "0")
            zet_instelling("ontvangst_module", "1" if f.get("ontvangst") else "0")
            zet_instelling("bescheiden_bevestiging", "1" if f.get("bevestiging") else "0")
            audit(f"stembescheiden: module {'aan' if f.get('module') else 'uit'}, verplicht {'ja' if f.get('verplicht') else 'nee'}, "
                  f"controle centrale locatie {'aan' if f.get('ontvangst') else 'uit'}")
        elif actie == "voorbeelden":
            n = c.execute("SELECT COALESCE(MAX(volgorde),0) m FROM bescheiden_soort").fetchone()["m"]
            for i, (naam, cat, st) in enumerate(VOORBEELDEN, 1):
                c.execute("INSERT INTO bescheiden_soort (naam, categorie, standaard, volgorde) VALUES (?,?,?,?)", (naam, cat, st, n + i))
            audit("stembescheiden: voorbeeldsoorten toegevoegd")
        elif actie in ("soort_toevoegen", "soort_opslaan"):
            naam = f.get("naam", "").strip()[:60]
            cat = f.get("categorie") if f.get("categorie") in CATEGORIEEN else "overig"
            if not naam:
                flash("Geef de soort een naam.")
            elif actie == "soort_toevoegen":
                n = c.execute("SELECT COALESCE(MAX(volgorde),0) m FROM bescheiden_soort").fetchone()["m"]
                c.execute("INSERT INTO bescheiden_soort (naam, categorie, standaard, volgorde) VALUES (?,?,?,?)", (naam, cat, getal("standaard", 999), n + 1))
                audit(f"stembescheiden: soort {naam} toegevoegd")
            elif sid:
                c.execute("UPDATE bescheiden_soort SET naam=?, categorie=?, standaard=?, actief=?, volgorde=? WHERE id=?",
                          (naam, cat, getal("standaard", 999), 1 if f.get("actief") else 0, getal("volgorde"), sid))
                audit(f"stembescheiden: soort {naam} gewijzigd")
        elif actie == "bevestiging_tekst":
            zet_instelling("bevestiging_onderwerp", f.get("onderwerp", "").strip()[:200])
            zet_instelling("bevestiging_tekst", f.get("tekst", "").replace("\r\n", "\n").strip()[:3000])
            zet_instelling("bevestiging_gemeente", f.get("gemeente", "").strip()[:200])
            audit("stembescheiden: tekst ontvangstbevestiging gewijzigd")
            flash("Tekst van de ontvangstbevestiging opgeslagen.")
        elif actie == "bevestiging_herstel":
            for sl in ("bevestiging_onderwerp", "bevestiging_tekst"):
                zet_instelling(sl, "")
            audit("stembescheiden: tekst ontvangstbevestiging hersteld naar standaard")
            flash("De standaardtekst is hersteld.")
        elif actie == "bevestiging_test":
            adres = (g.gebruiker["email"] or "").strip()
            if not adres:
                flash("Er is geen e-mailadres bij jouw account ingesteld (Account). De testmail gaat naar jezelf.")
            elif not mail_ingesteld():
                flash("E-mail is nog niet ingesteld (Beheer, Koppelingen).")
            else:
                onderwerp, tekst = bevestiging_bericht("12", "Voorbeeldschool", "Gemeenteraad\n  - Transportbox: 2\n  - Tas: 1", nu(app))
                try:
                    mail.stuur(mail_config(), adres, "[TEST] " + onderwerp, tekst)
                    flash("Testmail verstuurd naar je eigen e-mailadres.")
                except mail.MailFout as e:
                    flash(f"Testmail mislukt: {e}")
        elif actie == "soort_verwijder" and sid:
            if c.execute("SELECT 1 FROM bescheiden_aantal WHERE soort_id=? UNION SELECT 1 FROM ontvangst_aantal WHERE soort_id=?", (sid, sid)).fetchone():
                flash("Deze soort is al ingevuld; zet hem uit in plaats van te verwijderen.")
            else:
                c.execute("DELETE FROM bescheiden_soort WHERE id=?", (sid,))
                audit("stembescheiden: soort verwijderd")
        elif actie in ("verkiezing_toevoegen", "verkiezing_opslaan"):
            naam = f.get("naam", "").strip()[:80]
            datum = f.get("datum", "").strip()
            if not naam or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", datum):
                flash("Geef een naam en een datum op.")
            else:
                if actie == "verkiezing_toevoegen":
                    sid = c.execute("INSERT INTO bescheiden_verkiezing (naam, datum, actief) VALUES (?,?,1)", (naam, datum)).lastrowid
                elif sid:
                    c.execute("UPDATE bescheiden_verkiezing SET naam=?, datum=?, actief=? WHERE id=?", (naam, datum, 1 if f.get("actief") else 0, sid))
                if sid and actie == "verkiezing_opslaan":
                    alle = f.get("bereik", "alle") != "selectie"
                    c.execute("UPDATE bescheiden_verkiezing SET alle_stembureaus=? WHERE id=?", (1 if alle else 0, sid))
                    c.execute("DELETE FROM bescheiden_verkiezing_stembureau WHERE verkiezing_id=?", (sid,))
                    if not alle:
                        for x in f.getlist("bureau"):
                            if x.isdigit() and c.execute("SELECT 1 FROM stembureau WHERE id=?", (int(x),)).fetchone():
                                c.execute("INSERT INTO bescheiden_verkiezing_stembureau (verkiezing_id, stembureau_id) VALUES (?,?)", (sid, int(x)))
                if sid:
                    c.execute("DELETE FROM bescheiden_verkiezing_soort WHERE verkiezing_id=?", (sid,))
                    for x in f.getlist("soort"):
                        if x.isdigit() and c.execute("SELECT 1 FROM bescheiden_soort WHERE id=?", (int(x),)).fetchone():
                            c.execute("INSERT INTO bescheiden_verkiezing_soort (verkiezing_id, soort_id) VALUES (?,?)", (sid, int(x)))
                    audit(f"stembescheiden: verkiezing {naam} opgeslagen")
        elif actie == "verkiezing_verwijder" and sid:
            if c.execute("SELECT 1 FROM bescheiden_aantal WHERE verkiezing_id=? UNION SELECT 1 FROM ontvangst_aantal WHERE verkiezing_id=?", (sid, sid)).fetchone():
                flash("Bij deze verkiezing zijn al aantallen ingevuld; zet hem uit in plaats van te verwijderen.")
            else:
                c.execute("DELETE FROM bescheiden_verkiezing WHERE id=?", (sid,))
                audit("stembescheiden: verkiezing verwijderd")
        return redirect(url_for("beheer_bescheiden"))

    @app.post("/bericht/<int:bid>/klaar")
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def bericht_klaar(bid):
        b = db().execute("SELECT * FROM bericht WHERE id=?", (bid,)).fetchone()
        if not b:
            abort(404)
        if g.gebruiker["rol"] == "chauffeur" and b["route_id"] != g.gebruiker["route_id"]:
            abort(403)
        if g.gebruiker["rol"] == "chauffeur" and bescheiden_verplicht() and bescheiden_blokken(bid) and b["status"] == "onderweg":
            return redirect(url_for("bericht_bescheiden", bid=bid))
        markeer_klaar(bid)
        terug = request.form.get("terug", "")
        return redirect(terug if terug.startswith("/") and not terug.startswith("//") else url_for("start"))

    @app.post("/bericht/<int:bid>/verwijder")
    @rol_vereist("beheerder", "coordinator")
    def bericht_verwijder(bid):
        db().execute("DELETE FROM bericht WHERE id=?", (bid,))
        audit(f"bericht {bid} verwijderd")
        return redirect(url_for("portaal"))

    @app.get("/bericht/<int:bid>/print")
    @rol_vereist("beheerder", "coordinator")
    def bericht_print(bid):
        b = db().execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam, s.adres, s.telefoon, r.nummer AS route_nummer
                            FROM bericht b LEFT JOIN stembureau s ON s.id=b.stembureau_id
                            LEFT JOIN route r ON r.id=b.route_id WHERE b.id=?""", (bid,)).fetchone()
        if not b:
            abort(404)
        return render_template("print.html", b=b)

    # ---------- routepagina ----------
    @app.get("/route/<int:route_id>")
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def route_pagina(route_id):
        if g.gebruiker["rol"] == "chauffeur" and g.gebruiker["route_id"] != route_id:
            abort(403)
        route = db().execute("SELECT * FROM route WHERE id=?", (route_id,)).fetchone()
        if not route:
            abort(404)
        items = route_items(route_id)
        laatste_melding = db().execute("SELECT COALESCE(MAX(id),0) m FROM route_melding WHERE route_id=?", (route_id,)).fetchone()["m"]
        return render_template("route.html", route=route, items=items, laatste_melding=laatste_melding,
                               rijvolgorde=rijvolgorde_aan(), bescheiden_actief=bool(bescheiden_blokken()),
                               melding=instelling("melding_chauffeur", "1") == "1")

    def rijvolgorde_aan():
        return instelling("rijvolgorde", "0") == "1"

    def route_items(route_id):
        """Openstaande opdrachten van een route. Onderweg staat op rijvolgorde (als die aan staat en is ingesteld),
        daarna op volgorde van acceptatie."""
        return db().execute("""SELECT b.*, s.nummer AS sb_nummer, s.naam AS sb_naam, s.adres, s.telefoon
                               FROM bericht b LEFT JOIN stembureau s ON s.id=b.stembureau_id
                               WHERE b.route_id=? AND b.status IN ('toegewezen','onderweg')
                               ORDER BY """ + ("b.volgorde IS NULL, b.volgorde, " if rijvolgorde_aan() else "") +
                            "COALESCE(b.geaccepteerd_op, b.onderweg_op), b.id", (route_id,)).fetchall()

    @app.post("/bericht/<int:bid>/verplaats")
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def bericht_verplaats(bid):
        """Zet een opdracht onderweg een plek eerder of later in de rijvolgorde (chauffeur van de route of coordinator)."""
        b = db().execute("SELECT * FROM bericht WHERE id=?", (bid,)).fetchone()
        if not b:
            abort(404)
        if g.gebruiker["rol"] == "chauffeur" and b["route_id"] != g.gebruiker["route_id"]:
            abort(403)
        terug = request.form.get("terug", "")
        doel = terug if terug.startswith("/") and not terug.startswith("//") else url_for("start")
        if not rijvolgorde_aan() or b["status"] != "onderweg" or request.form.get("richting") not in ("op", "neer"):
            return redirect(doel)
        ids = [r["id"] for r in route_items(b["route_id"]) if r["status"] == "onderweg"]
        i = ids.index(bid)
        j = i - 1 if request.form["richting"] == "op" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
        for n, x in enumerate(ids, 1):  # hele lijst opnieuw nummeren zodat de volgorde vastligt
            db().execute("UPDATE bericht SET volgorde=? WHERE id=?", (n, x))
        audit(f"bericht {bid} verplaatst in rijvolgorde")
        return redirect(doel)

    @app.get("/route/<int:route_id>/status.json")
    @rol_vereist("beheerder", "coordinator", "chauffeur")
    def route_status(route_id):
        if g.gebruiker["rol"] == "chauffeur" and g.gebruiker["route_id"] != route_id:
            abort(403)
        rijen = route_items(route_id)
        handtekening = hashlib.sha1(";".join(f"{r['id']}:{r['status']}" for r in rijen).encode()).hexdigest()
        na = request.args.get("na", 0, type=int)
        meldingen = db().execute("SELECT id, tekst FROM route_melding WHERE route_id=? AND id>? ORDER BY id", (route_id, na)).fetchall()
        resp = jsonify(handtekening=handtekening, melding=instelling("melding_chauffeur", "1") == "1",
                       meldingen=[{"id": m["id"], "tekst": m["tekst"]} for m in meldingen],
                       items=[{"id": r["id"], "nr": r["sb_nummer"], "naam": r["sb_naam"] or "", "status": r["status"]} for r in rijen])
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/routes")
    @rol_vereist("beheerder", "coordinator")
    def routes_overzicht():
        rows = db().execute("SELECT * FROM route ORDER BY r.nummer".replace("r.", "")).fetchall()
        vandaag = werkdag(nu(app))
        data = {r["id"]: {"nummer": r["nummer"], "id": r["id"], "wacht": [], "onderweg": [], "klaar": []} for r in rows}
        for b in db().execute("""SELECT b.route_id, b.status, b.klaar_op, s.nummer FROM bericht b
                                 LEFT JOIN stembureau s ON s.id=b.stembureau_id
                                 WHERE b.route_id IS NOT NULL AND b.status IN ('toegewezen','onderweg','klaar')
                                 ORDER BY b.onderweg_op, b.id"""):
            d = data.get(b["route_id"])
            if d is None:
                continue
            nr = b["nummer"] if b["nummer"] is not None else "?"
            if b["status"] == "toegewezen":
                d["wacht"].append(nr)
            elif b["status"] == "onderweg":
                d["onderweg"].append(nr)
            elif werkdag(b["klaar_op"]) == vandaag:
                d["klaar"].append(nr)
        rows = list(data.values())
        nieuw = db().execute("SELECT COUNT(*) c FROM bericht WHERE status='nieuw'").fetchone()["c"]
        return render_template("routes.html", rows=rows, nieuw=nieuw,
                               accepteren=instelling("accepteren_verplicht", "0") == "1")

    # ---------- beheer ----------
    @app.get("/beheer")
    @rol_vereist("beheerder")
    def beheer():
        return redirect(url_for("beheer_stembureaus"))

    @app.get("/beheer/chauffeurs")
    @rol_vereist("beheerder")
    def beheer_chauffeurs():
        return render_template("beheer_chauffeurs.html", actief="chauffeurs",
                               n_routes=db().execute("SELECT COUNT(*) c FROM route").fetchone()["c"],
                               rijvolgorde=rijvolgorde_aan(), accepteren=instelling("accepteren_verplicht", "0") == "1", geluid=instelling("geluid_nieuw", "1") == "1",
                               melding_chauffeur=instelling("melding_chauffeur", "1") == "1", accepteer_drempel=instelling("accepteer_drempel", "5"),
                               sms_chauffeur=sms_uit_aan("chauffeur"),
                               chauffeurs=db().execute("""SELECT u.id, u.naam, u.telefoon, r.nummer AS route FROM gebruiker u
                                                          LEFT JOIN route r ON r.id=u.route_id WHERE u.rol='chauffeur' ORDER BY r.nummer, u.naam""").fetchall())

    def gateway_laatst_tekst():
        try:
            sec = int(time.time() - float(instelling("gateway_laatst", "0")))
        except ValueError:
            return ""
        if sec > 10**8:
            return "nog niet verbonden"
        return f"{sec} seconden geleden" if sec < 120 else f"{sec // 60} minuten geleden"

    @app.get("/beheer/koppelingen")
    @rol_vereist("beheerder")
    def beheer_koppelingen():
        return render_template("beheer_koppelingen.html", actief="koppelingen",
                               gateway=gateway_status(), api_sleutel=instelling("api_sleutel"), api_afzender=instelling("api_afzender"),
                               sleutel=instelling("sms_sleutel"), storing_s=instelling("storing_seconden", "600"),
                               notificatie_url=instelling("notificatie_url"),
                               mail=mail_config(), mail_via_env=bool(os.environ.get("SBL_SMTP_HOST")),
                               scherm_sleutel=instelling("scherm_sleutel"), scherm_drempel=instelling("scherm_drempel", "15"),
                               sms_uit=instelling("sms_uit_module", "0") == "1", sms_voorzitter=instelling("sms_voorzitter", "0") == "1",
                               sms_chauffeur=instelling("sms_chauffeur", "0") == "1", gateway_sleutel=instelling("gateway_sleutel"),
                               sms_tekst_voorzitter=instelling("sms_tekst_voorzitter", "") or SMS_VOORZITTER,
                               sms_tekst_chauffeur=instelling("sms_tekst_chauffeur", "") or SMS_CHAUFFEUR,
                               gateway_laatst=gateway_laatst_tekst(), sms_test_resultaat=instelling("sms_test_resultaat", ""),
                               sms_wachtrij=sms_wachtrij() if instelling("sms_uit_module", "0") == "1" else [])

    @app.post("/beheer/routes")
    @rol_vereist("beheerder")
    def beheer_routes():
        n = request.form.get("aantal", type=int)
        if n is None or not 1 <= n <= 200:
            flash("Kies een aantal tussen 1 en 200.")
            return redirect(url_for("beheer_chauffeurs"))
        for i in range(1, n + 1):
            db().execute("INSERT OR IGNORE INTO route (nummer, naam) VALUES (?,?)", (i, f"Route {i}"))
        extra = db().execute("SELECT id FROM route WHERE nummer>?", (n,)).fetchall()
        in_gebruik = [r["id"] for r in extra if db().execute(
            "SELECT 1 FROM stembureau WHERE route_id=? UNION SELECT 1 FROM bericht WHERE route_id=? AND status!='klaar'",
            (r["id"], r["id"])).fetchone()]
        if in_gebruik:
            flash("Routes boven het aantal zijn nog in gebruik en blijven bestaan.")
        for r in extra:
            if r["id"] not in in_gebruik:
                db().execute("DELETE FROM route WHERE id=?", (r["id"],))
        audit(f"aantal routes {n}")
        flash(f"Aantal routes ingesteld op {n}.")
        return redirect(url_for("beheer_chauffeurs"))

    @app.post("/beheer/api-sleutel")
    @rol_vereist("beheerder")
    def beheer_api_sleutel():
        actie = request.form.get("actie")
        if actie == "nieuw":
            zet_instelling("api_sleutel", "sbl_" + secrets.token_urlsafe(32))
            audit("api-sleutel (leverancier) aangemaakt of vernieuwd")
            flash("API-sleutel aangemaakt. De vorige sleutel werkt niet meer.")
        elif actie == "uit":
            zet_instelling("api_sleutel", "")
            audit("api-sleutel (leverancier) ingetrokken")
            flash("API-koppeling uitgezet.")
        elif actie == "afzender":
            zet_instelling("api_afzender", request.form.get("afzender", "").strip()[:80])
            audit("api: afzender ingesteld" if request.form.get("afzender", "").strip() else "api: afzenderfilter uitgezet")
            flash("Afzender opgeslagen.")
        return redirect(url_for("beheer_koppelingen"))

    @app.post("/beheer/instellingen")
    @rol_vereist("beheerder")
    def beheer_instellingen():
        if request.form.get("sleutel_modus") == "eigen":
            eigen = request.form.get("eigen_sleutel", "").strip()
            if eigen and eigen != instelling("sms_sleutel"):
                if not re.fullmatch(r"[A-Za-z0-9_.~-]{3,64}", eigen):
                    flash("Eigen sleutel: 3 tot 64 tekens, alleen letters, cijfers en _ . ~ -")
                    return redirect(url_for("beheer_koppelingen"))
                zet_instelling("sms_sleutel", eigen)
                audit("sms-sleutel zelf ingesteld (onveilig)")
        elif request.form.get("sleutel_modus") == "veilig":
            zet_instelling("sms_sleutel", secrets.token_urlsafe(24))
            audit("sms-sleutel vernieuwd")
        url = request.form.get("notificatie_url", "").strip()
        if url == "" or melding_url_veilig(url):
            zet_instelling("notificatie_url", url)
        else:
            flash("Meldings-URL niet opgeslagen: gebruik een openbaar http(s)-adres (geen intern netwerk).")
        s = request.form.get("storing_seconden", type=int)
        if s and 60 <= s <= 86400:
            zet_instelling("storing_seconden", s)
        flash("Instellingen opgeslagen.")
        return redirect(url_for("beheer_koppelingen"))

    @app.get("/beheer/stembureaus")
    @rol_vereist("beheerder")
    def beheer_stembureaus():
        rows = db().execute("""SELECT s.*, r.nummer AS route_nummer FROM stembureau s
                               LEFT JOIN route r ON r.id=s.route_id ORDER BY s.nummer""").fetchall()
        return render_template("stembureaus.html", rows=rows, routes=routes())

    @app.post("/beheer/stembureaus/opslaan")
    @rol_vereist("beheerder")
    def stembureau_opslaan():
        f = request.form
        nr = f.get("nummer", type=int)
        if not nr:
            abort(400, "Nummer ontbreekt")
        route_id = f.get("route_id", type=int) or None
        db().execute("""INSERT INTO stembureau (nummer,naam,adres,telefoon,route_id) VALUES (?,?,?,?,?)
                        ON CONFLICT(nummer) DO UPDATE SET naam=excluded.naam, adres=excluded.adres,
                        telefoon=excluded.telefoon, route_id=excluded.route_id""",
                     (nr, f.get("naam", "").strip(), f.get("adres", "").strip(), f.get("telefoon", "").strip(), route_id))
        audit(f"stembureau {nr} opgeslagen")
        return redirect(url_for("beheer_stembureaus"))

    @app.route("/beheer/stembureaus/<int:sid>/wijzig", methods=["GET", "POST"])
    @rol_vereist("beheerder")
    def stembureau_wijzig(sid):
        s = db().execute("SELECT * FROM stembureau WHERE id=?", (sid,)).fetchone()
        if not s:
            abort(404)
        if request.method == "POST":
            f = request.form
            nr = f.get("nummer", type=int)
            if not nr or nr < 1:
                flash("Vul een geldig stembureaunummer in.")
            elif db().execute("SELECT 1 FROM stembureau WHERE nummer=? AND id!=?", (nr, sid)).fetchone():
                flash(f"Stembureau {nr} bestaat al.")
            else:
                route_id = f.get("route_id", type=int) or None
                db().execute("UPDATE stembureau SET nummer=?, naam=?, adres=?, telefoon=?, route_id=? WHERE id=?",
                             (nr, f.get("naam", "").strip(), f.get("adres", "").strip(), f.get("telefoon", "").strip(), route_id, sid))
                audit(f"stembureau {s['nummer']} gewijzigd" + (f" (nieuw nummer {nr})" if nr != s["nummer"] else ""))
                flash("Stembureau opgeslagen.")
                return redirect(url_for("beheer_stembureaus"))
            s = {**dict(s), "nummer": f.get("nummer", ""), "naam": f.get("naam", ""), "adres": f.get("adres", ""),
                 "telefoon": f.get("telefoon", ""), "route_id": f.get("route_id", type=int)}
        return render_template("stembureau_wijzig.html", s=s, routes=routes())

    @app.post("/beheer/stembureaus/<int:sid>/verwijder")
    @rol_vereist("beheerder")
    def stembureau_verwijder(sid):
        db().execute("DELETE FROM stembureau WHERE id=?", (sid,))
        audit(f"stembureau-id {sid} verwijderd")
        return redirect(url_for("beheer_stembureaus"))

    @app.get("/beheer/import/sjabloon.xlsx")
    @rol_vereist("beheerder")
    def beheer_import_sjabloon():
        from flask import send_file
        wb = importer.maak_sjabloon(met_voorbeeld=request.args.get("voorbeeld") == "1")
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return send_file(buf, as_attachment=True,
                         download_name="stembureaus-voorbeeld.xlsx" if request.args.get("voorbeeld") == "1" else "stembureaus-sjabloon.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.route("/beheer/import", methods=["GET", "POST"])
    @rol_vereist("beheerder")
    def beheer_import():
        if request.method == "POST" and "bestand" in request.files:
            f = request.files["bestand"]
            try:
                items, fouten = importer.verwerk(importer.lees_rijen(f.filename, f.read()))
            except importer.ImportFout as e:
                flash(str(e))
                return redirect(url_for("beheer_import"))
            bestaand = {r["nummer"] for r in db().execute("SELECT nummer FROM stembureau")}
            bekend = {r["naam"].strip().lower() for r in db().execute("SELECT naam FROM bescheiden_verkiezing")}
            onbekend = sorted({n for i in items for n in i.get("verkiezingen", []) if n.lower() not in bekend})
            if onbekend:
                fouten = list(fouten) + [f"Verkiezing '{n}' bestaat nog niet (Beheer, Stembescheiden) en wordt overgeslagen." for n in onbekend]
            return render_template("import.html", voorbeeld=items, fouten=fouten,
                                   nieuw=sum(i["nummer"] not in bestaand for i in items),
                                   json_data=json.dumps(items))
        if request.method == "POST":  # bevestigen
            items = json.loads(request.form["data"])
            maxroute = max([i["route"] or 0 for i in items] + [0])
            if maxroute > 200:
                abort(400, "Routenummer te hoog")
            for n in range(1, maxroute + 1):
                db().execute("INSERT OR IGNORE INTO route (nummer, naam) VALUES (?,?)", (n, f"Route {n}"))
            if request.form.get("vervang") == "1":
                db().execute("DELETE FROM stembureau")
            for i in items:
                rid = None
                if i["route"]:
                    rid = db().execute("SELECT id FROM route WHERE nummer=?", (i["route"],)).fetchone()["id"]
                db().execute("""INSERT INTO stembureau (nummer,naam,adres,telefoon,route_id) VALUES (?,?,?,?,?)
                                ON CONFLICT(nummer) DO UPDATE SET naam=excluded.naam, adres=excluded.adres,
                                telefoon=excluded.telefoon, route_id=excluded.route_id""",
                             (i["nummer"], i["naam"], i["adres"], i["telefoon"], rid))
            # kolom 'verkiezingen': genoemde verkiezingen gelden daarna alleen nog voor de stembureaus die ze noemen
            vk = {r["naam"].strip().lower(): r["id"] for r in db().execute("SELECT id, naam FROM bescheiden_verkiezing")}
            genoemd = {n.lower() for i in items for n in i.get("verkiezingen", []) if n.lower() in vk}
            for n in genoemd:
                db().execute("UPDATE bescheiden_verkiezing SET alle_stembureaus=0 WHERE id=?", (vk[n],))
            for i in items:
                if not genoemd:
                    break
                sbid = db().execute("SELECT id FROM stembureau WHERE nummer=?", (i["nummer"],)).fetchone()["id"]
                eigen = {n.lower() for n in i.get("verkiezingen", [])}
                for n in genoemd:
                    if n in eigen:
                        db().execute("INSERT OR IGNORE INTO bescheiden_verkiezing_stembureau VALUES (?,?)", (vk[n], sbid))
                    else:
                        db().execute("DELETE FROM bescheiden_verkiezing_stembureau WHERE verkiezing_id=? AND stembureau_id=?", (vk[n], sbid))
            audit(f"import van {len(items)} stembureaus")
            flash(f"{len(items)} stembureaus geïmporteerd.")
            return redirect(url_for("beheer_stembureaus"))
        return render_template("import.html", voorbeeld=None)

    @app.get("/beheer/gebruikers")
    @rol_vereist("beheerder")
    def beheer_gebruikers():
        rows = db().execute("""SELECT u.*, r.nummer AS route_nummer FROM gebruiker u
                               LEFT JOIN route r ON r.id=u.route_id ORDER BY u.rol, u.naam""").fetchall()
        return render_template("gebruikers.html", rows=rows, routes=routes(), rollen=ROLLEN)

    @app.post("/beheer/gebruikers/nieuw")
    @rol_vereist("beheerder")
    def gebruiker_nieuw():
        f = request.form
        rol = f.get("rol")
        if rol not in ROLLEN or not f.get("naam", "").strip() or len(f.get("wachtwoord", "")) < 10:
            flash("Vul naam, rol en een wachtwoord van minimaal 10 tekens in.")
            return redirect(url_for("beheer_gebruikers"))
        try:
            db().execute("INSERT INTO gebruiker (naam,hash,rol,route_id,moet_wijzigen) VALUES (?,?,?,?,?)",
                         (f["naam"].strip(), generate_password_hash(f["wachtwoord"]), rol,
                          f.get("route_id", type=int) if rol == "chauffeur" else None,
                          1 if f.get("moet_wijzigen") else 0))
            if f.get("email", "").strip():
                nieuw_id = db().execute("SELECT id FROM gebruiker WHERE naam=?", (f["naam"].strip(),)).fetchone()["id"]
                fout = sla_email_op(nieuw_id, f["email"])
                if fout:
                    flash("Gebruiker aangemaakt, maar het e-mailadres is niet opgeslagen: " + fout)
        except sqlite3.IntegrityError:
            flash("Deze naam bestaat al.")
        audit(f"gebruiker {f['naam']} aangemaakt")
        return redirect(url_for("beheer_gebruikers"))

    def geldig_email(adres):
        """Eenvoudige controle; een leeg adres is toegestaan (geen e-mail ingesteld)."""
        return adres == "" or (len(adres) <= 120 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", adres) is not None)

    def sla_email_op(uid, adres):
        adres = adres.strip().lower()
        if not geldig_email(adres):
            return "Dit is geen geldig e-mailadres."
        if adres and db().execute("SELECT 1 FROM gebruiker WHERE lower(email)=? AND id!=?", (adres, uid)).fetchone():
            return "Dit e-mailadres is al in gebruik bij een andere gebruiker."
        db().execute("UPDATE gebruiker SET email=? WHERE id=?", (adres, uid))
        audit(f"e-mailadres gebruiker-id {uid} {'ingesteld' if adres else 'verwijderd'}")
        return None

    @app.post("/account/email")
    def account_email():
        if not g.gebruiker:
            abort(403)
        fout = sla_email_op(g.gebruiker["id"], request.form.get("email", ""))
        flash(fout or "E-mailadres opgeslagen.")
        return redirect(url_for("account"))

    @app.post("/account/telefoon")
    def account_telefoon():
        """Een chauffeur vult zelf het nummer in waarop hij een sms bij een nieuwe opdracht wil krijgen (leeg = geen sms)."""
        if not g.gebruiker or g.gebruiker["rol"] != "chauffeur" or not sms_uit_aan("chauffeur"):
            abort(403)
        ruw = request.form.get("telefoon", "").strip()
        nr = sms_nummer(ruw) if ruw else ""
        if ruw and not nr:
            flash("Dit is geen geldig telefoonnummer.")
        else:
            db().execute("UPDATE gebruiker SET telefoon=? WHERE id=?", (nr, g.gebruiker["id"]))
            audit("telefoonnummer voor sms " + ("ingesteld" if nr else "verwijderd") + " (door de chauffeur zelf)")
            flash("Telefoonnummer opgeslagen. Je krijgt een sms bij een nieuwe opdracht." if nr else "Telefoonnummer verwijderd: je krijgt geen sms meer.")
        return redirect(url_for("account"))

    @app.post("/beheer/gebruikers/<int:uid>/email")
    @rol_vereist("beheerder")
    def gebruiker_email(uid):
        fout = sla_email_op(uid, request.form.get("email", ""))
        flash(fout or "E-mailadres opgeslagen.")
        return redirect(url_for("beheer_gebruikers"))

    def tijdelijk_wachtwoord():
        alfabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
        return "".join(secrets.choice(alfabet) for _ in range(12))

    @app.post("/beheer/gebruikers/selectie")
    @rol_vereist("beheerder")
    def gebruikers_selectie():
        actie = request.form.get("actie", "")
        ids = [i for i in request.form.getlist("uid", type=int) if i != g.gebruiker["id"]]
        if not ids:
            flash("Selecteer eerst één of meer gebruikers (jezelf kun je hier niet wijzigen).")
            return redirect(url_for("beheer_gebruikers"))
        marks = ",".join("?" * len(ids))
        gekozen = db().execute(f"SELECT u.*, r.nummer AS route_nummer FROM gebruiker u "
                               f"LEFT JOIN route r ON r.id=u.route_id WHERE u.id IN ({marks}) ORDER BY u.naam", ids).fetchall()
        if actie == "wachtwoord":
            uit = []
            for u in gekozen:
                ww = tijdelijk_wachtwoord()
                db().execute("UPDATE gebruiker SET hash=?, moet_wijzigen=1, sessie_versie=sessie_versie+1 WHERE id=?", (generate_password_hash(ww), u["id"]))
                uit.append((u["naam"], u["route_nummer"], ww))
            audit(f"selectie: {len(uit)} wachtwoorden opnieuw ingesteld")
            return (render_template("bulk.html", routes=routes(), resultaat=uit, overgeslagen=[],
                                    melding=f"{len(uit)} nieuwe tijdelijke wachtwoorden ingesteld."),
                    200, {"Cache-Control": "no-store"})
        if actie == "wijzig_verplicht":
            db().execute(f"UPDATE gebruiker SET moet_wijzigen=1, sessie_versie=sessie_versie+1 WHERE id IN ({marks})", ids)
            flash(f"{len(ids)} gebruiker(s) moeten hun wachtwoord wijzigen bij de volgende login.")
        elif actie == "reset2fa":
            db().execute(f"UPDATE gebruiker SET totp_geheim=NULL, totp_laatst=0, herstel='[]', sessie_versie=sessie_versie+1 WHERE id IN ({marks})", ids)
            flash(f"2FA gereset voor {len(ids)} gebruiker(s).")
        elif actie == "route":
            rid = request.form.get("route_id", type=int)
            if not db().execute("SELECT 1 FROM route WHERE id=?", (rid,)).fetchone():
                flash("Kies een route.")
                return redirect(url_for("beheer_gebruikers"))
            n = db().execute(f"UPDATE gebruiker SET route_id=?, sessie_versie=sessie_versie+1 WHERE rol='chauffeur' AND id IN ({marks})", [rid] + ids).rowcount
            flash(f"Route gewijzigd voor {n} chauffeur(s); anderen zijn overgeslagen.")
        elif actie == "verwijder":
            beheerders_over = db().execute(
                f"SELECT COUNT(*) c FROM gebruiker WHERE rol='beheerder' AND id NOT IN ({marks})", ids).fetchone()["c"]
            if beheerders_over < 1:
                flash("Je kunt niet alle beheerders verwijderen.")
                return redirect(url_for("beheer_gebruikers"))
            db().execute(f"DELETE FROM gebruiker WHERE id IN ({marks})", ids)
            flash(f"{len(ids)} gebruiker(s) verwijderd.")
        else:
            abort(400, "Onbekende actie")
        audit(f"selectie: {actie} voor {len(ids)} gebruiker(s)")
        return redirect(url_for("beheer_gebruikers"))

    @app.post("/beheer/gebruikers/wachtwoorden.xlsx")
    @rol_vereist("beheerder")
    def wachtwoorden_excel():
        from flask import send_file
        from openpyxl import Workbook
        from openpyxl.styles import Font
        try:
            rijen = json.loads(request.form.get("data", "[]"))[:500]
            rijen = [(str(n)[:80], "" if r is None else str(r)[:10], str(w)[:40]) for n, r, w in rijen]
        except (ValueError, TypeError):
            abort(400, "Ongeldige gegevens")
        wb = Workbook()
        ws = wb.active
        ws.title = "Tijdelijke wachtwoorden"
        ws.append(["Route", "Gebruikersnaam", "Tijdelijk wachtwoord", "Inloggen op"])
        for c in ws[1]:
            c.font = Font(bold=True)
        url = request.url_root.rstrip("/") + url_for("login")
        for n, r, w in rijen:
            ws.append([int(r) if r.isdigit() else r, n, w, url])
        for kol, breedte in zip("ABCD", (8, 22, 24, 40)):
            ws.column_dimensions[kol].width = breedte
        # wachtwoorden als tekst, zodat Excel er niets van maakt
        for rij in ws.iter_rows(min_row=2, min_col=3, max_col=3):
            rij[0].number_format = "@"
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        audit(f"wachtwoordenlijst gedownload ({len(rijen)} rijen)")
        resp = send_file(buf, as_attachment=True, download_name="tijdelijke-wachtwoorden.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/beheer/gebruikers/bulk", methods=["GET", "POST"])
    @rol_vereist("beheerder")
    def gebruikers_bulk():
        if request.method == "GET":
            return render_template("bulk.html", routes=routes(), resultaat=None)
        voorvoegsel = "".join(ch for ch in request.form.get("voorvoegsel", "route").strip() if ch.isalnum() or ch in "-_") or "route"
        gekozen = set(request.form.getlist("route_id", type=int))
        gemaakt, overgeslagen = [], []
        for r in routes():
            if r["id"] not in gekozen:
                continue
            naam = f"{voorvoegsel}{r['nummer']}"
            ww = tijdelijk_wachtwoord()
            try:
                db().execute("INSERT INTO gebruiker (naam,hash,rol,route_id,moet_wijzigen) VALUES (?,?,'chauffeur',?,1)",
                             (naam, generate_password_hash(ww), r["id"]))
                gemaakt.append((naam, r["nummer"], ww))
            except sqlite3.IntegrityError:
                overgeslagen.append(naam)
        audit(f"bulk: {len(gemaakt)} chauffeursaccounts aangemaakt")
        resp = render_template("bulk.html", routes=routes(), resultaat=gemaakt, overgeslagen=overgeslagen,
                               melding=f"{len(gemaakt)} accounts aangemaakt.")
        return resp, 200, {"Cache-Control": "no-store"}

    @app.post("/beheer/gebruikers/<int:uid>/verwijder")
    @rol_vereist("beheerder")
    def gebruiker_verwijder(uid):
        if uid == g.gebruiker["id"]:
            flash("Je kunt jezelf niet verwijderen.")
        else:
            db().execute("DELETE FROM gebruiker WHERE id=?", (uid,))
            audit(f"gebruiker-id {uid} verwijderd")
        return redirect(url_for("beheer_gebruikers"))

    # ---------- back-up ----------
    def backup_map():
        m = os.environ.get("SBL_BACKUP_DIR") or os.path.join(os.path.dirname(os.path.abspath(app.config["DATABASE"])), "backups")
        os.makedirs(m, mode=0o700, exist_ok=True)
        return m

    BACKUPNAAM = re.compile(r"sbl-auto-\d{8}-\d{6}\.db")

    def maak_backup(doelpad):
        """Consistente kopie van de database (veilig tijdens gebruik) met bestandsrechten 0600."""
        tmp = doelpad + ".tmp"
        bron = sqlite3.connect(app.config["DATABASE"], timeout=30)
        doel = sqlite3.connect(tmp)
        try:
            bron.backup(doel)
            doel.execute("PRAGMA journal_mode=DELETE")  # een back-up is één los bestand, zonder -wal/-shm
        finally:
            doel.close()
            bron.close()
        os.chmod(tmp, 0o600)
        os.replace(tmp, doelpad)

    def backups_lijst():
        m = backup_map()
        uit = []
        for n in sorted(os.listdir(m), reverse=True):
            if BACKUPNAAM.fullmatch(n):
                st = os.stat(os.path.join(m, n))
                uit.append({"naam": n, "grootte": st.st_size, "tijd": datetime.fromtimestamp(st.st_mtime, ZoneInfo(app.config["TIJDZONE"])).strftime("%Y-%m-%d %H:%M")})
        return uit

    def auto_backup(forceer=False):
        """Maakt hooguit één automatische back-up per dag (vanaf 03:00) en ruimt oude op. Veilig bij meerdere workers."""
        with sqlite3.connect(app.config["DATABASE"], timeout=30) as c:
            def inst(k, d=""):
                r = c.execute("SELECT value FROM instelling WHERE key=?", (k,)).fetchone()
                return r[0] if r else d
            if not forceer and inst("backup_auto", "1") != "1":
                return None
            tz = ZoneInfo(app.config["TIJDZONE"])
            nu_dt = datetime.now(tz)
            laatste = inst("laatste_backup")
            if not forceer and laatste:
                if laatste[:10] >= nu_dt.strftime("%Y-%m-%d") or nu_dt.hour < 3:
                    return None
            c.execute("INSERT OR IGNORE INTO instelling VALUES ('laatste_backup','')")
            if not c.execute("UPDATE instelling SET value=? WHERE key='laatste_backup' AND value=?",
                             (nu_dt.strftime("%Y-%m-%d %H:%M:%S"), laatste)).rowcount:
                return None  # een andere worker was ons voor
            c.commit()
            bewaar = max(1, int(inst("backup_bewaar", "14")))
        naam = "sbl-auto-" + nu_dt.strftime("%Y%m%d-%H%M%S") + ".db"
        try:
            maak_backup(os.path.join(backup_map(), naam))
            for oud in backups_lijst()[bewaar:]:
                os.remove(os.path.join(backup_map(), oud["naam"]))
            fout = ""
        except Exception as e:
            fout = f"{type(e).__name__}: {e}"
            app.logger.warning("Automatische back-up mislukt: %s", e)
        with sqlite3.connect(app.config["DATABASE"], timeout=30) as c:
            c.execute("INSERT INTO instelling VALUES ('backup_fout',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (fout,))
            c.execute("INSERT INTO audit (tijd, gebruiker, actie) VALUES (?,?,?)",
                      (nu(app), None, "automatische back-up " + ("mislukt: " + fout if fout else naam)))
        return None if fout else naam

    app.auto_backup = auto_backup

    @app.get("/beheer/backup")
    @rol_vereist("beheerder")
    def beheer_backup_pagina():
        return render_template("backup.html", lijst=backups_lijst(), map=backup_map(),
                               auto=instelling("backup_auto", "1") == "1", bewaar=instelling("backup_bewaar", "14"),
                               laatste=instelling("laatste_backup"), fout=instelling("backup_fout"))

    @app.post("/beheer/backup/instellingen")
    @rol_vereist("beheerder")
    def backup_instellingen():
        n = request.form.get("bewaar", type=int)
        if n is None or not 1 <= n <= 365:
            flash("Kies een aantal tussen 1 en 365 back-ups om te bewaren.")
        else:
            zet_instelling("backup_auto", "1" if request.form.get("auto") else "0")
            zet_instelling("backup_bewaar", n)
            audit("back-upinstellingen gewijzigd")
            flash("Back-upinstellingen opgeslagen.")
        return redirect(url_for("beheer_backup_pagina"))

    # ---------- managementrapportage ----------
    def bescheiden_per_bericht():
        """{bericht_id: [ {verkiezing, soort, categorie, aantal, volgorde}, ... ]} voor alle ingevulde stembescheiden."""
        uit = {}
        for r in db().execute("""SELECT a.bericht_id, v.naam AS verkiezing, s.naam AS soort, s.categorie, a.aantal,
                                        v.datum || printf('%06d', v.id) || printf('%06d', s.volgorde) AS volgorde
                                 FROM bescheiden_aantal a JOIN bescheiden_verkiezing v ON v.id=a.verkiezing_id
                                 JOIN bescheiden_soort s ON s.id=a.soort_id ORDER BY v.datum, v.id, s.volgorde, s.id"""):
            uit.setdefault(r["bericht_id"], []).append(dict(r))
        return uit

    def samenvat(lijst):
        """Korte tekst van ingevulde stembescheiden, bijvoorbeeld 'Raad: Transportbox 2, Tas 1 · Referendum: Transportbox 1'."""
        per = {}
        for x in lijst or []:
            per.setdefault(x["verkiezing"], []).append(f"{x['soort']} {x['aantal']}")
        if len(per) == 1:
            return ", ".join(next(iter(per.values())))
        return " · ".join(f"{v}: {', '.join(t)}" for v, t in per.items())

    def huidige_regels():
        besch = bescheiden_per_bericht()
        regels = [dict(r) for r in db().execute("""SELECT b.id AS bericht_id, b.status AS status, s.nummer AS nummer, COALESCE(s.naam,'') AS naam, r.nummer AS route_nummer,
                       b.ontvangen, b.onderweg_op AS toegewezen, b.geaccepteerd_op AS geaccepteerd, b.klaar_op AS klaar
                       FROM bericht b LEFT JOIN stembureau s ON s.id=b.stembureau_id LEFT JOIN route r ON r.id=b.route_id
                       ORDER BY b.ontvangen, b.id""")]
        for r in regels:
            r["bescheiden"] = besch.get(r["bericht_id"], [])
        return regels

    def storingen_sinds(tijd):
        if not tijd:
            return 0
        return db().execute("SELECT COUNT(*) c FROM audit WHERE actie LIKE 'gateway-storing%' AND tijd>=?", (tijd,)).fetchone()["c"]

    def verkiezing_vastleggen(naam, datum):
        regels = huidige_regels()
        if not regels:
            return None
        eerste = min((r["ontvangen"] for r in regels if r["ontvangen"]), default=None)
        cur = db().execute("INSERT INTO verkiezing (naam, datum, vastgelegd_op, storingen) VALUES (?,?,?,?)",
                           (naam[:80], datum, nu(app), storingen_sinds(eerste)))
        for r in regels:
            rc = db().execute("INSERT INTO verkiezing_regel (verkiezing_id, nummer, naam, route_nummer, ontvangen, toegewezen, geaccepteerd, klaar)"
                              " VALUES (?,?,?,?,?,?,?,?)", (cur.lastrowid, r["nummer"], r["naam"], r["route_nummer"], r["ontvangen"],
                                                            r["toegewezen"], r["geaccepteerd"], r["klaar"]))
            for x in r["bescheiden"]:
                db().execute("INSERT INTO verkiezing_bescheiden (verkiezing_id, regel_id, verkiezing_naam, soort_naam, categorie, volgorde, aantal)"
                             " VALUES (?,?,?,?,?,?,?)", (cur.lastrowid, rc.lastrowid, x["verkiezing"], x["soort"], x["categorie"],
                                                         x["volgorde"], x["aantal"]))
        audit(f"rapportage vastgelegd: {naam[:80]} ({len(regels)} berichten)")
        return cur.lastrowid

    def rapport_voor(vid):
        """Geeft (titel, rapport) voor 'huidig' of een vastgelegde verkiezing; None als die niet bestaat."""
        if vid == "huidig":
            regels = huidige_regels()
            eerste = min((r["ontvangen"] for r in regels if r["ontvangen"]), default=None)
            return "Huidige gegevens", rapport.maak_rapport(regels, storingen_sinds(eerste), dagwissel_uur())
        v = db().execute("SELECT * FROM verkiezing WHERE id=?", (vid,)).fetchone() if str(vid).isdigit() else None
        if not v:
            return None
        regels = [dict(r) for r in db().execute("SELECT id AS regel_id, nummer, naam, route_nummer, ontvangen, toegewezen, geaccepteerd, klaar "
                                                "FROM verkiezing_regel WHERE verkiezing_id=? ORDER BY ontvangen, id", (v["id"],))]
        besch = {}
        for x in db().execute("SELECT regel_id, verkiezing_naam AS verkiezing, soort_naam AS soort, categorie, aantal, volgorde "
                              "FROM verkiezing_bescheiden WHERE verkiezing_id=? ORDER BY id", (v["id"],)):
            besch.setdefault(x["regel_id"], []).append(dict(x))
        for r in regels:
            r["bescheiden"] = besch.get(r["regel_id"], [])
        return f"{v['naam']} ({v['datum']})", rapport.maak_rapport(regels, v["storingen"], dagwissel_uur())

    @app.get("/rapportage")
    @rol_vereist("beheerder", "coordinator")
    def rapportage():
        lijst = db().execute("SELECT v.*, (SELECT COUNT(*) FROM verkiezing_regel x WHERE x.verkiezing_id=v.id) AS aantal "
                             "FROM verkiezing v ORDER BY v.datum DESC, v.id DESC").fetchall()
        n = db().execute("SELECT COUNT(*) c FROM bericht").fetchone()["c"]
        return render_template("rapportage_lijst.html", lijst=lijst, n=n, vandaag=nu(app)[:10])

    @app.post("/rapportage/vastleggen")
    @rol_vereist("beheerder")
    def rapportage_vastleggen():
        naam = request.form.get("naam", "").strip()
        datum = request.form.get("datum", "").strip()
        if not naam or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", datum):
            flash("Geef een naam en een datum op.")
            return redirect(url_for("rapportage"))
        vid = verkiezing_vastleggen(naam, datum)
        if vid is None:
            flash("Er zijn nog geen berichten om vast te leggen.")
            return redirect(url_for("rapportage"))
        flash("Rapportage vastgelegd. Je kunt nu eventueel opruimen.")
        return redirect(url_for("rapportage_toon", vid=vid))

    @app.get("/rapportage/<vid>")
    @rol_vereist("beheerder", "coordinator")
    def rapportage_toon(vid):
        r = rapport_voor(vid)
        if r is None:
            abort(404)
        return render_template("rapportage.html", titel=r[0], r=r[1], vid=vid, duur=rapport.duur)

    @app.post("/rapportage/<int:vid>/verwijder")
    @rol_vereist("beheerder")
    def rapportage_verwijder(vid):
        v = db().execute("SELECT naam FROM verkiezing WHERE id=?", (vid,)).fetchone()
        if v:
            db().execute("DELETE FROM verkiezing WHERE id=?", (vid,))
            audit(f"rapportage verwijderd: {v['naam']}")
        return redirect(url_for("rapportage"))

    @app.get("/rapportage/<vid>/excel")
    @rol_vereist("beheerder", "coordinator")
    def rapportage_excel(vid):
        from flask import send_file
        from openpyxl import Workbook
        from openpyxl.styles import Font
        x = rapport_voor(vid)
        if x is None:
            abort(404)
        titel, r = x
        d = rapport.duur
        wb = Workbook()
        ws = wb.active
        ws.title = "Samenvatting"
        rijen = [("Rapportage", titel), ("Berichten", r["berichten"]), ("Herkend", r["herkend"]), ("Niet herkend", r["onbekend"]),
                 ("Klaar", r["klaar"]), ("Nog open", r["open"]), ("Stembureaus met melding", r["stembureaus"]),
                 ("Stembureaus klaar", r["stembureaus_klaar"]), ("Stembureaus met meer dan één melding", r["stembureaus_dubbel"]),
                 ("Eerste bericht ontvangen", r["eerste_ontvangen"] or ""), ("Laatste klaar", r["laatste_klaar"] or ""),
                 ("Totale looptijd", d(r["looptijd"])), ("Gateway-storingen", r["storingen"]), ("", "")]
        for naam, k in (("Ontvangen tot toegewezen", "wacht"), ("Toegewezen tot klaar", "rit"), ("Ontvangen tot klaar", "totaal"),
                        ("Toegewezen tot geaccepteerd", "accept")):
            st = r[k]
            rijen += [(naam + " – gemiddeld", d(st["gem"])), (naam + " – mediaan", d(st["mediaan"])),
                      (naam + " – langste", d(st["max"])), (naam + " – kortste", d(st["min"]))]
        for rij in rijen:
            ws.append(list(rij))
        ws.column_dimensions["A"].width = 46
        ws.column_dimensions["B"].width = 30
        for c in ws["A"]:
            c.font = Font(bold=True)

        def blad(naam, kop, rijen_, breedtes):
            w = wb.create_sheet(naam)
            w.append(kop)
            for c in w[1]:
                c.font = Font(bold=True)
            for rij in rijen_:
                w.append(rij)
            for kol, b in zip("ABCDEFGHIJ", breedtes):
                w.column_dimensions[kol].width = b
            w.freeze_panes = "A2"
        blad("Per stembureau", ["Nummer", "Naam", "Route", "Meldingen", "Ontvangen", "Toegewezen", "Klaar", "Wachttijd (min)", "Toegewezen tot klaar (min)", "Totaal (min)"],
             [[s["nummer"], s["naam"], s["route"], s["meldingen"], s["ontvangen"] or "", s["toegewezen"] or "", s["klaar"] or "",
               round(s["wacht"] / 60, 1) if s["wacht"] is not None else "", round(s["rit"] / 60, 1) if s["rit"] is not None else "",
               round(s["totaal"] / 60, 1) if s["totaal"] is not None else ""] for s in r["alle_stembureaus"]],
             (10, 28, 8, 11, 20, 20, 20, 16, 26, 13))
        blad("Per route", ["Route", "Berichten", "Klaar", "Gem. toegewezen tot klaar (min)", "Langste (min)"],
             [[x["route"], x["berichten"], x["klaar"], round(x["rit"]["gem"] / 60, 1) if x["rit"]["gem"] is not None else "",
               round(x["rit"]["max"] / 60, 1) if x["rit"]["max"] is not None else ""] for x in r["per_route"]], (8, 11, 8, 32, 15))
        blad("Per uur", ["Uur", "Ontvangen", "Klaar"], [[f"{u['uur']:02d}:00", u["ontvangen"], u["klaar"]] for u in r["per_uur"]], (9, 11, 8))
        if r["bescheiden"]:
            bs = r["bescheiden"]
            blad("Stembescheiden totaal", ["Verkiezing", "Soort", "Categorie", "Totaal", "Stembureaus"],
                 [[t["verkiezing"], t["soort"], t["categorie"], t["totaal"], t["stembureaus"]] for t in bs["totalen"]], (28, 28, 14, 10, 13))
            blad("Stembescheiden per route", ["Route"] + [f"{k['verkiezing']} – {k['soort']}" for k in bs["kolommen"]],
                 [[x["route"]] + x["waarden"] for x in bs["per_route"]], (8,) + (22,) * 9)
            blad("Stembescheiden per stembureau", ["Nummer", "Naam", "Route", "Verkiezing", "Soort", "Aantal"],
                 [[x["nummer"], x["naam"], x["route"], x["verkiezing"], x["soort"], x["aantal"]] for x in bs["regels"]], (10, 28, 8, 28, 28, 9))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        audit(f"rapportage gedownload: {titel}")
        resp = send_file(buf, as_attachment=True, download_name="rapportage.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- opruimen na de verkiezing ----------
    def opruim_aantallen():
        c = db()
        return {
            "berichten": c.execute("SELECT COUNT(*) c FROM bericht").fetchone()["c"],
            "chauffeurs": c.execute("SELECT COUNT(*) c FROM gebruiker WHERE rol='chauffeur'").fetchone()["c"],
            "logboek": c.execute("SELECT COUNT(*) c FROM audit").fetchone()["c"],
            "backups": len(backups_lijst()),
            "stembureaus": c.execute("SELECT COUNT(*) c FROM stembureau").fetchone()["c"],
        }

    @app.get("/beheer/opruimen")
    @rol_vereist("beheerder")
    def beheer_opruimen():
        return render_template("opruimen.html", n=opruim_aantallen())

    @app.post("/beheer/opruimen")
    @rol_vereist("beheerder")
    def beheer_opruimen_uitvoeren():
        keuze = [k for k in ("berichten", "chauffeurs", "stembureaus", "logboek", "backups") if request.form.get(k)]
        if not keuze:
            flash("Kies minstens één onderdeel om op te ruimen.")
            return redirect(url_for("beheer_opruimen"))
        if request.form.get("bevestig", "").strip() != "OPRUIMEN":
            flash("Typ OPRUIMEN om te bevestigen. Er is niets gewist.")
            return redirect(url_for("beheer_opruimen"))
        c = db()
        vastleg = request.form.get("vastleg_naam", "").strip()
        if vastleg and "berichten" in keuze:
            if verkiezing_vastleggen(vastleg, nu(app)[:10]) is None:
                flash("Er zijn geen berichten om vast te leggen; er is niets gewist.")
                return redirect(url_for("beheer_opruimen"))
        veiligheid = None
        if "backups" not in keuze:
            c.commit()
            veiligheid = auto_backup(forceer=True)
            if not veiligheid:
                flash("Er kon geen back-up vooraf worden gemaakt; er is niets gewist.")
                return redirect(url_for("beheer_opruimen"))
        n = {}
        if "berichten" in keuze:
            n["berichten"] = c.execute("DELETE FROM bericht").rowcount
            c.execute("DELETE FROM route_melding")
        if "chauffeurs" in keuze:
            n["chauffeurs"] = c.execute("DELETE FROM gebruiker WHERE rol='chauffeur'").rowcount
        if "stembureaus" in keuze:
            n["stembureaus"] = c.execute("DELETE FROM stembureau").rowcount
        if "logboek" in keuze:
            n["logboek"] = c.execute("DELETE FROM audit").rowcount
        if "backups" in keuze:
            m = backup_map()
            k = 0
            for b in backups_lijst():
                os.remove(os.path.join(m, b["naam"]))
                k += 1
            n["backups"] = k
        audit("opgeruimd: " + ", ".join(f"{k} {v}" for k, v in n.items()))
        flash("Opgeruimd: " + ", ".join(f"{v} {k}" for k, v in n.items()) + "." +
              (f" Back-up vooraf: {veiligheid}; verwijder die later als ook die weg moet." if veiligheid else ""))
        return redirect(url_for("beheer_opruimen"))

    @app.post("/beheer/backup/nu")
    @rol_vereist("beheerder")
    def backup_nu():
        db().commit()
        naam = auto_backup(forceer=True)
        flash(f"Back-up gemaakt: {naam}" if naam else "Back-up maken is mislukt; zie het logboek.")
        return redirect(url_for("beheer_backup_pagina"))

    @app.post("/beheer/backup/download")
    @rol_vereist("beheerder")
    def backup_download():
        import tempfile
        from flask import send_file
        db().commit()
        fd, pad = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        maak_backup(pad)
        audit("back-up gedownload")
        db().commit()
        naam = "sbl-backup-" + nu(app).replace(" ", "_").replace(":", "") + ".db"
        resp = send_file(pad, as_attachment=True, download_name=naam, mimetype="application/octet-stream")
        resp.call_on_close(lambda: os.path.exists(pad) and os.remove(pad))
        return resp

    @app.post("/beheer/backup/bestand/<naam>")
    @rol_vereist("beheerder")
    def backup_bestand_download(naam):
        from flask import send_file
        if not BACKUPNAAM.fullmatch(naam) or not os.path.exists(os.path.join(backup_map(), naam)):
            abort(404)
        audit(f"back-upbestand gedownload: {naam}")
        return send_file(os.path.join(backup_map(), naam), as_attachment=True, download_name=naam)

    def herstel_uit_pad(pad):
        """Controleert een back-upbestand en vervangt de huidige database. Geeft een foutmelding of None."""
        bron = sqlite3.connect(pad)
        try:
            ok = bron.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tabellen = {r[0] for r in bron.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            ok = ok and {"route", "stembureau", "bericht", "gebruiker", "instelling"} <= tabellen
            ok = ok and bron.execute("SELECT COUNT(*) FROM gebruiker WHERE rol='beheerder'").fetchone()[0] > 0
        except sqlite3.DatabaseError:
            ok = False
        if not ok:
            bron.close()
            return "Dit is geen geldig back-upbestand (of er staat geen beheerder in)."
        db().commit()
        doel = sqlite3.connect(app.config["DATABASE"], timeout=30)
        bron.backup(doel)
        bron.close()
        migreer(doel)
        doel.execute("INSERT INTO instelling VALUES ('secret_key', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (app.config["SECRET_KEY"],))
        doel.execute("UPDATE gebruiker SET sessie_versie=sessie_versie+1")  # alle sessies vervallen
        doel.execute("INSERT INTO audit (tijd, gebruiker, actie) VALUES (?,?,?)",
                     (nu(app), session.get("naam"), "back-up hersteld"))
        doel.commit()
        doel.close()
        return None

    @app.post("/beheer/backup/herstel")
    @rol_vereist("beheerder")
    def backup_herstel():
        import tempfile
        f = request.files.get("bestand")
        opgeslagen = request.form.get("opgeslagen", "")
        if request.form.get("bevestig", "").strip().upper() != "HERSTEL" or not (f or opgeslagen):
            flash("Kies een bestand en typ HERSTEL om te bevestigen.")
            return redirect(url_for("beheer_backup_pagina"))
        if opgeslagen:
            if not BACKUPNAAM.fullmatch(opgeslagen) or not os.path.exists(os.path.join(backup_map(), opgeslagen)):
                abort(404)
            fout = herstel_uit_pad(os.path.join(backup_map(), opgeslagen))
        else:
            fd, pad = tempfile.mkstemp(suffix=".db")
            os.close(fd)
            try:
                f.save(pad)
                fout = herstel_uit_pad(pad)
            finally:
                os.remove(pad)
        if fout:
            flash(fout)
            return redirect(url_for("beheer_backup_pagina"))
        session.clear()
        flash("Back-up hersteld. Log opnieuw in.")
        return redirect(url_for("login"))

    # ---------- overzichtsscherm (wand) ----------
    def scherm_toegang():
        """Ingelogd als beheerder/coördinator, of met de geheime schermsleutel in de URL."""
        gb = g.get("gebruiker")
        if gb and gb["rol"] in ("beheerder", "coordinator"):
            return True
        sl = instelling("scherm_sleutel")
        return bool(sl) and secrets.compare_digest(request.args.get("sleutel", ""), sl)

    def minuten_sinds(tekst):
        if not tekst:
            return 0
        tz = ZoneInfo(app.config["TIJDZONE"])
        t = datetime.strptime(tekst, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
        return max(0, int((datetime.now(tz) - t).total_seconds() // 60))

    def voortgang():
        """Tellers over alle gegevens sinds de laatste opruiming: hoeveel stembureaus hebben zich gemeld, zijn opgehaald
        en zijn aangekomen. Na een verkiezing leg je die vast en ruim je op, zodat je schoon begint; een dag-grens is dus niet nodig."""
        c = db()
        totaal = c.execute("SELECT COUNT(*) n FROM stembureau").fetchone()["n"]
        gemeld = {r["stembureau_id"] for r in c.execute(
            "SELECT stembureau_id FROM bericht WHERE stembureau_id IS NOT NULL")}
        opgehaald = {r["stembureau_id"] for r in c.execute(
            "SELECT stembureau_id FROM bericht WHERE status='klaar' AND stembureau_id IS NOT NULL")}
        uit = {"totaal": totaal, "gemeld": len(gemeld), "opgehaald": len(opgehaald), "aangekomen": None}
        sets = {"gemeld": gemeld, "opgehaald": opgehaald}
        if ontvangst_aan():
            sets["aangekomen"] = {r["stembureau_id"] for r in c.execute(
                """SELECT b.stembureau_id FROM ontvangst o JOIN bericht b ON b.id=o.bericht_id
                   WHERE b.stembureau_id IS NOT NULL""")}
            uit["aangekomen"] = len(sets["aangekomen"])
        alle = [(r["id"], {"nr": r["nummer"], "naam": r["naam"]}) for r in c.execute("SELECT id, nummer, naam FROM stembureau ORDER BY nummer")]
        uit["lijsten"] = {k: {"gedaan": [x for i, x in alle if i in s], "nog": [x for i, x in alle if i not in s]} for k, s in sets.items()}
        return uit

    def scherm_gegevens():
        drempel = max(1, int(instelling("scherm_drempel", "15")))
        drempel_acc = max(1, int(instelling("accepteer_drempel", "5")))
        nieuw = [{"nr": r["nummer"], "naam": r["naam"] or "onbekend bericht", "min": minuten_sinds(r["ontvangen"])}
                 for r in db().execute("""SELECT b.ontvangen, s.nummer, s.naam FROM bericht b
                                          LEFT JOIN stembureau s ON s.id=b.stembureau_id
                                          WHERE b.status='nieuw' ORDER BY b.ontvangen""")]
        per_route = {}
        for r in db().execute("""SELECT b.route_id, b.onderweg_op, b.status, s.nummer, s.naam FROM bericht b
                                 LEFT JOIN stembureau s ON s.id=b.stembureau_id
                                 WHERE b.status IN ('toegewezen','onderweg') ORDER BY b.onderweg_op"""):
            per_route.setdefault(r["route_id"], []).append(
                {"nr": r["nummer"], "naam": r["naam"] or "", "min": minuten_sinds(r["onderweg_op"]),
                 "wacht": r["status"] == "toegewezen"})
        routes_uit = []
        for r in routes():
            items = per_route.get(r["id"], [])
            langste = max([i["min"] for i in items], default=0)
            niveau = "leeg" if not items else ("rood" if langste >= 2 * drempel else "oranje" if langste >= drempel else "groen")
            wacht_min = max([i["min"] for i in items if i["wacht"]], default=0)
            if wacht_min >= 2 * drempel_acc:
                niveau = "rood"
            elif wacht_min >= drempel_acc and niveau != "rood":
                niveau = "oranje"
            routes_uit.append({"nummer": r["nummer"], "open": items, "langste": langste, "niveau": niveau})
        vandaag = werkdag(nu(app))
        klaar = sum(1 for r in db().execute("SELECT klaar_op FROM bericht WHERE status='klaar' AND klaar_op>=?",
                                           ((datetime.now(ZoneInfo(app.config["TIJDZONE"])) - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),))
                    if werkdag(r["klaar_op"]) == vandaag)
        nieuwste = db().execute("SELECT COALESCE(MAX(id),0) m FROM bericht").fetchone()["m"]
        return {"tijd": nu(app)[11:16], "storing": gateway_storing(), "nieuw": nieuw, "nieuwste": nieuwste,
                "geluid": instelling("geluid_nieuw", "1") == "1", "routes": routes_uit,
                "klaar_vandaag": klaar, "drempel": drempel, "voortgang": voortgang(),
                "wachtend_nieuw_niveau": ("rood" if nieuw and nieuw[0]["min"] >= drempel else "oranje" if nieuw else "leeg")}

    @app.get("/scherm")
    def scherm():
        if not scherm_toegang():
            return redirect(url_for("login", next="/scherm"))
        return render_template("scherm.html", sleutel=request.args.get("sleutel", ""))

    @app.get("/scherm/data.json")
    def scherm_data():
        if not scherm_toegang():
            abort(403)
        resp = jsonify(scherm_gegevens())
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/beheer/werkwijze")
    @rol_vereist("beheerder")
    def beheer_werkwijze():
        aan = "1" if request.form.get("accepteren_verplicht") else "0"
        zet_instelling("accepteren_verplicht", aan)
        zet_instelling("geluid_nieuw", "1" if request.form.get("geluid_nieuw") else "0")
        zet_instelling("rijvolgorde", "1" if request.form.get("rijvolgorde") else "0")
        zet_instelling("melding_chauffeur", "1" if request.form.get("melding_chauffeur") else "0")
        d = request.form.get("accepteer_drempel", type=int)
        if d and 1 <= d <= 120:
            zet_instelling("accepteer_drempel", d)
        if aan == "0":  # openstaande opdrachten die nog op acceptatie wachten gaan gewoon door
            db().execute("UPDATE bericht SET status='onderweg' WHERE status='toegewezen'")
        audit(f"acceptatie door chauffeur {'aan' if aan == '1' else 'uit'}, rijvolgorde {'aan' if request.form.get('rijvolgorde') else 'uit'}")
        flash("Werkwijze opgeslagen.")
        return redirect(url_for("beheer_chauffeurs"))

    @app.post("/beheer/telefoon")
    @rol_vereist("beheerder")
    def beheer_telefoon():
        tonen = "1" if request.form.get("telefoon_tonen") else "0"
        zet_instelling("telefoon_tonen", tonen)
        audit(f"telefoonnummers van voorzitters {'tonen' if tonen == '1' else 'verbergen'}")
        flash("Instelling opgeslagen.")
        return redirect(url_for("beheer_stembureaus"))

    @app.post("/beheer/scherm")
    @rol_vereist("beheerder")
    def beheer_scherm():
        actie = request.form.get("actie")
        if actie == "nieuw":
            zet_instelling("scherm_sleutel", secrets.token_urlsafe(24))
            audit("schermsleutel aangemaakt")
        elif actie == "uit":
            zet_instelling("scherm_sleutel", "")
            audit("schermsleutel ingetrokken")
        d = request.form.get("drempel", type=int)
        if d and 1 <= d <= 600:
            zet_instelling("scherm_drempel", d)
        flash("Instellingen voor het overzichtsscherm opgeslagen.")
        return redirect(url_for("beheer_koppelingen"))

    # ---------- e-mail en wachtwoord vergeten ----------
    MAILVELDEN = (("host", "SBL_SMTP_HOST", ""), ("poort", "SBL_SMTP_POORT", "587"),
                  ("beveiliging", "SBL_SMTP_BEVEILIGING", "starttls"), ("gebruiker", "SBL_SMTP_GEBRUIKER", ""),
                  ("wachtwoord", "SBL_SMTP_WACHTWOORD", ""), ("van", "SBL_SMTP_VAN", ""),
                  ("publieke_url", "SBL_PUBLIEKE_URL", ""))

    def mail_config():
        """Omgevingsvariabelen gaan voor op de instellingen in de database."""
        return {k: os.environ.get(env) or instelling("smtp_" + k, d) for k, env, d in MAILVELDEN}

    def mail_ingesteld():
        c = mail_config()
        return bool(c["host"] and c["van"] and c["publieke_url"].startswith(("http://", "https://")))

    @app.context_processor
    def mail_context():
        return {"mail_ingesteld": mail_ingesteld()}

    def verstuur_op_achtergrond(aan, onderwerp, tekst):
        cfg = mail_config()

        def werk():
            try:
                mail.stuur(cfg, aan, onderwerp, tekst)
            except mail.MailFout as e:
                app.logger.warning("Mail naar gebruiker mislukt: %s", e)
        if app.config.get("TESTING"):
            werk()
        else:
            threading.Thread(target=werk, daemon=True).start()

    def token_hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @app.route("/wachtwoord-vergeten", methods=["GET", "POST"])
    def wachtwoord_vergeten():
        if not mail_ingesteld():
            abort(404)
        if request.method == "POST":
            adres = request.form.get("email", "").strip().lower()
            nu_ts = time.time()
            db().execute("DELETE FROM login_poging WHERE tijd<?", (nu_ts - 900,))
            sleutels = ("reset-ip:" + (request.remote_addr or ""), "reset:" + adres)
            if db().execute("SELECT COUNT(*) c FROM login_poging WHERE sleutel IN (?,?)", sleutels).fetchone()["c"] >= 5:
                flash("Te veel aanvragen. Probeer het over 15 minuten opnieuw.")
                return render_template("vergeten.html"), 429
            for k in sleutels:
                db().execute("INSERT INTO login_poging (tijd, sleutel) VALUES (?,?)", (nu_ts, k))
            u = db().execute("SELECT * FROM gebruiker WHERE lower(email)=? AND email!=''", (adres,)).fetchone()
            if u:
                token = secrets.token_urlsafe(32)
                db().execute("DELETE FROM herstel_token WHERE gebruiker_id=?", (u["id"],))
                db().execute("INSERT INTO herstel_token (gebruiker_id, hash, verloopt) VALUES (?,?,?)",
                             (u["id"], token_hash(token), nu_ts + 3600))
                db().commit()
                link = mail_config()["publieke_url"].rstrip("/") + url_for("wachtwoord_herstel", token=token)
                verstuur_op_achtergrond(u["email"], "SBL Portaal: wachtwoord opnieuw instellen",
                                        f"Hallo {u['naam']},\n\nVia deze link kies je een nieuw wachtwoord (één uur geldig, "
                                        f"één keer te gebruiken):\n\n{link}\n\nHeb je dit niet aangevraagd? Dan kun je deze "
                                        f"e-mail negeren; je wachtwoord blijft ongewijzigd.\n")
                audit(f"wachtwoordherstel aangevraagd voor gebruiker-id {u['id']}")
            return render_template("vergeten.html", verzonden=True)  # zelfde antwoord, ook bij onbekend adres
        return render_template("vergeten.html")

    @app.route("/wachtwoord-herstel/<token>", methods=["GET", "POST"])
    def wachtwoord_herstel(token):
        rij = db().execute("SELECT * FROM herstel_token WHERE hash=? AND verloopt>?",
                           (token_hash(token), time.time())).fetchone()
        if not rij:
            return render_template("melding.html", tekst="Deze link is ongeldig of verlopen. Vraag een nieuwe aan."), 410
        if request.method == "POST":
            nieuw = request.form.get("nieuw", "")
            if len(nieuw) < 10 or nieuw != request.form.get("nieuw2"):
                flash("Minimaal 10 tekens, en beide velden moeten gelijk zijn.")
            else:
                db().execute("UPDATE gebruiker SET hash=?, moet_wijzigen=0, sessie_versie=sessie_versie+1 WHERE id=?",
                             (generate_password_hash(nieuw), rij["gebruiker_id"]))
                db().execute("DELETE FROM herstel_token WHERE gebruiker_id=?", (rij["gebruiker_id"],))
                db().execute("DELETE FROM login_poging WHERE sleutel=(SELECT 'n:' || lower(naam) FROM gebruiker WHERE id=?)",
                             (rij["gebruiker_id"],))
                audit(f"wachtwoord hersteld via e-mail voor gebruiker-id {rij['gebruiker_id']}")
                flash("Wachtwoord ingesteld. Log nu in (2FA blijft gelden).")
                return redirect(url_for("login"))
        return render_template("herstel.html")

    @app.post("/beheer/mail")
    @rol_vereist("beheerder")
    def beheer_mail():
        f = request.form
        bev = f.get("beveiliging", "starttls")
        poort = f.get("poort", type=int)
        van = f.get("van", "").strip()
        url = f.get("publieke_url", "").strip()
        if bev not in mail.BEVEILIGING or (poort is not None and not 1 <= poort <= 65535) or (van and not geldig_email(van)) \
                or (url and not url.startswith(("http://", "https://"))):
            flash("Controleer de mailinstellingen (poort, beveiliging, afzenderadres, webadres).")
            return redirect(url_for("beheer_koppelingen"))
        zet_instelling("smtp_host", f.get("host", "").strip())
        zet_instelling("smtp_poort", poort or 587)
        zet_instelling("smtp_beveiliging", bev)
        zet_instelling("smtp_gebruiker", f.get("gebruiker", "").strip())
        if f.get("wachtwoord"):
            zet_instelling("smtp_wachtwoord", f["wachtwoord"])
        elif f.get("wachtwoord_wissen"):
            zet_instelling("smtp_wachtwoord", "")
        zet_instelling("smtp_van", van)
        zet_instelling("smtp_publieke_url", url.rstrip("/"))
        audit("mailinstellingen gewijzigd")
        if f.get("testmail"):
            aan = g.gebruiker["email"]
            if not aan:
                flash("Instellingen opgeslagen. Vul eerst je eigen e-mailadres in (Mijn account) om een testmail te kunnen ontvangen.")
            else:
                try:
                    mail.stuur(mail_config(), aan, "SBL Portaal: testmail", "Dit is een testmail van het SBL Portaal. De mailinstellingen werken.")
                    flash(f"Instellingen opgeslagen. Testmail verstuurd naar {aan}.")
                except mail.MailFout as e:
                    flash(f"Instellingen opgeslagen, maar de testmail is mislukt: {e}")
        else:
            flash("Mailinstellingen opgeslagen.")
        return redirect(url_for("beheer_koppelingen"))

    @app.get("/beheer/audit")
    @rol_vereist("beheerder")
    def beheer_audit():
        gekozen = request.args.get("type", "")
        rows = []
        for r in db().execute("SELECT * FROM audit ORDER BY id DESC LIMIT 5000"):
            t = audit_type(r["actie"])
            if gekozen and t != gekozen:
                continue
            rows.append({"tijd": r["tijd"], "gebruiker": r["gebruiker"], "actie": r["actie"], "type": t})
            if len(rows) >= 200:
                break
        return render_template("audit.html", rows=rows, types=AUDIT_TYPES, gekozen=gekozen)

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        if app.config.get("SESSION_COOKIE_SECURE"):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if not request.path.startswith("/static/"):
            resp.headers.setdefault("Cache-Control", "no-store")  # geen persoonsgegevens in de browsercache
        return resp

    return app
