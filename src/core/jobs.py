import logging
import os
import shutil
import threading
import time

import win32com.client
from PySide6.QtCore import QObject, QRunnable, Signal

from src.core.fs_utils import copytree_with_progress, get_tree_size

from .fs_utils import send_to_trash
from .secure_delete import SecureDelete

logger = logging.getLogger(__name__)


class JobSignals(QObject):
    progress = Signal(str, int)
    started = Signal(str)
    finished = Signal()
    error = Signal(str)
    cancelled = Signal()
    conflict = Signal(object, str, str, int, int)
    file_started = Signal(str, int, int)
    file_finished = Signal(str, bool)
    # qint64: PySide6 Signal(int) és int de C++ 32-bit — overflow amb fitxers >2GB
    total_size = Signal("qint64")


class BaseJob(QRunnable):
    def __init__(self):
        super().__init__()
        self.signals = JobSignals()
        self.is_cancelled = False

    def cancel(self):
        self.is_cancelled = True
        self.signals.cancelled.emit()

    def _emit_progress(self, text, percent):
        self.signals.progress.emit(text, percent)

    def _emit_progress_for_item(self, action, filename, i, total):
        percent = int(((i + 1) * 100) / total) if total > 0 else 0
        self._emit_progress(f"{action}: {filename} ({i + 1}/{total})...", percent)

    def _check_cancelled(self):
        if self.is_cancelled:
            self.signals.cancelled.emit()
            return True
        return False

    def _finish_or_cancel(self, action="Completado"):
        if not self.is_cancelled:
            self._emit_progress(action, 100)
            self.signals.finished.emit()
        else:
            self.signals.cancelled.emit()


class ConflictMixin:
    def _init_conflict(self):
        self._conflict_event = threading.Event()
        self._conflict_decision = None
        self._apply_all_decision = None

    def resolve_conflict(self, action, apply_all):
        self._conflict_decision = (action, apply_all)
        if apply_all:
            self._apply_all_decision = action
        self._conflict_event.set()

    def get_unique_dst(self, dst):
        if not os.path.exists(dst):
            return dst
        base, ext = os.path.splitext(dst)
        i = 1
        while os.path.exists(f"{base} ({i}){ext}"):
            i += 1
        return f"{base} ({i}){ext}"

    def _apply_action_to_conflict(self, action, src, dst):  # noqa: PLR0912
        if action == "skip":
            return False, dst
        if action == "rename":
            return True, self.get_unique_dst(dst)
        if action == "overwrite":
            return True, dst
        if action == "overwrite_if_newer":
            if os.path.isdir(src) and os.path.isdir(dst):
                return True, dst
            if (
                os.path.exists(src)
                and os.path.exists(dst)
                and os.path.getmtime(src) > os.path.getmtime(dst)
            ):
                return True, dst
            return False, dst
        if action == "overwrite_if_older":
            if os.path.isdir(src) and os.path.isdir(dst):
                return True, dst
            if (
                os.path.exists(src)
                and os.path.exists(dst)
                and os.path.getmtime(src) < os.path.getmtime(dst)
            ):
                return True, dst
            return False, dst
        if action == "skip_if_newer":
            if os.path.isdir(src) and os.path.isdir(dst):
                return True, dst
            if (
                os.path.exists(src)
                and os.path.exists(dst)
                and os.path.getmtime(src) > os.path.getmtime(dst)
            ):
                return False, dst
            return True, dst
        if action == "cancel":
            self.is_cancelled = True
            return False, dst
        return False, dst

    def check_conflicts(self, src, dst, index, total):
        if not os.path.exists(dst):
            return True, dst

        if self._apply_all_decision:
            return self._apply_action_to_conflict(self._apply_all_decision, src, dst)

        self._conflict_event.clear()
        self._conflict_decision = None
        self.signals.conflict.emit(self, src, dst, index, total)

        while not self._conflict_event.wait(timeout=0.1):
            if self.is_cancelled:
                return False, dst

        if self.is_cancelled:
            return False, dst

        action, apply_all = self._conflict_decision or ("skip", False)

        if apply_all:
            self._apply_all_decision = action

        return self._apply_action_to_conflict(action, src, dst)


