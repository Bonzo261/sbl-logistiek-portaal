"""Import van stembureaus en routes uit CSV of Excel (.xlsx)."""
import re
import csv
import io
import zipfile
from xml.etree import ElementTree as ET

ALIASSEN = {
    "nummer": ["nummer", "stembureau", "nr", "stembureaunummer", "stembureau nummer", "sbnummer", "sbnummers", "sb nummer", "sb"],
    "naam": ["naam", "locatie", "stembureaunaam"],
    "adres": ["adres"],
    "straat": ["straat", "staat"],
    "huisnummer": ["huisnummer"],
    "toevoeging": ["toevoeging", "huisnummertoevoeging"],
    "postcode": ["postcode"],
    "plaats": ["plaats", "woonplaats"],
    "telefoon": ["telefoon", "telefoonnummer", "tel", "voorzitter"],
    "route": ["route", "routenummer"],
    "verkiezingen": ["verkiezingen", "verkiezing"],
}


class ImportFout(ValueError):
    pass


def _cel(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def _lees_ods(data):
    """Leest het eerste werkblad van een .ods-bestand met alleen de standaardbibliotheek."""
    ns = {"t": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
          "x": "urn:oasis:names:tc:opendocument:xmlns:text:1.0"}
    T = "{%s}" % ns["t"]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("content.xml"))
    tabel = root.find(".//t:table", ns)
    rijen = []
    for rij in tabel.iter(T + "table-row"):
        cellen = []
        for c in rij:
            if c.tag not in (T + "table-cell", T + "covered-table-cell"):
                continue
            waarde = c.get("{urn:oasis:names:tc:opendocument:xmlns:office:1.0}value")
            if waarde is None:
                waarde = _cel(" ".join("".join(p.itertext()) for p in c.findall("x:p", ns)))
            else:
                waarde = _cel(float(waarde))
            cellen += [waarde] * min(int(c.get(T + "number-columns-repeated", 1)), 50)
        while cellen and not cellen[-1]:
            cellen.pop()
        herhaal = min(int(rij.get(T + "number-rows-repeated", 1)), 5)
        rijen += [cellen] * (herhaal if cellen else 0)
    return rijen


