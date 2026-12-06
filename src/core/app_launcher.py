import logging
import os
import shutil
import subprocess

from src.core.json_store import JsonStore

logger = logging.getLogger(__name__)

_DEFAULT_APPS = [
    {"name": "Notepad", "path": "notepad.exe", "args": ""},
    {"name": "Calculadora", "path": "calc.exe", "args": ""},
    {"name": "Paint", "path": "mspaint.exe", "args": ""},
]


class AppLauncher:
    def __init__(self, filepath="apps.json"):
        self._store = JsonStore(filepath)
        if not self._store.get_all():
            self._store.set_items(_DEFAULT_APPS)

    def load(self):
        return self._store.load()

    def save(self):
        self._store.save()

    def add_app(self, name, path, args=""):
        return self._store.add({"name": name, "path": path, "args": args}, unique_key="path")

    def remove_app(self, index):
        return self._store.remove(index)

    def update_app(self, index, name, path, args=""):
        return self._store.update(index, {"name": name, "path": path, "args": args})

    def move_up(self, index):
        return self._store.move_up(index)

    def move_down(self, index):
        return self._store.move_down(index)

    def get_all(self):
        return self._store.get_all()


app_launcher = AppLauncher()


def _clean_target(path):
    """Treu cometes i espais i expandeix variables d'entorn i ``~``."""
    return os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"')))


def _is_shell_uri(target):
    """``shell:...``, ``ms-settings:...`` o qualsevol altra URI/protocol."""
    return target.lower().startswith("shell:") or "://" in target


def _resolve_target(target, workdir):
    """Resol noms nus via PATH i camins relatius respecte del directori de treball."""
    if _is_shell_uri(target):
        return target
    if not os.path.dirname(target):
        return shutil.which(target) or target
    if not os.path.isabs(target):
        target = os.path.normpath(os.path.join(workdir or os.getcwd(), target))
    if not os.path.exists(target):
        msg = f"No existeix: {target}"
        raise FileNotFoundError(msg)
    return target


def _shell_open(target, arguments="", workdir=None):
    """Obre l'element amb ShellExecute (associacions, .lnk, URI, UAC...)."""
    if os.name == "nt":
        os.startfile(target, "open", arguments, workdir, 1)
    else:  # pragma: no cover - JMComander és Windows-only
        subprocess.Popen([target, *arguments.split()], cwd=workdir)


def _run_powershell(script, arguments, workdir):
    powershell = shutil.which("powershell.exe") or "powershell.exe"
    params = f'-NoProfile -ExecutionPolicy Bypass -File "{script}"'
    if arguments:
        params += f" {arguments}"
    _shell_open(powershell, params, workdir)


def launch_app(path, args="", cwd=None):
    """Llança qualsevol aplicació, script o accés directe de Windows.

    Fa servir ShellExecute (``os.startfile``), de manera que funcionen els
    executables clàssics (``.exe``, ``.com``), els scripts (``.bat``, ``.cmd``,
    ``.vbs``, ``.ps1``...), els accessos directes (``.lnk``, ``.url``,
    ``.appref-ms``), els fitxers associats i els protocols (``shell:AppsFolder``,
    ``ms-settings:``...). També resol els noms sense extensió via ``PATH`` i
    demana elevació si l'aplicació ho requereix. Els scripts (``.bat``,
    ``.cmd``, ``.ps1``) s'executen des de la seva pròpia carpeta perquè els
    camins relatius funcionin igual que amb un doble clic a l'Explorador.
    """
    target = _clean_target(path)
    if not target:
        msg = "Cal indicar un executable, script o accés directe"
        raise ValueError(msg)

    arguments = (args or "").strip()
    workdir = cwd if cwd and os.path.isdir(cwd) else None
    target = _resolve_target(target, workdir)
    ext = os.path.splitext(target)[1].lower()

    # Els scripts s'executen des de la seva propia carpeta, com en fer doble
    # clic a l'Explorador: si no, els camins relatius (.\python_embeded\...)
    # fallen quan el panell actiu es una altra carpeta.
    if ext in (".bat", ".cmd", ".ps1"):
        workdir = os.path.dirname(target) or None

    # cmd.exe no admet un directori de treball UNC: cauria a C:\Windows
    if ext in (".bat", ".cmd") and workdir and workdir.startswith("\\\\"):
        workdir = None

    logger.info("Llançant %r args=%r cwd=%r", target, arguments, workdir)

    if ext == ".ps1":
        _run_powershell(target, arguments, workdir)
        return target

    _shell_open(target, arguments, workdir)
    return target