class CopyJob(BaseJob, ConflictMixin):
    def __init__(self, src_list, dst_folder):
        BaseJob.__init__(self)
        ConflictMixin._init_conflict(self)  # noqa: SLF001
        self.src_list = src_list
        self.dst_folder = dst_folder
        # Src copiats amb èxit — MoveJob només esborra els originals d'aquesta llista
        self.copied_ok = []

    def cancel(self):
        self.is_cancelled = True
        self._conflict_event.set()
        self.signals.cancelled.emit()

    def run(self):  # noqa: PLR0912
        # v6.9.54: ordre estable (alfabètic) perquè les carpetes es copiïn
        # sempre en el mateix ordre i no es barregin lectures/scriptures.
        src_items = sorted(self.src_list, key=lambda p: os.path.basename(p).lower())
        total = len(src_items)
        if total == 0:
            self.signals.finished.emit()
            return

        # v6.9.64: breadcrumb perquè el log mostri fins on va arribar una còpia
        # que acaba tancant l'aplicació (log persistent amb rotació).
        logger.info(
            "[CopyJob] START %d element(s) -> %s | primer=%s",
            total,
            self.dst_folder,
            os.path.basename(src_items[0]) if src_items else "",
        )

        self._emit_progress("Calculando tamaño total...", 0)
        sizes = []

        def cancel_check():
            return self.is_cancelled

        for i, src in enumerate(src_items):
            if self._check_cancelled():
                return

            progress_percent = int((i / total) * 100) if total > 0 else 0
            self._emit_progress(f"Calculando tamaño: {os.path.basename(src)}", progress_percent)

            try:
                # v6.9.18: timeout 0.8s (abans 1.5s default) — carpetes grans comencen abans
                size = get_tree_size(src, cancel_flag=cancel_check, timeout_s=0.8)
                sizes.append(size)
            except Exception as e:  # noqa: BLE001
                logger.warning("[CopyJob] Cannot get tree size of %s: %s", src, e)
                sizes.append(0)

        total_size = sum(sizes) if sizes else 1
        # v6.9.18: si timeout (0) → total_size 0, progress callback usarà fallback temps
        # evitem total_size=1 artificial que falseja % quan fallback ja cobreix
        if total_size == 0:
            total_size = 0
        logger.info("[CopyJob] Total size to copy: %s bytes", total_size)
        self.signals.total_size.emit(total_size if total_size > 0 else 0)

        if self._check_cancelled():
            return

        completed_size = 0

        for i, src in enumerate(src_items):
            if self._check_cancelled():
                return

            filename = os.path.basename(src)
            raw_dst = os.path.join(self.dst_folder, filename)
            dst = self.get_unique_dst(raw_dst)

            start_progress = int((completed_size / total_size) * 100) if total_size > 0 else 0
            self._emit_progress(f"Copiando {filename} ({i + 1}/{total})...", start_progress)
            self.signals.file_started.emit(filename, i + 1, total)

            proceed, dst = self.check_conflicts(src, raw_dst, i, total)

            if self._check_cancelled():
                return

            if not proceed:
                logger.warning("[CopyJob] NOT proceeding with copy: src=%s, dst=%s", src, dst)
                self.signals.file_finished.emit(filename, False)
                continue

            dst_existed_before = os.path.exists(dst)

            try:
                if os.path.isdir(src):
                    last_percent = [-1]
                    last_emit_time = [0.0]
                    progress_lock = threading.Lock()
                    base_completed = completed_size

                    def progress_callback(total_copied):
                        # v6.9.54: com a màxim ~6 actualitzacions/s (abans 1 per MB),
                        # per no saturar la cua d'esdeveniments de Qt en USB lents.
                        now = time.monotonic()
                        if now - last_emit_time[0] < 0.15:  # noqa: B023
                            return
                        last_emit_time[0] = now  # noqa: B023
                        with progress_lock:  # noqa: B023
                            if total_size > 0:
                                global_percent = int(
                                    ((base_completed + total_copied) / total_size) * 100  # noqa: B023
                                )
                            else:
                                # Sense total conegut (timeout a get_tree_size): progrés per temps
                                global_percent = last_percent[0] + 1  # noqa: B023
                            if global_percent != last_percent[0] and 0 <= global_percent <= 100:  # noqa: B023
                                last_percent[0] = min(global_percent, 99)  # noqa: B023
                                current_file = os.path.join(filename, "...")  # noqa: B023
                                self._emit_progress(
                                    f"Copiant {current_file} ({global_percent}%)", global_percent
                                )

                    def cancel_check():
                        return self.is_cancelled

                    success, bytes_copied = copytree_with_progress(
                        src,
                        dst,
                        progress_callback=progress_callback,
                        cancel_flag=cancel_check,
                        action=self._apply_all_decision,
                        dirs_exist_ok=True,
                    )

                    logger.info(
                        "[CopyJob] After directory copy, success=%s, bytes_copied=%s",
                        success,
                        bytes_copied,
                    )

                    completed_size += bytes_copied

                    if not success:
                        if self.is_cancelled:
                            # v6.9.20: cancel conserva parcial
                            logger.info(
                                "[CopyJob] Cancel: conservant parcial a %s (%s bytes)",
                                dst,
                                bytes_copied,
                            )
                            self.signals.cancelled.emit()
                        else:
                            # v6.9.20: error real (ex: F:\ protegit contra escritura) — abans es confonia amb cancel i no mostrava barra/error
                            msg = f"No se pudo copiar a {dst}: medio protegido contra escritura o permiso denegado. Verifica que el disco no esté en solo lectura."
                            logger.error(msg)
                            self.signals.error.emit(msg)
                            self.signals.cancelled.emit()
                        return

                    self.copied_ok.append(src)
                    self.signals.file_finished.emit(filename, True)
                else:
                    size = os.path.getsize(src)

                    if size == 0:
                        open(dst, "wb").close()
                        if self._check_cancelled():
                            if not dst_existed_before and os.path.exists(dst):
                                os.remove(dst)
                            self.signals.cancelled.emit()
                            return
                        self.copied_ok.append(src)
                        self.signals.file_finished.emit(filename, True)
                    else:
                        fsrc = None
                        fdst = None
                        try:
                            fsrc = open(src, "rb")  # noqa: SIM115
                            fdst = open(dst, "wb")  # noqa: SIM115
                            # Pre-allocar espai NOMÉS per fitxers petits (a grans, truncate
                            # escriu zeros i bloqueja la còpia durant minuts)
                            if size <= 64 * 1024 * 1024:  # 64MB
                                try:
                                    fdst.truncate(size)
                                except OSError:
                                    pass  # FS sense suport de truncate previ
                            copied = 0
                            buffer_size = 4 * 1024 * 1024  # 4MB buffer (consistent amb fs_utils)
                            last_emit_percent = -1
                            while True:
                                if self.is_cancelled:
                                    break
                                buf = fsrc.read(buffer_size)
                                if not buf:
                                    break
                                fdst.write(buf)
                                copied += len(buf)
                                percent = int((copied / size) * 100) if size > 0 else 100
                                if percent != last_emit_percent:
                                    global_copied = completed_size + copied
                                    total_percent = (
                                        int((global_copied / total_size) * 100)
                                        if total_size > 0
                                        else int(((i + 1) * 100) / total)
                                    )
                                    self._emit_progress(
                                        f"Copiando {filename} ({percent}%) [{i + 1}/{total}]",
                                        total_percent,
                                    )
                                    last_emit_percent = percent

                            if self.is_cancelled:
                                # v6.9.18: cancel fitxer únic — esborrat async si cal, però
                                # os.remove és instantani, mantenim síncron per simplicitat
                                if not dst_existed_before and os.path.exists(dst):
                                    try:
                                        os.remove(dst)
                                    except Exception:  # noqa: BLE001
                                        pass
                                self.signals.cancelled.emit()
                                return

                            shutil.copystat(src, dst)
                            completed_size += sizes[i]
                            self.copied_ok.append(src)
                            self.signals.file_finished.emit(filename, True)
                        finally:
                            if fdst:
                                try:
                                    fdst.close()
                                except Exception:  # noqa: BLE001
                                    pass
                            if fsrc:
                                try:
                                    fsrc.close()
                                except Exception:  # noqa: BLE001
                                    pass

            except Exception as e:  # noqa: BLE001
                try:
                    if not dst_existed_before:
                        if os.path.isfile(dst) and os.path.exists(dst):
                            try:
                                os.remove(dst)
                            except Exception:  # noqa: BLE001
                                pass
                        elif os.path.isdir(dst) and os.path.exists(dst):
                            # v6.9.18: error cleanup async per no bloquejar
                            _dst_err = dst

                            def _async_rmtree_err(p=_dst_err):
                                try:
                                    shutil.rmtree(p, ignore_errors=True)
                                except Exception:  # noqa: BLE001
                                    pass

                            threading.Thread(target=_async_rmtree_err, daemon=True).start()
                except Exception:  # noqa: BLE001
                    pass

                if not self.is_cancelled:
                    self.signals.error.emit(f"Error copiando {src}: {e}")
                self.signals.file_finished.emit(filename, False)

            end_progress = int((completed_size / total_size) * 100) if total_size > 0 else 0
            self._emit_progress(f"Copiando {filename} ({i + 1}/{total})...", min(end_progress, 100))

        logger.info(
            "[CopyJob] END copied=%d/%d cancelled=%s",
            len(self.copied_ok),
            total,
            self.is_cancelled,
        )
        self._finish_or_cancel()


