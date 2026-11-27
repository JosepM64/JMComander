import ctypes
import logging
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)

# Mantener import para compatibilidad
import send2trash  # noqa: E402

ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33

OPTIMAL_BUFFER_SIZE = 4 * 1024 * 1024  # 4MB — millor rendiment a USB lent
# v6.9.19: 2→4→8 workers + CopyFileW per tots els fitxers; prova carpetes grans
# abans creava estructura + copiat lent (loop Python per cada fitxer)
PARALLEL_COPY_WORKERS = min(8, (os.cpu_count() or 4) * 2)

# Noms reservats Windows (+ .git que copytree ha de saltar) — font única a utils
from src.core.utils import WINDOWS_RESERVED_NAMES as _WIN_RESERVED  # noqa: E402

RESERVED_NAMES = set(_WIN_RESERVED) | {".git"}

DRIVE_REMOVABLE = 2
DRIVE_REMOTE = 4


def is_slow_destination(path):
    """True si el destí és un dispositiu extraïble (USB) o una unitat de xarxa.

    En aquests destins convé copiar d'un fitxer a l'altre (1 sol worker):
    escriure diversos fitxers alhora satura la memòria cau del dispositiu i
    el fa molt més lent.
    """
    if os.name != "nt":
        return False
    abs_path = os.path.abspath(path)
    # v6.9.58: les rutes UNC (\\servidor\share) són xarxa encara que el servidor
    # no respongui ara: GetDriveTypeW retornaria DRIVE_NO_ROOT_DIR i es copiaria
    # amb 8 workers, saturant el link. Les rutes \\?\ i \\.\ són locals.
    if abs_path.startswith("\\\\") and not abs_path.startswith(("\\\\?\\", "\\\\.\\")):
        return True
    try:
        drive = os.path.splitdrive(abs_path)[0]
        if not drive:
            return False
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(drive + "\\"))
    except Exception:  # noqa: BLE001
        return False
    else:
        return drive_type in (DRIVE_REMOVABLE, DRIVE_REMOTE)


def is_file_locked(path):
    """
    Verifica si un archivo o carpeta está en uso por otro proceso.
    Returns True si está bloqueado, False si se puede acceder.
    """
    if not os.path.exists(path):
        return False

    abs_path = os.path.abspath(path)

    if os.path.isdir(abs_path):
        return _is_dir_locked(abs_path)
    return _is_file_locked_windows(abs_path)


def _is_file_locked_windows(filepath):
    """Intenta abrir un archivo en modo exclusivo para verificar si está bloqueado."""
    try:
        handle = ctypes.windll.kernel32.CreateFileW(
            filepath,
            0x00000001,  # GENERIC_READ
            0,  # No sharing - wants exclusive access
            None,
            3,  # OPEN_EXISTING
            0x00000080,  # FILE_ATTRIBUTE_NORMAL
            None,
        )
        if handle in (-1, 0):
            error = ctypes.get_last_error()
            return error in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION)
        ctypes.windll.kernel32.CloseHandle(handle)
        return False  # noqa: TRY300
    except Exception:  # noqa: BLE001
        return False


def _is_dir_locked(dirpath):
    """Verifica si una carpeta está en uso por otro proceso."""
    try:
        test_file = os.path.join(dirpath, ".jmcomander_lock_test_" + str(os.getpid()))
        with open(test_file, "w") as f:
            f.write("test")
        os.remove(test_file)
        return False  # noqa: TRY300
    except (PermissionError, OSError):
        try:
            os.scandir(dirpath)
            return False  # noqa: TRY300
        except (PermissionError, OSError):
            return True


def get_locked_paths(paths):
    """Devuelve una lista de paths que están bloqueados/en uso."""
    return [path for path in paths if is_file_locked(path)]


def send_to_trash(path):
    """Envía archivos a la papelera. Si falla devuelve False — NUNCA escala
    a borrado permanente (destrucción irreversible sin consentimiento)."""
    abs_path = os.path.normpath(os.path.abspath(path))
    try:
        send2trash.send2trash(abs_path)
        return True  # noqa: TRY300
    except Exception as e:  # noqa: BLE001
        logger.warning("No se pudo mover a la papelera %s: %s", abs_path, e)
        return False


def safe_delete(path, use_trash=True):
    """Borrado robusto: Papelera vs Permanente"""
    abs_path = os.path.normpath(os.path.abspath(path))

    if use_trash:
        send_to_trash(abs_path)
    elif os.path.isdir(abs_path):
        shutil.rmtree(abs_path)
    else:
        os.remove(abs_path)


