"""
Gestió de dispositius MTP (Media Transfer Protocol) com iPhone.
Inclou detecció d'iPhone connectat via USB i navegació via Shell Namespace de Windows.

Extret de panel.py per complir amb SoC (Separation of Concerns).
"""

import logging
import os
import shutil
import time
import uuid

import win32com.client

logger = logging.getLogger(__name__)

_iphone_cache = None
_iphone_cache_time = 0
_IPHONE_CACHE_TIMEOUT = 30  # resultat positiu (iPhone connectat)
_IPHONE_NEGATIVE_TTL = 300  # sense iPhone: no re-escanejar COM a cada navegació
_shell_app = None  # singleton COM — tot corre al thread d'UI, afinitat garantida

# --- Còpia des de MTP/iPhone ------------------------------------------------
# CopyHere és ASÍNCRON: retorna molt abans que el fitxer estigui copiat. Si no
# s'espera, el job acaba, CoUninitialize mata la transferència i queden fitxers
# a mitges (o cap). Per això es copia a una carpeta temporal dins del destí,
# s'espera que l'arbre deixi de créixer i després es mou al nom definitiu.
_MTP_COPY_FLAGS = 0x0004 | 0x0010 | 0x0200 | 0x0400
# FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOCONFIRMMKDIR | FOF_NOERRORUI
_MTP_POLL_INTERVAL = 0.4
_MTP_STABLE_SECONDS = 1.5  # mida desconeguda: sense canvis = acabat
_MTP_STABLE_FOLDER_SECONDS = 4.0  # carpetes: marge més gran entre fitxers
_MTP_CONFIRM_SECONDS = 0.5  # mida coneguda: confirmació després de coincidir
_MTP_STALL_SECONDS = 180.0  # sense cap canvi de mida = còpia encallada
_MTP_MAX_SECONDS = 6 * 3600  # per element (vídeos molt grans)


def _get_shell():
    """Retorna la instància COM Shell.Application reutilitzada.
    Crear un Dispatch per crida costava ~100ms i deixava objectes COM solts."""
    global _shell_app  # noqa: PLW0603
    if _shell_app is None:
        _shell_app = win32com.client.Dispatch("Shell.Application")
    return _shell_app


def _sid_name(part):
    """Nom visible d'un segment ``SID-{NUM,Nom,Mida}``; None si no és un SID.

    El nom pot contenir comes (``SID-{40001,IMG,1.JPG,12345}``): per això es
    descarta només el primer camp (número) i l'últim (mida).
    """
    text = str(part).strip()
    if text.lower().startswith("sid-"):
        text = text[4:]
    if not text.startswith("{") or not text.endswith("}"):
        return None
    payload = text[1:-1]
    pieces = payload.split(",")
    if len(pieces) < 2:
        return None
    name = ",".join(pieces[1:-1]) if len(pieces) > 2 else pieces[1]
    return name.strip() or None


def _sid_token(part):
    """Token per buscar dins ``item.Path`` quan el nom no és fiable."""
    token = str(part).strip().lower()
    if token.lower().startswith("sid-"):
        return token
    return token if token.startswith("{") and token.endswith("}") else None


