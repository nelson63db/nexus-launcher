#!/usr/bin/env python3
"""
NEXUS - Terminal Development Environment Manager
A cypherpunk-style terminal launcher for tmux projects and system tools.
"""

import os
import re
import sys
import json
import time
import codecs
import select
import shlex
import shutil
import tty
import termios
import functools
import subprocess
import unicodedata
import importlib.util
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swd_registry  # puertos fijos y perfiles de agente (~/.config/swd-bridge/registry.json)

# ═══════════════════════════════════════════════════════════════════════════════
# ANSI COLOR CODES
# ═══════════════════════════════════════════════════════════════════════════════

class Colors:
    # Reset
    RESET = '\033[0m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    BLINK = '\033[5m'
    UNDERLINE = '\033[4m'
    REVERSE = '\033[7m'

    # Regular Colors
    BLACK = '\033[30m'
    RED = '\033[31m'
    GREEN = '\033[32m'
    YELLOW = '\033[33m'
    BLUE = '\033[34m'
    MAGENTA = '\033[35m'
    CYAN = '\033[36m'
    WHITE = '\033[37m'

    # Bright Colors
    BRIGHT_BLACK = '\033[90m'
    BRIGHT_RED = '\033[91m'
    BRIGHT_GREEN = '\033[92m'
    BRIGHT_YELLOW = '\033[93m'
    BRIGHT_BLUE = '\033[94m'
    BRIGHT_MAGENTA = '\033[95m'
    BRIGHT_CYAN = '\033[96m'
    BRIGHT_WHITE = '\033[97m'

    # Background
    BG_BLACK = '\033[40m'
    BG_RED = '\033[41m'
    BG_GREEN = '\033[42m'
    BG_CYAN = '\033[46m'

C = Colors  # Alias for convenience

# ═══════════════════════════════════════════════════════════════════════════════
# ASCII ART & VISUAL ELEMENTS
# ═══════════════════════════════════════════════════════════════════════════════

NEXUS_LOGO = f"""
{C.CYAN}    ███╗   ██╗███████╗██╗  ██╗██╗   ██╗███████╗
    ████╗  ██║██╔════╝╚██╗██╔╝██║   ██║██╔════╝
    ██╔██╗ ██║█████╗   ╚███╔╝ ██║   ██║███████╗
    ██║╚██╗██║██╔══╝   ██╔██╗ ██║   ██║╚════██║
    ██║ ╚████║███████╗██╔╝ ██╗╚██████╔╝███████║
    ╚═╝  ╚═══╝╚══════╝╚═╝  ╚═╝ ╚═════╝ ╚══════╝{C.RESET}
"""

BOOT_SEQUENCE = f"""
{C.BRIGHT_BLACK}╔══════════════════════════════════════════════════════════════════╗
║                                                                  ║
║  {C.GREEN}>>>{C.BRIGHT_BLACK} INITIALIZING NEXUS TERMINAL ENVIRONMENT {C.GREEN}<<<{C.BRIGHT_BLACK}                 ║
║                                                                  ║
║  {C.DIM}┌──────────────────────────────────────────────────────────┐{C.RESET}{C.BRIGHT_BLACK}    ║
║  {C.DIM}│{C.RESET} {C.CYAN}■{C.RESET} System Core ............ {C.GREEN}LOADED{C.RESET}                        {C.DIM}│{C.RESET}{C.BRIGHT_BLACK}    ║
║  {C.DIM}│{C.RESET} {C.CYAN}■{C.RESET} Project Database ........ {C.GREEN}SYNCED{C.RESET}                       {C.DIM}│{C.RESET}{C.BRIGHT_BLACK}    ║
║  {C.DIM}│{C.RESET} {C.CYAN}■{C.RESET} TMUX Interface .......... {C.GREEN}READY{C.RESET}                        {C.DIM}│{C.RESET}{C.BRIGHT_BLACK}    ║
║  {C.DIM}│{C.RESET} {C.CYAN}■{C.RESET} External Modules ........ {C.GREEN}ONLINE{C.RESET}                       {C.DIM}│{C.RESET}{C.BRIGHT_BLACK}    ║
║  {C.DIM}└──────────────────────────────────────────────────────────┘{C.RESET}{C.BRIGHT_BLACK}    ║
║                                                                  ║
║  {C.YELLOW}[ CYPHERPUNK DEVELOPMENT STATION v2.0 ]{C.BRIGHT_BLACK}                         ║
║  {C.DIM}"In code we trust"{C.RESET}{C.BRIGHT_BLACK}                                              ║
║                                                                  ║
╚══════════════════════════════════════════════════════════════════╝{C.RESET}
"""

MATRIX_CHARS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ01"

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════════════

# Get the directory where this script is located
SCRIPT_DIR = Path(__file__).parent.resolve()

# Private data directory (excluded from public git)
PRIVATE_DIR = Path(os.environ.get("NEXUS_PRIVATE_DIR") or SCRIPT_DIR / "nexus-private")   # override: pruebas

# Paths for user data
DATA_FILE = PRIVATE_DIR / "projects.json"
APPS_DIR = PRIVATE_DIR / "apps"
SCRIPTS_DIR = PRIVATE_DIR / "scripts"

# Cutoff for the git status probe on the project list, per repo.
GIT_STATUS_TIMEOUT = 2.0


def init_private_directory():
    """Create nexus-private directory structure if it doesn't exist."""
    if not PRIVATE_DIR.exists():
        PRIVATE_DIR.mkdir(parents=True)
        print(f"  {C.CYAN}Created:{C.RESET} {PRIVATE_DIR}/")

    for subdir in [APPS_DIR, SCRIPTS_DIR]:
        if not subdir.exists():
            subdir.mkdir(parents=True)
            print(f"  {C.CYAN}Created:{C.RESET} {subdir}/")

    # Create template files for new users
    apps_template = APPS_DIR / "_template.py.example"
    if not apps_template.exists():
        apps_template.write_text('''#!/usr/bin/env python3
"""
Template for NEXUS external programs.
Rename this file to your_app.py and implement main()
"""

def main():
    """Entry point for the application."""
    print("Hello from your NEXUS app!")
    # Your code here
    return 0  # Return 0 for success

if __name__ == "__main__":
    exit(main())
''')

    scripts_template = SCRIPTS_DIR / "_template.sh.example"
    if not scripts_template.exists():
        scripts_template.write_text('''#!/bin/bash
# Description: Template script for NEXUS
# Rename this file to your_script.sh

echo "Hello from your NEXUS script!"
# Your commands here
''')

    # Create README for nexus-private
    private_readme = PRIVATE_DIR / "README.md"
    if not private_readme.exists():
        private_readme.write_text('''# NEXUS Private Data

This directory contains your personal data for NEXUS launcher.
It is excluded from the public repository via .gitignore.

## Contents

- `apps/` - Your Python programs (must have a `main()` function)
- `scripts/` - Your shell scripts (.sh, .py, .bash)
- `projects.json` - Your tmux project configurations

## Backup Recommendation

Initialize a private git repository here to backup your personal data:

```bash
cd nexus-private
git init
git add .
git commit -m "Initial backup"
git remote add origin git@github.com:YOUR_USER/nexus-private.git
git push -u origin main
```
''')

# ═══════════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════

def clear_screen():
    os.system('clear' if os.name != 'nt' else 'cls')

def header_lines(title, width=60):
    """Líneas del header con caja (las usa print_header y el selector de proyectos)."""
    padding = (width - len(title) - 4) // 2
    return [
        "",
        f"{C.CYAN}{'═' * width}{C.RESET}",
        f"{C.CYAN}║{C.RESET}{' ' * padding}{C.BOLD}{C.BRIGHT_CYAN}{title}{C.RESET}{' ' * (width - padding - len(title) - 2)}{C.CYAN}║{C.RESET}",
        f"{C.CYAN}{'═' * width}{C.RESET}",
    ]

def print_header(title, width=60):
    """Print a styled header box."""
    print('\n'.join(header_lines(title, width)))

def print_divider(char='─', width=60):
    print(f"{C.BRIGHT_BLACK}{char * width}{C.RESET}")

def print_status(message, status="OK", status_color=None):
    """Print a status line with aligned status indicator."""
    if status_color is None:
        status_color = C.GREEN if status == "OK" else C.RED if status == "ERR" else C.YELLOW
    dots = '.' * (50 - len(message))
    print(f"  {C.CYAN}■{C.RESET} {message} {C.DIM}{dots}{C.RESET} {status_color}{status}{C.RESET}")

def animated_text(text, delay=0.02):
    """Print text with typing animation."""
    for char in text:
        sys.stdout.write(char)
        sys.stdout.flush()
        time.sleep(delay)
    print()

def loading_bar(duration=1.5, width=40):
    """Display an animated loading bar."""
    for i in range(width + 1):
        progress = int((i / width) * 100)
        bar = f"{C.GREEN}{'█' * i}{C.BRIGHT_BLACK}{'░' * (width - i)}{C.RESET}"
        sys.stdout.write(f"\r  [{bar}] {progress}%")
        sys.stdout.flush()
        time.sleep(duration / width)
    print()

def prompt(text, default=None):
    """Styled input prompt."""
    if default:
        result = input(f"  {C.YELLOW}>{C.RESET} {text} {C.DIM}[{default}]{C.RESET}: ").strip()
        return result if result else default
    return input(f"  {C.YELLOW}>{C.RESET} {text}: ").strip()

def confirm(text, default=True):
    """Yes/No confirmation prompt."""
    suffix = "[S/n]" if default else "[s/N]"
    response = input(f"  {C.YELLOW}?{C.RESET} {text} {C.DIM}{suffix}{C.RESET}: ").strip().lower()
    if not response:
        return default
    return response in ('s', 'si', 'y', 'yes')

def show_error(message):
    print(f"\n  {C.RED}✖ ERROR:{C.RESET} {message}")

def show_success(message):
    print(f"\n  {C.GREEN}✔{C.RESET} {message}")

def show_warning(message):
    print(f"\n  {C.YELLOW}⚠{C.RESET} {message}")

def show_info(message):
    print(f"  {C.CYAN}ℹ{C.RESET} {message}")

def animated_menu_prompt(prompt_text):
    """Styled input prompt with intense cyberpunk animation."""
    # Multi-layer spinners for intense effect (fixed width so text doesn't shift)
    _spinner_main = ['█▄', '▄█', '█▀', '▀█', '●▮', '▮●', '◆◇', '◇◆']
    _spinner_side = ['◄  ', '◄◄ ', '◄◄◄', '◄◄ ', '◄  ', '►  ', '►► ', '►►►', '►► ', '►  ']
    _statuses = [
        ('NEXUS ACTIVE      ', C.BRIGHT_CYAN),
        ('SYS_LOCKED       ', C.BRIGHT_MAGENTA),
        ('FIREWALL UP      ', C.BRIGHT_GREEN),
        ('NEURAL_NET ON    ', C.BRIGHT_YELLOW),
        ('CRYPTO_ENGAGED   ', C.BRIGHT_CYAN),
        ('DAEMON_RUNNING   ', C.BRIGHT_RED),
        ('STREAM_ONLINE    ', C.BRIGHT_MAGENTA),
        ('NODE_CONNECTED   ', C.BRIGHT_GREEN),
        ('SIGNAL_STRONG    ', C.BRIGHT_YELLOW),
        ('PROTOCOL_OK      ', C.BRIGHT_CYAN),
    ]

    sys.stdout.write(f"  {C.BRIGHT_CYAN}◆{C.RESET} {C.DIM}NEXUS ACTIVE{C.RESET}\n")
    sys.stdout.write(f"  {C.BRIGHT_MAGENTA}>{C.RESET} {prompt_text}: ")
    sys.stdout.flush()

    if not sys.stdin.isatty():
        return input("").strip()

    result = ""
    frame  = 0
    fd     = sys.stdin.fileno()
    old    = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            r, _, _ = select.select([sys.stdin], [], [], 0.15)
            if r:
                ch = sys.stdin.read(1)
                if ch in ('\r', '\n'):
                    sys.stdout.write('\n')
                    sys.stdout.flush()
                    break
                elif ch in ('\x7f', '\x08'):
                    if result:
                        result = result[:-1]
                        sys.stdout.write('\b \b')
                        sys.stdout.flush()
                elif ch == '\x03':
                    raise KeyboardInterrupt
                elif ch == '\x1b':
                    while select.select([sys.stdin], [], [], 0)[0]:
                        sys.stdin.read(1)
                elif ch >= ' ':
                    result += ch
                    sys.stdout.write(ch)
                    sys.stdout.flush()

            # Animated status disabled for macOS compatibility
            # (was causing cursor to drift upward)
            frame += 1
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

    return result.strip()

# ═══════════════════════════════════════════════════════════════════════════════
# DATA MODELS
# ═══════════════════════════════════════════════════════════════════════════════

class PaneConfig:
    """Configuration for a single tmux pane."""
    def __init__(self, name, use_cd=True, use_venv=True, custom_cmd=None):
        self.name = name
        self.use_cd = use_cd
        self.use_venv = use_venv
        self.custom_cmd = custom_cmd

    def to_dict(self):
        return self.__dict__

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


class Project:
    """
    Project configuration including layout and pane settings.
    """
    def __init__(self, alias, path, venv_path, activation_cmd=None,
                 layout_splits=None, panes_config=None, aliases=None,
                 description='', category=None):
        self.alias = alias
        self.path = path
        self.venv_path = venv_path
        self.activation_cmd = activation_cmd if activation_cmd else f"source {os.path.join(venv_path, 'bin', 'activate')}"
        # Nicknames for this project; also used by reco to link tasks to it.
        self.aliases = list(aliases) if aliases else []

        if layout_splits is None:
            self.layout_splits = [
                {'direction': 'h', 'percent': 30, 'target': None},
                {'direction': 'v', 'percent': 30, 'target': '0'}
            ]
        else:
            self.layout_splits = layout_splits

        if panes_config is None:
            self.panes_config = [
                PaneConfig("Editor/Main", True, True, None),
                PaneConfig("Server", True, True, None),
                PaneConfig("Extra", True, True, None)
            ]
        else:
            self.panes_config = [PaneConfig.from_dict(p) if isinstance(p, dict) else p for p in panes_config]

        # Opcionales: una línea que dice qué es el proyecto (se busca y se muestra al seleccionarlo) y
        # categoría forzada (trabajo/personal/otros). Sin categoría se deduce de la ruta (classify_project).
        self.description = description or ''
        self.category = category or None

    def to_dict(self):
        data = self.__dict__.copy()
        data['panes_config'] = [p.to_dict() for p in self.panes_config]
        # Los opcionales vacíos no se guardan: el JSON de quien no los usa queda igual que antes.
        for key in ('description', 'category'):
            if not data.get(key):
                data.pop(key, None)
        return data

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


# ═══════════════════════════════════════════════════════════════════════════════
# AGENT PICKER
# ═══════════════════════════════════════════════════════════════════════════════

def _pick(title, options, allow_default=False):
    """Menú numerado → índice elegido; None = Enter (valor por defecto, solo si se permite); -1 = cancelar."""
    print(f"\n  {C.YELLOW}{title}{C.RESET}")
    for i, label in enumerate(options, 1):
        print(f"    {C.CYAN}{i}{C.RESET}  {label}")
    hint = "Enter = por defecto, " if allow_default else ""
    while True:
        raw = input(f"  {C.DIM}{hint}número, q cancela{C.RESET} > ").strip().lower()
        if raw == 'q':
            return -1
        if raw == '' and allow_default:
            return None
        if raw.isdecimal() and 1 <= int(raw) <= len(options):
            return int(raw) - 1


def choose_agent(project):
    """Pregunta qué agente abrir en el panel principal. Enter = ninguno (como siempre). → spec o None."""
    profs = swd_registry.profiles()
    names = list(profs)
    print(f"\n  {C.YELLOW}Agente para {project.alias}{C.RESET}   {C.DIM}(Enter = ninguno){C.RESET}")
    for i, name in enumerate(names, 1):
        print(f"    {C.CYAN}{i}{C.RESET}  {name:<14}{C.DIM}{swd_registry.describe(profs[name])}{C.RESET}")
    print(f"    {C.CYAN}o{C.RESET}  otro: elegir proveedor, modelo y esfuerzo entre todos los del CLI")
    while True:
        raw = input(f"  > ").strip().lower()
        if raw == '':
            return None
        if raw.isdecimal() and 1 <= int(raw) <= len(names):
            return profs[names[int(raw) - 1]]
        if raw in names:
            return profs[raw]
        if raw == 'o':
            break
    prov = _pick("Proveedor", ["Claude", "Codex"])
    if prov < 0:
        return None
    if prov == 0:
        cat = swd_registry.claude_catalog()
        model_i = _pick("Modelo de Claude", cat['models'])
        if model_i < 0:
            return None
        eff_i = _pick("Esfuerzo", cat['efforts'], allow_default=True)
        if eff_i is not None and eff_i < 0:
            return None
        return {'provider': 'claude', 'model': cat['models'][model_i],
                'effort': cat['efforts'][eff_i] if eff_i is not None else None}
    models = swd_registry.codex_catalog()
    if not models:
        show_warning("No encontré la lista de modelos de Codex (~/.codex/models_cache.json). Abre Codex una vez.")
        return None
    model_i = _pick("Modelo de Codex", [f"{m['slug']:<16}{C.DIM}{m['name']}{C.RESET}" for m in models])
    if model_i < 0:
        return None
    m = models[model_i]
    eff_i = _pick(f"Esfuerzo ({m['slug']})", m['efforts'], allow_default=True)
    if eff_i is not None and eff_i < 0:
        return None
    return {'provider': 'codex', 'model': m['slug'], 'effort': m['efforts'][eff_i] if eff_i is not None else None}


# ═══════════════════════════════════════════════════════════════════════════════
# PROJECT MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

class ProjectManager:
    def __init__(self, filepath):
        self.filepath = filepath
        self.projects = self._load_projects()
        self.global_config = {
            'default_h_split': 30,
            'default_v_split': 30
        }

    def _load_projects(self):
        if not os.path.exists(self.filepath):
            return []
        try:
            with open(self.filepath, 'r') as f:
                data = json.load(f)
                return [Project.from_dict(p) for p in data]
        except (json.JSONDecodeError, IOError):
            return []

    def save_projects(self):
        with open(self.filepath, 'w') as f:
            json.dump([p.to_dict() for p in self.projects], f, indent=4)

    def add_project(self, project):
        self.projects.append(project)
        self.save_projects()

    def delete_project(self, identifier):
        project = self.get_project(identifier)
        if project:
            self.projects.remove(project)
            self.save_projects()
            return True
        return False

    def get_project(self, identifier):
        if str(identifier).isdecimal():
            idx = int(identifier) - 1
            if 0 <= idx < len(self.projects):
                return self.projects[idx]
        wanted = str(identifier).lower()
        for p in self.projects:
            if p.alias.lower() == wanted:
                return p
        for p in self.projects:
            if wanted in [a.lower() for a in p.aliases]:
                return p
        return None


# ═══════════════════════════════════════════════════════════════════════════════
# GIT STATUS
# ═══════════════════════════════════════════════════════════════════════════════

def normalize_path(path):
    """Normalize a project path for comparison (~, escapes, trailing /)."""
    if not path:
        return ""
    return os.path.normpath(os.path.expanduser(path.replace('\\', '')))


def _probe_dirty(project):
    """True if the project is a git repo with uncommitted or untracked changes."""
    path = normalize_path(project.path)
    if not os.path.isdir(path):
        return project.alias, False
    try:
        res = subprocess.run(['git', '-C', path, 'status', '--porcelain'],
                             capture_output=True, text=True,
                             timeout=GIT_STATUS_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError):
        return project.alias, False
    return project.alias, res.returncode == 0 and bool(res.stdout.strip())


def git_dirty_map(projects):
    """Probe every project at once; the menu redraws often and repos are slow."""
    if not projects:
        return {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(_probe_dirty, projects))


# ═══════════════════════════════════════════════════════════════════════════════
# RECO TASKS
# ═══════════════════════════════════════════════════════════════════════════════

RECO_TASKS_PATH = Path.home() / '.codex' / 'reminders-chirho' / 'tasks.json'
RECO_CLOSED_STATUSES = {'done', 'cancelled'}


def open_task_counts(projects):
    """Open reco tasks per project alias, linked through project_ref_chirho."""
    try:
        with open(RECO_TASKS_PATH) as f:
            tasks = json.load(f).get('tasks_chirho', [])
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}
    known = {p.alias.lower(): p.alias for p in projects}
    counts = {}
    for task in tasks:
        if task.get('status_chirho') in RECO_CLOSED_STATUSES:
            continue
        ref = task.get('project_ref_chirho') or ''
        if not ref:
            # Tasks predating the link: their project string may carry a personal/ prefix.
            ref = str(task.get('project_chirho') or '').split('/')[-1]
        alias = known.get(str(ref).lower())
        if alias:
            counts[alias] = counts.get(alias, 0) + 1
    return counts


