# JMcomander — Projecte

## Descripció
Administrador de fitxers de doble panel. Python 3.13 + PySide6.
- **Versió**: 6.9.29 | **Data**: 2026-10-19

## Estructura
```
JMComander/
├── main.py                    # Entry point
├── build.bat                  # Build ràpid
├── src/
│   ├── version.py             # Versió: 6.9.24
│   ├── core/                  # Lògica
│   │   ├── jobs.py, fs_utils.py, config.py, actions.py
│   │   ├── directory_watcher.py   # [NEW v6.8.0] Watcher + polling extret de panel.py
│   │   └── path_history.py        # Historial de navegació
│   ├── ui/                    # UI
│   │   ├── main_window.py
│   │   ├── panel.py               # 1379 línies (vs 1442 a v6.8.0)
│   │   └── components/
│   │       └── breadcrumb_bar.py  # Breadcrumb amb barra de path
│   └── plugins/               # 16 plugins
└── scripts/                   # verify_automatica.py (79 PASS / 0 FAIL / 1 WARN)
```

## Com executar
```bat
run.bat
```

## Com compilar
```bat
build.bat
# Resultat: dist/JMComander/JMComander.exe (~200 MB)
```

## Verificació
```bat
python scripts/verify_automatica.py
```

## Dependències específiques
```
send2trash, rarfile, py7zr, paramiko, cryptography, bcrypt, mutagen, numpy, musicbrainzngs
```