def get_iphone_storage_path(force_refresh=False):
    """
    Retorna (path, name) de l'emmagatzematge intern del primer iPhone detectat.
    Si no troba 'Internal Storage', retorna la ruta del dispositiu.

    Args:
        force_refresh: Si True, ignora el cache i força nova detecció
    """
    global _iphone_cache, _iphone_cache_time  # noqa: PLW0603

    logger.debug(
        "get_iphone_storage_path llamado: force_refresh=%s, cache_time=%s, cache=%s",
        force_refresh,
        _iphone_cache_time,
        _iphone_cache,
    )

    if not force_refresh and _iphone_cache_time > 0:
        # TTL llarg per resultats negatius: en màquines SENSE iPhone, passats els
        # 30s cada navegació disparava una enumeració COM completa de "Aquest PC"
        ttl = _IPHONE_CACHE_TIMEOUT if _iphone_cache else _IPHONE_NEGATIVE_TTL
        elapsed = time.time() - _iphone_cache_time
        if elapsed < ttl:
            logger.debug(
                f"Usando cache de iPhone (hace {elapsed:.1f}s, resultado: {_iphone_cache})"  # noqa: G004
            )
            return _iphone_cache

    try:
        shell = _get_shell()
        computers = shell.NameSpace("shell:::{20D04FE0-3AEA-1069-A2D8-08002B30309D}")
        if computers is None:
            logger.debug("No se pudo obtener el namespace de This PC")
            _iphone_cache = None
            _iphone_cache_time = time.time()
            logger.debug("Cache guardado: None (tiempo: %s)", _iphone_cache_time)
            return None

        for item in computers.Items():
            if item.Name and "iPhone" in item.Name:
                logger.debug("Dispositivo iPhone encontrado: %s, Path: %s", item, item)

                try:
                    device_folder = shell.NameSpace(item.Path)
                    if device_folder:
                        items_in_device = device_folder.Items()
                        logger.debug("Items en dispositivo iPhone: %s", items_in_device)

                        result = (item.Path, f"{item.Name}")
                        logger.debug("Retornant dispositiu base iPhone: %s", item)

                        _iphone_cache = result
                        _iphone_cache_time = time.time()
                        logger.debug("Cache guardat: %s", result)
                        return result
                except Exception as folder_error:  # noqa: BLE001
                    logger.debug(
                        f"Error accediendo al folder del iPhone {item.Name}: {folder_error}"  # noqa: G004
                    )

                logger.debug("Usando ruta del dispositivo directamente: %s", item)
                result = (item.Path, item.Name)
                _iphone_cache = result
                _iphone_cache_time = time.time()
                logger.debug(
                    "Cache guardado: fallback dispositivo (tiempo: %s)", _iphone_cache_time
                )
                return result

        logger.debug("No se encontraron dispositivos iPhone en This PC")
    except Exception as e:  # noqa: BLE001
        logger.warning("Error detectando iPhone via shell: %s", e)

        try:
            wmi = win32com.client.GetObject("winmgmts:")
            devices = wmi.ExecQuery("SELECT * FROM Win32_PnPEntity WHERE Name LIKE '%iPhone%'")
            for device in devices:
                logger.debug("Dispositivo iPhone WMI: %s, DeviceID: %s", device, device)
        except Exception as wmi_error:  # noqa: BLE001
            logger.debug("Error en detección WMI: %s", wmi_error)

    _iphone_cache = None
    _iphone_cache_time = time.time()
    logger.debug("Cache guardado: No hay iPhone (tiempo: %s)", _iphone_cache_time)
    return None


def list_shell_folder(path):
    """
    Llista el contingut d'una carpeta usant Shell.Namespace de Windows.
    Funciona per a rutes de dispositiu MTP com iPhone.
    """
    try:
        logger.info("list_shell_folder: intentanto listar %s", path)
        shell = _get_shell()

        folder = shell.NameSpace(path)
        if folder is None:
            logger.warning("Shell folder es None para path: %s", path)
            return _list_shell_folder_fallback(path, shell)

        logger.debug("Folder obtenido exitosamente para %s", path)

        folder_items = folder.Items()
        item_count = folder_items.Count
        logger.info("Items encontrados: %s para path: %s", item_count, path)

        items = []

        try:
            for item in folder_items:
                try:
                    name = item.Name
                    item_path = item.Path
                    is_dir = item.IsFolder
                    size = _get_item_size(folder, item, is_dir)
                    mtime = _get_item_date(folder, item)

                    items.append(
                        {
                            "name": name,
                            "path": item_path,
                            "is_dir": is_dir,
                            "size": size,
                            "mtime": mtime,
                        }
                    )
                    logger.debug(" Item: %s (carpeta: %s) -> %s", name, is_dir, item_path)
                except Exception as inner_e:  # noqa: BLE001
                    logger.warning("Error procesando item: %s", inner_e)
        except Exception as iter_e:  # noqa: BLE001
            logger.warning("Error iterando sobre folder_items: %s", iter_e)

        logger.info("Total items devueltos: %s", len(items))
        return items  # noqa: TRY300

    except Exception as e:  # noqa: BLE001
        logger.warning("Error listing shell folder %s: %s", path, e)
        return []


