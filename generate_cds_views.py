#!/usr/bin/env python3
"""
generate_cds_views.py
=====================
Generiert extraktionsfaehige CDS-View-DDL-Sources (.asddls) fuer Z-Tabellen
aus einem DD03L-/SE11-Export, fuer die Anbindung per ODP-OData (S/4HANA 2023).

Eingaben
--------
1. Felder-CSV (DD03L-Export), erwartete Spalten (Gross-/Kleinschreibung egal):
     TABNAME, FIELDNAME, POSITION, KEYFLAG [, DATATYPE, DDTEXT]
   Delimiter ';' oder ',' wird automatisch erkannt.
   Zeilen mit FIELDNAME beginnend mit '.' (Includes) werden uebersprungen,
   ebenso Client-Felder (DATATYPE = CLNT bzw. FIELDNAME MANDT/CLIENT) --
   die Client-Behandlung uebernimmt CDS implizit.

2. Config-CSV, eine Zeile pro Tabelle:
     TABNAME, DELTA_METHOD [, DELTA_FIELD, VIEW_NAME, LABEL]
   DELTA_METHOD: cdc | by_element | full
     cdc        -> @Analytics.dataExtraction.delta.changeDataCapture.automatic
                   (empfohlen; erfasst auch Deletes; Tabelle braucht Primaerschluessel)
     by_element -> Timestamp-Delta ueber DELTA_FIELD (keine Deletes!)
     full       -> nur @Analytics.dataExtraction.enabled (Full Load)

Aufruf
------
    python generate_cds_views.py felder.csv config.csv -o out/

Ausgabe: eine <VIEWNAME>.asddls pro Tabelle + Zusammenfassung auf stdout.
Die Dateien in ADT (Eclipse) als "Data Definition" anlegen und Inhalt einfuegen.
Danach erscheinen die Views automatisch im ODP-Kontext ABAP_CDS und koennen
als ODP-OData-Service exponiert werden.
"""

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

MAX_NAME_LEN = 30
VIEW_PREFIX = "ZEXT_"
BY_ELEMENT_MAX_DELAY = 1800  # Sekunden Sicherheitsintervall fuer Timestamp-Delta

VALID_METHODS = {"cdc", "by_element", "full"}


def read_csv(path):
    """CSV mit auto-erkanntem Delimiter (; oder ,) als Liste von Dicts
    mit UPPERCASE-Schluesseln lesen."""
    text = Path(path).read_text(encoding="utf-8-sig")
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    rows = []
    for row in reader:
        rows.append({(k or "").strip().upper(): (v or "").strip()
                     for k, v in row.items()})
    return rows


def is_client_field(field):
    if field.get("DATATYPE", "").upper() == "CLNT":
        return True
    return field.get("FIELDNAME", "").upper() in ("MANDT", "CLIENT")


def build_view_name(tabname, override):
    name = (override or (VIEW_PREFIX + tabname)).upper()
    if len(name) > MAX_NAME_LEN:
        truncated = name[:MAX_NAME_LEN]
        print(f"  WARNUNG [{tabname}]: Viewname '{name}' > {MAX_NAME_LEN} "
              f"Zeichen, gekuerzt auf '{truncated}'. Besser VIEW_NAME in der "
              f"Config setzen.", file=sys.stderr)
        name = truncated
    return name