class MoveJob(BaseJob, ConflictMixin):
    def __init__(self, src_list, dst_folder):
        BaseJob.__init__(self)
        ConflictMixin._init_conflict(self)  # noqa: SLF001
        self.src_list = src_list
        self.dst_folder = dst_folder
        self._copy_job = None

    def cancel(self):
        self.is_cancelled = True
        self._conflict_event.set()
        # Propagar la cancel·lació al CopyJob intern (si està actiu)
        if self._copy_job is not None:
            self._copy_job.cancel()
        self.signals.cancelled.emit()

    def run(self):
        total = len(self.src_list)
        if total == 0:
            self.signals.finished.emit()
            return

        # Fast-path: origen i destí al MATEIX volum -> rename directe (instantani).
        # La ruta copia+esborra era ~1000x més lenta per res aquí.
        dst_drive = os.path.splitdrive(os.path.abspath(self.dst_folder))[0].lower()
        if dst_drive and all(
            os.path.splitdrive(os.path.abspath(s))[0].lower() == dst_drive for s in self.src_list
        ):
            self._run_same_volume(total)
            return

        # Reutilitzar CopyJob: còpia amb progrés, cancel·lació i paral·lelisme
        # (shutil.move entre unitats faria la còpia a cegues, sense progrés ni cancel).
        # Sense bucle de mida propi: CopyJob ja calcula la mida i emet total_size.
        copy_job = CopyJob(self.src_list, self.dst_folder)
        self._copy_job = copy_job
        copy_job._apply_all_decision = self._apply_all_decision  # noqa: SLF001
        copy_job.signals.progress.connect(self.signals.progress.emit)
        copy_job.signals.total_size.connect(self.signals.total_size.emit)
        copy_job.signals.file_started.connect(self.signals.file_started.emit)
        copy_job.signals.file_finished.connect(self.signals.file_finished.emit)
        copy_job.signals.error.connect(self.signals.error.emit)
        copy_job.signals.cancelled.connect(self.signals.cancelled.emit)
        # CRÍTIC: reemetre conflictes a través del MoveJob perquè l'engine els resolgui
        # (sense això, un destí existent penjaria la còpia esperant una decisió que mai arriba)
        copy_job.signals.conflict.connect(self.signals.conflict.emit)
        copy_job.run()

        if self.is_cancelled or copy_job.is_cancelled:
            return

        # Eliminar originals NOMÉS dels ítems copiats amb èxit.
        # Un "Ometre" al conflicte o un error de còpia NO ha d'esborrar l'original.
        for src in self.src_list:
            if src not in copy_job.copied_ok:
                continue
            if not os.path.exists(src):
                continue
            try:
                if os.path.isdir(src):
                    shutil.rmtree(src)
                else:
                    os.remove(src)
            except Exception as e:  # noqa: BLE001
                logger.warning("[MoveJob] No se pudo eliminar original %s: %s", src, e)

        self._finish_or_cancel()

    def _run_same_volume(self, total):
        """Mateix volum: rename directe amb gestió de conflictes reutilitzada."""
        src_list = sorted(self.src_list, key=lambda p: os.path.basename(p).lower())
        for i, src in enumerate(src_list):
            if self._check_cancelled():
                return
            filename = os.path.basename(src)
            self.signals.file_started.emit(filename, i + 1, total)
            raw_dst = os.path.join(self.dst_folder, filename)

            proceed, dst = self.check_conflicts(src, raw_dst, i, total)
            if self._check_cancelled():
                return
            if not proceed:
                continue

            try:
                # replace: rename si no existeix, sobreescriptura atòmica si sí
                os.replace(src, dst)
                self._emit_progress_for_item("Moviendo", filename, i, total)
            except OSError as e:
                logger.warning("[MoveJob] Rename failed %s -> %s: %s", src, dst, e)
                if not self.is_cancelled:
                    self.signals.error.emit(f"No se pudo mover {filename}: {e}")

        self._finish_or_cancel()