def _get_item_size(folder, item, is_dir):
    """Mida en bytes. GetDetailsOf (columna 2) és el que dona MTP de pressa;
    si no en surt res es prova System.Size, que és exacte."""
    if is_dir:
        return 0
    size = _size_from_details(folder, item)
    if size:
        return size
    try:
        raw = item.ExtendedProperty("System.Size")
        return int(raw) if raw else 0
    except Exception:  # noqa: BLE001
        return 0


def _size_from_details(folder, item):
    """Converteix el text de GetDetailsOf ('2,89 MB') a bytes (arrodonit)."""
    try:
        detail = folder.GetDetailsOf(item, 2)
        if not detail:
            return 0
        detail = detail.strip().replace("\xa0", " ")
        # Format "2,89 MB", "1.024 KB", "500 bytes"
        parts = detail.split(" ")
        if len(parts) != 2:
            return 0
        try:
            value = float(parts[0].replace(",", "."))
        except ValueError:
            return 0
        unit = parts[1].lower()
        mult = {
            "bytes": 1,
            "kb": 1024,
            "mb": 1024**2,
            "gb": 1024**3,
            "tb": 1024**4,
        }
        factor = mult.get(unit, 0)
        return int(value * factor) if factor else 0
    except Exception:  # noqa: BLE001
        return 0


def _get_item_date(folder, item):
    """Obtenir data de modificació via GetDetailsOf (columna 3)."""
    try:
        detail = folder.GetDetailsOf(item, 3)
        if not detail:
            return None
        # Formats possibles: "30/6/2019 15:42" o amb hora
        return detail.strip()
    except Exception:  # noqa: BLE001
        return None


def _list_shell_folder_fallback(path, shell):
    """
    Fallback per a rutes MTP/iPhone on shell.NameSpace() no funciona directament.
    Navega des del dispositiu pare baixant per CADA segment del path (SID o GUID),
    usant GetFolder sobre els items que coincideixin.
    """
    logger.info("Intent fallback per a path: %s", path)
    path_str = str(path)

    parts = _split_shell_path(path_str)
    if not parts:
        logger.warning("No s'han trobat parts navegables a: %s", path_str)
        return []

    try:
        folder = shell.NameSpace(path_str)
        if folder is not None:
            # NameSpace directe ja funciona
            items = _collect_folder_items(folder)
            logger.info("Fallback (directe): %s items", len(items))
            return items

        # Si NameSpace falla, navegar des de la base del dispositiu
        base_path = path_str.split("\\SID-", maxsplit=1)[0].split("\\{", maxsplit=1)[0].rstrip("\\")
        folder = shell.NameSpace(base_path)
        if folder is None:
            folder = _find_mtp_device_folder(shell, base_path, [])
            if folder is None:
                logger.warning("No s'ha pogut trobar el dispositiu MTP")
                return []

        for part in parts:
            folder = _descend_shell(folder, part)
            if folder is None:
                logger.warning("No s'ha pogut baixar al segment: %s", part)
                return []

        items = _collect_folder_items(folder)
        logger.info("Fallback: retornant %s items", len(items))
    except Exception as e:  # noqa: BLE001
        logger.warning("Error en fallback list_shell_folder: %s", e)
        return []

    return items


def _descend_shell(folder, part):
    """
    Baixa un nivell dins un Folder shell fins al subitem que coincideix amb `part`.
    `part` pot ser un SID (SID-{NUM,Nom,Mida}) o un GUID ({xxxx-...}).
    Retorna el subfolder o None si no troba coincidència.
    """
    part = str(part)
    target_name = _sid_name(part)
    part_token = part.lower()

    for item in folder.Items():
        if not item.IsFolder:
            continue
        item_name = str(item.Name)
        # Coincideix per nom visible (SID) o pel token del path (GUID/SID)
        if target_name is not None and item_name == target_name:
            sub = item.GetFolder
            return sub if sub is not None else None
        try:
            if part_token in str(item.Path).lower():
                sub = item.GetFolder
                return sub if sub is not None else None
        except Exception:  # noqa: BLE001
            continue

    return None


def _extract_child_name_from_sid(path_or_seg):
    """Extreu el nom del fill d'una ruta MTP amb format SID-{...,Nom,...}
    o directament d'un segment {NUM,Nom,Mida}."""
    sid_and_child = path_or_seg.split("\\SID-")[-1] if "\\SID-" in path_or_seg else path_or_seg
    return _sid_name(sid_and_child)