def lees_rijen(bestandsnaam, data):
    """Geeft lijst van lijsten (eerste rij = kopregel)."""
    naam = (bestandsnaam or "").lower()
    if naam.endswith(".xlsx"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [[_cel(c) for c in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    if naam.endswith(".ods"):
        return _lees_ods(data)
    if naam.endswith((".csv", ".txt")):
        try:
            tekst = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            tekst = data.decode("latin-1")
        try:
            dialect = csv.Sniffer().sniff(tekst[:4096], delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
        return [[_cel(c) for c in r] for r in csv.reader(io.StringIO(tekst), dialect)]
    raise ImportFout("Alleen .csv, .xlsx en .ods worden ondersteund.")


def _telefoon(t):
    """Excel slaat 0612345678 vaak op als getal; herstel de weggevallen 0."""
    return "0" + t if t.isdigit() and len(t) == 9 else t


def verwerk(rijen):
    """Zet rijen om naar stembureaus. Geeft (stembureaus, fouten)."""
    rijen = [r for r in rijen if any(c for c in r)]
    if len(rijen) < 2:
        raise ImportFout("Het bestand bevat geen gegevens.")
    kop = [c.strip().lower() for c in rijen[0]]
    kol = {}
    for sleutel, namen in ALIASSEN.items():
        for i, k in enumerate(kop):
            if k in namen and sleutel not in kol:
                kol[sleutel] = i
    if "nummer" not in kol:
        raise ImportFout("Kolom 'nummer' (stembureaunummer) niet gevonden. Kolommen: " + ", ".join(rijen[0]))
    uit, fouten, gezien = [], [], set()
    for regel, r in enumerate(rijen[1:], start=2):
        def g(s):
            i = kol.get(s)
            return r[i].strip() if i is not None and i < len(r) else ""
        try:
            nr = int(float(g("nummer")))
        except ValueError:
            fouten.append(f"Regel {regel}: ongeldig stembureaunummer '{g('nummer')}'")
            continue
        if nr in gezien:
            fouten.append(f"Regel {regel}: stembureau {nr} komt dubbel voor")
            continue
        gezien.add(nr)
        adres = g("adres")
        if not adres:
            deel = " ".join(x for x in [g("straat"), g("huisnummer") + g("toevoeging")] if x.strip())
            adres = ", ".join(x for x in [deel.strip(), (g("postcode") + " " + g("plaats")).strip()] if x)
        route = None
        if g("route"):
            try:
                route = int(float(g("route")))
            except ValueError:
                fouten.append(f"Regel {regel}: ongeldige route '{g('route')}'")
        uit.append({"nummer": nr, "naam": g("naam"), "adres": adres,
                    "telefoon": _telefoon(g("telefoon")), "route": route,
                    "verkiezingen": [x.strip() for x in re.split(r"[;|/]", g("verkiezingen")) if x.strip()]})
    return uit, fouten


KOLOMMEN_SJABLOON = ["nummer", "naam", "straat", "huisnummer", "toevoeging", "postcode", "plaats", "telefoon", "route", "verkiezingen"]
_VOORBEELD = [
    (1, "Voorbeeldschool De Regenboog", "Voorbeeldstraat", 12, "", "1234 AB", "Voorbeeldstad", "0612345678", 1, "Gemeenteraad; Referendum"),
    (2, "Buurthuis Het Plein", "Marktplein", 3, "A", "1234 AC", "Voorbeeldstad", "0687654321", 1, "Gemeenteraad; Referendum"),
    (3, "Sporthal Noord", "Sportlaan", 100, "", "1235 CD", "Voorbeeldstad", "0611223344", 2, "Gemeenteraad"),
    (4, "Bibliotheek Centrum", "Kerkstraat", 7, "", "1236 EF", "Voorbeeldstad", "0655667788", 2, "Gemeenteraad"),
    (5, "Dorpshuis De Hoek", "Dorpsweg", 21, "B", "1237 GH", "Voorbeelddorp", "0699887766", 3, "Gemeenteraad; Referendum"),
    (6, "Gemeentehuis (balie)", "Raadhuisplein", 1, "", "1238 JK", "Voorbeeldstad", "", "", ""),
]


def maak_sjabloon(met_voorbeeld=False):
    """Excelbestand om te importeren: leeg (alleen kopregel) of met verzonnen voorbeeldrijen, plus een tabblad met uitleg."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stembureaus"
    ws.append(KOLOMMEN_SJABLOON)
    for r in (_VOORBEELD if met_voorbeeld else []):
        ws.append(list(r))
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0B2A5B")
    for kol, breedte in zip("ABCDEFGHIJ", (10, 34, 22, 12, 12, 11, 16, 15, 8, 28)):
        ws.column_dimensions[kol].width = breedte
    # postcode, toevoeging en telefoon als tekst, zodat een voorloopnul of '1A' niet wordt aangepast (ook voor lege rijen)
    for letter in "EFH":
        for rij in range(2, 502):
            ws[f"{letter}{rij}"].number_format = "@"
    ws.freeze_panes = "A2"
    u = wb.create_sheet("Uitleg")
    regels = [
        ("Import van stembureaus",),
        ("",),
        ("Vul het tabblad 'Stembureaus' in, met één stembureau per rij (de eerste rij met de kolomnamen laat je staan), en importeer het bestand via Beheer → Stembureaus → Importeren uit een bestand. Je ziet eerst een voorbeeld voordat er iets wordt opgeslagen.",),
        ("",),
        ("Kolom", "Verplicht", "Toelichting"),
        ("nummer", "ja", "Het stembureaunummer, alleen cijfers. Elk nummer mag maar één keer voorkomen. Ook herkend: stembureau, nr, stembureaunummer, sbNummers."),
        ("naam", "nee", "De naam of locatie van het stembureau. Ook herkend: locatie."),
        ("straat, huisnummer, toevoeging, postcode, plaats", "nee", "Worden samengevoegd tot één adres, dat de chauffeur gebruikt om te navigeren. Je kunt in plaats daarvan ook één kolom 'adres' gebruiken."),
        ("telefoon", "nee", "Het telefoonnummer van de voorzitter. Laat de cel op tekst staan, anders verdwijnt de eerste 0. Zonder nummer verschijnt de knop Bel voorzitter niet."),
        ("route", "nee", "Het routenummer waaraan het stembureau vast gekoppeld wordt. Routes tot en met het hoogste nummer in het bestand worden bij het importeren automatisch aangemaakt. Laat leeg als je dat later in het portaal wilt doen."),
        ("verkiezingen", "nee", "Alleen nodig als niet elke verkiezing op elk stembureau is (module Stembescheiden). Zet de namen van de verkiezingen die op dit stembureau gelden achter elkaar, gescheiden door een puntkomma, bijvoorbeeld 'Gemeenteraad; Referendum'. De namen moeten gelijk zijn aan de verkiezingen die je in Beheer → Stembescheiden hebt aangemaakt. Een verkiezing die in het bestand wordt genoemd, geldt na het importeren alleen nog voor de stembureaus die hem noemen; verkiezingen die je niet noemt blijven ongewijzigd. Zonder deze kolom verandert er niets."),
    ]
    if met_voorbeeld:
        regels += [("",), ("Alle namen, adressen en nummers op het tabblad 'Stembureaus' zijn verzonnen.",)]
    for r in regels:
        u.append(list(r))
    u["A1"].font = Font(bold=True, size=14)
    for c in u[5]:
        c.font = Font(bold=True)
    u.column_dimensions["A"].width = 44
    u.column_dimensions["B"].width = 11
    u.column_dimensions["C"].width = 95
    for row in u.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    u.merge_cells("A3:C3")
    u.row_dimensions[3].height = 32
    return wb
