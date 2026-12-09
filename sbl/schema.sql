CREATE TABLE IF NOT EXISTS route (
  id INTEGER PRIMARY KEY, nummer INTEGER UNIQUE NOT NULL, naam TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS stembureau (
  id INTEGER PRIMARY KEY, nummer INTEGER UNIQUE NOT NULL, naam TEXT NOT NULL DEFAULT '',
  adres TEXT NOT NULL DEFAULT '', telefoon TEXT NOT NULL DEFAULT '',
  route_id INTEGER REFERENCES route(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS bericht (
  id INTEGER PRIMARY KEY, stembureau_id INTEGER REFERENCES stembureau(id) ON DELETE SET NULL,
  tekst TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'nieuw',
  route_id INTEGER REFERENCES route(id) ON DELETE SET NULL,
  ontvangen TEXT NOT NULL, onderweg_op TEXT, klaar_op TEXT
);
CREATE TABLE IF NOT EXISTS gebruiker (
  id INTEGER PRIMARY KEY, naam TEXT UNIQUE NOT NULL, hash TEXT NOT NULL,
  rol TEXT NOT NULL CHECK (rol IN ('beheerder','coordinator','chauffeur','ontvanger')),
  route_id INTEGER REFERENCES route(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS instelling (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, tijd TEXT NOT NULL, gebruiker TEXT, actie TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_poging (
  id INTEGER PRIMARY KEY, tijd REAL NOT NULL, sleutel TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS herstel_token (
  id INTEGER PRIMARY KEY, gebruiker_id INTEGER NOT NULL REFERENCES gebruiker(id) ON DELETE CASCADE,
  hash TEXT UNIQUE NOT NULL, verloopt REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS route_melding (
  id INTEGER PRIMARY KEY, route_id INTEGER NOT NULL REFERENCES route(id) ON DELETE CASCADE,
  tekst TEXT NOT NULL, tijd REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS verkiezing (
  id INTEGER PRIMARY KEY, naam TEXT NOT NULL, datum TEXT NOT NULL, vastgelegd_op TEXT NOT NULL,
  storingen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS verkiezing_regel (
  id INTEGER PRIMARY KEY, verkiezing_id INTEGER NOT NULL REFERENCES verkiezing(id) ON DELETE CASCADE,
  nummer INTEGER, naam TEXT NOT NULL DEFAULT '', route_nummer INTEGER,
  ontvangen TEXT, toegewezen TEXT, geaccepteerd TEXT, klaar TEXT
);
CREATE TABLE IF NOT EXISTS bescheiden_soort (
  id INTEGER PRIMARY KEY, naam TEXT NOT NULL, categorie TEXT NOT NULL DEFAULT 'overig',
  standaard INTEGER NOT NULL DEFAULT 0, actief INTEGER NOT NULL DEFAULT 1, volgorde INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bescheiden_verkiezing (
  id INTEGER PRIMARY KEY, naam TEXT NOT NULL, datum TEXT NOT NULL, actief INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bescheiden_verkiezing_stembureau (
  verkiezing_id INTEGER NOT NULL REFERENCES bescheiden_verkiezing(id) ON DELETE CASCADE,
  stembureau_id INTEGER NOT NULL REFERENCES stembureau(id) ON DELETE CASCADE,
  PRIMARY KEY (verkiezing_id, stembureau_id)
);
CREATE TABLE IF NOT EXISTS bescheiden_verkiezing_soort (
  verkiezing_id INTEGER NOT NULL REFERENCES bescheiden_verkiezing(id) ON DELETE CASCADE,
  soort_id INTEGER NOT NULL REFERENCES bescheiden_soort(id) ON DELETE CASCADE,
  PRIMARY KEY (verkiezing_id, soort_id)
);
CREATE TABLE IF NOT EXISTS bescheiden_aantal (
  bericht_id INTEGER NOT NULL REFERENCES bericht(id) ON DELETE CASCADE,
  verkiezing_id INTEGER NOT NULL REFERENCES bescheiden_verkiezing(id) ON DELETE CASCADE,
  soort_id INTEGER NOT NULL REFERENCES bescheiden_soort(id) ON DELETE CASCADE,
  aantal INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bericht_id, verkiezing_id, soort_id)
);
CREATE TABLE IF NOT EXISTS verkiezing_bescheiden (
  id INTEGER PRIMARY KEY, verkiezing_id INTEGER NOT NULL REFERENCES verkiezing(id) ON DELETE CASCADE,
  regel_id INTEGER NOT NULL, verkiezing_naam TEXT NOT NULL, soort_naam TEXT NOT NULL, categorie TEXT NOT NULL DEFAULT 'overig',
  volgorde TEXT NOT NULL DEFAULT '', aantal INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ontvangst (
  bericht_id INTEGER PRIMARY KEY REFERENCES bericht(id) ON DELETE CASCADE,
  ontvangen_op TEXT NOT NULL, door TEXT, opmerking TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ontvangst_aantal (
  bericht_id INTEGER NOT NULL REFERENCES bericht(id) ON DELETE CASCADE,
  verkiezing_id INTEGER NOT NULL REFERENCES bescheiden_verkiezing(id) ON DELETE CASCADE,
  soort_id INTEGER NOT NULL REFERENCES bescheiden_soort(id) ON DELETE CASCADE,
  aantal INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bericht_id, verkiezing_id, soort_id)
);

CREATE TABLE IF NOT EXISTS sms_uit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, aan TEXT NOT NULL DEFAULT '', tekst TEXT NOT NULL DEFAULT '',
  soort TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'wacht',
  aangemaakt REAL NOT NULL, lease REAL NOT NULL DEFAULT 0, fout TEXT NOT NULL DEFAULT ''
);
