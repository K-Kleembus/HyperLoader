# HyperLoader – Entwicklung

## Starten
- **Aus dem Quellcode:** `HyperLoader (Dev).bat` (nutzt `.venv`, Änderungen wirken sofort)
- **Paket bauen:** `powershell -ExecutionPolicy Bypass -File build.ps1`
  → `build\dist\HyperLoader\` und `release\HyperLoader-<version>.zip`

Neu aufsetzen: `py -3.12 -m venv .venv` → `.venv\Scripts\pip install -r requirements-dev.txt`
→ `bin\` braucht `yt-dlp.exe`, `ffmpeg.exe`, `deno.exe`, `uv.exe` (uv.exe liegt nach pip in `.venv\Scripts`).

## Aufbau
```
hyperloader/
  app.py              Hauptfenster, Start, Single-Instance, Auto-Update-Check
  version.py          Version + GitHub-Repo für App-Updates
  core/               gemeinsames Fundament (von allen Modulen benutzt)
    module.py         ToolModule – die Schnittstelle für jeden Tab
    context.py        AppContext – Dienste, die jedes Modul bekommt
    settings.py       Einstellungen + deklaratives Schema (Field)
    jobs.py           Job / ThreadJob / JobQueue – Warteschlange, Fortschritt, Retry
    logs.py           App-Log + ein Log pro Job (data/logs)
    history.py        Verlauf fertiger Jobs (Home-Seite)
    components.py     externe Tools mit Version/Update (yt-dlp, deno, ffmpeg, uv, App)
    engines.py        portable Python-Umgebungen für KI-Features (per uv)
    process.py        Prozesse ohne Konsolenfenster, zeilenweise Ausgabe
    theme.py          Farbpalette (MusicShuffler) + Akzentfarben pro Tab
    icons.py, net.py, paths.py, tasks.py
  ui/                 wiederverwendbare Widgets, Job-Liste, Log-Viewer, Kopfzeile
  modules/            die Tabs (home, youtube, instrumentler, settings)
  workers/            Skripte, die in fremden Pythons laufen (KI-Engine)
```

## Design-Regeln (damit alles auf einer Linie bleibt)
- Größen nur aus `core/theme.py`: `CONTROL_H` (jeder Button/Input/Combo = 34 px), `CONTROL_H_BIG`,
  `ICON_BTN`, `RADIUS`, `RADIUS_CARD`, `GAP`, `PAGE_MARGIN`, `LABEL_COL`. Keine eigenen Pixelwerte.
- Bausteine aus `ui/widgets.py` benutzen: `button()`, `icon_button()`, `Segmented`, `Card`, `page_header()`,
  `PathPicker`, `Banner`, `DropZone`, `retain_size()` (versteckte Elemente behalten ihren Platz).
- Formulare: `form_card()` in `modules/settings_page.py` (feste Label-Spalte, Hilfetext unter dem Feld).
- Jede Seite bekommt beim Erstellen ihr eigenes Stylesheet mit ihrer Akzentfarbe → Tabwechsel ist sofort.
- Icon-Schriftgrößen über `GlyphLabel` (nicht `setFont`), sonst überschreibt das Stylesheet die Größe.

## Neuen Tab hinzufügen
1. `hyperloader/modules/mein_tool.py`:
   ```python
   from ..core.module import ToolModule
   from ..core.theme import Accent

   class MeinTool(ToolModule):
       id = "meintool"; title = "Mein Tool"; icon = "bolt"
       accent = Accent("#2EC4B6", "#4ADE80")      # eigene Akzentfarbe / Verlauf
       description = "Kurzbeschreibung für die Home-Seite"

       def settings_fields(self):                  # erscheinen automatisch unter Einstellungen
           return [Field("meintool.ordner", "Ausgabeordner", "folder", default_factory=...)]

       def build_page(self):
           q = self.make_queue()                    # Warteschlange inkl. Verlauf + Benachrichtigung
           ...                                      # Seite aus ui/widgets.py bauen, JobList(q, ...)
   ```
2. In `modules/__init__.py` zu `MODULES` hinzufügen. Fertig – Tab, Farbe, Einstellungen, Logs,
   Verlauf und Badge laufen automatisch.

## Neuer yt-dlp-Downloader (z.B. SoundCloud)
```python
class SoundCloudModule(YtDlpModule):
    id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FFAA00")
    url_regex = r"soundcloud\.com/"; supports_video = False
    description = "Tracks und Playlists von SoundCloud"
```
UI, Optionen, Cookies, Fehlertexte, Logs – alles geerbt aus `ytdlp_base.py`.

## Musik-Pipeline (Spotify & künftige Streaming-Links)

`hyperloader/music/` ist unabhängig von der Oberfläche:

- `spotify.py` liest einen Link in eine `Collection` (Liste von `TrackMeta`).
  Ohne Login über die öffentliche Embed-Seite (max. 100 Songs), mit eigener
  Spotify-Developer-App (Client-ID/Secret in den Einstellungen) über die offizielle API.
- `sources.py` sucht jeden Song auf DRM-freien Quellen (YouTube Music über die
  öffentliche Web-Suche, YouTube-Videos, SoundCloud über yt-dlp), bewertet
  Titel/Künstler/Länge/Versionen (live, remix, sped up …) und wählt unter den guten
  Treffern die beste Qualität. Kopiergeschützte Quellen werden nie angefasst.
- `enrich.py` ergänzt Album, Tracknummer, ISRC, Genre über die öffentliche Deezer-API
  (Sampler werden vermieden).
- `tagging.py` schreibt Tags + Cover (mp3/m4a/opus/ogg/flac, via mutagen).

Ein neuer Importer (z.B. Deezer- oder Apple-Music-Playlists) braucht nur einen Leser,
der eine `Collection` liefert – Suche, Download, Tags, .m3u8 und die Versionswahl im
Tab (`modules/spotify.py`) sind gemeinsam.

Jobs können eine `group` haben (Songs einer Playlist bleiben in der Liste zusammen und
in Reihenfolge), `quiet` (kein Toast) und `no_history` (eigener Verlaufseintrag pro Playlist).

## Jobs
- Eigener Job: von `Job` erben, `_start()` (nicht blockierend) und `_cancel()` implementieren,
  `self.update(prozent, text)`, `self.outputs.append(pfad)`, am Ende `self.succeed()` / `self.fail(text)`.
- Blockierende Python-Funktion: `ThreadJob(module_id, titel, fn)` – `fn(job)` läuft im Hintergrund.
- `retryable = True` + `clone()` → "Erneut versuchen"-Knopf.

## App-Updates
Update-Kanal ist das private Repo `K-Kleembus/HyperLoader` (`UPDATE_REPO` in `version.py`).
Neue Version veröffentlichen:
1. `VERSION` in `hyperloader/version.py` erhöhen
2. committen
3. `powershell -ExecutionPolicy Bypass -File release.ps1 -Notes "Was ist neu"`
   → baut, pusht und legt das GitHub-Release `v<version>` mit der Zip an.

Installierte Kopien finden das Update beim Start und installieren es auf Wunsch
(Einstellungen › Komponenten). `data\`, `engines\`, `models\` und `Output\` werden nie angefasst.

Weil das Repo privat ist, braucht die Update-Prüfung Zugriff: entweder ein angemeldetes GitHub CLI
(`gh auth login`) auf dem PC oder ein Token unter Einstellungen › Allgemein › Updates.
Ohne Zugriff (z.B. bei Freunden) zeigt HyperLoader nur einen Hinweis – dann die neue Zip direkt schicken.