def should_overwrite_file(src_file, dst_file, action=None):
    """Determine if file should be overwritten based on action."""
    if action is None or action == "overwrite":
        return True

    if not os.path.exists(dst_file):
        return True

    try:
        src_mtime = os.path.getmtime(src_file)
        dst_mtime = os.path.getmtime(dst_file)

        if action == "overwrite_if_newer":
            return src_mtime > dst_mtime
        if action == "overwrite_if_older":
            return src_mtime < dst_mtime
        if action == "skip_if_newer":
            return src_mtime <= dst_mtime
    except OSError:
        pass

    return False


def copytree_with_progress(  # noqa: PLR0912, PLR0917
    src,
    dst,
    progress_callback=None,
    cancel_flag=None,
    action=None,
    dirs_exist_ok=True,  # noqa: ARG001
):
    """Copy directory with progress and cancellation support.
    Returns (success, bytes_copied).
    """
    logger.info("[copytree_with_progress] START: src=%s, dst=%s, action=%s", src, dst, action)

    if not os.path.exists(src):
        logger.error("[copytree_with_progress] Source does not exist: %s", src)
        return False, 0

    try:
        os.makedirs(dst, exist_ok=True)
    except Exception:
        logger.exception("[copytree_with_progress] Error creating destination: ")
        return False, 0

    total_copied = 0
    files_copied = 0
    files_skipped = 0
    last_emit_bytes = 0  # throttle: només emet cada ~1MB copiat
    last_emit_time = 0.0  # throttle temporal del callback per fitxer
    stats_lock = threading.Lock()
    cancelled_by_worker = False

    # v6.9.54: a USB/xarxa, còpia seqüencial (1 worker) per no saturar el dispositiu.
    slow_dst = is_slow_destination(dst)
    workers = 1 if slow_dst else PARALLEL_COPY_WORKERS
    if slow_dst:
        logger.info("[copytree_with_progress] Destí lent (USB/xarxa): còpia seqüencial a %s", dst)

    def _copy_single_file(src_file, dst_file):  # noqa: PLR0912
        """Copia un fitxer i retorna bytes copiats, o None si s'ha cancel·lat."""
        nonlocal cancelled_by_worker, total_copied, last_emit_bytes, files_copied

        if cancel_flag and cancel_flag():
            cancelled_by_worker = True
            return None

        try:
            file_size = os.path.getsize(src_file)

            if file_size == 0:
                open(dst_file, "wb").close()
                try:
                    shutil.copystat(src_file, dst_file)
                except Exception:  # noqa: BLE001
                    pass
                with stats_lock:
                    files_copied += 1
                return True

            # v6.9.19: CopyFileW per TOTS els fitxers en Windows (no només >64MB)
            # És kernel-level, ~2-3x més ràpid que loop Python, evita 4MB buffer+lock
            if os.name == "nt":
                try:
                    if cancel_flag and cancel_flag():
                        cancelled_by_worker = True
                        return None
                    # Usar CopyFileW — prova per tots els mides; fallback si falla
                    ok = ctypes.windll.kernel32.CopyFileW(
                        ctypes.c_wchar_p(src_file), ctypes.c_wchar_p(dst_file), False
                    )
                    if ok:
                        with stats_lock:
                            total_copied += file_size
                            if progress_callback and (total_copied - last_emit_bytes) >= (
                                1024 * 1024
                            ):
                                progress_callback(total_copied)
                                last_emit_bytes = total_copied
                        try:
                            shutil.copystat(src_file, dst_file)
                        except Exception:  # noqa: BLE001
                            pass
                        with stats_lock:
                            files_copied += 1
                        return True
                    # Si CopyFileW falla (ex: path llarg, permís), fallback
                except Exception:  # noqa: BLE001
                    pass
                # Check cancel després de CopyFileW intent
                if cancel_flag and cancel_flag():
                    cancelled_by_worker = True
                    return None

            # Fallback Linux o Windows si CopyFileW falla — loop Python
            with open(src_file, "rb") as fsrc, open(dst_file, "wb") as fdst:
                if file_size <= 64 * 1024 * 1024:
                    try:
                        fdst.truncate(file_size)
                    except OSError:
                        pass
                try:
                    while True:
                        if cancel_flag and cancel_flag():
                            cancelled_by_worker = True
                            return None
                        buf = fsrc.read(OPTIMAL_BUFFER_SIZE)
                        if not buf:
                            break
                        fdst.write(buf)
                        with stats_lock:
                            total_copied += len(buf)
                            if progress_callback and (total_copied - last_emit_bytes) >= (
                                1024 * 1024
                            ):
                                progress_callback(total_copied)
                                last_emit_bytes = total_copied
                finally:
                    pass

            try:
                shutil.copystat(src_file, dst_file)
            except Exception:  # noqa: BLE001
                pass
            with stats_lock:
                files_copied += 1
            return True  # noqa: TRY300

        except Exception as e:  # noqa: BLE001
            if cancelled_by_worker:
                # v6.9.19: cancel — conservar parcial (no esborrar), només signal
                return None
            logger.warning("Error copying %s: %s", src_file, e)
            return False

    # v6.9.19: global futures — abans barrera per directori (seqüencial)
    # v6.9.19: per-directori amb barrera — simple i robust, evita empty-folder bug
    # global futures donava 9x però fràgil amb walk+submit paral·lel
    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for root, dirs, files in os.walk(src):
                # v6.9.54: ordre estable (dirs i fitxers alfabètic) perquè la
                # còpia siga previsible i no varie entre execucions.
                dirs.sort(key=str.lower)
                files.sort(key=str.lower)
                if cancel_flag and cancel_flag():
                    return False, total_copied

                if any(name in RESERVED_NAMES for name in root.split(os.sep)):
                    continue

                rel_root = os.path.relpath(root, src)
                dst_root = dst if rel_root == "." else os.path.join(dst, rel_root)

                try:
                    os.makedirs(dst_root, exist_ok=True)
                except Exception:  # noqa: BLE001
                    pass

                for dir_name in dirs:
                    try:
                        dst_dir = os.path.join(dst_root, dir_name)
                        os.makedirs(dst_dir, exist_ok=True)
                    except Exception:  # noqa: BLE001
                        pass

                # Filtrar i preparar tasks del directori actual
                tasks = []
                for file_name in files:
                    if file_name in RESERVED_NAMES:
                        continue
                    src_file = os.path.join(root, file_name)
                    dst_file = os.path.join(dst_root, file_name)
                    if not should_overwrite_file(src_file, dst_file, action):
                        files_skipped += 1
                        continue
                    tasks.append((src_file, dst_file))

                if not tasks:
                    continue

                # Enviar tasks del directori en paral·lel (4-8 workers) i esperar
                futures = {executor.submit(_copy_single_file, s, d): s for s, d in tasks}
                for future in as_completed(futures):
                    if cancel_flag and cancel_flag():
                        cancelled_by_worker = True
                    try:
                        res = future.result()
                        if res is None:
                            cancelled_by_worker = True
                    except Exception:  # noqa: BLE001
                        pass
                    if progress_callback:
                        now = time.monotonic()
                        with stats_lock:
                            if now - last_emit_time >= 0.15:
                                progress_callback(total_copied)
                                last_emit_bytes = total_copied
                                last_emit_time = now
                    if cancelled_by_worker:
                        for f in futures:
                            try:
                                f.cancel()
                            except Exception:  # noqa: BLE001
                                pass
                        break

                if cancelled_by_worker:
                    for f in futures:
                        try:
                            f.cancel()
                        except Exception:  # noqa: BLE001
                            pass
                    return False, total_copied

        return True, total_copied  # noqa: TRY300

    except Exception:
        logger.exception("Error in copytree_with_progress: ")
        return False, total_copied


def get_tree_size(path, progress_callback=None, cancel_flag=None, timeout_s=0.8):  # noqa: ARG001
    """Calculate total size of a file or directory recursively (iterative, no recursion limit).
    Returns 0 if timeout_s is exceeded, to avoid blocking on slow drives.
    v6.9.18: 1.5s → 0.8s: carpetes grans (10k+ fitxers) comencen a copiar abans;
    el fallback time-based de CopyJob ja cobreix progress sense total_size."""
    import time  # noqa: PLC0415

    start_time = time.monotonic()
    total = 0
    if os.path.isfile(path):
        try:
            total = os.path.getsize(path)
        except OSError:
            pass
    elif os.path.isdir(path):
        stack = [path]
        while stack:
            if time.monotonic() - start_time > timeout_s:
                return 0  # USB lent — saltar estimació
            if cancel_flag and cancel_flag():
                return 0
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        if entry.is_file(follow_symlinks=False):
                            try:
                                total += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
            except (PermissionError, OSError):
                pass
    return total