## Últimes versions
- **v6.9.67** (2026-12-07): Els scripts s'executen des de la seva pròpia carpeta
  - `app_launcher.py`: `.bat`, `.cmd` i `.ps1` fixen el `cwd` a la carpeta del script (com el doble clic a l'Explorador); abans s'heretava el panell actiu i els camins relatius tipus ComfyUI `.\python_embeded\python.exe` fallaven. Els `.exe` mantenen el cwd del panell; scripts en UNC segueixen sense `cwd`.
  - Test `test_app_launcher.py` amb regressió ComfyUI i `test_bat_menu.py` (menú real) ALL PASS.
- **v6.9.66** (2026-12-06): El llançador d'aplicacions obre qualsevol tipus de programa
  - `app_launcher.py`: `launch_app()` via ShellExecute (`os.startfile`) — `.exe`/`.com`, `.bat`/`.cmd`, `.vbs`, `.ps1` (amb `powershell -ExecutionPolicy Bypass -File`), `.lnk`, `.url`, `.appref-ms`, `.msc`, fitxers associats i protocols (`shell:AppsFolder\...`, `ms-settings:`); resol noms via `PATH` i permet UAC.
  - `main_window.py`: `_launch_app` deixa el `subprocess`/`shell=True` i passa els arguments sencers (cometes incloses); `app_launcher_editor.py` accepta tots els tipus al diàleg.
  - `.bat`/`.cmd` amb cwd UNC ja no arrenquen cmd a `C:\Windows`.
  - Test `test_app_launcher.py` 30 checks ALL PASS (bat/cmd/vbs/ps1/lnk reals, args amb espais, cwd, shell:AppsFolder).
- **v6.9.65** (2026-12-02): Access violation en copiar molta informació a un USB
  - `file_system_model.py`: l'arrel del proxy ja no és un `QModelIndex` cru sinó `QPersistentModelIndex` + `current_root_path` normalitzat; `filterAcceptsRow` compara paths i mai desreferencia l'índex guardat (era la línia del crash: `filePath(current_root_source_index)`).
  - `panel.py`: `_on_watcher_refresh` ja no fa `setRootPath("")` a cada refresc de 300 ms (destruïa nodes del `QFileSystemModel` i deixava l'índex penjat); només canvia l'arrel si difereix i reaplica amb `invalidateFilter()`.
  - Test `test_proxy_model.py` 26 checks ALL PASS (inclou reset del model simulat).
- **v6.9.64** (2026-12-02): Diagnòstic de tancaments inesperats
  - `main.py`: log persistent amb rotació `.1`-`.3` (mode append, abans `w` esborrava l'evidència a cada arrencada); `faulthandler` a `jmcomander-crash.log`; marques `aboutToQuit` i `Exit (atexit)`.
  - `main_window.py`: `run_operation` i slots de progrés/error protegits amb `try/except` (una excepció en un slot pot tancar l'app).
  - `jobs.py`: `[CopyJob] START/END` al log per saber fins on va arribar una còpia.
- **v6.9.63** (2026-12-01): Versions reals a `__dependencies__`
  - `version.py` mostrava PySide6 6.11.2, Pillow 12.3.0, numpy 2.5.3...; ara reflecteix les instal·lades (PySide6 6.12.1, Pillow 13.0.0, pillow-heif 1.9.0, send2trash 2.2.0, py7zr 1.1.4, paramiko 5.1.0, cryptography 50.0.2, numpy 2.5.5).
- **v6.9.62** (2026-12-01): Nom sencer al tooltip
  - `file_system_model.py`: `ToolTipRole` retorna `nom_complet\nruta_completa` per a fitxers i carpetes; es veu en llista, detalls i icones quan el nom queda tallat.
  - `shell_browser.py`: tooltip amb el nom complet a la llista de l'iPhone.
- **v6.9.61** (2026-12-01): Neteja de codi orfe
  - Eliminades funcions sense cap referencia: `mtp_handler.copy_shell_items` i `_extract_child_name_from_sid`, `ShellBrowser.get_visible_items_text`, `ArchiveBrowser.get_visible_items_text`, `MainWindow._reapply_icon_after_show`, `utils.is_windows_special_file`, `file_constants.get_category_display_name` (+ `CATEGORY_DISPLAY_NAMES`), `archive_handler.get_display_path`, `terminal.is_wezterm_available`, `IconLoader.get_theme`, `assets/icon_utils.load_icon_from_path`.
  - Es mantenen (API pública o crida dinàmica): `run_*` dels plugins, `PluginAPI.*`, `PluginManager.get_plugin/load_plugins/reload_plugin`, `ActionRegistry.list_all/list_by_category`, `DirectoryWatcher.unwatch`.
  - `src/assets/icon_theme.py` no s'importa però es llegeix com a text des de `icon_loader.py`: no és codi mort.
  - Comprovat amb script AST: cap cos idèntic duplicat entre mòduls; l'únic `cancel_check x2` és dins de dos bucles de `CopyJob.run` (legítim).
- **v6.9.60** (2026-12-01): Clicar al panell de l'iPhone el fa actiu
  - `panel.py`: el `ShellBrowser` (widget, viewport o capçalera) emet `focused` en clicar; abans Copiar agafava el PC com a origen i sortia el diàleg "no es pot copiar a MTP".
  - `mtp_handler.py`: `_navigate_to_last_item_ex` retorna la carpeta pare → la mida esperada es llegeix amb `GetDetailsOf` i l'espera de `CopyHere` valida la mida real; carpetes amb 4 s d'estabilitat (abans 1,5 s).
- **v6.9.59** (2026-12-01): Copiar de l'iPhone fiable
  - `mtp_handler.py`: `CopyHere` és asíncrona → cada fitxer a una carpeta temporal `.jmcomander-mtp-<uuid>` i `_wait_for_shell_copy` (mida ±1 % estable 0,5 s; desconeguda 1,5 s; timeout 180 s) abans de moure al nom final. Flags `0x14` → `0x614` (NOCONFIRMMKDIR+NOERRORUI), 3 intents, `_ShellCache`, noms SID amb comes.
  - `jobs.py`: `MtpCopyJob` emet progrés amb nom visible i valida el destí. `actions.py`: copiar/moure per `queue_mtp_copy` (`transfer_pool`, 1 fil).
- **v6.9.58** (2026-12-01): Moure i eliminar amb la cua optimitzada
  - `engine.py`: `queue_delete`/`queue_secure_delete` també a `transfer_pool`; `jobs.py`: `DeleteJob` i `MoveJob` (mateix volum) en ordre alfabètic; `fs_utils.is_slow_destination` retorna True per UNC encara que el servidor no respongui (excepte `\\?\` i `\\.\`).
- **v6.9.57** (2026-11-27): Icones del shell sense MFC
  - `file_icons.py`: conversió HICON→QImage amb ctypes (`GetIconInfo`/`GetDIBits`, `DrawIconEx`+màscara per icones antigues), zero pywin32: `win32ui` fallava en un Windows net per falta de `mfc140u.dll`.
  - `panel.py`: `_perform_drop` resol la vista que posseeix el viewport i crida `view.indexAt(...)` (fix `'QWidget' object has no attribute 'indexAt'`).
- **v6.9.30 – v6.9.56**: detall al `CHANGELOG.md` (icones shell, modes de vista per panell, quick help, transferències ordenades, etc.).
- **v6.9.29** (2026-10-19): Botó iPhone visible a "Orden Barra" i toolbar principal
  - `toolbar_constants.py`: `iphone` a `TOOLBAR_MASTER_LAYOUT` (després de `explorer`).
  - `main_window.py`: acció `iphone` (icona `mdi-cellphone` nova) → `detect_iphone_panels()` als dos panells.
  - `config.py`: merge recol·loca `iphone` abans del spacer en configs antigues.
  - `version.py` bump 6.9.28 → 6.9.29.
- **v6.9.28** (2026-10-04): Botó iPhone a l'ajuda de la toolbar (roda dentada)
  - `toolbar_constants.py`: entrada `iphone` a `TOOLBAR_DISPLAY_NAMES` ("📱 Detectar iPhone / MTP") i `TOOLBAR_DEFAULT_TOOLTIPS` ("Detectar iPhone / dispositiu MTP connectat (a demanda)"). Apareix a les pestanyes "Orden Barra" i "Textos Ayuda" del SettingsDialog.
  - `panel.py`: el botó iPhone utilitza el tooltip del diccionari per consistència.
  - `version.py` bump 6.9.27 → 6.9.28. verify 79 PASS / 0 FAIL / 1 WARN. build BUILD SUCCESSFUL.
- **v6.9.27** (2026-10-04): Detecció MTP/iPhone a demanda (desactivada al iniciar)
  - `drive_combo.py`: `update_drives()` no afegeix l'entrada iPhone per defecte; nou mètode `detect_iphone_manual()` que força detecció i afegeix l'entrada al combo si n'hi ha dispositiu connectat.
  - `panel.py`: eliminat `QTimer` de detecció diferida (300ms); nou botó "iPhone" a la barra de navegació (`SP_ComputerIcon`) que crida `detect_iphone_manual()` al clicar. Zero enumeració COM al arrancar.
- **v6.9.26** (2026-10-04): Optimització d'arrancada
  - `file_system_model.py`: icones cachejades per extensió via `DecorationRole` + `QStyle.standardIcon()`, elimina crides Win32 `SHGetFileInfo` per fitxer (~430ms al cProfile)
  - `drive_combo.py`: paràmetre `include_iphone` per omitre detecció MTP al iniciar
  - `panel.py`: detecció MTP diferida 300ms (`QTimer.singleShot`) al panell esquerre
  - `main_window.py`: `_validate_startup_path()` no accepta paths shell inexistents (evita enumeració COM de "Aquest PC" si `config.json` té `left_path` d'iPhone no connectat)
- **v6.9.25** (2026-10-04): Terminal WezTerm amb fallback a PowerShell
  - Nou `src/core/terminal.py` (detecció PATH + rutes + registre, `wezterm start --cwd`); acció `open_wezterm` a `actions.py` amb avís + fallback PowerShell
  - Toolbar (`toolbar_constants.py`, `config.py`, `main_window.py`), menú natiu (`native_menu.py`: "Terminal (WezTerm)" fitxers+fons), icona `mdi-wezterm.svg`, `hiddenimports` al `.spec`
  - Nota: `src/core/actions.py` va desaparèixer del disc durant la sessió (fora del control de l'agent); reconstruït sencer des de la lectura verificada + re-aplicats els canvis WezTerm — compila i el registre carrega 29 accions
- **v6.9.24** (2026-09-24): Higiene + verify 0 FAIL + inici neteja ruff
  - `verify_automatica.py`: tret `progress_dialog.py` de la llista `dialogs` (codi mort) i check noms reservats reescrit via `RESERVED_NAMES`/`WINDOWS_RESERVED_NAMES` a `fs_content` → **79 PASS / 0 FAIL / 1 WARN**
  - Esborrats duplicats: `src/ui/panel(1).py`, `src/version(1).py` i els seus `.pyc` `(1)`
  - Creat `src/plugins/disk_space/__init__.py` (resol INP001)
  - Ruff en curs: de ~122 → ~87 errors (`--fix`, scripts temporals G004/SIM102/G201); **PENDENT**: reparar `native_menu.py:241` (sintaxi `try` orfe) i `panel.py:457-462` (F821 `s`/`o` fusionats) causats per `scripts/_fix_ruff2.py`, després completar ruff a 0 i re-validar
- **v6.9.23** (2026-09-01): Eliminada confirmació arxiu gran >100MB
  - `src/ui/panel.py:1001` eliminat `QMessageBox.question("Archivo grande","¿Abrirlo de todas formas?")` — doble-clic ara obre directe amb `QDesktopServices.openUrl` sense `os.path.getsize` (vídeos grans ja no pregunten)
- **v6.9.22** (2026-08-30): Millora UI còpia/moviment → mostrar nom del fitxer actual a la barra inline
  - `src/ui/panel.py` afegit `inline_progress_label` i `show_inline_progress(percent, text)`
  - `src/ui/main_window.py` `_on_dialog_progress` passa text i `_on_inline_file_started` actualitza etiqueta
  - Barra de progrés ara mostra `filename (current/total)` durant còpia/movent
- **v6.9.21** (2026-08-30): Fix F:\ protegit contra escritura + error visible
  - `F:\` Kingston `IsReadOnly=True` (WinError 19) → `CopyJob:278` distingeix cancel vs error i `main_window.py:929` mostra `QMessageBox.critical` (abans no apareixia barra)
  - Verificat: `F:\` NO escrivible, `D:\` SÍ (15 fitxers PASS)
- **v6.9.20** (2026-08-30): Fix carpetes buides + 8x estable
  - Revertit `global futures` → per-directori robust (`fs_utils.py:286` indent fix) + `CopyFileW` per tots + 8 workers → 0.17s
  - Cancel conserva parcial (15ms) sense `rmtree`
- **v6.9.19** (2026-08-30): Fase 5.1 9x més ràpid + cancel conserva
  - `CopyFileW` per TOTS + 8 workers + global futures → 1.34s→0.15s (`fs_utils.py:19,157`)
  - Cancel conserva parcial: ja NO esborra `dst` (`jobs.py:278`) — `cancelled` en 15ms
- **v6.9.18** (2026-08-30): Fase 5 rendiment còpies grans + cancel instantani
  - Cancel·lació instantània: `shutil.rmtree` del destí parcial ara en `Thread` daemon (abans bloquejava segons/minuts amb carpetes grans) — senyal `cancelled` en ~30ms (`jobs.py:273`)
  - `PARALLEL_COPY_WORKERS` 2→4 (`min(4, cpu_count)`) guanya ~30-50% en SSD amb molts fitxers petits (`fs_utils.py:19`)
  - `get_tree_size` timeout 1.5s→0.8s: carpetes grans comencen a copiar abans, fallback temps ja cobreix progress (`fs_utils.py:326`)
  - Fast-path `CopyFileW` per fitxers >64MB (Win32 natiu ~20-40% més ràpid) + cancel de futures pendents (`fs_utils.py:173`)
- **v6.9.17** (2026-08-27): Millores d'estabilitat al drill-down de disk_space
  - Es cancel·la l'escanys previ avant d'iniciar un nou escaneig per a evitar condicions de carrera que podien producir el tancament improvès del programa al navegar rapidament per carpetes.
- **v6.9.16** (2026-08-27): Millora de contrast a la selecció del drill-down de disk_space
  - Fons de selecció més fosc per a millor visibilitat de l'ítem escogit a l'arbre
- **v6.9.15** (2026-08-27): Esborrat de carpetes des del drill-down de disk_space
- **v6.9.12** (2026-08-25): Fase 3 rendiment còpies+MTP
  - MoveJob mateix volum → os.replace instantani; mida calculada 1 cop
  - MtpCopyJob(QRunnable): còpia iPhone en background amb progrés i cancel·lació (CoInitialize propi al worker)
  - _get_shell() singleton COM (4 Dispatch eliminats)
  - TTL negatiu iPhone 5min (evita escaneig COM a cada navegació sense iPhone)
  - ThreadPoolExecutor únic per còpia (no un per directori)
  - Caché detecció SSD per unitat
- **v6.9.13** (2026-08-26): Fase 4 SoC, consolidació d'utilitats i neteja de codi mort
  - format_size consolidat: única funció a core/utils.py, delegada per sync i shell_browser
  - Noms reservats Windows unificats: RESERVED_NAMES = WINDOWS_RESERVED_NAMES ∪ {".git"}
  - Codi mort esborrat: progress_dialog.py (291 línies), _refresh_views, change_directory_dialog, exit_btn
  - Acció "Acerca de" reparada: _show_about crida show_about_dialog
  - Rendiment filtre: fast-path a filterAcceptsRow (fill directe root sense filtre)
  - Duplicar (F9) en background: nou DuplicateJob, evita congelació UI amb carpetes grans
  - toolbar_manager: fix reconstructió del botó de Plugins (métode inexistent)
- **v6.9.14** (2026-08-27): Correccions pendents
  - **disk_space** arrencava al directori actiu (ex. C:\Users\JM); ara puja a l'arrel del disc amb `os.path.splitdrive` i mostra vista global
  - **disk_space** no apareixia al menú: `register()` duplicava el registre de `plugin.json`; ara `pass` (patró de la resta de plugins)
  - **image_converter**: el checkbox "Mantener proporción" no tenia cap efecte; ara calcula la dimensió que falta quan el checkbox està marcat
  - **disk_space drill-down recursiu** (nou): vista d'arbre amb mides agregades, percentatges, botó "← Subir" i "Obrir al Explorador"; escaneig en background amb `FolderSizeWorker` + `os.scandir`
- **v6.9.11** (2026-08-25): Fase 2 rendiment navegació
  - config.json només es guarda al closeEvent; menú recents lazy (botó pressed)
  - Fix senyal fantasma: path_input textEdited en lloc de textChanged
  - set_active_panel: CSS només quan canvia el color
  - Unificar _on_directory_loaded/_delayed_directory_refresh → _reapply_root_index; sort redundant a set_path eliminat
  - DriveCombo early-exit mateixa unitat; WM_DEVICECHANGE amb force_refresh=True
  - Model: caché mtimes al DisplayRole (1 stat/fitxer per directori carregat)
- **v6.9.10** (2026-08-25): Fase 1 seguretat de dades + bugs
  - MoveJob només esborra originals dels ítems copiats amb èxit (`CopyJob.copied_ok`)
  - send_to_trash mai escala a borrat permanent si la paperera falla
  - Fix fuita connexions botó cancel·lar in-line (disconnect abans de connect)
  - Fix jobs zombis a engine.active_jobs (cancelled també allibera)
  - plugin_manager: sys.path restaurat amb try/finally
- **v6.9.9** (2026-08-05): Vista iPhone amb columnes ordenables
  - Nou `ShellBrowser(QTreeWidget)` (src/ui/components/shell_browser.py) amb columnes Nom/Mida/Data de modificació
  - `list_shell_folder` obté mida i data reals via `GetDetailsOf` (columnes 2 i 3) — MTP no exposa item.Size
  - `_get_item_size` parseja "2,89 MB"/"978 B" a bytes; `_get_item_date` la data
  - Delegate `_SizeSortDelegate`: mostra mida formatada però ordena pel valor numèric
  - panel.py: mode shell usa `shell_browser` (get_selected_paths, invert, select, filter, double-click)
  - Verificat: navegació 93 carpetes → 93 fotos, ordenació per mida numèrica correcta
- **v6.9.8** (2026-08-05): Fix MTP/iPhone — navegació i còpia
  - Bug: a l'iPhone es veien les subcarpetes però no es podia obrir ni copiar res
  - Causa 1: el fallback de navegació shell només descomponia `\SID-{...}` i no els GUIDs `\{xxxx-...}` dels subnivells → mostrava el contingut del pare en lloc del fill
  - Fix 1: `_split_shell_path` + `_descend_shell` — navegació pas a pas per tots els segments (SID o GUID)
  - Fix 2: `copy_shell_items` — còpia MTP amb `Shell.CopyHere` (0x14 silent); `_copy_files`/`_move_files` a actions.py detecten paths shell i usen CopyHere en lloc de shutil
  - Verificat: navegació 3 nivells (Internal Storage → 201906_a → fotos) + còpia de 2 fotos real
- **v6.9.7** (2026-07-13): Fix P0 — crash amb fitxers >2GB (overflow int 32-bit)
  - Causa real del "0% i no es pot cancel·lar": `JobSignals.total_size = Signal(int)` a PySide6 és un int de C++ de 32 bits (màx 2.147.483.647). Amb fitxers >2GB, `total_size.emit()` llençava OverflowError → el job moria a la 1a línia → 0% permanent i sense cancel·lació
  - Fix: `total_size = Signal("qint64")` (64 bits) a jobs.py:27
  - Verificat: move real de 5.91GB C:→E: amb 109 updates de progrés, 6.1s, sense error
- **v6.9.6** (2026-07-13): Fix crític — move es penjava per conflicte no resolt
  - Causa real: el CopyJob intern del MoveJob emetia `conflict` sense cap receptor — si el destí ja té el fitxer, esperava una decisió que mai arribava → 0% infinit
  - Fix: `copy_job.signals.conflict.connect(self.signals.conflict.emit)` perquè l'engine resolgui el conflicte via diàleg
  - Fix: cancel·lació propagada al CopyJob intern (`MoveJob._copy_job.cancel()`)
  - Test: move amb conflicte (overwrite) resolt en 0.1s; 2 fitxers de 600MB amb 160 updates de progrés
- **v6.9.5** (2026-07-13): Fix crític — move entre unitats es penjava
  - Causa: `shutil.move` entre unitats diferents fa copy+delete a cegues, sense progrés ni cancel·lació (models 8GB+ → 0% durant minuts)
  - Fix: MoveJob reutilitza CopyJob (progrés + cancel·lació + paral·lelisme) i elimina originals al final
  - Test: move 300MB amb 88 updates de progrés; cancel·lació preserva l'original
- **v6.9.4** (2026-07-13): Fix crític — còpia de fitxers grans bloquejada
  - Causa: `fdst.truncate(size)` pre-allocava l'espai escrivint zeros; amb 8GB bloquejava la còpia durant minuts (0% i sense cancel·lació)
  - Fix: pre-allocació NOMÉS per fitxers ≤64MB (jobs.py:295 + fs_utils.py:215)
  - Buffer de còpia a jobs.py unificat a 4MB (consistent amb fs_utils)
  - Test: còpia de 200MB amb 59 updates de progrés, sense bloqueig
- **v6.9.3** (2026-07-13): Simplificació progrés — una sola barra
  - Eliminat diàleg modal (ProgressDialog) de les operacions
  - `run_operation_with_dialog` → `run_operation`: només barra in-line al panell ACTIU (no als 2 panells ni barra d'estat)
  - Neteja imports ProgressDialog, botons cancel_btn de la barra d'estat, i referències `_operation_dialog`
- **v6.9.2** (2026-07-13): Còpia paral·lel per directori
  - T7: `ThreadPoolExecutor` (2 workers) copia fitxers en paral·lel dins de cada directori de `copytree_with_progress`
  - `_copy_single_file` extraïda com a funció auxiliar thread-safe; comptadors amb `stats_lock`
  - Callback de progrés protegit amb lock a jobs.py (thread-safe)
- **v6.9.1** (2026-07-13): Cancel·lació in-line + pre-allocació + progrés USB lent
  - T4: Botó X a la barra de progrés in-line (QFrame amb QProgressBar + cancel) — panel.py + main_window.py
  - T5: Pre-allocar fitxer destí amb `fdst.truncate(size)` per reduir fragmentació USB (fs_utils.py + jobs.py)
  - T6: `progress_callback` sempre actiu; mode USB lent avança per temps (0.5s/1%) — cap de congelació visual
- **v6.9.0** (2026-07-13): Optimizacions rendiment + UX
  - T1: Barra de progrés in-line sota el nav_frame (panel.py + main_window.py) — no modal
  - T2: `get_tree_size` amb timeout 1.5s — si USB lent, salta estimació i mostra progrés per fitxers
  - T3: ~~Confirmació abans d'obrir arxius >100MB a unitats lentes (QMessageBox)~~ eliminat a v6.9.23
  - `fs_utils.py`: buffer 1MB→4MB, eliminat rmtree(dst) previ, throttle callback 1MB
  - `progress_dialog.py`: timer 50ms→100ms, eliminats repaint()/processEvents() redundants
  - Breadcrumb: colors explícits (#1a1a1a/#666) per visibilitat als dos panells
- **v6.8.3** (2026-07-13): Optimització operacions fitxer + breadcrumb
  - P1: `breadcrumb_bar.py` — colors explícits `#1a1a1a`/`#666` en lloc de `palette(text)` per visibilitat al panell inactiu
  - P1: `main_window.py` — estils `#navFrame`/`BreadcrumbBar` al `set_active_panel`
  - P2: `fs_utils.py` — buffer 1MB→4MB, eliminat `rmtree(dst)` previ (bloquejava a USB), throttle callback cada ~1MB
  - P2: `progress_dialog.py` — timer 50ms→100ms, eliminat `repaint()`/`processEvents()` redundants
  - Fix: `breadcrumb_bar.py` — capturar el widget una sola vegada abans de `setParent(None)`/`deleteLater()` a `_rebuild()` (evita `AttributeError` a `item.widget()` al segon `set_path()`)
- **v6.8.0** (2026-07-07): Refactor profund SoC
  - P0: `breadcrumb_bar.py` — `setParent(None)` abans de `deleteLater()` per evitar widgets penjats visualment
  - P1: `panel.py` — `path_changed` signal com a única font de veritat; nav widgets (breadcrumb, path_input, drive_combo, tabs) s'actualitzen via signal handler `_on_path_changed_update_nav`
  - P2a: `src/core/directory_watcher.py` — nou; watcher + polling extret de panel.py
  - P2b: `set_path` descompost en `_apply_to_model`, `_apply_to_archive`, `_push_history`, `_on_path_changed_update_nav`
  - `panel.py` −152 línies (1594 → 1442)
  - P3: `core/actions.py` — `ActionContext` + handlers per copy/move/delete/terminal/create_folder/view/edit; `main_window.py` delega via `_run_action()`, −10 imports inlines
  - Build verificat: `PyInstaller` v6.22.2 (rebuild 18/08/2026)
- **v6.7.1**: Fallback directori usuari si USB desconnectat
- **v6.7.0**: Neteja Ruff 0 errors, 80/80 tests
- **v6.6.0**: Neteja codi mort, imports, fitxers orfes

 Versions anteriors: veure `CHANGELOG.md`

## Fixos recents
- **2026-07-29**: Breadcrumb / DriveCombo bug deixa el DriveCombo en "Local"
  - Causa: a `_rebuild()` el widget es capturava dues vegades; al segon `set_path()` el widget ja estava garbage-collectejar i `item.widget()` llançava `AttributeError`, tallant `_on_path_changed_update_nav`
  - Fix: capturar el widget una sola vegada a la variable local abans de `setParent(None)`/`deleteLater()` a `breadcrumb_bar.py`
- **2026-07-07**: Breadcrumb no s'actualitzava en navegar per bookmarks
  - Causa: `deleteLater()` sense `setParent(None)` a `_rebuild` — widgets vells seguien renderitzant-se
  - Fix: `item.widget().setParent(None)` abans de `deleteLater()` a `breadcrumb_bar.py:118`
  - Addicional: refactor P1+P2 per prevenir bugs similars
- **2026-06-30**: Botons Terminal/PowerShell no funcionaven
  - Causa: `shell=True` en `subprocess.Popen` doblava wrapping amb `cmd.exe /c`, i PowerShell usava cometes simples
  - Fix: eliminar `shell=True` de `main_window.py:533` i `native_menu.py:613,624`; PowerShell amb `f'Set-Location "{path}"'`

## Arquitectura d'accions (P3)

```
main_window.py                core/actions.py
─────────────────             ──────────────
setup_actions()               ActionRegistry + ActionContext
setup_function_bar()          handlers: _copy_files, _delete_files, etc.
  ↓ via _run_action("id")     ↓ ctx.active_panel, ctx.engine, ctx.parent
```

- `ActionContext` conté: `active_panel`, `inactive_panel`, `engine`, `bookmarks`, `parent`, `run_operation`, `refresh_bookmarks_bar`, `update_bookmarks_menu`
- Per afegir una acció nova: (1) crear handler `_fn(ctx)` a `actions.py`, (2) registrar amb `action_registry.register(Action(id="...", handler=_fn))`, (3) cridar des de main_window amb `self._run_action("id")`
- Les accions sense handler (pures UI: rename, select_all, etc.) es queden a main_window
- Els handlers d'accions NO importen MainWindow — només `ActionContext`

## Regles
- Pre-run: `verify_automatica.py` abans de cada build
- No tocar git sense permís
- Build: `build.bat` des de l'arrel del projecte (paths relatius al `.spec`)
- Si es crea un fitxer .py nou al core, afegir-lo a `hiddenimports` del `.spec`
- `DirectoryWatcher` es crea a `panel.py` i es connecta via `directory_changed → _on_watcher_refresh`
- El breadcrumb `_rebuild` ha de fer `setParent(None)` + `deleteLater()` per evitar artefactes visuals
- `ActionContext` es construeix via property `_action_context` a MainWindow — no cal crear-lo manualment