def render_ddl(tabname, fields, method, delta_field, view_name, label):
    lines = []
    lines.append("@AccessControl.authorizationCheck: #NOT_ALLOWED")
    lines.append(f"@EndUserText.label: '{label or 'Extraktion ' + tabname}'")
    lines.append("@Analytics.dataExtraction.enabled: true")

    if method == "cdc":
        lines.append(
            "@Analytics.dataExtraction.delta.changeDataCapture.automatic: true")
    elif method == "by_element":
        lines.append(
            f"@Analytics.dataExtraction.delta.byElement.name: '{delta_field}'")
        lines.append(
            f"@Analytics.dataExtraction.delta.byElement.maxDelayInSeconds: "
            f"{BY_ELEMENT_MAX_DELAY}")

    lines.append(f"define root view entity {view_name}")
    lines.append(f"  as select from {tabname.lower()}")
    lines.append("{")

    field_lines = []
    for f in fields:
        prefix = "  key " if f["is_key"] else "      "
        field_lines.append(f"{prefix}{f['name'].lower()}")
    lines.append(",\n".join(field_lines))
    lines.append("}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(
        description="CDS-Extraction-View-Generator fuer Z-Tabellen")
    ap.add_argument("fields_csv", help="DD03L-/SE11-Export (Felderliste)")
    ap.add_argument("config_csv", help="Tabellen-Config (Delta-Methode je Tabelle)")
    ap.add_argument("-o", "--out-dir", default="cds_out",
                    help="Ausgabeverzeichnis (Default: cds_out)")
    args = ap.parse_args()

    field_rows = read_csv(args.fields_csv)
    config_rows = read_csv(args.config_csv)

    # Felder je Tabelle sammeln (Includes und Client-Feld ueberspringen)
    tables = defaultdict(list)
    for row in field_rows:
        tab = row.get("TABNAME", "").upper()
        fname = row.get("FIELDNAME", "")
        if not tab or not fname or fname.startswith("."):
            continue
        if is_client_field(row):
            continue
        try:
            pos = int(row.get("POSITION") or 0)
        except ValueError:
            pos = 0
        tables[tab].append({
            "name": fname.upper(),
            "pos": pos,
            "is_key": row.get("KEYFLAG", "").upper() in ("X", "TRUE", "1"),
        })

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    generated, errors = 0, 0
    for cfg in config_rows:
        tab = cfg.get("TABNAME", "").upper()
        method = cfg.get("DELTA_METHOD", "").lower()
        delta_field = cfg.get("DELTA_FIELD", "").upper()

        if not tab:
            continue
        if method not in VALID_METHODS:
            print(f"  FEHLER [{tab}]: unbekannte DELTA_METHOD '{method}' "
                  f"(erlaubt: {', '.join(sorted(VALID_METHODS))})",
                  file=sys.stderr)
            errors += 1
            continue
        if tab not in tables:
            print(f"  FEHLER [{tab}]: keine Felder im DD03L-Export gefunden",
                  file=sys.stderr)
            errors += 1
            continue

        fields = sorted(tables[tab], key=lambda f: f["pos"])
        keys = [f for f in fields if f["is_key"]]
        fieldnames = {f["name"] for f in fields}

        # Plausibilitaetspruefungen
        if method == "cdc" and not keys:
            print(f"  FEHLER [{tab}]: CDC-Delta braucht Schluesselfelder "
                  f"(KEYFLAG=X) -- keine gefunden", file=sys.stderr)
            errors += 1
            continue
        if method == "by_element":
            if not delta_field:
                print(f"  FEHLER [{tab}]: by_element braucht DELTA_FIELD",
                      file=sys.stderr)
                errors += 1
                continue
            if delta_field not in fieldnames:
                print(f"  FEHLER [{tab}]: DELTA_FIELD '{delta_field}' nicht "
                      f"in der Tabelle", file=sys.stderr)
                errors += 1
                continue

        view_name = build_view_name(tab, cfg.get("VIEW_NAME"))
        ddl = render_ddl(tab, fields, method, delta_field, view_name,
                         cfg.get("LABEL"))
        out_file = out_dir / f"{view_name}.asddls"
        out_file.write_text(ddl, encoding="utf-8")
        print(f"  OK   [{tab}] -> {out_file}  (Methode: {method}, "
              f"{len(fields)} Felder, {len(keys)} Schluessel)")
        generated += 1

    print(f"\n{generated} View(s) generiert, {errors} Fehler.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