def _find_mtp_device_folder(shell, hardware_path, child_names):  # noqa: ARG001
    """Troba dispositiu MTP navegant des de This PC i retorna la carpeta arrel.
    Cerca items amb SID- al path (dispositius portables)."""
    computers = shell.NameSpace("shell:::{20D04FE0-3AEA-1069-A2D8-08002B30309D}")
    if computers is None:
        return None

    for item in computers.Items():
        if not item.IsFolder:
            continue
        try:
            item_path = str(item.Path)
            if "SID-" not in item_path:
                continue
            folder = item.GetFolder
            if folder is not None:
                logger.info("MTP trobat a This PC: %s", item.Name)
                return folder
        except Exception:  # noqa: BLE001
            continue

    logger.warning("No s'ha trobat MTP a This PC per: %s", hardware_path)
    return None


def _collect_folder_items(folder):
    """Recull els items d'un Folder object del Shell."""
    items = []
    for sub_item in folder.Items():
        try:
            is_dir = sub_item.IsFolder
            items.append(
                {
                    "name": sub_item.Name,
                    "path": sub_item.Path,
                    "is_dir": is_dir,
                    "size": _get_item_size(folder, sub_item, is_dir),
                    "mtime": _get_item_date(folder, sub_item),
                }
            )
        except Exception:  # noqa: BLE001
            pass
    return items


def get_shell_display_name(shell_path):
    """Retorna el nom de visualització per a rutes shell (com iPhone)."""
    text = str(shell_path)
    if "\\SID-" in text:
        name = _sid_name(text.rsplit("\\SID-", 1)[-1])
        if name:
            return name
    return text.rsplit("\\", 1)[-1] if "\\" in text else "iPhone"


def open_shell_file(shell_path):
    """
    Obre un fitxer dins d'un dispositiu MTP (iPhone) amb l'aplicació per defecte.
    Navega des de l'arrel fins al fitxer i invoca el verb 'open'.
    """
    logger.info("open_shell_file: %s", shell_path)
    path_str = str(shell_path)
    shell = _get_shell()

    # Navegar al pare i trobar l'item
    item = _navigate_to_last_item(path_str, shell)
    if item is None:
        logger.warning("No s'ha trobat l'item per: %s", shell_path)
        return False

    try:
        item.InvokeVerb("open")
        logger.info("InvokeVerb('open') executat per: %s", item.Name)
    except Exception as e:  # noqa: BLE001
        logger.warning("Error InvokeVerb('open') per %s: %s", shell_path, e)
        return False

    return True


class _ShellCache:
    """Cache de Folder/items per a un mateix apartament COM (durada d'un job).

    Enumerar carpetes MTP per USB és molt lent (centenars de ms per carpeta);
    sense cache, copiar 100 fotos re-enumerava DCIM 100 vegades.
    """

    def __init__(self, shell):
        self._shell = shell
        self._folders = {}
        self._items = {}

    def folder(self, path):
        if path not in self._folders:
            try:
                self._folders[path] = self._shell.NameSpace(path)
            except Exception:  # noqa: BLE001
                self._folders[path] = None
        return self._folders[path]

    def set_folder(self, path, folder):
        self._folders[path] = folder
        return folder

    def items(self, path, folder):
        if path not in self._items:
            entries = []
            if folder is not None:
                try:
                    entries = [(str(item.Name), item) for item in folder.Items()]
                except Exception:  # noqa: BLE001
                    logger.warning("No s'han pogut enumerar els items de %s", path)
                    entries = []
            self._items[path] = entries
        return self._items[path]


def _folder_of(cache, shell, path):
    if cache is not None:
        return cache.folder(path)
    try:
        return shell.NameSpace(path)
    except Exception:  # noqa: BLE001
        return None


def _items_of(cache, folder, path):
    if cache is not None:
        return cache.items(path, folder)
    return [(str(i.Name), i) for i in folder.Items()]


def _tree_signature(root):
    """(nombre de fitxers, bytes totals) d'un arbre local, per detectar progrés.

    ``os.stat`` (no ``DirEntry.stat``): la mida de la cache de directori de
    Windows es queda a 0 mentre el fitxer està obert i creixent.
    """
    files = 0
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                else:
                    total += os.stat(entry.path).st_size
                    files += 1
            except OSError:
                continue
    return files, total