# ═══════════════════════════════════════════════════════════════════════════════
# PROJECT ORGANIZATION (clasificación, descripciones, búsqueda)
# ═══════════════════════════════════════════════════════════════════════════════
# Lógica pura (sin terminal): se prueba en test_nexus_launcher.py.

# (clave, etiqueta, raíz de rutas). Orden = orden en que aparecen los grupos en la lista.
CATEGORIES = [
    ('trabajo', 'TRABAJO', '~/dev-chirho'),
    ('personal', 'PERSONAL', '~/PycharmProjects'),
    ('otros', 'OTROS', None),            # cualquier otra ruta (~/napps, ~/Documents/...)
]
CATEGORY_KEYS = {k: k for k, _, _ in CATEGORIES}
CATEGORY_KEYS.update({'work': 'trabajo', 'otro': 'otros', 'other': 'otros'})

DESCRIPTION_FILES = ('README.md', 'CLAUDE.md', 'AGENTS.md', 'README.rst', 'README.txt', 'README')
DESCRIPTION_MAX = 60
DESCRIPTION_READ_BYTES = 4096            # basta con el principio del archivo
_DESCRIPTION_CACHE = {}                  # ruta normalizada -> descripción deducida ('' si no hay)


def classify_project(path, category=None):
    """'trabajo' (bajo ~/dev-chirho), 'personal' (bajo ~/PycharmProjects) u 'otros'.
    `category` (campo opcional del JSON) manda sobre la ruta si es válido."""
    forced = CATEGORY_KEYS.get(str(category or '').strip().lower())
    if forced:
        return forced
    full = normalize_path(path)
    for key, _label, root in CATEGORIES:
        if root:
            root = os.path.normpath(os.path.expanduser(root))
            if full == root or full.startswith(root + os.sep):
                return key
    return 'otros'