class MtpCopyJob(BaseJob):
    """Còpia des de MTP/iPhone en un thread worker (la versió síncrona
    congelava la UI minuts amb molts fitxers o USB lent).
    Nota COM: el worker té el seu propi apartament — NO fer servir el
    singleton _get_shell() del thread principal, crear un Dispatch aquí."""

    def __init__(self, shell_paths, dst_folder):
        super().__init__()
        self.shell_paths = list(shell_paths)
        self.dst_folder = dst_folder

    def run(self):
        import pythoncom  # noqa: PLC0415

        from src.core.mtp_handler import (  # noqa: PLC0415
            _copy_single_shell_item,
            _ShellCache,
            get_shell_display_name,
        )

        pythoncom.CoInitialize()
        try:
            total = len(self.shell_paths)
            if total == 0:
                self.signals.finished.emit()
                return

            if not os.path.isdir(self.dst_folder):
                self.signals.error.emit(f"Destí no vàlid: {self.dst_folder}")
                self.signals.cancelled.emit()
                return

            try:
                shell = win32com.client.Dispatch("Shell.Application")
            except Exception as e:  # noqa: BLE001
                self.signals.error.emit(f"Error accedint a Shell: {e}")
                self.signals.cancelled.emit()
                return

            # Cache de carpetes/items: sense això cada foto re-enumerava el
            # DCIM sencer per USB (la còpia anava a pas de cargol).
            cache = _ShellCache(shell)

            copied = 0
            errors = []
            for i, sp in enumerate(self.shell_paths):
                if self._check_cancelled():
                    return
                name = get_shell_display_name(str(sp)) or os.path.basename(str(sp)) or str(sp)
                self._emit_progress(
                    f"Copiant del iPhone: {name} ({i + 1}/{total})...", int((i / total) * 100)
                )
                self.signals.file_started.emit(name, i + 1, total)
                try:
                    # Bloqueja fins que el fitxer és al destí de debò (CopyHere
                    # és asíncrona); retorna el nom final (pot portar " (n)").
                    final_name = _copy_single_shell_item(shell, self.dst_folder, sp, cache)
                    copied += 1
                    self.signals.file_finished.emit(final_name or name, True)
                except Exception as e:  # noqa: BLE001
                    errors.append(name)
                    logger.warning("[MtpCopyJob] Error copiant %s: %s", name, e)
                    if not self.is_cancelled:
                        self.signals.error.emit(f"Error copiant {name}: {e}")
                    self.signals.file_finished.emit(name, False)

            logger.info("[MtpCopyJob] Copiats %d/%d, errors %d", copied, total, len(errors))
            self._finish_or_cancel()
        finally:
            pythoncom.CoUninitialize()