def _wait_for_shell_copy(tmp_dir, expected_size=0, is_folder=False):
    """Espera que CopyHere acabi de debò.

    CopyHere no té esdeveniment de final: es considera acabat quan l'arbre
    temporal té fitxers i (a) si es coneix la mida, coincideix amb la d'origen
    i no canvia des de fa ``_MTP_CONFIRM_SECONDS``; (b) si no es coneix, no
    canvia des de fa ``_MTP_STABLE_SECONDS`` (per a carpetes, un marge més gran
    ``_MTP_STABLE_FOLDER_SECONDS``, perquè el shell pot fer pauses entre fitxers).
    """
    started = time.monotonic()
    last_state = None
    last_change = started
    while True:
        state = _tree_signature(tmp_dir)
        now = time.monotonic()
        if state != last_state:
            last_state = state
            last_change = now
        files, size = state
        stable = now - last_change
        if files:
            if expected_size > 0:
                tolerance = max(65536, int(expected_size * 0.01))
                if abs(size - expected_size) <= tolerance and stable >= _MTP_CONFIRM_SECONDS:
                    return
            elif stable >= (
                _MTP_STABLE_FOLDER_SECONDS if is_folder else _MTP_STABLE_SECONDS
            ):
                return
        if stable >= _MTP_STALL_SECONDS:
            if files:
                msg = f"La còpia s'ha aturat a mitges: {files} fitxer(s), {size} bytes"
            else:
                msg = "El dispositiu no ha començat a copiar (MTP sense resposta)"
            raise TimeoutError(msg)
        if (now - started) >= _MTP_MAX_SECONDS:
            msg = "Temps d'espera exhaurit copiant del dispositiu"
            raise TimeoutError(msg)
        time.sleep(_MTP_POLL_INTERVAL)


def _unique_destination(dst):
    """Retorna un path lliure a destí (afegeix ' (n)' si cal)."""
    if not os.path.exists(dst):
        return dst
    base, ext = os.path.splitext(dst)
    i = 1
    while os.path.exists(f"{base} ({i}){ext}"):
        i += 1
    return f"{base} ({i}){ext}"


def _move_copy_to_destination(tmp_dir, dst_folder):
    """Mou el contingut de la carpeta temporal al destí definitiu."""
    final_name = ""
    for name in os.listdir(tmp_dir):
        src = os.path.join(tmp_dir, name)
        dst = _unique_destination(os.path.join(dst_folder, name))
        shutil.move(src, dst)
        final_name = os.path.basename(dst)
    return final_name


def copy_shell_items(shell_paths, dst_folder):
    """
    Copia items MTP (iPhone) al destí usant Shell.CopyHere de Windows.
    Retorna (copiats, errors) amb els noms.
    Síncron — per a còpies des de la UI fer servir MtpCopyJob (jobs.py).
    """
    shell = _get_shell()
    cache = _ShellCache(shell)
    copied = []
    errors = []

    for shell_path in shell_paths:
        try:
            copied.append(_copy_single_shell_item(shell, dst_folder, shell_path, cache))
        except Exception as e:  # noqa: BLE001
            logger.warning("Error copiant %s: %s", shell_path, e)
            errors.append(get_shell_display_name(shell_path))

    return copied, errors