def group_projects(projects):
    """[(clave, etiqueta, [(índice_en_projects, proyecto), ...]), ...]: solo grupos con proyectos,
    en el orden de CATEGORIES y alfabético por alias dentro de cada uno.

    Alfabético y no «reciente»: la posición de cada proyecto no cambia entre aperturas (se aprende
    de memoria) y no hace falta guardar estado; lo que se está usando ya lo marcan el ● y las tareas."""
    buckets = {key: [] for key, _, _ in CATEGORIES}
    for i, p in enumerate(projects):
        buckets[classify_project(p.path, p.category)].append((i, p))
    return [(key, label, sorted(buckets[key], key=lambda t: (t[1].alias.casefold(), t[0])))
            for key, label, _ in CATEGORIES if buckets[key]]


def shorten_home(path):
    """Ruta normalizada con ~ en lugar del home (para mostrar y para buscar)."""
    full = normalize_path(path)
    home = os.path.expanduser('~')
    if full == home:
        return '~'
    if full.startswith(home + os.sep):
        return '~' + full[len(home):]
    return full


# ── Descripción ──────────────────────────────────────────────────────────────

_MD_COMMENT = re.compile(r'<!--.*?-->', re.S)
_MD_LINK = re.compile(r'\[([^\]]*)\]\([^)]*\)')
_MD_TAG = re.compile(r'<[^>]+>')
_MD_JUNK_START = ('@', '<', '|', '![', '[![', '[!', '---', '===', '***', ':::', '{%')
# Cabeceras ceremoniales de los repos del trabajo (versículo, saludo): nunca describen el proyecto.
_JUNK_PHRASES = ('for god so loved', 'jesus christ is lord', 'hallelujah', 'aleluya', 'john 3:16',
                 'please comment', 'this file provides guidance')


def first_useful_line(text, maxlen=DESCRIPTION_MAX):
    """Primera línea de prosa de un README/CLAUDE.md, limpia de markdown y recortada a `maxlen`.
    Si no hay prosa, el primer encabezado con sentido; si nada sirve, ''."""
    text = _MD_COMMENT.sub('', text)
    lines = text.splitlines()
    if lines and lines[0].strip() == '---':                 # frontmatter YAML
        end = next((i for i, l in enumerate(lines[1:], 1) if l.strip() == '---'), None)
        lines = lines[end + 1:] if end else lines
    heading = None
    in_code = False
    for raw in lines:
        line = raw.strip()
        if line.startswith(('```', '~~~')):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        low = line.lower()
        if any(j in low for j in _JUNK_PHRASES):
            continue
        if line.startswith('#'):
            cand = line.lstrip('#').strip()
            if heading is None and len(cand.split()) >= 2:
                heading = cand
            continue
        if line.startswith(_MD_JUNK_START) or re.match(r'([-*+]|\d+[.)])\s', line):
            continue
        line = line.lstrip('>').strip()                       # cita de una línea = eslogan
        line = _MD_TAG.sub('', _MD_LINK.sub(r'\1', line))
        line = re.sub(r'[*_`]+', '', line).strip()
        if len(line) >= 12 and len(line.split()) >= 3:
            return _clip_right(re.split(r'(?<=[.!?])\s', line, maxsplit=1)[0], maxlen)
    if heading:
        return _clip_right(re.sub(r'[*_`]+', '', _MD_LINK.sub(r'\1', heading)).strip(), maxlen)
    return ''


def derived_description(path):
    """Descripción deducida del README/CLAUDE.md de la carpeta; cacheada en memoria por proceso.
    Lee solo el principio del primer archivo útil y nunca lanza: sin archivo, '' ."""
    key = normalize_path(path)
    if not key:
        return ''
    if key in _DESCRIPTION_CACHE:
        return _DESCRIPTION_CACHE[key]
    found = ''
    for name in DESCRIPTION_FILES:
        try:
            with open(os.path.join(key, name), 'rb') as f:
                chunk = f.read(DESCRIPTION_READ_BYTES).decode('utf-8', 'replace')
        except OSError:
            continue
        if '\x00' in chunk:                                   # binario o UTF-16: no es prosa
            continue
        found = re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', '', first_useful_line(chunk))
        if found:
            break
    _DESCRIPTION_CACHE[key] = found
    return found


def project_description(project):
    """La descripción escrita en el JSON; si no hay, la deducida de la carpeta."""
    return (project.description or '').strip() or derived_description(project.path)


def load_descriptions(projects):
    """{alias: descripción} en paralelo (son lecturas pequeñas; no bloquea el arranque porque
    el selector lo pide en segundo plano)."""
    if not projects:
        return {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip((p.alias for p in projects), pool.map(project_description, projects)))


# ── Búsqueda ─────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=None)
def _fold_char(c):
    base = ''.join(x for x in unicodedata.normalize('NFD', c) if not unicodedata.combining(x))
    return (base or c).lower()[:1]


def fold(text):
    """Minúsculas y sin tildes, SIEMPRE con la misma longitud (los rangos sirven sobre el original)."""
    return ''.join(_fold_char(c) for c in text)


def _merge_ranges(ranges):
    out = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def _find(hay, tok, subsequence=False):
    """(calidad, [(ini, fin), ...]) o None. Calidad: 10 exacto, 8 prefijo, 6 inicio de palabra,
    4 subcadena, 2 subsecuencia (letras en orden, solo si `subsequence`)."""
    if not tok:
        return None
    if hay == tok:
        return 10, [(0, len(tok))]
    i = hay.find(tok)
    if i == 0:
        return 8, [(0, len(tok))]
    if i > 0:
        j = i
        while j != -1:                                       # ¿hay una aparición al inicio de palabra?
            if not hay[j - 1].isalnum():
                return 6, [(j, j + len(tok))]
            j = hay.find(tok, j + 1)
        return 4, [(i, i + len(tok))]
    if subsequence and len(tok) >= 3:
        ranges, pos = [], 0
        for ch in tok:
            k = hay.find(ch, pos)
            if k < 0:
                return None
            ranges.append((k, k + 1))
            pos = k + 1
        return 2, _merge_ranges(ranges)
    return None


def highlight_ranges(text, tokens, subsequence=False):
    """Rangos de `text` que coinciden con algún token (para resaltarlos al pintar)."""
    hay = fold(text)
    ranges = []
    for tok in tokens:
        hit = _find(hay, tok, subsequence)
        if hit:
            ranges.extend(hit[1])
    return _merge_ranges(ranges)


def _search_fields(project, description):
    """(peso, texto en minúsculas sin tildes, ¿admite subsecuencia?) de cada campo donde se busca.
    La subsecuencia (búsqueda difusa) solo en nombres: en rutas y descripciones solo daría ruido."""
    fields = [(100, fold(project.alias), True)]
    fields += [(90, fold(a), True) for a in project.aliases]
    fields.append((70, fold(os.path.basename(normalize_path(project.path))), True))
    if description:
        fields.append((40, fold(description), False))
    fields.append((30, fold(shorten_home(project.path)), False))
    return fields


def filter_projects(projects, query, descriptions=None):
    """Búsqueda incremental: devuelve ([índices de mayor a menor relevancia], usó_subsecuencia).

    Cada palabra del query debe aparecer (sin importar mayúsculas ni tildes) en el alias, los aliases,
    el nombre de carpeta, la ruta o la descripción. Si nada coincide por subcadena, se reintenta con
    subsecuencia sobre esos mismos campos («sfty» → safety). Un número solo, igual al de un proyecto,
    lo pone primero (compatibilidad con «nexus 12»). Query vacío → [] (la lista es entonces la agrupada)."""
    tokens = fold(query).split()
    if not tokens:
        return [], False
    descriptions = descriptions or {}
    group_rank = {key: n for n, (key, _, _) in enumerate(CATEGORIES)}
    for subsequence in (False, True):
        scored = []
        for i, p in enumerate(projects):
            fields = _search_fields(p, descriptions.get(p.alias, ''))
            total = 0
            for tok in tokens:
                best = 0
                for weight, hay, fuzzy_ok in fields:
                    hit = _find(hay, tok, subsequence and fuzzy_ok)
                    if hit:
                        best = max(best, weight * hit[0])
                total = total + best if best and total is not None else None
            if total is None:
                continue
            scored.append((-total, group_rank[classify_project(p.path, p.category)], p.alias.casefold(), i))
        number = int(tokens[0]) if len(tokens) == 1 and tokens[0].isdecimal() else None
        if number is not None and 1 <= number <= len(projects) and not any(t[3] == number - 1 for t in scored):
            scored.append((-5000, 0, '', number - 1))
        elif number is not None:
            scored = [(-5000 if t[3] == number - 1 else t[0],) + t[1:] for t in scored]
        if scored:
            return [t[3] for t in sorted(scored)], subsequence
    return [], True


# ── Texto en terminal (anchos, recortes, resaltado) ──────────────────────────

_ANSI_RE = re.compile(r'(\x1b\[[0-9;]*[A-Za-z])')


def _char_width(c):
    if unicodedata.category(c) in ('Mn', 'Me', 'Cf'):
        return 0
    return 2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1


def text_width(text):
    return sum(_char_width(c) for c in text)


def _clip_right(text, width):
    if text_width(text) <= width:
        return text
    out, w = '', 0
    for c in text:
        if w + _char_width(c) > width - 1:
            break
        out, w = out + c, w + _char_width(c)
    return out + '…'


def _clip_left(text, width):
    """Recorta por la izquierda (en rutas importa el final): …/proyecto/carpeta."""
    if text_width(text) <= width:
        return text
    out, w = '', 0
    for c in reversed(text):
        if w + _char_width(c) > width - 1:
            break
        out, w = c + out, w + _char_width(c)
    return '…' + out


