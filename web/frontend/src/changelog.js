/**
 * Versionen und Änderungen, neueste zuerst. Der oberste Eintrag IST die angezeigte Version.
 * Bei jeder Änderung für den Benutzer hier ergänzen: neue Funktion = zweite Zahl hoch (1.16 → 1.17),
 * nur eine Korrektur = dritte Zahl hoch (1.16.0 → 1.16.1).
 * Art: neu | besser | fix
 */
export const CHANGELOG = [
  {
    version: '1.24.0',
    date: '2027-01-02',
    title: 'Ligen: echtes xG und xGA vor jedem Spiel',
    items: [
      ['neu', 'Liga → xG / xGA: Stand beider Teams vor jedem Spiel, auch in vergangenen Saisons, als Median und Durchschnitt, mit Prognose und Verlauf pro Team'],
      ['neu', 'Echtes xG (aus Torchancen) neben dem alten xG, umschaltbar. Strategien rechnen vorerst weiter mit dem alten Wert'],
      ['neu', 'Fehlendes echtes xG für Spiele ab 2023 wird nachts nachgeladen'],
    ],
  },
  {
    version: '1.23.0',
    date: '2027-01-02',
    title: 'Bahigo-App: kommende Spiele je Strategie, alle Telegram-Spiele',
    items: [
      ['neu', 'Bahigo-App → Strategien: unter jeder Strategie stehen ihre kommenden Spiele, Antippen öffnet die Bahigo-Suche'],
      ['fix', 'Bahigo-App: Spiele von Strategien mit Telegram-Glocke 🔔 fehlten, wenn die Strategie im Minus war. Jetzt sind alle da'],
      ['fix', 'Bahigo-App: verschobene und abgebrochene Spiele stehen unter „Alle“ und nicht mehr als offen oder laufend'],
    ],
  },
  {
    version: '1.22.0',
    date: '2027-01-01',
    title: 'Ligen: Over-Serien',
    items: [
      ['neu', 'Ligen-Tabelle: aktuelle Over-Serie mit längster und Median-Serie, für 2.5, 3.5 und 4.5'],
      ['neu', 'Liga → Serien: wie viele Spiele in Folge Over oder Under endeten und wie oft jede Länge vorkam'],
      ['fix', 'Liga → Spiele: bei Verlängerung zählt für Over/Under nur noch das Ergebnis nach 90 Minuten'],
      ['besser', 'Liga → Spiele: bei jedem Spiel steht, das wievielte Over (▲) oder Under (▼) in Folge es war'],
    ],
  },
  {
    version: '1.21.0',
    date: '2027-01-01',
    title: 'Ligen: gleicher Zeitraum in vergangenen Saisons',
    items: [
      ['neu', 'Liga → Zeitraum: wie die Spiele in den gleichen Wochen der vergangenen Saisons ausgingen (Over 2.5, 3.5, 4.5 und Tore pro Spiel)'],
      ['neu', 'Wählbar: letzte 30 Tage, nächste 30 Tage, Saisonstart bis heute oder eigener Zeitraum, mit Spieleliste je Saison'],
    ],
  },
  {
    version: '1.20.0',
    date: '2027-01-01',
    title: 'Ligen: Over-Verlauf und Fenster schliessen',
    items: [
      ['neu', 'Liga → Chart: Over 2.5, 3.5 und 4.5 in Prozent pro Saison, als Diagramm und Tabelle'],
      ['neu', 'Liga → Chart: Verlauf Spiel für Spiel in einer Saison, oder alle Saisons im Vergleich'],
      ['fix', 'Liga-Fenster lässt sich schliessen: Knopf „Schliessen“, Esc oder nochmals auf die Liga klicken'],
    ],
  },
  {
    version: '1.19.0',
    date: '2026-12-28',
    title: 'Spiele, die zum Minus-Status geführt haben',
    items: [
      ['neu', 'Wetten-Liste: unter jeder Wette stehen die verlorenen Spiele davor, die zu ihrem Minus-Status geführt haben'],
      ['neu', 'Minus-Status in der Liste anklicken klappt die vorherigen Spiele auf und zu'],
      ['besser', 'Minus-Status oben wählen zeigt in der Liste gleich die gespielten Wetten'],
    ],
  },
  {
    version: '1.18.0',
    date: '2026-12-28',
    title: 'Minus-Status als Filter für die Statistik',
    items: [['neu', 'Verifikation: Minus-Status oben wählbar (auch mehrere), gilt für Gesamt, Profit-Verlauf, Pro Strategie und Liste']],
  },
  {
    version: '1.17.0',
    date: '2026-12-27',
    title: 'Minus-Status in der Verifikation',
    items: [
      ['neu', 'Jede Wette zeigt, wie oft die Strategie davor hintereinander verloren hat (0, 1, 2 …), nach einem Gewinn wieder 0'],
      ['neu', 'Tabelle: Profit je Strategie und Minus-Status, Zahl anklicken zeigt die Wetten'],
      ['neu', 'Wetten-Liste nach Minus-Status filtern'],
    ],
  },
  {
    version: '1.16.0',
    date: '2026-12-27',
    title: 'Versionen und Änderungen',
    items: [
      ['neu', 'Seite „Änderungen“: was in welcher Version dazugekommen ist (PC und Bahigo-App)'],
      ['besser', 'Verständliche Versionsnummer oben, Antippen öffnet die Änderungen'],
    ],
  },
  {
    version: '1.15.0',
    date: '2026-12-27',
    title: 'Serien',
    items: [
      ['neu', 'Tab „Serien“: Profit der nächsten Wette, nachdem eine Strategie 1× bis 5× verloren oder gewonnen hat'],
      ['neu', 'Jede Strategie nach Ligen aufteilbar'],
      ['neu', 'Umschalter Backtest / Verifikation, Filter nach Markt und Mindestzahl Wetten'],
      ['neu', 'Serien auch als vierter Tab in der Bahigo-App'],
    ],
  },
  {
    version: '1.14.0',
    date: '2026-12-23',
    title: 'Serien der Ligen',
    items: [['neu', 'Ligen: längste und Median-Serie neben der aktuellen Under-Serie (2.5 / 3.5 / 4.5)']],
  },
  {
    version: '1.13.0',
    date: '2026-12-22',
    title: 'Bester Zusatz-Parameter',
    items: [
      ['neu', 'Auto-Strategie zeigt je Kombination den besten Zusatz-Parameter, geprüft an der neueren Hälfte der Spiele'],
      ['neu', 'Knopf „Mit Zusatz-Parameter übernehmen“'],
      ['neu', 'Parameter xG Home ÷ Away, xGA Home ÷ Away und Tempo-Summe nur mit Heim- bzw. Auswärtsspielen'],
    ],
  },
  {
    version: '1.12.0',
    date: '2026-12-21',
    title: 'Bahigo-App: Filter und Farben',
    items: [
      ['neu', 'Strategien nach Serien-Status filtern und nach Ergebnis sortieren'],
      ['neu', 'Gespielte Spiele der letzten 3 Tage in Grün und Rot'],
      ['neu', 'Strategien per Stern selbst ein- und ausschalten'],
      ['fix', 'Gewinn und Verlust in den Handy-Apps wieder farbig, gesetzte Wetten grün/rot'],
    ],
  },
  {
    version: '1.11.0',
    date: '2026-12-19',
    title: 'Bahigo-App',
    items: [
      ['neu', 'Handy-App „Bahigo Tipps“ (/bh) mit eigenem Symbol für den Home-Bildschirm'],
      ['neu', 'Karte antippen öffnet die Bahigo-Suche, Wetten als „Gesetzt“ markieren'],
      ['neu', 'Profit-Verlauf, Serien und letzte 10 Spiele je Strategie'],
      ['neu', 'Telegram-Meldungen werden nach dem Ergebnis gelöscht und bei neuem Status neu gesendet'],
      ['fix', 'Neue Versionen erscheinen am Handy sofort'],
    ],
  },
  {
    version: '1.10.0',
    date: '2026-12-18',
    title: 'Serien-Status in der Verifikation',
    items: [
      ['neu', 'Status je Wette: Lauf, Normal, Erhöht, Kritisch, Rekord, mit Filter und ROI je Status'],
      ['neu', 'Telegram-Meldungen zeigen Profit, ROI und Serien der Strategie'],
    ],
  },
  {
    version: '1.9.0',
    date: '2026-12-16',
    title: 'Auto-Strategie, Wetter, neue Parameter',
    items: [
      ['neu', 'Tab „Auto-Strategie“: alle Kombinationen von Quotenbändern auf einmal auswerten'],
      ['neu', 'Wetter beim Anpfiff (Temperatur, Wind, Böen, Regen) als Parameter und in Telegram'],
      ['neu', 'Parameter xG pro Tor, Finishing- und Abwehr-Glück, Schuss-Tempo, Trend, Ruhetage'],
      ['neu', 'Ligen: Tore und xG pro Spiel, Tore minus xG, Filter nach xG-Abdeckung'],
    ],
  },
  {
    version: '1.8.0',
    date: '2026-12-05',
    title: 'Frühere Telegram-Meldungen',
    items: [['neu', 'Treffer schon Tage vor dem Spiel, Teamnamen zum Kopieren']],
  },
  {
    version: '1.7.0',
    date: '2026-11-22',
    title: 'Telegram und Over-Prognose',
    items: [
      ['neu', 'Telegram-Meldungen für abonnierte Strategien (Glocke), auf Wunsch auch ohne Swisslos'],
      ['neu', 'Ligen: Over-Prognose für 2.5 / 3.5 / 4.5 mit 90-%-Bereich'],
      ['neu', 'Strategie-Builder: eigene Quotenbänder und Auswahl der Parameter'],
      ['fix', 'Fehlendes xG wird rund 10 Tage lang nachgeladen'],
    ],
  },
  {
    version: '1.6.0',
    date: '2026-11-15',
    title: 'Konten',
    items: [
      ['neu', 'Anmeldung mit eigenem Konto und Einladungscode, Strategien pro Konto'],
      ['neu', 'Verschobene Spiele werden nachgezogen, nach 14 Tagen ohne Ergebnis storniert'],
    ],
  },
  {
    version: '1.5.0',
    date: '2026-11-14',
    title: 'Strategie-Builder',
    items: [
      ['neu', 'Strategie-Builder mit Lern-, Auswahl- und Prüfzeitraum'],
      ['neu', 'Machine Learning: Filter mit Merkmal-Gruppen je Markt, LightGBM und XGBoost'],
      ['fix', 'Backtest rechnet über die ganze Geschichte statt nur über die neuesten 12’000 Spiele'],
    ],
  },
  {
    version: '1.4.0',
    date: '2026-11-08',
    title: 'Server und Machine Learning',
    items: [
      ['neu', 'Flashscore läuft dauerhaft auf einem Server'],
      ['neu', 'Tab „Machine Learning“ mit mehreren Modellen'],
      ['neu', 'Prüfung der Datenqualität in „DB Statistik“'],
      ['besser', 'Glicko-Werte werden vor dem Anpfiff eingefroren'],
    ],
  },
  {
    version: '1.3.0',
    date: '2026-10-31',
    title: 'Verifikation ausgebaut',
    items: [
      ['neu', 'Geänderte Strategien bekommen eine Versionsnummer'],
      ['neu', 'Spiele nach live, bevorstehend und beendet gruppiert, mit Filter und Sortierung'],
      ['fix', 'Sommer- und Winterzeit richtig, Quotenbereich nicht gewählter Märkte filtert mit'],
    ],
  },
  {
    version: '1.2.0',
    date: '2026-10-24',
    title: 'Verifikation und Swisslos',
    items: [
      ['neu', 'Tab „Verifikation“: Treffer vor dem Spiel festhalten und danach abrechnen, mit Profit-Verlauf'],
      ['neu', 'Swisslos-Quoten im Vergleich mit Pinnacle, Wett-Assistent'],
      ['neu', 'Handy-App „SL Tipps“ (/sl)'],
      ['neu', 'Metriken Power (xG ÷ xGA) und Tempo (xG + xGA)'],
      ['fix', 'Filter entfernt, die Wissen aus der Zukunft nutzten; Closing-Quote wirklich vor Anpfiff'],
    ],
  },
  {
    version: '1.1.0',
    date: '2026-10-23',
    title: 'Automatischer Betrieb',
    items: [
      ['neu', 'Ergebnisse, xG und Form werden automatisch nachgeladen'],
      ['neu', 'Strategien werden auf dem Server gespeichert, Tabelle aller bevorstehenden Spiele'],
      ['neu', 'Feste Liga-Liste, einheitliche Namen für Metriken'],
      ['besser', 'Schnellere Seiten, Start ohne Fenster'],
    ],
  },
  {
    version: '1.0.0',
    date: '2026-10-23',
    title: 'Erste Version',
    items: [['neu', 'Ligen, Spiele, Strategie-Backtest und DB Statistik im Browser']],
  },
]

export const APP_VERSION = CHANGELOG[0].version