class DuplicateJob(BaseJob):
    """Duplica la selecció com 'nom-copia.ext' al mateix directori.
    Abans corria shutil al thread d'UI: F9 sobre una carpeta gran congelava tot."""

    def __init__(self, src_list):
        super().__init__()
        self.src_list = list(src_list)

    def run(self):
        total = len(self.src_list)
        if total == 0:
            self.signals.finished.emit()
            return

        duplicated = []
        for i, p in enumerate(self.src_list):
            if self._check_cancelled():
                return
            basename = os.path.basename(p)
            name, ext = os.path.splitext(basename)
            parent_dir = os.path.dirname(p)
            copy_path = os.path.join(parent_dir, f"{name}-copia{ext}")

            counter = 1
            while os.path.exists(copy_path):
                copy_path = os.path.join(parent_dir, f"{name}-copia ({counter}){ext}")
                counter += 1

            self._emit_progress_for_item("Duplicando", basename, i, total)
            self.signals.file_started.emit(basename, i + 1, total)
            try:
                if os.path.isdir(p):
                    shutil.copytree(p, copy_path, dirs_exist_ok=True)
                else:
                    shutil.copy2(p, copy_path)
                duplicated.append(os.path.basename(copy_path))
                self.signals.file_finished.emit(basename, True)
            except Exception as e:  # noqa: BLE001
                logger.debug("Error duplicando %s: %s", p, e)
                self.signals.file_finished.emit(basename, False)

        logger.info("[DuplicateJob] %d elements duplicats", len(duplicated))
        self._finish_or_cancel()