def clip_ansi(line, width):
    """Recorta una línea con códigos ANSI a `width` columnas visibles (conserva los códigos)."""
    out, w = [], 0
    for part in _ANSI_RE.split(line):
        if _ANSI_RE.fullmatch(part):
            out.append(part)
            continue
        for c in part:
            cw = _char_width(c)
            if w + cw > width:
                return ''.join(out) + C.RESET
            out.append(c)
            w += cw
    return ''.join(out)


def paint(text, ranges=(), base='', hl=None):
    """`text` con `base` como estilo y los `ranges` resaltados con `hl` (vuelve a `base` después)."""
    hl = hl or f"{C.BOLD}{C.UNDERLINE}{C.BRIGHT_YELLOW}"
    out, pos = [], 0
    for s, e in _merge_ranges(ranges):
        out.append(text[pos:s])
        out.append(f"{C.RESET}{hl}{text[s:e]}{C.RESET}{base}")
        pos = e
    out.append(text[pos:])
    return f"{base}{''.join(out)}{C.RESET}"


# ── Teclas ───────────────────────────────────────────────────────────────────

_KEY_CSI = re.compile(r'\x1b[\[O]([0-9;]*)([A-Za-z~])')
_KEY_CSI_PARTIAL = re.compile(r'\x1b(?:[\[O][0-9;]*)?$')
_KEY_FINALS = {'A': 'UP', 'B': 'DOWN', 'C': 'RIGHT', 'D': 'LEFT', 'H': 'HOME', 'F': 'END'}
_KEY_TILDE = {'1': 'HOME', '7': 'HOME', '4': 'END', '8': 'END', '3': 'DEL', '5': 'PGUP', '6': 'PGDN'}
_KEY_CTRL = {'\r': 'ENTER', '\n': 'ENTER', '\x7f': 'BACKSPACE', '\x08': 'BACKSPACE', '\x03': 'CTRL_C',
             '\x15': 'CTRL_U', '\x17': 'CTRL_W', '\x0e': 'DOWN', '\x10': 'UP'}     # Ctrl+N / Ctrl+P


def escape_incomplete(data):
    """True si `data` termina en una secuencia de escape a medias (hay que leer un poco más)."""
    return bool(_KEY_CSI_PARTIAL.search(data))


def parse_keys(data):
    """Texto crudo del teclado → lista de teclas: 'UP', 'DOWN', 'ENTER', 'ESC', 'BACKSPACE'... o el
    carácter imprimible (un str de longitud 1). Lo desconocido se descarta ('IGNORE')."""
    keys, i = [], 0
    while i < len(data):
        c = data[i]
        if c == '\x1b':
            m = _KEY_CSI.match(data, i)
            if m:
                params, final = m.groups()
                key = _KEY_TILDE.get(params.split(';')[0]) if final == '~' else _KEY_FINALS.get(final)
                keys.append(key or 'IGNORE')
                i = m.end()
            elif i + 1 < len(data) and data[i + 1] not in '[O':      # Alt+tecla: no es Esc
                keys.append('IGNORE')
                i += 2
            else:
                keys.append('ESC')
                i += 1
        elif c in _KEY_CTRL:
            keys.append(_KEY_CTRL[c])
            i += 1
        elif c >= ' ' and c != '\x7f':
            keys.append(c)
            i += 1
        else:
            keys.append('IGNORE')
            i += 1
    return [k for k in keys if k != 'IGNORE']


def scroll_top(top, focus, height, total):
    """Primera línea visible para que `focus` quede dentro de una ventana de `height` líneas,
    moviéndola lo mínimo (la lista no salta al navegar)."""
    if height >= total:
        return 0
    if focus is not None:
        if focus < top:
            top = focus
        elif focus >= top + height:
            top = focus - height + 1
    return max(0, min(top, total - height))


# ═══════════════════════════════════════════════════════════════════════════════
# PROJECT PICKER (lista con búsqueda en vivo)
# ═══════════════════════════════════════════════════════════════════════════════

MENU_OPTIONS = f"""
  {C.CYAN}Quick Actions{C.RESET}                    {C.CYAN}System Tools{C.RESET}
  {C.BRIGHT_BLACK}──────────────{C.RESET}                    {C.BRIGHT_BLACK}────────────{C.RESET}
  {C.YELLOW}[N]{C.RESET} New project                 {C.YELLOW}[P]{C.RESET} External programs
  {C.YELLOW}[E]{C.RESET} Edit project                {C.YELLOW}[S]{C.RESET} System scripts
  {C.YELLOW}[C]{C.RESET} Configuration               {C.YELLOW}[H]{C.RESET} Help
                                  {C.YELLOW}[Q]{C.RESET} Quit
"""

PICKER_COMMANDS = ('n', 'e', 'c', 'p', 's', 'h', 'q')


