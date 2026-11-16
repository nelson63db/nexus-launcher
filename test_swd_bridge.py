"""Pruebas del puente (lado laptop): python3 -m unittest test_swd_bridge -v"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import swd_bridge as b  # noqa: E402


class VocabularyTests(unittest.TestCase):
    def test_same_contract_as_the_server(self):
        self.assertEqual(b.clean('capture', {'pane': '%3'}), {'pane': '%3', 'lines': 120})
        self.assertEqual(b.clean('git-diff', {'window': '@2'})['mode'], 'stat')
        self.assertEqual(b.clean('capture', {'pane': '%3', 'lines': 10 ** 6})['lines'], 400)
        bad = [('shell', {'cmd': 'ls'}), ('capture', {'pane': '%3; ls'}), ('git-diff', {'window': '@1', 'mode': '--output=x'}),
               ('git-status', {'window': '@1', 'cwd': '/'}), ('server-log', {'window': 'swd'})]
        for verb, args in bad:
            with self.assertRaises(b.VerbError, msg=(verb, args)):
                b.clean(verb, args)

    def test_server_side_vocabulary_matches(self):
        """Si SWDprod está al lado, sus verbos y límites deben ser los mismos que los de acá."""
        path = Path.home() / 'PycharmProjects' / 'SWDprod' / 'remote' / 'verbs.py'
        if not path.exists():
            self.skipTest('SWDprod no está en esta máquina')
        ns = {}
        exec(compile(path.read_text(), str(path), 'exec'), ns)  # noqa: S102 — archivo propio, solo constantes
        self.assertEqual(ns['VERBS'], b.VERBS)
        self.assertEqual((ns['MAX_LINES'], ns['DEFAULT_LINES'], ns['DIFF_MODES']), (b.MAX_LINES, b.DEFAULT_LINES, b.DIFF_MODES))


class RedactTests(unittest.TestCase):
    def test_secrets_are_hidden(self):
        samples = {
            'export OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwxyz123': 'sk-proj-abcdef',
            'token: ghp_' + 'a' * 36: 'ghp_aaaa',
            'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig': 'eyJhbGci',
            'RECO_TOKEN="supersecretvalue123"': 'supersecretvalue123',
            'postgres://user:hunter2pass@db:5432/x': 'hunter2pass',
            'AKIAABCDEFGHIJKLMNOP': 'AKIAABCDEFGHIJKLMNOP',
            '-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----': 'abc',
        }
        for text, leaked in samples.items():
            self.assertNotIn(leaked, b.redact(text), text)

    def test_normal_output_is_untouched(self):
        text = 'Starting development server at http://localhost:8006/\n M swd/settings.py\n'
        self.assertEqual(b.redact(text), text)


class HookTests(unittest.TestCase):
    def run_hook(self, *args, stdin='', pane='%77', home=None):
        env = {**os.environ, 'TMUX_PANE': pane, 'SWD_BRIDGE_DIR': home}
        return subprocess.run([sys.executable, str(HERE / 'swd_bridge_hook.py'), *args], input=stdin,
                              capture_output=True, text=True, env=env, timeout=10)

    def test_states_and_silence(self):
        with tempfile.TemporaryDirectory() as home:
            state = Path(home) / 'state' / '77.json'
            r = self.run_hook('claude', 'UserPromptSubmit', stdin='{"prompt": "hola"}', home=home)
            self.assertEqual((r.returncode, r.stdout), (0, ''))           # nunca imprime nada
            self.assertEqual(json.loads(state.read_text())['state'], 'working')
            self.run_hook('claude', 'Notification', stdin='{"notification_type": "permission_prompt"}', home=home)
            self.assertEqual(json.loads(state.read_text())['state'], 'needs_input')
            self.run_hook('claude', 'Notification', stdin='{"notification_type": "idle_prompt"}', home=home)
            self.assertEqual(json.loads(state.read_text())['state'], 'done')
            self.run_hook('codex', 'PermissionRequest', home=home)
            self.assertEqual(json.loads(state.read_text())['agent'], 'codex')
            self.run_hook('claude', 'SessionEnd', home=home)
            self.assertFalse(state.exists())
            r = self.run_hook('claude', 'Stop', stdin='no es json', home=home)
            self.assertEqual(r.returncode, 0)

    def test_outside_tmux_does_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_hook('claude', 'Stop', pane='', home=home)
            self.assertFalse((Path(home) / 'state').exists())


if __name__ == '__main__':
    unittest.main()


class WriteVocabularyTests(unittest.TestCase):
    def test_write_verbs_match_the_server(self):
        path = Path.home() / 'PycharmProjects' / 'SWDprod' / 'remote' / 'verbs.py'
        if not path.exists():
            self.skipTest('SWDprod no está en esta máquina')
        ns = {}
        exec(compile(path.read_text(), str(path), 'exec'), ns)  # noqa: S102
        self.assertEqual((ns['WRITE_VERBS'], ns['KEYS'], ns['MAX_TEXT'], ns['NAME_RE'].pattern),
                         (b.WRITE_VERBS, b.KEYS, b.MAX_TEXT, b.NAME_RE.pattern))

    def test_text_is_cleaned(self):
        self.assertEqual(b.clean_text('  hola\r\nmundo\x1b[31m\x07  '), 'hola\nmundo[31m')   # sin ESC ni BEL
        for bad in ('', '   ', '\x1b\x1b', 'x' * (b.MAX_TEXT + 1), None):
            with self.assertRaises(b.VerbError):
                b.clean_text(bad)

    def test_keys_and_names(self):
        self.assertEqual(b.clean('key', {'pane': '%1', 'key': 'ctrl-c'})['key'], 'ctrl-c')
        self.assertEqual(set(b.KEYS), set(b.TMUX_KEYS))
        for args in ({'pane': '%1', 'key': 'C-d'}, {'pane': '%1', 'key': 'enter; ls'}):
            with self.assertRaises(b.VerbError):
                b.clean('key', args)
        for name in ('../x', 'a b', '-rf', '', 'x' * 50):
            with self.assertRaises(b.VerbError):
                b.clean('start', {'project': name, 'profile': 'sonnet-bajo'})


@unittest.skipUnless(subprocess.run(['which', 'tmux', 'cc'], capture_output=True).returncode == 0, 'sin tmux o cc')
class LiveTmuxTests(unittest.TestCase):
    """Contra un servidor de tmux PROPIO (`tmux -L`), jamás la sesión real. El «agente» es una copia de `cat` llamada
    `claude` (tmux ve el nombre del proceso), y el servidor un http.server en un puerto alto."""
    SOCK = f'swdbridge-test-{os.getpid()}'
    PORT = 18197

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        # Un «agente» de mentira: un eco mínimo compilado y llamado `claude` (tmux ve el nombre del ejecutable). Copiar
        # /bin/cat no sirve: macOS mata la copia de un binario del sistema (pierde la firma).
        fake_agent = t / 'claude'
        (t / 'agent.c').write_text('#include <unistd.h>\nint main(void){char b[4096];ssize_t n;'
                                   'while((n=read(0,b,sizeof b))>0)write(1,b,n);return 0;}\n')
        if subprocess.run(['cc', '-o', str(fake_agent), str(t / 'agent.c')], capture_output=True).returncode != 0:
            raise unittest.SkipTest('sin compilador de C para el agente de prueba')
        projects = [{'alias': 'fakeproj', 'path': str(t), 'venv_path': '', 'panes_config': [
            {'name': 'Main', 'use_cd': False, 'use_venv': False, 'custom_cmd': None},
            {'name': 'Server', 'use_cd': False, 'use_venv': False, 'custom_cmd': 'python3 -m http.server $PORT --bind 127.0.0.1'},
            {'name': 'Extra', 'use_cd': False, 'use_venv': False, 'custom_cmd': None}]},
            {'alias': 'otro', 'path': str(t), 'venv_path': '', 'panes_config': []}]
        (t / 'projects.json').write_text(json.dumps(projects))
        (t / 'registry.json').write_text(json.dumps({'ports': {'fakeproj': cls.PORT}, 'profiles': {}}))
        launcher = t / 'launcher.py'
        launcher.write_text('import sys, pathlib; pathlib.Path(sys.argv[0]).with_name("launched.txt").write_text(" ".join(sys.argv[1:]))\n')
        cls.env = {**os.environ, 'SWD_BRIDGE_TMUX_SOCKET': cls.SOCK, 'SWD_BRIDGE_PROJECTS': str(t / 'projects.json'),
                   'SWD_REGISTRY': str(t / 'registry.json'), 'SWD_BRIDGE_LAUNCHER': str(launcher), 'SWD_BRIDGE_DIR': str(t)}
        tm = ['tmux', '-L', cls.SOCK]
        wid = subprocess.run([*tm, 'new-session', '-d', '-P', '-F', '#{window_id}', '-s', 't', '-n', 'fakeproj',
                              '-x', '160', '-y', '40', '-c', str(t), f'exec {fake_agent}'],
                             check=True, capture_output=True, text=True).stdout.strip()
        # Sin renombrado automático: tmux le pondría a la ventana el nombre del comando y dejaría de ser «fakeproj».
        subprocess.run([*tm, 'set-window-option', '-t', wid, 'automatic-rename', 'off'], check=True)
        subprocess.run([*tm, 'set-window-option', '-t', wid, 'allow-rename', 'off'], check=True)   # el prompt de zsh la renombra
        subprocess.run([*tm, 'split-window', '-v', '-t', f'{wid}', '-c', str(t)], check=True)
        subprocess.run([*tm, 'split-window', '-h', '-t', f'{wid}', '-c', str(t)], check=True)
        panes = subprocess.run([*tm, 'list-panes', '-t', wid, '-F', '#{pane_id}'], capture_output=True, text=True).stdout.split()
        subprocess.run([*tm, 'send-keys', '-t', panes[2], f'python3 -m http.server {cls.PORT} --bind 127.0.0.1', 'Enter'], check=True)
        time.sleep(1.5)
        # El default-command de ~/.tmux.conf hace `tmux rename-window Hallelujah` en cada panel nuevo; el launcher real
        # renombra al final, igual que acá.
        subprocess.run([*tm, 'rename-window', '-t', wid, 'fakeproj'], check=True)

    @classmethod
    def tearDownClass(cls):
        subprocess.run(['tmux', '-L', cls.SOCK, 'kill-server'], capture_output=True)
        cls.tmp.cleanup()

    def bridge(self, *args):
        return subprocess.run([sys.executable, str(HERE / 'swd_bridge.py'), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def snap(self):
        return json.loads(self.bridge('--snapshot').stdout)

    def pane(self, role):
        w = next(w for w in self.snap()['windows'] if w['name'] == 'fakeproj')
        return w, next(p for p in w['panes'] if p['role'] == role)

    def test_1_snapshot_declares_projects_and_roles(self):
        s = self.snap()
        self.assertEqual(s['projects'], ['fakeproj', 'otro'])
        w, agent = self.pane('agent')
        self.assertEqual((agent['command'], w['port']), ('claude', self.PORT))

    def test_2_send_and_keys_reach_the_agent(self):
        _, agent = self.pane('agent')
        r = self.bridge('--exec', 'send', f'pane={agent["id"]}', 'text=hola desde el teléfono')
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.5)
        out = self.bridge('--exec', 'capture', f'pane={agent["id"]}').stdout
        self.assertIn('hola desde el teléfono', out)
        self.assertEqual(self.bridge('--exec', 'key', f'pane={agent["id"]}', 'key=y').returncode, 0)

    def test_3_writes_never_go_to_a_shell_or_server_pane(self):
        for role in ('shell', 'server'):
            _, p = self.pane(role)
            r = self.bridge('--exec', 'send', f'pane={p["id"]}', 'text=rm -rf ~')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('no se escribe en una terminal', r.stderr)
            r = self.bridge('--exec', 'key', f'pane={p["id"]}', 'key=enter')
            self.assertNotEqual(r.returncode, 0)

    def test_4_server_restart_runs_the_registered_command(self):
        w, server = self.pane('server')
        r = self.bridge('--exec', 'server-restart', f'window={w["id"]}')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'export PORT', subprocess.run(['tmux', '-L', self.SOCK, 'capture-pane', '-p', '-t', server['id'], '-S', '-40'],
                                                     capture_output=True, text=True).stdout)
        self.assertIn('http.server $PORT', r.stdout)
        time.sleep(1)
        self.assertEqual(self.pane('server')[1]['command'].lower()[:6], 'python')     # volvió a correr

    def test_5_start_validates_and_uses_the_launcher_in_remote_mode(self):
        r = self.bridge('--exec', 'start', 'project=noexiste', 'profile=sonnet-bajo')
        self.assertIn('no está en projects.json', r.stderr)
        r = self.bridge('--exec', 'start', 'project=fakeproj', 'profile=sonnet-bajo')
        self.assertIn('ya está abierto', r.stderr)
        r = self.bridge('--exec', 'start', 'project=otro', 'profile=noexiste')
        self.assertIn('no existe', r.stderr)
        r = self.bridge('--exec', 'start', 'project=otro', 'profile=sonnet-bajo')
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(1.5)
        launched = (Path(self.tmp.name) / 'launched.txt').read_text()
        self.assertEqual(launched, 'otro --profile sonnet-bajo --remote')

    def test_6_late_writes_are_refused(self):
        _, agent = self.pane('agent')
        calls = []
        orig_call, orig_audit = b.call, b.audit
        b.call = lambda url, token, path, payload, timeout=20: calls.append(payload) or (200, {})
        b.audit = lambda entry: None
        try:
            b.handle('u', 't', {'id': 9, 'verb': 'send', 'args': {'pane': agent['id'], 'text': 'tarde'}, 'age': 120},
                     {'windows': []})
        finally:
            b.call, b.audit = orig_call, orig_audit
        self.assertFalse(calls[0]['ok'])
        self.assertIn('llegó tarde', calls[0]['error'])


@unittest.skipUnless(subprocess.run(['which', 'tmux'], capture_output=True).returncode == 0, 'sin tmux')
class StartDoesNotTouchOtherWindowsTests(unittest.TestCase):
    """Regresión 2026-11-10: al abrir un proyecto desde el teléfono, el launcher dividió y renombró la ventana donde
    estaba el cursor (la de otro proyecto) en vez de la ventana nueva. Acá corre el launcher REAL contra un tmux propio:
    la ventana «activa» (la del cursor) tiene que quedar exactamente como estaba."""
    SOCK = f'swdbridge-start-{os.getpid()}'

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        (t / 'priv').mkdir()
        (t / 'zdot').mkdir()                                  # zsh sin .zshrc: sin los alias de agentes (claudep/codext)
        pane = lambda name, cmd=None: {'name': name, 'use_cd': True, 'use_venv': False, 'custom_cmd': cmd}   # noqa: E731
        projects = [{'alias': 'otro', 'path': str(t), 'venv_path': str(t / 'venv'), 'panes_config': [
            pane('Main'), pane('Server', 'echo servidor en $PORT'), pane('Extra')]}]
        (t / 'priv' / 'projects.json').write_text(json.dumps(projects))
        (t / 'registry.json').write_text(json.dumps({'ports': {'otro': 18311}, 'profiles': {}}))
        cls.env = {**os.environ, 'SWD_BRIDGE_TMUX_SOCKET': cls.SOCK, 'SWD_BRIDGE_PROJECTS': str(t / 'priv' / 'projects.json'),
                   'NEXUS_PRIVATE_DIR': str(t / 'priv'), 'SWD_REGISTRY': str(t / 'registry.json'),
                   'SWD_BRIDGE_DIR': str(t), 'ZDOTDIR': str(t / 'zdot'), 'SHELL': '/bin/zsh'}
        tm = ['tmux', '-L', cls.SOCK, '-f', '/dev/null']
        cls.active = subprocess.run([*tm, 'new-session', '-d', '-P', '-F', '#{window_id}', '-s', 't', '-n', 'obsidian',
                                     '-x', '160', '-y', '40', '-c', str(t)], check=True, capture_output=True, text=True,
                                    env=cls.env).stdout.strip()

    @classmethod
    def tearDownClass(cls):
        subprocess.run(['tmux', '-L', cls.SOCK, 'kill-server'], capture_output=True)
        cls.tmp.cleanup()

    def tmux(self, *a):
        return subprocess.run(['tmux', '-L', self.SOCK, *a], capture_output=True, text=True).stdout.strip()

    def test_the_active_window_is_left_alone_and_the_new_one_gets_the_layout(self):
        before_panes = self.tmux('list-panes', '-t', self.active, '-F', '#{pane_id}')
        r = subprocess.run([sys.executable, str(HERE / 'swd_bridge.py'), '--exec', 'start', 'project=otro',
                            'profile=luna-bajo'], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # la ventana del «cursor»: mismos paneles, mismo nombre
        self.assertEqual(self.tmux('list-panes', '-t', self.active, '-F', '#{pane_id}'), before_panes)
        self.assertEqual(len(before_panes.split()), 1)
        self.assertEqual(self.tmux('display-message', '-p', '-t', self.active, '#{window_name}'), 'obsidian')
        # la ventana nueva: el layout de 3 paneles y el nombre del proyecto
        wins = self.tmux('list-windows', '-F', '#{window_id} #{window_name} #{window_panes}').splitlines()
        new = [w.split() for w in wins if w.split()[0] != self.active]
        self.assertEqual(len(new), 1, wins)
        self.assertEqual((new[0][1], new[0][2]), ('otro', '3'))
        self.assertIn('3 paneles', r.stdout)                                   # el resultado dice cuántos paneles se armaron

    def test_remote_launch_refuses_to_split_a_window_that_already_has_panes(self):
        self.tmux('split-window', '-d', '-t', self.active)
        try:
            pane = self.tmux('list-panes', '-t', self.active, '-F', '#{pane_id}').split()[0]
            r = subprocess.run([sys.executable, str(HERE / 'nexus-launcher.py'), 'otro', '--profile', 'luna-bajo', '--remote'],
                               env={**self.env, 'TMUX_PANE': pane, 'TMUX': self.tmux('display-message', '-p', '#{socket_path},0,0')},
                               capture_output=True, text=True, timeout=30)
            self.assertIn('no la divido', r.stdout + r.stderr)
            self.assertEqual(len(self.tmux('list-panes', '-t', self.active, '-F', '#{pane_id}').split()), 2)
        finally:
            self.tmux('kill-pane', '-t', self.tmux('list-panes', '-t', self.active, '-F', '#{pane_id}').split()[-1])


class ColorAndSecretsTests(unittest.TestCase):
    def test_color_option_in_the_contract(self):
        self.assertEqual(b.clean('capture', {'pane': '%1', 'color': '1'}), {'pane': '%1', 'lines': 120, 'color': 1})
        self.assertEqual(b.clean('capture', {'pane': '%1'}), {'pane': '%1', 'lines': 120})      # sin color, args intactos
        self.assertEqual(b.clean('capture', {'pane': '%1', 'color': '0'}), {'pane': '%1', 'lines': 120})
        self.assertEqual(b.clean('git-diff', {'window': '@1', 'color': 1})['color'], 1)

    def test_model_verb_contract(self):
        self.assertEqual(b.clean('model', {'pane': '%1', 'model': 'opus', 'effort': 'high'}),
                         {'pane': '%1', 'model': 'opus', 'effort': 'high'})
        self.assertEqual(b.clean('model', {'pane': '%1'}), {'pane': '%1'})
        for args in ({'pane': '%1', 'model': 'opus; ls'}, {'pane': '%1', 'model': '../x'}, {'pane': '%1', 'effort': 'extreme'},
                     {'pane': '%1', 'effort': 'HIGH'}, {'pane': '%1', 'text': 'x'}):
            with self.assertRaises(b.VerbError, msg=args):
                b.clean('model', args)

    def test_server_contract_matches_for_model_and_effort(self):
        path = Path.home() / 'PycharmProjects' / 'SWDprod' / 'remote' / 'verbs.py'
        if not path.exists():
            self.skipTest('SWDprod no está en esta máquina')
        ns = {}
        exec(compile(path.read_text(), str(path), 'exec'), ns)  # noqa: S102
        self.assertEqual(ns['EFFORTS'], b.EFFORTS)
        self.assertEqual(ns['VERBS'], b.VERBS)

    def test_secrets_are_still_hidden_in_colored_text(self):
        self.assertNotIn('sk-proj-abcdefghijklmnopqrstuvwxyz123', b.safe_text('\x1b[31mkey: sk-proj-abcdefghijklmnopqrstuvwxyz123\x1b[0m'))

    def test_a_secret_split_by_color_codes_is_not_leaked(self):
        split = 'token: sk-proj-abcdefghij\x1b[31mklmnopqrstuvwxyz123\x1b[0m'
        out = b.safe_text(split)
        self.assertNotIn('klmnopqrstuvwxyz123', out)
        self.assertNotIn('abcdefghij', out)
        self.assertNotIn('\x1b', out)                                          # se manda sin colores: mejor feo que filtrado

    def test_normal_colored_text_keeps_its_colors(self):
        text = '\x1b[32mok\x1b[0m servidor en http://127.0.0.1:8006/\n'
        self.assertEqual(b.safe_text(text), text)


@unittest.skipUnless(subprocess.run(['which', 'tmux', 'cc', 'git'], capture_output=True).returncode == 0, 'sin tmux/cc/git')
class ColorAndModelLiveTests(unittest.TestCase):
    """Contra un tmux propio. Los «agentes» son ecos compilados llamados `claude` y `codex`."""
    SOCK = f'swdbridge-model-{os.getpid()}'

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        (t / 'agent.c').write_text('#include <unistd.h>\nint main(void){char b[4096];ssize_t n;'
                                   'while((n=read(0,b,sizeof b))>0)write(1,b,n);return 0;}\n')
        for name in ('claude', 'codex'):
            if subprocess.run(['cc', '-o', str(t / name), str(t / 'agent.c')], capture_output=True).returncode != 0:
                raise unittest.SkipTest('sin compilador de C')
        repo = t / 'repo'
        repo.mkdir()
        run = lambda *a: subprocess.run(['git', *a], cwd=repo, check=True, capture_output=True)   # noqa: E731
        run('init', '-q'); run('config', 'user.email', 'a@b.c'); run('config', 'user.name', 'T')
        (repo / 'f.txt').write_text('uno\n'); run('add', '.'); run('commit', '-qm', 'primero')
        (repo / 'f.txt').write_text('uno\ndos\n')
        (t / 'registry.json').write_text(json.dumps({'ports': {}, 'profiles': {}}))
        cls.env = {**os.environ, 'SWD_BRIDGE_TMUX_SOCKET': cls.SOCK, 'SWD_REGISTRY': str(t / 'registry.json'),
                   'SWD_BRIDGE_DIR': str(t), 'SWD_BRIDGE_PROJECTS': str(t / 'none.json')}
        tm = ['tmux', '-L', cls.SOCK, '-f', '/dev/null']
        cls.wid = subprocess.run([*tm, 'new-session', '-d', '-P', '-F', '#{window_id}', '-s', 't', '-n', 'proj', '-x', '160',
                                  '-y', '40', '-c', str(repo), f'exec {t / "claude"}'], check=True, capture_output=True,
                                 text=True, env=cls.env).stdout.strip()
        subprocess.run([*tm, 'set-window-option', '-t', cls.wid, 'automatic-rename', 'off'], check=True)
        cls.codex_wid = subprocess.run([*tm, 'new-window', '-d', '-P', '-F', '#{window_id}', '-n', 'cx', '-c', str(repo),
                                        f'exec {t / "codex"}'], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run([*tm, 'set-window-option', '-t', cls.codex_wid, 'automatic-rename', 'off'], check=True)
        # una línea con color escrita en el panel del «agente» para probar la captura con -e
        cls.pane = subprocess.run([*tm, 'list-panes', '-t', cls.wid, '-F', '#{pane_id}'], capture_output=True, text=True).stdout.split()[0]
        cls.codex_pane = subprocess.run([*tm, 'list-panes', '-t', cls.codex_wid, '-F', '#{pane_id}'], capture_output=True, text=True).stdout.split()[0]
        subprocess.run([*tm, 'send-keys', '-t', cls.pane, '-l', '\x1b[32mverde\x1b[0m normal'], check=True)
        subprocess.run([*tm, 'send-keys', '-t', cls.pane, 'Enter'], check=True)
        time.sleep(0.8)

    @classmethod
    def tearDownClass(cls):
        subprocess.run(['tmux', '-L', cls.SOCK, 'kill-server'], capture_output=True)
        cls.tmp.cleanup()

    def bridge(self, *args):
        return subprocess.run([sys.executable, str(HERE / 'swd_bridge.py'), *args], env=self.env, capture_output=True,
                              text=True, timeout=60)

    def screen(self, pane):
        return subprocess.run(['tmux', '-L', self.SOCK, 'capture-pane', '-p', '-J', '-t', pane, '-S', '-40'],
                              capture_output=True, text=True).stdout

    def test_1_capture_with_color_carries_the_escape_sequences_and_without_it_does_not(self):
        colored = self.bridge('--exec', 'capture', f'pane={self.pane}', 'color=1').stdout
        plain = self.bridge('--exec', 'capture', f'pane={self.pane}').stdout
        self.assertIn('\x1b[', colored)
        self.assertNotIn('\x1b', plain)
        self.assertIn('normal', plain)

    def test_2_git_color_option(self):
        w = next(w for w in json.loads(self.bridge('--snapshot').stdout)['windows'] if w['id'] == self.wid)
        colored = self.bridge('--exec', 'git-diff', f'window={w["id"]}', 'mode=full', 'color=1').stdout
        plain = self.bridge('--exec', 'git-diff', f'window={w["id"]}', 'mode=full').stdout
        self.assertIn('\x1b[3', colored)                                  # + en verde, @@ en cian…
        self.assertNotIn('\x1b', plain)
        self.assertIn('+dos', plain)
        status = self.bridge('--exec', 'git-status', f'window={w["id"]}', 'color=1').stdout
        self.assertIn('\x1b[', status)
        self.assertIn('primero', status)

    def test_3_snapshot_publishes_the_models_and_claude_presets(self):
        s = json.loads(self.bridge('--snapshot').stdout)
        self.assertIn('opus', s['claude']['models'])
        self.assertIn('high', s['claude']['efforts'])
        self.assertIn('opus-alto', s['claude_presets'])
        self.assertEqual((s['claude_presets']['opus-alto']['model'], s['claude_presets']['opus-alto']['effort']), ('opus', 'high'))
        self.assertNotIn('terra-medio', s['claude_presets'])              # solo los de Claude

    def test_4_claude_model_and_effort_are_typed_as_slash_commands(self):
        r = self.bridge('--exec', 'model', f'pane={self.pane}', 'model=opus', 'effort=high')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('modelo opus', r.stdout)
        screen = self.screen(self.pane)
        self.assertIn('/model opus', screen)
        self.assertIn('/effort high', screen)

    def test_5_unknown_model_or_nothing_is_refused_and_nothing_is_typed(self):
        before = self.screen(self.pane)
        for args, msg in ((['model=noexiste'], 'no está entre los modelos'), ([], 'falta el modelo'),
                          (['effort=xhigh;ls'], 'effort inválido')):
            r = self.bridge('--exec', 'model', f'pane={self.pane}', *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(msg, r.stderr)
        self.assertEqual(self.screen(self.pane), before)

    def test_6_codex_only_opens_its_own_selector(self):
        r = self.bridge('--exec', 'model', f'pane={self.codex_pane}', 'model=opus')
        self.assertIn('propio menú', r.stderr)
        r = self.bridge('--exec', 'model', f'pane={self.codex_pane}')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('/model', self.screen(self.codex_pane))

    def test_7_it_does_not_type_while_the_agent_waits_for_a_permission(self):
        (Path(self.tmp.name) / 'state').mkdir(exist_ok=True)
        (Path(self.tmp.name) / 'state' / f'{self.pane.lstrip("%")}.json').write_text(
            json.dumps({'state': 'needs_input', 'agent': 'claude', 'ts': time.time()}))
        before = self.screen(self.pane)
        r = self.bridge('--exec', 'model', f'pane={self.pane}', 'model=sonnet')
        self.assertIn('esperando tu respuesta', r.stderr)
        self.assertEqual(self.screen(self.pane), before)

    def test_8_never_to_a_shell_pane(self):
        tm = ['tmux', '-L', self.SOCK]
        shell = subprocess.run([*tm, 'split-window', '-d', '-P', '-F', '#{pane_id}', '-t', self.wid], capture_output=True,
                               text=True).stdout.strip()
        time.sleep(0.5)
        r = self.bridge('--exec', 'model', f'pane={shell}', 'model=opus')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no se escribe en una terminal', r.stderr)