class DeleteJob(BaseJob):
    def __init__(self, src_list, permanent=False):
        super().__init__()
        self.src_list = src_list
        self.permanent = permanent

    def _safe_remove(self, path):
        if self.is_cancelled:
            return False
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            return True  # noqa: TRY300
        except Exception:
            logger.exception("[SafeRemove] Error al eliminar %s: ", path)
            return False

    def run(self):
        total = len(self.src_list)
        if total == 0:
            self.signals.finished.emit()
            return

        # v6.9.58: mateix ordre determinista que CopyJob (per nom), així el
        # progrés i l'ordre d'esborrat són previsibles amb molts elements.
        src_list = sorted(self.src_list, key=lambda p: os.path.basename(p).lower())

        for i, src in enumerate(src_list):
            if self._check_cancelled():
                return

            if not os.path.exists(src):
                continue

            filename = os.path.basename(src)
            action = "Eliminando" if self.permanent else "Moviendo a papelera"
            start_progress = int((i * 100) / total) if total > 0 else 0
            self._emit_progress(f"{action}: {filename} ({i + 1}/{total})...", start_progress)
            self.signals.file_started.emit(filename, i + 1, total)

            try:
                success = False
                if self.permanent:
                    success = self._safe_remove(src)
                    if not success:
                        self.signals.error.emit(f"No se pudo eliminar: {filename}")
                else:
                    success = send_to_trash(src)
                    if not success:
                        # NO escalar a borrado permanente: solo informar del error
                        self.signals.error.emit(f"No se pudo mover a papelera: {filename}")

                self.signals.file_finished.emit(filename, success)
            except Exception as e:  # noqa: BLE001
                self.signals.error.emit(f"Error: {e}")
                self.signals.file_finished.emit(filename, False)

            self._emit_progress_for_item(action, filename, i, total)

        self._finish_or_cancel()


class SecureDeleteJob(BaseJob):
    def __init__(self, src_list, secure_params):
        super().__init__()
        self.src_list = src_list
        self.secure_params = secure_params

    def run(self):
        logger.info(
            "[SecureDeleteJob] Iniciando borrado seguro de %s elementos, method=%s",
            len(self.src_list),
            self.secure_params.get("method"),
        )
        try:
            total = len(self.src_list)
            if total == 0:
                self.signals.finished.emit()
                return

            method = self.secure_params.get("method", "auto")
            passes = self.secure_params.get("passes", 3)

            for i, src in enumerate(self.src_list):
                if self._check_cancelled():
                    return

                filename = os.path.basename(src)
                start_progress = int((i * 100) / total) if total > 0 else 0
                self._emit_progress(
                    f"Borrado seguro: {filename} ({i + 1}/{total})...", start_progress
                )
                self.signals.file_started.emit(filename, i + 1, total)

                try:

                    def progress_callback(p):
                        overall = int(((i + p) / total) * 100)  # noqa: B023
                        self._emit_progress(f"Borrando {filename}...", overall)  # noqa: B023

                    success = SecureDelete.delete(
                        src, method=method, passes=passes, progress_callback=progress_callback
                    )

                    if success:
                        self.signals.file_finished.emit(filename, True)
                    else:
                        self.signals.error.emit(f"Error en borrado seguro de {src}")
                        self.signals.file_finished.emit(filename, False)

                except Exception as e:  # noqa: BLE001
                    if not self.is_cancelled:
                        self.signals.error.emit(f"Error borrando {src}: {e}")
                    self.signals.file_finished.emit(filename, False)

            self._finish_or_cancel()
        except Exception:
            logger.exception("[SecureDeleteJob] Excepción no capturada: ")
            raise