class ProjectPicker:
    """Lista de proyectos agrupada (trabajo / personal / otros) con filtro en vivo.

    Escribir filtra; ↑/↓ mueven la selección; Enter abre; Esc limpia el filtro (o sale si ya está
    vacío); Backspace edita. `handle(tecla)` devuelve None mientras se sigue y, al terminar, el mismo
    texto que antes devolvía el prompt: número de proyecto, letra de comando ('n', 'q'...)."""

    def __init__(self, projects, dirty=None, tasks=None, descriptions=None):
        self.projects = projects
        self.dirty = dirty or {}
        self.tasks = tasks or {}
        # las del JSON se ven y se buscan al instante; las deducidas del README llegan de fondo
        self.descriptions = dict(descriptions) if descriptions else {
            p.alias: p.description.strip() for p in projects if (p.description or '').strip()}
        self.query = ''
        self.sel = None              # índice en projects del resaltado (None = nada resaltado todavía)
        self.navigated = False       # ¿movió la selección con las flechas desde la última vez que escribió?
        self.fuzzy = False
        self.top = 0
        self.page = 10
        self.notice = ''
        self.lines = []              # ('h', etiqueta, cantidad) | ('r', índice)
        self.all_lines = len(projects) + len(group_projects(projects))   # alto de la lista sin filtrar
        self.order = []              # índices seleccionables en el orden en que se ven
        self.pending = {}            # nombre → Future (git, descripciones) que llegan después de pintar
        self._refresh()

    # ── estado ────────────────────────────────────────────────────────────

    def _refresh(self):
        self.notice = ''
        if self.query.strip():
            self.order, self.fuzzy = filter_projects(self.projects, self.query, self.descriptions)
            self.lines = [('r', i) for i in self.order]
            self.sel = self.order[0] if self.order else None
        else:
            self.fuzzy = False
            self.lines = []
            for _key, label, items in group_projects(self.projects):
                self.lines.append(('h', label, len(items)))
                self.lines.extend(('r', i) for i, _ in items)
            self.order = [l[1] for l in self.lines if l[0] == 'r']
            self.sel = None
        self.navigated = False

    def tokens(self):
        return fold(self.query).split()

    def poll_background(self):
        """Incorpora lo que terminó en segundo plano (● de git, descripciones). True si hay que repintar."""
        changed = False
        for name, fut in list(self.pending.items()):
            if not fut.done():
                continue
            del self.pending[name]
            try:
                result = fut.result()
            except Exception:
                continue
            if name == 'dirty':
                self.dirty = result
            elif name == 'descriptions':
                self.descriptions = result
                keep = self.sel if self.navigated else None
                self._refresh()
                if keep in self.order:
                    self.sel, self.navigated = keep, True
            changed = True
        return changed

    # ── teclas ────────────────────────────────────────────────────────────

    def _move(self, delta):
        if not self.order:
            return
        self.navigated = True
        if self.sel not in self.order:
            self.sel = self.order[0] if delta > 0 else self.order[-1]
        else:
            self.sel = self.order[(self.order.index(self.sel) + delta) % len(self.order)]

    def _jump(self, pos):
        if self.order:
            self.navigated = True
            self.sel = self.order[pos]

    def _step_page(self, direction):
        if not self.order:
            return
        self.navigated = True
        cur = self.order.index(self.sel) if self.sel in self.order else (-1 if direction > 0 else len(self.order))
        self.sel = self.order[max(0, min(len(self.order) - 1, cur + direction * self.page))]

    def handle(self, key):
        """Aplica una tecla. None = seguir; str = resultado final (ver la clase)."""
        if len(key) == 1:
            self.query += key
            self._refresh()
        elif key == 'BACKSPACE':
            self.query = self.query[:-1]
            self._refresh()
        elif key == 'CTRL_U':
            self.query = ''
            self._refresh()
        elif key == 'CTRL_W':
            self.query = self.query.rstrip().rsplit(' ', 1)[0] if ' ' in self.query.rstrip() else ''
            self._refresh()
        elif key == 'ESC':
            if self.query:
                self.query = ''
                self._refresh()
            else:
                return 'q'
        elif key == 'UP':
            self._move(-1)
        elif key == 'DOWN':
            self._move(1)
        elif key == 'PGUP':
            self._step_page(-1)
        elif key == 'PGDN':
            self._step_page(1)
        elif key == 'HOME':
            self._jump(0)
        elif key == 'END':
            self._jump(-1)
        elif key == 'CTRL_C':
            raise KeyboardInterrupt
        elif key == 'ENTER':
            return self._enter()
        return None

    def _enter(self):
        """Qué hace Enter, en este orden: letra de comando o número escritos (como siempre), alias
        exacto, o el resaltado. Con el filtro vacío y sin haber usado las flechas no hace nada
        (evita abrir un proyecto por un Enter suelto)."""
        text = self.query.strip()
        if not self.navigated and text:
            if text.lower() in PICKER_COMMANDS:
                return text.lower()
            if text.isdecimal() and 1 <= int(text) <= len(self.projects):
                return text
            low = text.lower()
            for i, p in enumerate(self.projects):
                if low == p.alias.lower() or low in [a.lower() for a in p.aliases]:
                    return str(i + 1)
        if self.sel is not None and (text or self.navigated):
            return str(self.sel + 1)
        if text:
            self.notice = f'Sin coincidencias para «{text}»'
        return None

    # ── pintado ───────────────────────────────────────────────────────────

    def _alias_width(self):
        return max([8] + [min(len(p.alias), 20) for p in self.projects])

    def _row(self, idx, cols, alias_w):
        p = self.projects[idx]
        selected = idx == self.sel
        toks = self.tokens()
        base = C.REVERSE if selected else ''
        hl = f"{C.REVERSE}{C.BOLD}{C.YELLOW}" if selected else None
        alias = _clip_right(p.alias, alias_w)
        mark = f"{C.YELLOW}●{C.RESET}{base}" if self.dirty.get(p.alias) else " "
        count = self.tasks.get(p.alias)
        badge = f"{C.CYAN}{count:>2}{C.RESET}{base}" if count else "  "
        path_w = cols - 1 - (13 + alias_w)      # 13 = sangría, número, marcas y espacios fijos de la fila
        path = _clip_left(shorten_home(p.path), path_w) if path_w >= 8 else ''
        alias_txt = paint(alias.ljust(alias_w), highlight_ranges(alias, toks, self.fuzzy), base + C.BOLD, hl)
        path_txt = paint(path, highlight_ranges(path, toks), base + ('' if selected else C.DIM), hl)
        lead = '▸ ' if selected else '  '
        return f"{base}{lead}{idx + 1:>2} │ {mark} {badge} {alias_txt}{base} {path_txt}"

    def _detail(self, cols):
        """Dos líneas con lo que se sabe del resaltado: aliases y descripción (la lista no los lleva)."""
        if self.sel is None:
            if self.query.strip():
                return [f"  {C.YELLOW}Sin coincidencias para «{self.query.strip()}»{C.RESET}  "
                        f"{C.DIM}Backspace edita · Esc limpia{C.RESET}", ""]
            return [f"  {C.YELLOW}{self.notice}{C.RESET}" if self.notice else "", ""]
        p = self.projects[self.sel]
        toks = self.tokens()
        aka = f"  {C.DIM}aka {', '.join(p.aliases)}{C.RESET}" if p.aliases else ""
        desc = _clip_right(self.descriptions.get(p.alias, ''), cols - 6)
        desc_txt = paint(desc, highlight_ranges(desc, toks)) if desc else ""
        return [f"  {C.BRIGHT_CYAN}▸{C.RESET} {C.BOLD}{p.alias}{C.RESET}{aka}",
                f"    {desc_txt}" if desc else ""]

    def frame(self, rows, cols):
        """Pantalla completa → lista de líneas (≤ rows, cada una ≤ cols-1 columnas visibles).

        Con poca altura se quitan primero el logo y la barra de estado, luego la caja del título y el
        menú de opciones (sus letras pasan a una línea de ayuda). La variante se elige según la lista
        SIN filtrar, para que el diseño no salte mientras se escribe."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        in_tmux = bool(os.environ.get('TMUX'))
        tmux_status = f"{C.GREEN}ACTIVE{C.RESET}" if in_tmux else f"{C.RED}INACTIVE{C.RESET}"
        status_bar = [
            f"  {C.BRIGHT_BLACK}┌─────────────────────────────────────────────────────────┐{C.RESET}",
            f"  {C.BRIGHT_BLACK}│{C.RESET}  {C.DIM}TMUX:{C.RESET} {tmux_status}  {C.DIM}│{C.RESET}  {C.DIM}Projects:{C.RESET} {C.CYAN}{len(self.projects)}{C.RESET}  {C.DIM}│{C.RESET}  {C.DIM}{now}{C.RESET}  {C.BRIGHT_BLACK}│{C.RESET}",
            f"  {C.BRIGHT_BLACK}└─────────────────────────────────────────────────────────┘{C.RESET}",
        ]
        divider = f"{C.BRIGHT_BLACK}{'═' * 60}{C.RESET}"
        hint = f"  {C.DIM}↑↓ elegir · Enter abrir · Esc limpiar/salir · escribe para filtrar{C.RESET}"
        hint_all = (f"  {C.DIM}↑↓ Enter · Esc · n nuevo · e editar · c config · "
                    f"p progs · s scripts · h ayuda · q salir{C.RESET}")
        filtering = bool(self.query.strip())
        prompt_lines = [
            f"  {C.BRIGHT_CYAN}◆{C.RESET} {C.DIM}NEXUS ACTIVE{C.RESET}"
            + (f"  {C.DIM}{len(self.order)}/{len(self.projects)}{C.RESET}" if filtering else ""),
            f"  {C.BRIGHT_MAGENTA}>{C.RESET} Select: {self.query}",
        ]
        detail = self._detail(cols)
        variants = [
            (NEXUS_LOGO.split('\n') + status_bar + header_lines('PROJECTS'),
             detail + [divider] + MENU_OPTIONS.strip('\n').split('\n') + [divider, hint]),
            (header_lines('PROJECTS')[1:], detail + [hint_all]),
            ([f"  {C.BOLD}{C.BRIGHT_CYAN}PROJECTS{C.RESET} {C.DIM}· TMUX {'on' if in_tmux else 'off'} · {len(self.projects)}{C.RESET}"],
             detail + [hint_all]),
        ]
        plans = [(head, foot, rows - len(head) - len(foot) - len(prompt_lines)) for head, foot in variants]
        plan = next((p for p in plans if p[2] >= self.all_lines), None) \
            or (plans[1] if plans[1][2] >= 8 else plans[2])
        head, foot, height = plan
        height = max(1, min(height, self.all_lines))      # el espacio que sobra no se reserva: el pie sube con la lista

        total = len(self.lines)
        overflow = total > height and height > 3          # reserva una línea arriba y otra abajo para ▲/▼
        view = height - 2 if overflow else height
        focus = None
        if self.sel in self.order:
            focus = next(n for n, l in enumerate(self.lines) if l[0] == 'r' and l[1] == self.sel)
            if focus > 0 and self.lines[focus - 1][0] == 'h':     # primera fila de un grupo: que se vea su título
                self.top = scroll_top(self.top, focus - 1, view, total)
        self.top = scroll_top(self.top, focus, view, total)
        self.page = max(1, view - 1)

        alias_w = self._alias_width()
        body = []
        for entry in self.lines[self.top:self.top + view]:
            if entry[0] == 'h':
                label, count = entry[1], entry[2]
                rule = max(0, min(cols - 1, 60) - 2 - len(label) - 1 - len(str(count)) - 1)
                body.append(f"  {C.BOLD}{C.CYAN}{label}{C.RESET} {C.DIM}{count}{C.RESET} {C.BRIGHT_BLACK}{'─' * rule}{C.RESET}")
            else:
                body.append(self._row(entry[1], cols, alias_w))
        body += [''] * (view - len(body))                 # el pie y el prompt no se mueven al filtrar
        if overflow:
            above = sum(1 for l in self.lines[:self.top] if l[0] == 'r')
            below = sum(1 for l in self.lines[self.top + view:] if l[0] == 'r')
            body.insert(0, f"  {C.DIM}▲ {above} más{C.RESET}" if above else "")
            body.append(f"  {C.DIM}▼ {below} más{C.RESET}" if below else "")
        out = head + body + foot + prompt_lines
        out = out[max(0, len(out) - rows):]
        return [clip_ansi(l, cols - 1) for l in out]

    # ── terminal ──────────────────────────────────────────────────────────

    def run(self):
        """Bucle interactivo en modo cbreak. Devuelve lo mismo que `handle` al terminar.
        La terminal se restaura SIEMPRE (Ctrl+C, error o salida normal) en el finally."""
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        size, redraw = None, True
        try:
            tty.setcbreak(fd)
            while True:
                if self.poll_background():
                    redraw = True
                current = shutil.get_terminal_size((80, 24))
                if current != size:                  # primera vez o redimensionada: pantalla limpia
                    size, redraw = current, True
                    sys.stdout.write('\033[2J')
                if redraw:
                    # Un solo write por cuadro (sin parpadeo); el cursor queda al final del prompt.
                    lines = self.frame(current.lines, current.columns)
                    sys.stdout.write('\033[H' + '\033[K\n'.join(lines) + '\033[K\033[J')
                    sys.stdout.flush()
                    redraw = False
                if not select.select([fd], [], [], 0.2)[0]:
                    continue
                data = os.read(fd, 1024)
                if not data:                         # stdin cerrado
                    return 'q'
                text = decoder.decode(data)
                while escape_incomplete(text) and select.select([fd], [], [], 0.05)[0]:
                    text += decoder.decode(os.read(fd, 1024))      # flecha partida en dos lecturas
                for key in parse_keys(text):
                    result = self.handle(key)
                    if result is not None:
                        sys.stdout.write('\n')
                        sys.stdout.flush()
                        return result
                redraw = True
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            for fut in self.pending.values():
                fut.cancel()


# ═══════════════════════════════════════════════════════════════════════════════
# TMUX ORCHESTRATOR
# ═══════════════════════════════════════════════════════════════════════════════

class TmuxOrchestrator:
    def check_tmux_session(self):
        if not os.environ.get('TMUX'):
            show_error("Este script debe ejecutarse DENTRO de una sesion de tmux")
            input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")
            return False
        return True

    def _build_cmds(self, project, pane_conf, port=None):
        """Build command list for a pane based on its config."""
        cmds = []
        if pane_conf.use_cd:
            cmds.append(f"cd {shlex.quote(os.path.expanduser(project.path))}")
        if pane_conf.use_venv:
            cmds.append(project.activation_cmd)
        if port:
            cmds.append(f"export PORT={port}")   # en TODOS los paneles: el agente y el shell ven el mismo puerto

        cmds.append("clear")

        if pane_conf.custom_cmd:
            cmds.append(pane_conf.custom_cmd)
        return cmds

    def _project_port(self, project):
        """El puerto del proyecto si algún panel lo usa (`$PORT` en su comando); si no, None (no gasta uno del rango)."""
        if any('$PORT' in (c.custom_cmd or '') for c in project.panes_config):
            return swd_registry.port_for(project.alias)
        return None

    @staticmethod
    def _busy_message(project, port, owner):
        who = f"{owner['command']} (pid {owner['pid']}" + (f", {owner['cwd']}" if owner['cwd'] else '') + ')'
        return (f"echo '⚠ {project.alias}: el puerto {port} ya lo usa {who}. "
                f"No arranco el servidor. Ciérralo (kill {owner['pid']}) y repite el comando.'")

    def _send_keys(self, pane_target, commands):
        for cmd in commands:
            subprocess.run(['tmux', 'send-keys', '-t', str(pane_target), cmd, 'C-m'],
                         capture_output=True)

    def _tmux_id(self, args):
        res = subprocess.run(['tmux'] + args, capture_output=True, text=True)
        return res.stdout.strip() if res.returncode == 0 else None

    def launch_layout(self, project, agent_spec=None, remote=False):
        """Build the project's pane layout and run each pane's configured command.

        `agent_spec` (perfil de swd_registry) arranca el agente en el panel principal con modelo y esfuerzo."""
        if not self.check_tmux_session():
            return False

        show_info(f"Launching layout for {C.CYAN}{project.alias}{C.RESET}...")

        # La ventana de ESTE panel (TMUX_PANE), no «la ventana actual»: sin `-t`, tmux elige la ventana donde está el
        # cursor del cliente, que puede ser otra (se divideron y renombraron las de otro proyecto al abrir uno desde el
        # teléfono, 2026-11-10).
        own_pane = os.environ.get('TMUX_PANE')
        win = (self._tmux_id(['display-message', '-p', '-t', own_pane, '#{window_id}']) if own_pane
               else self._tmux_id(['display-message', '-p', '#{window_id}']))
        if not win:
            show_error("Could not resolve the target tmux window")
            return False
        if remote:
            # Abierto desde el teléfono: la ventana tiene que ser NUEVA (un solo panel). Nunca dividir la de alguien.
            panes = self._tmux_id(['list-panes', '-t', win, '-F', '#{pane_id}']) or ''
            if len(panes.split()) != 1:
                show_error(f"La ventana {win} ya tiene {len(panes.split())} paneles: no la divido.")
                return False

        # Execute splits
        for split in project.layout_splits:
            target = split.get('target') or '0'
            subprocess.run(['tmux', 'split-window', f"-{split['direction']}",
                            '-p', str(split['percent']), '-t', f"{win}.{target}"],
                           capture_output=True)

        # Pane index -> panes_config index.
        # 3-pane layout: pane 0 = main (the big one, top-left), pane 1 = the
        # short bottom-left strip, pane 2 = the tall right column where the
        # server runs. 2-pane layout maps straight through.
        n = len(project.panes_config)
        mapping = [(0, 0), (1, 1)] if n == 2 else [(0, 0), (1, 2), (2, 1)]

        port = self._project_port(project)
        owner = swd_registry.listening(port) if port else None
        agent_cmd = None
        if agent_spec:
            try:
                agent_cmd = swd_registry.agent_command(agent_spec, project.path, remote=remote)
            except ValueError as exc:
                show_warning(str(exc))

        for pane_idx, conf_idx in mapping:
            if conf_idx >= n:
                continue
            conf = project.panes_config[conf_idx]
            cmds = self._build_cmds(project, conf, port)
            if owner and '$PORT' in (conf.custom_cmd or ''):
                cmds[-1] = self._busy_message(project, port, owner)     # no pisar un servidor ajeno
                show_warning(f"Puerto {port} ocupado por {owner['command']} (pid {owner['pid']})")
            if pane_idx == 0 and agent_cmd:
                cmds.append(agent_cmd)
            self._send_keys(f"{win}.{pane_idx}", cmds)
        if port:
            show_info(f"Puerto de {project.alias}: {C.CYAN}{port}{C.RESET}  (export PORT={port})")
        if agent_cmd:
            show_info(f"Agente: {C.CYAN}{swd_registry.describe(agent_spec)}{C.RESET}")

        # Rename window and set focus on the main pane
        subprocess.run(['tmux', 'rename-window', '-t', win, project.alias],
                       capture_output=True)
        subprocess.run(['tmux', 'select-pane', '-t', f"{win}.0"], capture_output=True)

        show_success(f"Project '{project.alias}' loaded successfully")
        return win


# ═══════════════════════════════════════════════════════════════════════════════
# EXTERNAL PROGRAMS MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

class ExternalProgramsManager:
    """Manages external Python programs in the apps directory."""

    def __init__(self, apps_dir=APPS_DIR):
        self.apps_dir = Path(apps_dir)

    def list_programs(self):
        """List all available Python programs."""
        programs = []
        if self.apps_dir.exists():
            for f in sorted(self.apps_dir.glob("*.py")):
                if not f.name.startswith('_'):
                    programs.append({
                        'name': f.stem,
                        'path': str(f),
                        'description': self._get_description(f)
                    })
        return programs

    def _get_description(self, filepath):
        """Extract docstring from Python file."""
        try:
            with open(filepath, 'r') as f:
                content = f.read()
                # Simple docstring extraction
                if '"""' in content:
                    start = content.find('"""') + 3
                    end = content.find('"""', start)
                    if end > start:
                        doc = content[start:end].strip().split('\n')[0]
                        return doc[:50] + '...' if len(doc) > 50 else doc
        except:
            pass
        return "No description"

    def run_program(self, identifier):
        """Run an external Python program."""
        programs = self.list_programs()

        # Find by index or name
        program = None
        if str(identifier).isdecimal():
            idx = int(identifier) - 1
            if 0 <= idx < len(programs):
                program = programs[idx]
        else:
            for p in programs:
                if p['name'].lower() == str(identifier).lower():
                    program = p
                    break

        if not program:
            show_error(f"Program '{identifier}' not found")
            return False

        print_header(f"RUNNING: {program['name'].upper()}")
        print()

        try:
            # Method 1: Import and run main()
            spec = importlib.util.spec_from_file_location(program['name'], program['path'])
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)

            if hasattr(module, 'main'):
                result = module.main()
                return result == 0 if isinstance(result, int) else True
            else:
                show_warning("Program has no main() function - executed as script")
                return True

        except Exception as e:
            show_error(f"Execution failed: {str(e)}")
            return False