def _copy_single_shell_item(shell, dst_folder, shell_path, cache=None):
    """Copia UN element shell (MTP) al destí i retorna el nom final.

    CopyHere és asíncrona i no informa del final; per no donar per bona una
    còpia a mitges es copia a una subcarpeta temporal del destí, s'espera que
    l'arbre deixi de créixer (i que la mida coincideixi amb la d'origen) i
    després es mou al lloc definitiu amb el primer nom lliure.
    """
    if not dst_folder or not os.path.isdir(dst_folder):
        msg = f"Destí no vàlid: {dst_folder}"
        raise ValueError(msg)

    item, parent = _navigate_to_last_item_ex(str(shell_path), shell, cache)
    if item is None:
        msg = f"Item no trobat: {shell_path}"
        raise LookupError(msg)

    name = str(item.Name)
    is_dir = bool(item.IsFolder)
    expected = _get_item_size(parent, item, is_dir) if parent is not None and not is_dir else 0

    tmp_dir = os.path.join(dst_folder, f".jmcomander-mtp-{uuid.uuid4().hex[:12]}")
    os.makedirs(tmp_dir, exist_ok=False)
    try:
        tmp_ns = shell.NameSpace(tmp_dir)
        if tmp_ns is None:
            msg = f"No s'ha pogut obrir la carpeta temporal: {tmp_dir}"
            raise OSError(msg)

        attempts = 0
        while True:
            attempts += 1
            try:
                tmp_ns.CopyHere(item, _MTP_COPY_FLAGS)
                break
            except Exception as exc:
                if attempts >= 3:
                    msg = f"CopyHere ha fallat per {name}: {exc}"
                    raise OSError(msg) from exc
                logger.warning(
                    "CopyHere ha fallat (intent %d/3) per %s: %s", attempts, name, exc
                )
                time.sleep(1.5)

        _wait_for_shell_copy(tmp_dir, expected, is_folder=is_dir)
        return _move_copy_to_destination(tmp_dir, dst_folder)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _navigate_to_last_item(path_str, shell):
    """Compatibilitat: retorna només l'item (o None)."""
    item, _parent = _navigate_to_last_item_ex(path_str, shell)
    return item


def _navigate_to_last_item_ex(path_str, shell, cache=None):  # noqa: PLR0912
    """
    Navega des de l'arrel d'un path shell fins al darrer item (fitxer o carpeta).
    Retorna (item, folder_pare) o (None, None).
    Gestiona tant segments SID-{NUM,Nom,Mida} com GUIDs.
    """
    parts = _split_shell_path(path_str)
    if not parts:
        return None, None

    # Base del dispositiu: tot el path abans del primer SID/GUID
    base_path = path_str.split("\\SID-")[0].split("\\{")[0].rstrip("\\")
    current_path = base_path
    folder = _folder_of(cache, shell, current_path)
    if folder is None:
        # Alguns dispositius no accepten NameSpace al path base.
        folder = _find_mtp_device_folder(shell, base_path, [])
        if folder is None:
            return None, None
        if cache is not None:
            cache.set_folder(current_path, folder)

    last_item = None
    last_parent = None
    for part in parts:
        target_name = _sid_name(part)
        token = _sid_token(part)
        entries = _items_of(cache, folder, current_path)

        found_item = None
        if target_name is not None:
            for item_name, item in entries:
                if item_name == target_name:
                    found_item = item
                    break
        if found_item is None and token is not None:
            for _item_name, item in entries:
                try:
                    if token in str(item.Path).lower():
                        found_item = item
                        break
                except Exception:  # noqa: BLE001
                    continue

        if found_item is None:
            logger.warning("Segment MTP no trobat: %s (path: %s)", part, path_str)
            return None, None

        last_item = found_item
        last_parent = folder
        current_path = f"{current_path}\\{part}"
        if found_item.IsFolder:
            sub_folder = found_item.GetFolder
            if sub_folder is None:
                sub_folder = _folder_of(cache, shell, current_path)
            folder = sub_folder
            if cache is not None and folder is not None:
                cache.set_folder(current_path, folder)
        else:
            folder = None

    return last_item, last_parent


def _split_shell_path(path_str):
    r"""
    Descompon un path shell MTP en segments navegables.
    Ex: ::{CLSID}\\\?\usb#...\SID-{NUM,Nom,Mida}\{GUID1}\{GUID2}
    -> ['SID-{NUM,Nom,Mida}', '{GUID1}', '{GUID2}']
    """
    path_str = str(path_str)
    parts = []
    current = path_str
    while True:
        low = current.lower()
        sid_idx = low.find("\\sid-")
        guid_idx = low.find("\\{")
        if sid_idx == -1 and guid_idx == -1:
            break
        idx = sid_idx if sid_idx != -1 and (guid_idx == -1 or sid_idx < guid_idx) else guid_idx
        rest = current[idx + 1 :]
        # Trobar el final del segment
        end = len(rest)
        sid_next = rest.lower().find("\\sid-", 5 if rest.lower().startswith("sid-") else 1)
        guid_next = rest.lower().find("\\{", 5 if rest.lower().startswith("sid-") else 1)
        candidates = [e for e in (sid_next, guid_next) if e != -1]
        if candidates:
            end = min(candidates)
        parts.append(rest[:end])
        current = current[idx + 1 + end :]

    return parts
