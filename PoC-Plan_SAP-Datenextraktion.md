# PoC-Plan: Eigenständige SAP-Datenextraktion

**System:** S/4HANA 2023 (on-premise) · **Ziel:** SQL Server · **Stand:** Juli 2026

## 1. Ausgangslage und Ziel

Die Datenextraktion aus SAP erfolgt heute über Theobald (3rd Party). Ziel ist eine eigenständige, lizenzrechtlich saubere Extraktionsstrecke auf Basis von SAP-Standardmechanismen: CDS Views mit Extraktions-Annotation, exponiert über ODP-OData, konsumiert durch einen eigenen Extraktor, der per Delta-Verfahren in SQL Server lädt. Der PoC soll Machbarkeit, Durchsatz und Implementierungsaufwand mit einer repräsentativen Tabelle nachweisen.

## 2. Rahmenbedingungen

SAP Note 3255746 untersagt die Nutzung der ODP-RFC-API durch Kunden- und Drittanwendungen; seit dem Sicherheitspatch vom Juni 2026 werden nicht-konforme ODP-RFC-Aufrufe technisch blockiert. Der freigegebene Weg für externe Konsumenten ist ODP über OData. Direkter Zugriff auf die HANA-Datenbank scheidet wegen der Runtime-Lizenz aus. Die geplante Architektur bewegt sich vollständig im sanktionierten Rahmen und benötigt keine Zusatzlizenzen.

## 3. Zielarchitektur

Datenfluss: **CDS View (S/4) → ODP-OData-Service (Gateway) → Extraktor (Python/.NET) → SQL Server (Staging → Merge)**

| Komponente | Aufgabe | Verantwortlich |
|---|---|---|
| CDS Extraction Views | Datenmodell + Delta-Fähigkeit (CDC) je Tabelle | ABAP-Team |
| ODP-OData-Services | Exponierung der Views (OData V2), techn. User, Berechtigungen | ABAP-/Basis-Team |
| Extraktor | Initial Load, Delta-Abholung, Schema-Handling, Laden | Data-/Cloud-Team |
| SQL Server | Staging-Schema, Zieltabellen, Merge-Logik, Steuerungstabellen | Data-Team |
| Betrieb | Scheduling, Monitoring (ODQMON + Extraktor-Logs), Reconciliation | gemeinsam |

Delta-Mechanik: Der ODP-OData-Service verwaltet die Subscription serverseitig in der Delta-Queue (ODQ). Der Extraktor folgt dem Delta-Link der jeweils letzten Response und persistiert ihn zusammen mit Lauf-Metadaten in einer Steuerungstabelle. Delta-Pakete werden roh in Staging-Tabellen geschrieben und anhand der ODQ-Spalten (`ODQ_CHANGEMODE` C/U/D, `ODQ_ENTITYCNTR` für Reihenfolge und Deduplizierung) per `MERGE` ins Ziel übernommen.

## 4. PoC-Umfang

Eine mittelgroße Tabelle mit SAP-Standard-Extraction-View (Vorschlag: eine Finanz- oder Belegtabelle über die zugehörige `C_*`-Extraction-View) plus eine eigene Z-Tabelle mit selbst gebauter CDC-View. Durchzuspielen sind: Initial Load mit Paging, mindestens drei Delta-Zyklen inklusive Update und Delete, ein kontrollierter Abbruch mit Wiederaufsetzen am letzten Delta-Link sowie eine Durchsatzmessung des Initial Loads.

Nicht im PoC-Umfang: Data Lake-Anbindung, Near-Realtime, Massen-Onboarding aller Tabellen, Produktions-Scheduling.

## 5. Phasenplan

| Phase | Inhalt | Wer | Dauer (ca.) |
|---|---|---|---|
| 0 – Vorbereitung | Tabellenauswahl, techn. User + Rollen, Gateway-Konfiguration prüfen, Netzwerkfreigabe SAP → Extraktor-Host | Basis + Data | 2–3 Tage |
| 1 – SAP-Seite | Standard-View identifizieren bzw. Z-CDS-View mit CDC bauen, ODP-OData-Services generieren und testen (z. B. via `/IWFND/GW_CLIENT`) | ABAP | 3–5 Tage |
| 2 – Extraktor | OData-Client (Initial + Delta), Steuerungstabelle, Metadaten→DDL, Staging + Merge, Logging | Data | 5–10 Tage |
| 3 – Test & Bewertung | Delta-Zyklen inkl. Delete, Abbruch/Recovery, Durchsatzmessung, Reconciliation-Check, Abschlussbewertung | gemeinsam | 3–5 Tage |

## 6. Umgang mit Custom-Tabellen (Ausblick nach PoC)

Z-Tabellen werden über dünne 1:1-CDS-Projektionen mit `@Analytics.dataExtraction.enabled` angebunden. Die Delta-Methode wird pro Tabelle klassifiziert: CDC-Delta (`changeDataCapture`) für große Tabellen und alle mit Löschungen; Timestamp-Delta (`delta.byElement`) nur wo CDC nicht möglich und ein gepflegtes Änderungsfeld existiert (erfasst keine Deletes); Full Load für kleine Tabellen. Grundlage ist ein Inventar (Zeilenzahl, Änderungsvolumen, Timestamp vorhanden, Löschverhalten). Die View-Erstellung ist Boilerplate und wird per Generator-Skript aus den DDIC-Definitionen automatisiert (siehe `generate_cds_views.py`).

## 7. Erfolgskriterien

Der PoC gilt als erfolgreich, wenn: der Initial Load vollständig und reproduzierbar durchläuft und der Durchsatz eine Hochrechnung auf die größten Produktivtabellen erlaubt; Inserts, Updates und Deletes über drei Delta-Zyklen korrekt in SQL Server ankommen (Zeilen- und Stichprobenvergleich); ein abgebrochener Lauf ohne Datenverlust und ohne Neu-Initialisierung wiederaufsetzt; und der Aufwand pro zusätzlicher Tabelle nach Framework-Fertigstellung bei „Konfiguration + ggf. eine CDS View" liegt.

## 8. Risiken und offene Punkte

| Risiko | Einschätzung / Gegenmaßnahme |
|---|---|
| OData-Durchsatz beim Initial Load großer Tabellen | Paging + gzip + Parallelisierung/Partitionierung (z. B. nach Geschäftsjahr); Delta-Volumen danach unkritisch |
| Schema-Änderungen an Quelltabellen | Extraktor stoppt bei Metadaten-Abweichung und alarmiert, statt still weiterzuladen |
| ODQ-/CDC-Logging-Tabellen wachsen | Housekeeping/Retention in ODQMON von Anfang an einplanen |
| CDC-Trigger-Overhead auf Schreiblast | Für Batch-Szenarien vernachlässigbar; im PoC an der Z-Tabelle verifizieren |
| Berechtigungen/Freigabe der Services | Früh mit Basis klären (Phase 0), minimale Rollen für techn. User |

## 9. Nächste Schritte

Tabellenkandidaten benennen, Phase 0 starten, Z-Tabellen-Inventar parallel aufbauen. Nach erfolgreichem PoC: Extraktor-Framework härten, Tabellen-Onboarding über den View-Generator, danach optionale Erweiterung Richtung Data Lake.