# ═══════════════════════════════════════════════════════════════════════════════
# SYSTEM SCRIPTS MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

class SystemScriptsManager:
    """Manages system configuration scripts."""

    def __init__(self, scripts_dir=SCRIPTS_DIR):
        self.scripts_dir = Path(scripts_dir)

    def list_scripts(self):
        """List all available scripts."""
        scripts = []
        if self.scripts_dir.exists():
            for ext in ['*.sh', '*.py', '*.bash']:
                for f in sorted(self.scripts_dir.glob(ext)):
                    if not f.name.startswith('_'):
                        scripts.append({
                            'name': f.stem,
                            'path': str(f),
                            'type': f.suffix,
                            'description': self._get_description(f)
                        })
        return scripts

    def _get_description(self, filepath):
        """Extract description from script comments."""
        try:
            with open(filepath, 'r') as f:
                for line in f:
                    if line.startswith('# Description:'):
                        return line.replace('# Description:', '').strip()[:50]
        except:
            pass
        return "No description"

    def run_script(self, identifier, sudo=False):
        """Run a system script."""
        scripts = self.list_scripts()

        script = None
        if str(identifier).isdecimal():
            idx = int(identifier) - 1
            if 0 <= idx < len(scripts):
                script = scripts[idx]
        else:
            for s in scripts:
                if s['name'].lower() == str(identifier).lower():
                    script = s
                    break

        if not script:
            show_error(f"Script '{identifier}' not found")
            return False

        print_header(f"EXECUTING: {script['name']}")
        print()

        try:
            cmd = []
            if sudo:
                cmd.append('sudo')

            if script['type'] == '.py':
                cmd.extend(['python3', script['path']])
            else:
                cmd.extend(['bash', script['path']])

            result = subprocess.run(cmd)
            return result.returncode == 0

        except Exception as e:
            show_error(f"Execution failed: {str(e)}")
            return False


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN APPLICATION
# ═══════════════════════════════════════════════════════════════════════════════

class NexusApp:
    def __init__(self):
        self.manager = ProjectManager(DATA_FILE)
        self.tmux = TmuxOrchestrator()
        self.programs = ExternalProgramsManager()
        self.scripts = SystemScriptsManager()
        self.show_boot = True

    # ─────────────────────────────────────────────────────────────────────────
    # BOOT SEQUENCE
    # ─────────────────────────────────────────────────────────────────────────

    def boot_sequence(self):
        """Display the boot animation."""
        clear_screen()
        print(NEXUS_LOGO)
        time.sleep(0.1)

        # Animated loading
        print(f"\n  {C.BRIGHT_BLACK}Initializing system...{C.RESET}")
        loading_bar(duration=0.5)

        clear_screen()
        print(NEXUS_LOGO)
        print(BOOT_SEQUENCE)

        time.sleep(0.1)
        input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

    # ─────────────────────────────────────────────────────────────────────────
    # PROJECT MANAGEMENT UI
    # ─────────────────────────────────────────────────────────────────────────

    def create_project_ui(self):
        """Interactive project creation wizard."""
        print_header("NEW PROJECT")

        alias = prompt("Project alias")
        if not alias:
            show_error("Alias is required")
            return

        path = prompt("Absolute project path")
        description = prompt(f"Description (optional, ≤{DESCRIPTION_MAX} chars; searched and shown when selected)", "")
        venv = prompt("Absolute venv path (empty = no venv)", "")

        if venv:
            default_activate = f"source {os.path.join(venv, 'bin', 'activate')}"
        else:
            default_activate = "echo ."
        act_cmd = prompt("Venv activation command", default_activate)

        print(f"\n  {C.CYAN}─── Panel Configuration ───{C.RESET}")
        h_size = self.manager.global_config['default_h_split']
        v_size = self.manager.global_config['default_v_split']

        three_panes = confirm("Use 3 panels? (No = 2 panels)", default=True)

        # Main panel (always)
        print(f"\n  {C.YELLOW}[Left / Main Panel]{C.RESET}")
        main_cmd  = prompt("Command to execute (optional)", "")
        main_cd   = confirm("Enter project directory?")
        main_venv = confirm("Activate virtual environment?")

        # Right panel (always)
        print(f"\n  {C.YELLOW}[Right Panel]{C.RESET} {C.DIM}({h_size}% width){C.RESET}")
        srv_cmd  = prompt("Command to execute (optional)", "")
        srv_cd   = confirm("Enter project directory?")
        srv_venv = confirm("Activate virtual environment?")

        if three_panes:
            # Bottom-left panel (optional)
            print(f"\n  {C.YELLOW}[Bottom-Left Panel]{C.RESET} {C.DIM}({v_size}% height){C.RESET}")
            ext_cmd  = prompt("Command to execute (optional)", "")
            ext_cd   = confirm("Enter project directory?")
            ext_venv = confirm("Activate virtual environment?")

            layout = [
                {'direction': 'h', 'percent': h_size, 'target': None},
                {'direction': 'v', 'percent': v_size, 'target': '0'}
            ]
            panes = [
                PaneConfig("Main",   main_cd,  main_venv,  main_cmd  or None),
                PaneConfig("Server", srv_cd,   srv_venv,   srv_cmd   or None),
                PaneConfig("Extra",  ext_cd,   ext_venv,   ext_cmd   or None),
            ]
        else:
            layout = [
                {'direction': 'h', 'percent': h_size, 'target': None}
            ]
            panes = [
                PaneConfig("Main",   main_cd,  main_venv,  main_cmd  or None),
                PaneConfig("Server", srv_cd,   srv_venv,   srv_cmd   or None),
            ]

        new_proj = Project(alias, path, venv, act_cmd, layout, panes, description=description[:DESCRIPTION_MAX * 2])
        self.manager.add_project(new_proj)
        show_success(f"Project '{alias}' created successfully")

    def delete_project_ui(self):
        """Delete a project."""
        if not self.manager.projects:
            show_warning("No projects to delete")
            return

        print_header("DELETE PROJECT")
        self._display_projects_list()

        choice = prompt("Enter project number or alias to delete")
        project = self.manager.get_project(choice)

        if project:
            if confirm(f"Delete project '{project.alias}'?", default=False):
                self.manager.delete_project(choice)
                show_success(f"Project '{project.alias}' deleted")
        else:
            show_error("Project not found")

    def edit_project_ui(self):
        """Edit an existing project's pane configurations."""
        if not self.manager.projects:
            show_warning("No projects to edit")
            return

        print_header("EDIT PROJECT")
        self._display_projects_list()

        choice = prompt("Enter project number or alias to edit")
        project = self.manager.get_project(choice)

        if not project:
            show_error("Project not found")
            return

        while True:
            clear_screen()
            print(NEXUS_LOGO)
            print_header(f"EDITING: {project.alias}")

            # Show current config
            print(f"\n  {C.CYAN}General{C.RESET}")
            print(f"  {C.BRIGHT_BLACK}{'─' * 50}{C.RESET}")
            print(f"  {C.YELLOW}1{C.RESET} │ Alias          : {C.GREEN}{project.alias}{C.RESET}")
            print(f"  {C.YELLOW}2{C.RESET} │ Path           : {C.GREEN}{project.path}{C.RESET}")
            print(f"  {C.YELLOW}3{C.RESET} │ Venv path      : {C.GREEN}{project.venv_path}{C.RESET}")
            print(f"  {C.YELLOW}4{C.RESET} │ Activation cmd : {C.GREEN}{project.activation_cmd}{C.RESET}")
            if project.description:
                desc_shown = f"{C.GREEN}{project.description}{C.RESET}"
            else:
                desc_shown = f"{C.DIM}{derived_description(project.path) or '(none)'}  ← from README/CLAUDE.md{C.RESET}"
            print(f"  {C.YELLOW}5{C.RESET} │ Description    : {desc_shown}")
            auto_cat = classify_project(project.path)
            cat_shown = (f"{C.GREEN}{project.category}{C.RESET}" if project.category
                         else f"{C.DIM}auto → {auto_cat}{C.RESET}")
            print(f"  {C.YELLOW}6{C.RESET} │ Category       : {cat_shown}")

            pane_count = len(project.panes_config)
            print(f"\n  {C.CYAN}Panes{C.RESET} {C.DIM}({pane_count} total){C.RESET}")
            print(f"  {C.BRIGHT_BLACK}{'─' * 50}{C.RESET}")
            for i, pane in enumerate(project.panes_config):
                cd_status = f"{C.GREEN}Yes{C.RESET}" if pane.use_cd else f"{C.RED}No{C.RESET}"
                venv_status = f"{C.GREEN}Yes{C.RESET}" if pane.use_venv else f"{C.RED}No{C.RESET}"
                cmd_display = pane.custom_cmd if pane.custom_cmd else f"{C.DIM}(none){C.RESET}"
                label = chr(ord('A') + i)
                print(f"  {C.YELLOW}[{label}]{C.RESET} │ {C.BOLD}{pane.name:<10}{C.RESET} cd:{cd_status}  venv:{venv_status}  cmd: {cmd_display}")

            if pane_count < 3:
                print(f"  {C.YELLOW}[+]{C.RESET} │ Add panel (current: {pane_count} → 3)")
            if pane_count > 2:
                print(f"  {C.YELLOW}[-]{C.RESET} │ Remove last panel (current: {pane_count} → 2)")

            print(f"\n  {C.YELLOW}[X]{C.RESET} │ Back (save & exit)")
            print()

            opt = prompt("Option").strip()

            if opt.lower() == 'x':
                self.manager.save_projects()
                show_success(f"Project '{project.alias}' saved")
                break

            elif opt == '1':
                new_val = prompt("New alias", project.alias)
                if new_val:
                    project.alias = new_val

            elif opt == '2':
                new_val = prompt("New path", project.path)
                if new_val:
                    project.path = new_val

            elif opt == '3':
                new_val = prompt("New venv path", project.venv_path)
                project.venv_path = new_val

            elif opt == '4':
                new_val = prompt("New activation command", project.activation_cmd)
                if new_val:
                    project.activation_cmd = new_val

            elif opt == '5':
                new_val = prompt(f"New description (≤{DESCRIPTION_MAX} chars, '-' = clear and use README)", project.description)
                project.description = '' if new_val == '-' else new_val

            elif opt == '6':
                new_val = prompt("Category (trabajo / personal / otros, '-' = automatic from path)",
                                 project.category or '').strip().lower()
                if new_val in ('', '-'):
                    project.category = None
                elif new_val in CATEGORY_KEYS:
                    project.category = CATEGORY_KEYS[new_val]
                else:
                    show_error("Use trabajo, personal u otros ('-' para automático)")
                    time.sleep(0.8)

            elif opt == '+' and len(project.panes_config) < 3:
                h_size = self.manager.global_config['default_h_split']
                v_size = self.manager.global_config['default_v_split']
                print(f"\n  {C.YELLOW}[New Bottom-Left Panel]{C.RESET}")
                ext_cmd  = prompt("Command to execute (optional)", "")
                ext_cd   = confirm("Enter project directory?")
                ext_venv = confirm("Activate virtual environment?")
                project.panes_config.append(
                    PaneConfig("Extra", ext_cd, ext_venv, ext_cmd or None)
                )
                project.layout_splits.append(
                    {'direction': 'v', 'percent': v_size, 'target': '0'}
                )
                show_success("Panel added")
                time.sleep(0.5)

            elif opt == '-' and len(project.panes_config) > 2:
                if confirm(f"Remove last panel '{project.panes_config[-1].name}'?", default=False):
                    project.panes_config.pop()
                    project.layout_splits = [s for s in project.layout_splits
                                             if s['direction'] != 'v']
                    show_success("Panel removed")
                    time.sleep(0.5)

            elif opt.upper() in [chr(ord('A') + i) for i in range(len(project.panes_config))]:
                pane_idx = ord(opt.upper()) - ord('A')
                pane = project.panes_config[pane_idx]
                self._edit_pane(pane)

            else:
                show_error("Invalid option")
                time.sleep(0.5)

    def _edit_pane(self, pane):
        """Edit a single pane configuration."""
        print(f"\n  {C.CYAN}─── Editing pane: {pane.name} ───{C.RESET}")

        new_name = prompt("Pane name", pane.name)
        if new_name:
            pane.name = new_name

        pane.use_cd = confirm("Enter project directory?", pane.use_cd)
        pane.use_venv = confirm("Activate virtual environment?", pane.use_venv)

        if pane.custom_cmd:
            print(f"  {C.DIM}Current command: {pane.custom_cmd}{C.RESET}")
        new_cmd = prompt("Command to execute (empty to clear)")
        if new_cmd:
            pane.custom_cmd = new_cmd
        else:
            pane.custom_cmd = None

        show_success(f"Pane '{pane.name}' updated")
        time.sleep(0.5)

    def _display_projects_list(self, show_git=False):
        """Display formatted project list, optionally flagging dirty git repos."""
        if not self.manager.projects:
            print(f"\n  {C.DIM}No projects configured{C.RESET}")
            return False

        dirty = git_dirty_map(self.manager.projects) if show_git else {}
        tasks = open_task_counts(self.manager.projects)

        # Agrupada por categoría (trabajo / personal / otros); el número sigue siendo el del orden del
        # JSON, el mismo que usa `nexus <número>` y `nexus --list`.
        print()
        for _key, label, items in group_projects(self.manager.projects):
            print(f"  {C.BOLD}{C.CYAN}{label}{C.RESET} {C.DIM}{len(items)}{C.RESET}")
            for i, p in items:
                path_display = _clip_left(shorten_home(p.path), 40)
                mark = f"{C.YELLOW}●{C.RESET}" if dirty.get(p.alias) else " "
                count = tasks.get(p.alias)
                badge = f"{C.CYAN}{count:>2}{C.RESET}" if count else "  "
                print(f"  {C.CYAN}{i + 1:>2}{C.RESET} │ {mark} {badge} {C.BOLD}{p.alias:<15}{C.RESET} {C.DIM}{path_display}{C.RESET}")
        print()

        dirty_count = sum(1 for v in dirty.values() if v)
        open_tasks = sum(tasks.values())
        if dirty_count:
            print(f"  {C.YELLOW}●{C.RESET} {C.DIM}{dirty_count} with uncommitted changes{C.RESET}")
        if open_tasks:
            print(f"  {C.CYAN}##{C.RESET} {C.DIM}{open_tasks} open reco tasks{C.RESET}")
        if dirty_count or open_tasks:
            print()
        return True

    # ─────────────────────────────────────────────────────────────────────────
    # EXTERNAL PROGRAMS UI
    # ─────────────────────────────────────────────────────────────────────────

    def programs_menu(self):
        """External programs submenu."""
        while True:
            clear_screen()
            print(NEXUS_LOGO)
            print_header("EXTERNAL PROGRAMS")

            programs = self.programs.list_programs()

            if programs:
                print()
                for i, p in enumerate(programs, 1):
                    print(f"  {C.MAGENTA}{i:>2}{C.RESET} │ {C.BOLD}{p['name']:<20}{C.RESET} {C.DIM}{p['description']}{C.RESET}")
                print()
            else:
                print(f"\n  {C.DIM}No programs found in {self.programs.apps_dir}/{C.RESET}")
                print(f"  {C.DIM}Add .py files to run them from here{C.RESET}\n")

            print_divider()
            print(f"  {C.YELLOW}[N]{C.RESET} New program   {C.YELLOW}[R]{C.RESET} Refresh   {C.YELLOW}[B]{C.RESET} Back")
            print_divider()

            choice = prompt("Select program or option")

            if choice.lower() == 'b':
                break
            elif choice.lower() == 'n':
                show_info(f"Create new .py files in: {self.programs.apps_dir}/")
                input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")
            elif choice.lower() == 'r':
                continue
            elif choice:
                self.programs.run_program(choice)
                input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

    # ─────────────────────────────────────────────────────────────────────────
    # SYSTEM SCRIPTS UI
    # ─────────────────────────────────────────────────────────────────────────

    def scripts_menu(self):
        """System scripts submenu."""
        while True:
            clear_screen()
            print(NEXUS_LOGO)
            print_header("SYSTEM SCRIPTS")

            scripts = self.scripts.list_scripts()

            if scripts:
                print()
                for i, s in enumerate(scripts, 1):
                    type_color = C.GREEN if s['type'] == '.sh' else C.BLUE
                    print(f"  {C.RED}{i:>2}{C.RESET} │ {type_color}{s['type']}{C.RESET} │ {C.BOLD}{s['name']:<18}{C.RESET} {C.DIM}{s['description']}{C.RESET}")
                print()
            else:
                print(f"\n  {C.DIM}No scripts found in {self.scripts.scripts_dir}/{C.RESET}")
                print(f"  {C.DIM}Add .sh or .py files to run them from here{C.RESET}\n")

            print_divider()
            print(f"  {C.YELLOW}[N]{C.RESET} New script   {C.YELLOW}[S]{C.RESET} Run with sudo   {C.YELLOW}[B]{C.RESET} Back")
            print_divider()

            choice = prompt("Select script or option")

            if choice.lower() == 'b':
                break
            elif choice.lower() == 'n':
                show_info(f"Create scripts in: {self.scripts.scripts_dir}/")
                input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")
            elif choice.lower() == 's':
                script_id = prompt("Script number/name to run with sudo")
                if script_id:
                    self.scripts.run_script(script_id, sudo=True)
                    input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")
            elif choice:
                self.scripts.run_script(choice)
                input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

    # ─────────────────────────────────────────────────────────────────────────
    # CONFIGURATION MENU
    # ─────────────────────────────────────────────────────────────────────────

    def config_menu(self):
        """Global configuration menu."""
        while True:
            clear_screen()
            print(NEXUS_LOGO)
            print_header("CONFIGURATION")

            gc = self.manager.global_config

            print(f"""
  {C.CYAN}Layout Defaults{C.RESET}
  {C.BRIGHT_BLACK}─────────────────────────────────{C.RESET}
  {C.YELLOW}1{C.RESET} │ Right panel width    : {C.GREEN}{gc['default_h_split']}%{C.RESET}
  {C.YELLOW}2{C.RESET} │ Bottom-left height   : {C.GREEN}{gc['default_v_split']}%{C.RESET}

  {C.CYAN}Project Management{C.RESET}
  {C.BRIGHT_BLACK}─────────────────────────────────{C.RESET}
  {C.YELLOW}D{C.RESET} │ Delete a project

  {C.YELLOW}B{C.RESET} │ Back to main menu
""")

            choice = prompt("Option")

            if choice.lower() == 'b':
                break
            elif choice == '1':
                try:
                    val = int(prompt("New percentage (10-90)", str(gc['default_h_split'])))
                    if 10 <= val <= 90:
                        gc['default_h_split'] = val
                        show_success("Updated")
                except ValueError:
                    show_error("Invalid number")
            elif choice == '2':
                try:
                    val = int(prompt("New percentage (10-90)", str(gc['default_v_split'])))
                    if 10 <= val <= 90:
                        gc['default_v_split'] = val
                        show_success("Updated")
                except ValueError:
                    show_error("Invalid number")
            elif choice.lower() == 'd':
                self.delete_project_ui()
                input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

    # ─────────────────────────────────────────────────────────────────────────
    # MAIN MENU
    # ─────────────────────────────────────────────────────────────────────────

    def _main_menu_picker(self):
        """Menú principal interactivo: lista agrupada con búsqueda en vivo (ver ProjectPicker).
        Pinta al instante; el ● de git y las descripciones llegan de fondo y se repintan solas."""
        projects = self.manager.projects
        picker = ProjectPicker(projects, tasks=open_task_counts(projects))
        pool = ThreadPoolExecutor(max_workers=2)
        picker.pending = {'dirty': pool.submit(git_dirty_map, projects),
                          'descriptions': pool.submit(load_descriptions, projects)}
        try:
            return picker.run()
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def main_menu(self):
        """Display main menu and handle navigation."""
        if (self.manager.projects and sys.stdin.isatty() and sys.stdout.isatty()
                and os.environ.get('TERM', 'dumb') != 'dumb'):
            return self._main_menu_picker()
        clear_screen()
        print(NEXUS_LOGO)

        # System status bar
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        tmux_status = f"{C.GREEN}ACTIVE{C.RESET}" if os.environ.get('TMUX') else f"{C.RED}INACTIVE{C.RESET}"
        print(f"  {C.BRIGHT_BLACK}┌─────────────────────────────────────────────────────────┐{C.RESET}")
        print(f"  {C.BRIGHT_BLACK}│{C.RESET}  {C.DIM}TMUX:{C.RESET} {tmux_status}  {C.DIM}│{C.RESET}  {C.DIM}Projects:{C.RESET} {C.CYAN}{len(self.manager.projects)}{C.RESET}  {C.DIM}│{C.RESET}  {C.DIM}{now}{C.RESET}  {C.BRIGHT_BLACK}│{C.RESET}")
        print(f"  {C.BRIGHT_BLACK}└─────────────────────────────────────────────────────────┘{C.RESET}")

        # Quick access projects
        print_header("PROJECTS")
        has_projects = self._display_projects_list(show_git=True)

        # Menu options
        print_divider('═')
        print(MENU_OPTIONS)
        print_divider('═')

        if has_projects:
            print(f"  {C.DIM}Enter project number/alias to launch{C.RESET}")
        print()
        return animated_menu_prompt("Select")

    def show_help(self):
        """Display help information."""
        clear_screen()
        print(NEXUS_LOGO)
        print_header("HELP & INFO")

        print(f"""
  {C.CYAN}NEXUS Terminal Environment Manager{C.RESET}
  {C.BRIGHT_BLACK}──────────────────────────────────────────{C.RESET}

  {C.YELLOW}PROJECT LAUNCHER{C.RESET}
    Launch tmux layouts with pre-configured panels,
    virtual environments, and commands.

    Projects are grouped by where they live: {C.CYAN}TRABAJO{C.RESET}
    (~/dev-chirho), {C.CYAN}PERSONAL{C.RESET} (~/PycharmProjects) and
    {C.CYAN}OTROS{C.RESET}. Set "category" in projects.json to override.

    {C.YELLOW}Type{C.RESET} to filter live by alias, nickname, folder, path
    or description (accents and case ignored; several words
    must all match). {C.YELLOW}↑/↓{C.RESET} move, {C.YELLOW}Enter{C.RESET} opens, {C.YELLOW}Esc{C.RESET}
    clears the filter (or quits when it is empty),
    {C.YELLOW}Backspace{C.RESET} edits. A project number or alias plus
    Enter still works, and so do n/e/c/p/s/h/q.

    A {C.YELLOW}●{C.RESET} next to a project means its git repo has
    uncommitted or untracked changes — work left midway.

    The {C.CYAN}number{C.RESET} after it counts that project's open reco
    tasks ({C.DIM}codex-reminder-chirho list --project <alias>{C.RESET}).

    To pick up an agent conversation, launch the project
    and run {C.DIM}claude --resume{C.RESET} or {C.DIM}codex resume{C.RESET} inside it:
    both list that directory's past sessions.

  {C.YELLOW}EXTERNAL PROGRAMS{C.RESET}  {C.DIM}(apps/ directory){C.RESET}
    Run custom Python programs. Each program should
    have a main() function as entry point.

  {C.YELLOW}SYSTEM SCRIPTS{C.RESET}  {C.DIM}(scripts/ directory){C.RESET}
    Execute shell scripts for system configuration.
    Supports .sh and .py files.

  {C.YELLOW}KEYBOARD SHORTCUTS{C.RESET}
    Most menus accept both numbers and letters.
    Press 'B' to go back, 'Q' to quit.

  {C.BRIGHT_BLACK}──────────────────────────────────────────{C.RESET}
  {C.DIM}"Privacy is not about hiding something.
   It's about the right to be left alone."{C.RESET}
""")
        input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

    # ─────────────────────────────────────────────────────────────────────────
    # MAIN RUN LOOP
    # ─────────────────────────────────────────────────────────────────────────

    def run(self):
        """Main application loop."""
        try:
            if self.show_boot:
                self.boot_sequence()

            while True:
                choice = self.main_menu()

                if not choice:
                    continue

                choice_lower = choice.lower()

                if choice_lower == 'q':
                    clear_screen()
                    print(f"\n  {C.CYAN}Goodbye, cypherpunk.{C.RESET}")
                    print(f"  {C.DIM}\"The Net is the great equalizer.\"{C.RESET}\n")
                    break

                elif choice_lower == 'n':
                    self.create_project_ui()
                    input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

                elif choice_lower == 'e':
                    self.edit_project_ui()
                    input(f"\n  {C.DIM}Press ENTER to continue...{C.RESET}")

                elif choice_lower == 'c':
                    self.config_menu()

                elif choice_lower == 'p':
                    self.programs_menu()

                elif choice_lower == 's':
                    self.scripts_menu()

                elif choice_lower == 'h':
                    self.show_help()

                elif self.manager.projects:
                    # Try to launch a project
                    project = self.manager.get_project(choice)
                    if project:
                        if self.tmux.launch_layout(project, choose_agent(project)):
                            break  # Exit after launching
                    else:
                        show_error(f"Project '{choice}' not found")
                        time.sleep(1)
                else:
                    show_warning("Invalid option")
                    time.sleep(0.5)

        except KeyboardInterrupt:
            print(f"\n\n  {C.YELLOW}Interrupted by user{C.RESET}\n")
            sys.exit(0)


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    """Entry point for NEXUS."""
    # Initialize private directory structure
    init_private_directory()

    app = NexusApp()

    # --remote: lo abrió swd-bridge desde el teléfono → el agente arranca pidiendo permisos (ver swd_registry).
    remote = '--remote' in sys.argv
    if remote:
        sys.argv.remove('--remote')
    # --profile NAME (cualquier posición): agente a abrir en el panel principal. --profile none = ninguno.
    profile_name = None
    if '--profile' in sys.argv:
        i = sys.argv.index('--profile')
        profile_name = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
        del sys.argv[i:i + 2]
        if profile_name and profile_name != 'none' and profile_name not in swd_registry.profiles():
            show_error(f"Perfil '{profile_name}' no existe. Disponibles: {', '.join(swd_registry.profiles())}")
            return 1

    # Check for command line arguments for quick launch
    if len(sys.argv) > 1:
        arg = sys.argv[1]

        if arg in ('--help', '-h'):
            print(f"""
{C.CYAN}NEXUS{C.RESET} - Terminal Development Environment Manager

{C.YELLOW}Usage:{C.RESET}
  nexus                    Launch interactive mode
  nexus <project>          Quick launch project by alias/number
                           (interactive mode: type to filter, ↑/↓ + Enter to open)
  nexus --no-boot          Skip boot animation
  nexus --list             List all projects
  nexus <project> --profile NAME   Open the project with an agent (swd_registry.py profiles)
  nexus --help             Show this help

{C.YELLOW}Examples:{C.RESET}
  nexus myproject          Launch 'myproject'
  nexus 1                  Launch first project
""")
            return 0

        elif arg == '--list':
            app.show_boot = False
            manager = ProjectManager(DATA_FILE)
            if manager.projects:
                print(f"\n{C.CYAN}Available Projects:{C.RESET}\n")
                for i, p in enumerate(manager.projects, 1):
                    print(f"  {i}. {p.alias}")
            else:
                print(f"\n{C.DIM}No projects configured{C.RESET}")
            return 0

        elif arg == '--no-boot':
            app.show_boot = False

        else:
            # Quick launch mode
            app.show_boot = False
            project = app.manager.get_project(arg)
            if project:
                print(f"\n  {C.CYAN}Quick launching:{C.RESET} {project.alias}")
                spec = swd_registry.profiles().get(profile_name) if profile_name else None
                app.tmux.launch_layout(project, spec, remote=remote)
                return 0
            else:
                show_error(f"Project '{arg}' not found")
                return 1

    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
