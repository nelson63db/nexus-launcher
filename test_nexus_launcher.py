"""Pruebas de la lógica pura del launcher (clasificación, búsqueda, descripciones, teclas, selector):
python3 -m unittest test_nexus_launcher -v"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = tempfile.TemporaryDirectory()
os.environ['NEXUS_PRIVATE_DIR'] = PRIVATE.name            # nunca tocar el projects.json real

spec = importlib.util.spec_from_file_location('nexus_launcher', HERE / 'nexus-launcher.py')
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)

ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')


def plain(line):
    return ANSI.sub('', line)


def proj(alias, path, **kw):
    return nl.Project(alias, path, '', **kw)


class HomeMixin:
    """HOME falso: las rutas con ~ no dependen de quién ejecute las pruebas."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self._old_home = os.environ.get('HOME')
        os.environ['HOME'] = self.home
        nl._DESCRIPTION_CACHE.clear()

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop('HOME', None)
        else:
            os.environ['HOME'] = self._old_home
        self.tmp.cleanup()


class ClassifyTests(HomeMixin, unittest.TestCase):
    def test_work_personal_and_other_come_from_the_path(self):
        self.assertEqual(nl.classify_project('~/dev-chirho/intranet-chirho'), 'trabajo')
        self.assertEqual(nl.classify_project(f'{self.home}/dev-chirho/rebar-core-chirho/'), 'trabajo')
        self.assertEqual(nl.classify_project('~/PycharmProjects/SWDprod'), 'personal')
        self.assertEqual(nl.classify_project('~/napps'), 'otros')
        self.assertEqual(nl.classify_project('~'), 'otros')
        self.assertEqual(nl.classify_project('/opt/algo'), 'otros')

    def test_similar_prefix_is_not_a_match(self):
        self.assertEqual(nl.classify_project('~/dev-chirho-viejo/x'), 'otros')
        self.assertEqual(nl.classify_project('~/PycharmProjects2/x'), 'otros')

    def test_category_field_overrides_the_path(self):
        self.assertEqual(nl.classify_project('~/napps', 'personal'), 'personal')
        self.assertEqual(nl.classify_project('~/dev-chirho/x', 'Otros'), 'otros')
        self.assertEqual(nl.classify_project('~/PycharmProjects/x', 'work'), 'trabajo')

    def test_invalid_category_falls_back_to_the_path(self):
        self.assertEqual(nl.classify_project('~/dev-chirho/x', 'banana'), 'trabajo')
        self.assertEqual(nl.classify_project('~/dev-chirho/x', ''), 'trabajo')

    def test_groups_order_alphabetical_and_original_index(self):
        projs = [proj('zeta', '~/PycharmProjects/z'), proj('beta', '~/dev-chirho/b'),
                 proj('Alfa', '~/dev-chirho/a'), proj('home', '~'), proj('cero', '~/PycharmProjects/c', category='trabajo')]
        groups = nl.group_projects(projs)
        self.assertEqual([g[0] for g in groups], ['trabajo', 'personal', 'otros'])
        self.assertEqual([p.alias for _, p in groups[0][2]], ['Alfa', 'beta', 'cero'])    # sin distinguir mayúsculas
        self.assertEqual([i for i, _ in groups[0][2]], [2, 1, 4])                        # índice del JSON
        self.assertEqual([p.alias for _, p in groups[1][2]], ['zeta'])
        self.assertEqual([p.alias for _, p in groups[2][2]], ['home'])

    def test_empty_groups_are_omitted(self):
        groups = nl.group_projects([proj('a', '~/dev-chirho/a')])
        self.assertEqual([g[0] for g in groups], ['trabajo'])
        self.assertEqual(nl.group_projects([]), [])

    def test_shorten_home(self):
        self.assertEqual(nl.shorten_home(f'{self.home}/napps'), '~/napps')
        self.assertEqual(nl.shorten_home('~/napps/'), '~/napps')
        self.assertEqual(nl.shorten_home(self.home), '~')
        self.assertEqual(nl.shorten_home('/opt/x'), '/opt/x')


class ProjectModelTests(unittest.TestCase):
    OLD = {'alias': 'a', 'path': '~/x', 'venv_path': '', 'activation_cmd': 'echo .',
           'layout_splits': [], 'panes_config': [], 'aliases': ['aa']}

    def test_json_without_new_fields_still_loads(self):
        p = nl.Project.from_dict(dict(self.OLD))
        self.assertEqual((p.description, p.category), ('', None))

    def test_new_fields_roundtrip(self):
        p = nl.Project.from_dict(dict(self.OLD, description='Hace cosas', category='personal'))
        again = nl.Project.from_dict(p.to_dict())
        self.assertEqual((again.description, again.category), ('Hace cosas', 'personal'))

    def test_empty_optionals_are_not_written(self):
        data = nl.Project.from_dict(dict(self.OLD)).to_dict()
        self.assertNotIn('description', data)
        self.assertNotIn('category', data)

    def test_positional_signature_is_unchanged(self):
        p = nl.Project('a', '/x', '', None, None, None, ['n'])
        self.assertEqual(p.aliases, ['n'])


class FoldTests(unittest.TestCase):
    def test_fold_ignores_case_and_accents_keeping_length(self):
        for text in ['Descripción', 'ÑANDÚ', 'İstanbul', 'straße', 'áb']:
            self.assertEqual(len(nl.fold(text)), len(text), text)
        self.assertEqual(nl.fold('Gestión Académica'), 'gestion academica')


class SearchTests(HomeMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.projs = [
            proj('safety', '~/dev-chirho/safetyrecordchirho/', aliases=['sr', 'safetyrecord']),     # 0
            proj('intranet', '~/dev-chirho/intranet-chirho', aliases=['fetranet', 'int']),         # 1
            proj('swd', '~/PycharmProjects/SWDprod', aliases=['smart web dev']),                    # 2
            proj('home', '~'),                                                                      # 3
            proj('safety-vr', '~/dev-chirho/safety-training-vr-chirho', aliases=['vr']),            # 4
            proj('cyberdeck-cold', '~/PycharmProjects/cyberdeck-cold', aliases=['cold']),           # 5
        ]
        self.descs = {'safety': 'Administración de clientes PRAIND', 'swd': 'Portafolio y micro-apps',
                      'cyberdeck-cold': 'Billetera fría Bitcoin'}

    def names(self, query):
        idx, _ = nl.filter_projects(self.projs, query, self.descs)
        return [self.projs[i].alias for i in idx]

    def test_empty_query_returns_nothing(self):
        self.assertEqual(nl.filter_projects(self.projs, '', self.descs), ([], False))
        self.assertEqual(nl.filter_projects(self.projs, '   ', self.descs), ([], False))

    def test_matches_alias_and_nickname(self):
        self.assertEqual(self.names('fetra'), ['intranet'])
        self.assertEqual(self.names('smart'), ['swd'])
        self.assertEqual(self.names('sr')[0], 'safety')

    def test_matches_folder_and_path(self):
        self.assertEqual(self.names('SWDprod'), ['swd'])
        self.assertEqual(self.names('recordchirho'), ['safety'])
        self.assertEqual(set(self.names('pycharm')), {'swd', 'cyberdeck-cold'})

    def test_matches_description_without_accents_or_case(self):
        self.assertEqual(self.names('administracion'), ['safety'])
        self.assertEqual(self.names('BITCOIN'), ['cyberdeck-cold'])
        self.assertEqual(self.names('fria'), ['cyberdeck-cold'])

    def test_all_words_must_match_in_any_order(self):
        self.assertEqual(self.names('bitcoin cold'), ['cyberdeck-cold'])
        self.assertEqual(self.names('cold bitcoin'), ['cyberdeck-cold'])
        self.assertEqual(self.names('bitcoin intranet'), [])

    def test_exact_alias_ranks_first(self):
        self.assertEqual(self.names('int')[0], 'intranet')
        self.assertEqual(self.names('safety')[0], 'safety')           # exacto antes que safety-vr
        self.assertEqual(self.names('safety'), ['safety', 'safety-vr'])

    def test_alias_beats_description_and_path(self):
        projs = [proj('algo', '~/PycharmProjects/otro'), proj('otro', '~/PycharmProjects/algo')]
        idx, _ = nl.filter_projects(projs, 'otro', {})
        self.assertEqual([projs[i].alias for i in idx], ['otro', 'algo'])

    def test_a_bare_number_selects_that_project_first(self):
        self.assertEqual(self.names('5')[0], 'safety-vr')             # el número del JSON es i + 1
        self.assertEqual(self.names('5'), ['safety-vr'])
        self.assertEqual(self.names('99'), [])

    def test_fuzzy_only_when_nothing_matches_as_substring(self):
        idx, fuzzy = nl.filter_projects(self.projs, 'sfty', self.descs)
        self.assertTrue(fuzzy)
        self.assertEqual([self.projs[i].alias for i in idx], ['safety', 'safety-vr'])
        _, fuzzy = nl.filter_projects(self.projs, 'saf', self.descs)
        self.assertFalse(fuzzy)

    def test_fuzzy_does_not_search_paths_or_descriptions(self):
        # «bcn»: subsecuencia de «Bitcoin» (descripción) y de rutas; no debe devolver nada.
        self.assertEqual(self.names('bcn'), [])

    def test_no_match(self):
        self.assertEqual(self.names('zzzz'), [])

    def test_highlight_ranges(self):
        self.assertEqual(nl.highlight_ranges('safety-vr', ['saf']), [(0, 3)])
        self.assertEqual(nl.highlight_ranges('Administración', ['administracion']), [(0, 14)])
        self.assertEqual(nl.highlight_ranges('abc abc', ['abc']), [(0, 3)])
        self.assertEqual(nl.highlight_ranges('abcdef', ['bc', 'cd']), [(1, 4)])      # se fusionan
        self.assertEqual(nl.highlight_ranges('safety', ['zz']), [])
        self.assertEqual(nl.highlight_ranges('safety', ['sfy'], subsequence=True), [(0, 1), (2, 3), (5, 6)])


class DescriptionTests(HomeMixin, unittest.TestCase):
    def write(self, name, text, sub='p'):
        d = Path(self.home) / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text, encoding='utf-8')
        return str(d)

    def test_skips_verse_badges_and_headings_to_reach_prose(self):
        text = ('# For God so loved the world, that He gave His only begotten Son\n'
                '# Mi App\n\n[![CI](https://x/badge.svg)](https://x)\n<p align="center"></p>\n\n'
                'Plataforma para **gestionar** pedidos de [clientes](http://x). Segunda frase.\n')
        self.assertEqual(nl.first_useful_line(text), 'Plataforma para gestionar pedidos de clientes.')

    def test_skips_code_comments_frontmatter_lists_and_imports(self):
        text = ('---\ntitle: x\n---\n<!-- comentario\nmultilínea -->\n@AGENTS.md\n```bash\nnpm install todo esto no\n```\n'
                '- un punto de lista que no describe nada\n| a | b |\n> Gestor de tareas para equipos pequeños\n')
        self.assertEqual(nl.first_useful_line(text), 'Gestor de tareas para equipos pequeños')

    def test_falls_back_to_a_meaningful_heading(self):
        self.assertEqual(nl.first_useful_line('# Sistema de reservas\n\n- uno\n'), 'Sistema de reservas')
        self.assertEqual(nl.first_useful_line('# app\n'), '')                      # un solo término: no dice nada

    def test_nothing_useful_returns_empty(self):
        self.assertEqual(nl.first_useful_line(''), '')
        self.assertEqual(nl.first_useful_line('@AGENTS.md\n\n---\n'), '')
        self.assertEqual(nl.first_useful_line('# Jesus Christ is Lord\n'), '')

    def test_long_lines_are_clipped(self):
        out = nl.first_useful_line('palabra ' * 40)
        self.assertLessEqual(len(out), nl.DESCRIPTION_MAX)
        self.assertTrue(out.endswith('…'))

    def test_derived_from_readme_then_claude_md(self):
        path = self.write('README.md', '# x\n\nSistema de gestión académica para colegios.\n')
        self.assertEqual(nl.derived_description(path), 'Sistema de gestión académica para colegios.')
        path2 = self.write('CLAUDE.md', '@AGENTS.md\n', sub='q')
        self.write('AGENTS.md', 'Proyecto de ejemplo que hace cosas útiles.\n', sub='q')
        self.assertEqual(nl.derived_description(path2), 'Proyecto de ejemplo que hace cosas útiles.')

    def test_missing_dir_or_files_gives_empty_and_never_raises(self):
        self.assertEqual(nl.derived_description(f'{self.home}/no-existe'), '')
        self.assertEqual(nl.derived_description(self.home), '')

    def test_binary_garbage_does_not_raise(self):
        d = Path(self.home) / 'bin'
        d.mkdir()
        (d / 'README.md').write_bytes(b'\xff\xfe\x00\x01 \x80\x81 ' * 50)
        nl.derived_description(str(d))

    def test_only_the_start_of_the_file_is_read(self):
        path = self.write('README.md', ('\n' * nl.DESCRIPTION_READ_BYTES) + 'Descripción enterrada muy abajo del todo.\n')
        self.assertEqual(nl.derived_description(path), '')

    def test_cache_is_used(self):
        path = self.write('README.md', 'Primera versión del proyecto de prueba.\n')
        self.assertEqual(nl.derived_description(path), 'Primera versión del proyecto de prueba.')
        (Path(path) / 'README.md').write_text('Otra cosa distinta que dice el archivo.\n')
        self.assertEqual(nl.derived_description(path), 'Primera versión del proyecto de prueba.')

    def test_explicit_description_wins_and_skips_the_disk(self):
        path = self.write('README.md', 'Texto del README que no debería usarse.\n')
        self.assertEqual(nl.project_description(proj('a', path, description='  Mía  ')), 'Mía')
        self.assertNotIn(os.path.normpath(path), nl._DESCRIPTION_CACHE)
        self.assertEqual(nl.project_description(proj('b', path)), 'Texto del README que no debería usarse.')

    def test_load_descriptions_by_alias(self):
        path = self.write('README.md', 'Texto del README de este proyecto.\n')
        got = nl.load_descriptions([proj('a', path), proj('b', path, description='x'), proj('c', '/no/existe')])
        self.assertEqual(got, {'a': 'Texto del README de este proyecto.', 'b': 'x', 'c': ''})
        self.assertEqual(nl.load_descriptions([]), {})


class KeyTests(unittest.TestCase):
    def test_arrows_in_both_flavours(self):
        self.assertEqual(nl.parse_keys('\x1b[A\x1b[B\x1bOA\x1bOB\x1b[C\x1b[D'), ['UP', 'DOWN', 'UP', 'DOWN', 'RIGHT', 'LEFT'])

    def test_special_keys(self):
        self.assertEqual(nl.parse_keys('\r\n\x7f\x08'), ['ENTER', 'ENTER', 'BACKSPACE', 'BACKSPACE'])
        self.assertEqual(nl.parse_keys('\x1b[H\x1b[F\x1b[5~\x1b[6~\x1b[3~'), ['HOME', 'END', 'PGUP', 'PGDN', 'DEL'])
        self.assertEqual(nl.parse_keys('\x0e\x10\x15\x17'), ['DOWN', 'UP', 'CTRL_U', 'CTRL_W'])

    def test_lone_escape_is_esc(self):
        self.assertEqual(nl.parse_keys('\x1b'), ['ESC'])
        self.assertEqual(nl.parse_keys('a\x1b'), ['a', 'ESC'])

    def test_alt_key_is_not_esc(self):
        self.assertEqual(nl.parse_keys('\x1bx'), [])

    def test_modified_arrows_and_unknown_sequences(self):
        self.assertEqual(nl.parse_keys('\x1b[1;5A'), ['UP'])
        self.assertEqual(nl.parse_keys('\x1b[15~z'), ['z'])

    def test_printable_and_utf8(self):
        self.assertEqual(nl.parse_keys('ab ñ'), ['a', 'b', ' ', 'ñ'])
        self.assertEqual(nl.parse_keys('\t\x01'), [])

    def test_pasted_text_and_keys_in_one_chunk(self):
        self.assertEqual(nl.parse_keys('sw\x1b[B\r'), ['s', 'w', 'DOWN', 'ENTER'])

    def test_incomplete_escape_detection(self):
        self.assertTrue(nl.escape_incomplete('\x1b'))
        self.assertTrue(nl.escape_incomplete('ab\x1b['))
        self.assertTrue(nl.escape_incomplete('\x1b[1;'))
        self.assertFalse(nl.escape_incomplete('\x1b[A'))
        self.assertFalse(nl.escape_incomplete('hola'))


class TextTests(unittest.TestCase):
    def test_width_counts_wide_chars_and_ignores_combining(self):
        self.assertEqual(nl.text_width('abc'), 3)
        self.assertEqual(nl.text_width('🎮 x'), 4)
        self.assertEqual(nl.text_width('é'), 1)

    def test_clip(self):
        self.assertEqual(nl._clip_right('abcdef', 4), 'abc…')
        self.assertEqual(nl._clip_left('abcdef', 4), '…def')
        self.assertEqual(nl._clip_right('abc', 4), 'abc')
        self.assertLessEqual(nl.text_width(nl._clip_left('🎮🎮🎮🎮', 5)), 5)

    def test_clip_ansi_keeps_codes_and_counts_visible_width(self):
        line = f"{nl.C.RED}hola mundo{nl.C.RESET}"
        out = nl.clip_ansi(line, 4)
        self.assertEqual(plain(out), 'hola')
        self.assertTrue(out.endswith(nl.C.RESET))
        self.assertEqual(nl.clip_ansi(line, 50), line)

    def test_paint_highlights_and_returns_to_base(self):
        out = nl.paint('safety', [(0, 3)], base=nl.C.DIM)
        self.assertEqual(plain(out), 'safety')
        self.assertIn(nl.C.UNDERLINE, out)
        self.assertEqual(plain(nl.paint('safety')), 'safety')

    def test_scroll_top(self):
        self.assertEqual(nl.scroll_top(0, 5, 10, 30), 0)
        self.assertEqual(nl.scroll_top(0, 12, 10, 30), 3)         # mínimo movimiento
        self.assertEqual(nl.scroll_top(3, 2, 10, 30), 2)
        self.assertEqual(nl.scroll_top(5, 29, 10, 30), 20)        # nunca pasa del final
        self.assertEqual(nl.scroll_top(7, None, 10, 30), 7)
        self.assertEqual(nl.scroll_top(9, 3, 40, 30), 0)          # todo cabe


def sample_projects(n_work=6, n_personal=4):
    projs = [proj(f'trab{i}', f'~/dev-chirho/trab{i}-chirho', description=f'Cosa de trabajo {i}') for i in range(n_work)]
    projs += [proj(f'pers{i}', f'~/PycharmProjects/pers{i}') for i in range(n_personal)]
    projs.append(proj('home', '~', aliases=['casa']))
    return projs


class PickerTests(HomeMixin, unittest.TestCase):
    def picker(self, projs=None, **kw):
        projs = projs or sample_projects()
        return nl.ProjectPicker(projs, descriptions={p.alias: p.description for p in projs}, **kw)

    def type(self, picker, text):
        for ch in text:
            self.assertIsNone(picker.handle(ch))

    def test_initial_state_is_grouped_with_nothing_highlighted(self):
        pk = self.picker()
        heads = [l for l in pk.lines if l[0] == 'h']
        self.assertEqual([(h[1], h[2]) for h in heads], [('TRABAJO', 6), ('PERSONAL', 4), ('OTROS', 1)])
        self.assertIsNone(pk.sel)

    def test_typing_filters_and_highlights_best_match(self):
        pk = self.picker()
        self.type(pk, 'pers2')
        self.assertEqual(pk.order, [8])
        self.assertEqual(pk.sel, 8)
        self.assertEqual(pk.handle('ENTER'), '9')                  # el número del JSON, como antes

    def test_enter_on_empty_filter_does_nothing(self):
        pk = self.picker()
        self.assertIsNone(pk.handle('ENTER'))

    def test_arrows_then_enter_opens_highlighted(self):
        pk = self.picker()
        pk.handle('DOWN')
        self.assertEqual(pk.sel, 0)                                # primero de TRABAJO, alfabético
        pk.handle('DOWN')
        self.assertEqual(pk.sel, 1)
        pk.handle('UP')
        pk.handle('UP')
        self.assertEqual(pk.sel, 10)                               # da la vuelta al principio → el último (home)
        self.assertEqual(pk.handle('ENTER'), '11')

    def test_up_from_nothing_goes_to_last(self):
        pk = self.picker()
        pk.handle('UP')
        self.assertEqual(pk.sel, 10)

    def test_navigation_order_follows_groups(self):
        projs = [proj('zz', '~/PycharmProjects/zz'), proj('aa', '~/dev-chirho/aa'), proj('mm', '~/napps')]
        pk = self.picker(projs)
        seen = []
        for _ in range(3):
            pk.handle('DOWN')
            seen.append(projs[pk.sel].alias)
        self.assertEqual(seen, ['aa', 'zz', 'mm'])

    def test_arrows_move_within_filtered_results(self):
        pk = self.picker()
        self.type(pk, 'trab')
        self.assertEqual(len(pk.order), 6)
        first = pk.sel
        pk.handle('DOWN')
        self.assertNotEqual(pk.sel, first)
        self.assertEqual(pk.handle('ENTER'), str(pk.sel + 1))

    def test_backspace_edits_and_empty_returns_to_groups(self):
        pk = self.picker()
        self.type(pk, 'pers')
        self.assertEqual(len(pk.order), 4)
        pk.handle('BACKSPACE')
        pk.handle('BACKSPACE')
        pk.handle('BACKSPACE')
        pk.handle('BACKSPACE')
        self.assertEqual(pk.query, '')
        self.assertTrue(any(l[0] == 'h' for l in pk.lines))
        pk.handle('BACKSPACE')                                     # sin nada que borrar: no falla
        self.assertEqual(pk.query, '')

    def test_esc_clears_then_quits(self):
        pk = self.picker()
        self.type(pk, 'pers')
        self.assertIsNone(pk.handle('ESC'))
        self.assertEqual(pk.query, '')
        self.assertIsNone(pk.sel)
        self.assertEqual(pk.handle('ESC'), 'q')

    def test_ctrl_u_and_ctrl_w(self):
        pk = self.picker()
        self.type(pk, 'uno dos')
        pk.handle('CTRL_W')
        self.assertEqual(pk.query, 'uno')
        pk.handle('CTRL_W')
        self.assertEqual(pk.query, '')
        self.type(pk, 'abc')
        pk.handle('CTRL_U')
        self.assertEqual(pk.query, '')

    def test_command_letters_still_work(self):
        for letter in 'necpshq':
            pk = self.picker()
            self.type(pk, letter)
            self.assertEqual(pk.handle('ENTER'), letter)
        pk = self.picker()
        self.type(pk, 'Q')
        self.assertEqual(pk.handle('ENTER'), 'q')

    def test_command_letter_loses_to_explicit_navigation(self):
        pk = self.picker([proj('nostr', '~/PycharmProjects/nostr'), proj('otro', '~/PycharmProjects/otro')])
        self.type(pk, 'n')
        pk.handle('DOWN')                                          # eligió a mano: abre el resaltado
        self.assertNotEqual(pk.handle('ENTER'), 'n')

    def test_number_still_works(self):
        pk = self.picker()
        self.type(pk, '3')
        self.assertEqual(pk.handle('ENTER'), '3')

    def test_exact_alias_and_nickname(self):
        pk = self.picker()
        self.type(pk, 'casa')
        self.assertEqual(pk.handle('ENTER'), '11')
        pk = self.picker()
        self.type(pk, 'TRAB3')
        self.assertEqual(pk.handle('ENTER'), '4')

    def test_no_matches_keeps_the_screen_and_says_so(self):
        pk = self.picker()
        self.type(pk, 'zzzz')
        self.assertIsNone(pk.sel)
        self.assertIsNone(pk.handle('ENTER'))
        self.assertIn('Sin coincidencias', plain(' '.join(pk.frame(40, 100))))

    def test_ctrl_c_propagates(self):
        with self.assertRaises(KeyboardInterrupt):
            self.picker().handle('CTRL_C')

    def test_background_results_are_picked_up(self):
        from concurrent.futures import Future
        pk = nl.ProjectPicker([nl.Project(p.alias, p.path, '') for p in sample_projects()])   # sin descripción en el JSON
        f_dirty, f_desc = Future(), Future()
        pk.pending = {'dirty': f_dirty, 'descriptions': f_desc}
        self.assertFalse(pk.poll_background())
        f_dirty.set_result({'trab1': True})
        self.assertTrue(pk.poll_background())
        self.assertEqual(pk.dirty, {'trab1': True})
        self.type(pk, 'cosa de trabajo')
        self.assertEqual(pk.order, [])                             # aún no llegaron las descripciones
        f_desc.set_result({'trab2': 'Cosa de trabajo 2'})
        self.assertTrue(pk.poll_background())
        self.assertEqual(pk.order, [2])                            # el filtro se reaplica solo
        self.assertEqual(pk.pending, {})

    def test_json_descriptions_searchable_immediately(self):
        pk = nl.ProjectPicker(sample_projects())
        self.type(pk, 'cosa de trabajo 2')
        self.assertEqual(pk.order, [2])                            # sin esperar al hilo de fondo

    def test_unicode_digit_does_not_crash(self):
        self.assertEqual(nl.filter_projects(sample_projects(), '²')[0], [])
        pk = self.picker()
        self.type(pk, '²')
        pk.handle('ENTER')                                         # antes: ValueError en int('²')

    def test_derived_description_empty_path_and_control_chars(self):
        self.assertEqual(nl.derived_description(''), '')
        d = tempfile.mkdtemp()
        with open(os.path.join(d, 'README.md'), 'wb') as f:
            f.write('Texto \x1b[31mrojo\x1b[0m de un proyecto de prueba.'.encode())
        self.assertNotIn('\x1b', nl.derived_description(d))
        d2 = tempfile.mkdtemp()
        with open(os.path.join(d2, 'README.md'), 'wb') as f:
            f.write('Un proyecto de prueba en utf16'.encode('utf-16'))
        self.assertEqual(nl.derived_description(d2), '')

    def test_failed_background_job_is_ignored(self):
        from concurrent.futures import Future
        pk = nl.ProjectPicker(sample_projects())
        f = Future()
        f.set_exception(RuntimeError('git roto'))
        pk.pending = {'dirty': f}
        pk.poll_background()
        self.assertEqual(pk.dirty, {})

    # ── pintado ───────────────────────────────────────────────────────────

    def test_frame_fits_the_terminal_for_many_sizes(self):
        projs = sample_projects(14, 14)
        for rows, cols in [(60, 120), (50, 80), (40, 80), (30, 100), (24, 80), (16, 60), (10, 40), (8, 30)]:
            pk = self.picker(projs)
            for step in range(30):
                lines = pk.frame(rows, cols)
                self.assertLessEqual(len(lines), rows, (rows, cols))
                for l in lines:
                    self.assertLessEqual(nl.text_width(plain(l)), cols - 1, (rows, cols, plain(l)))
                pk.handle('DOWN')

    def test_selected_row_is_always_visible_while_scrolling(self):
        projs = sample_projects(14, 14)
        pk = self.picker(projs)
        for _ in range(len(projs) + 3):
            pk.handle('DOWN')
            text = [plain(l) for l in pk.frame(20, 80)]
            self.assertTrue(any(l.startswith('▸ ') and projs[pk.sel].alias in l for l in text), pk.sel)

    def test_group_title_is_shown_with_its_first_row(self):
        projs = sample_projects(14, 14)
        pk = self.picker(projs)
        for _ in range(len(projs)):
            pk.handle('DOWN')
        for _ in range(len(projs) + 1):
            pk.handle('UP')
            text = [plain(l) for l in pk.frame(20, 80)]
            if pk.sel == 14:                                       # primer proyecto de PERSONAL
                self.assertTrue(any(l.strip().startswith('PERSONAL') for l in text))

    def test_rows_stay_clean_no_inline_descriptions_or_paths_of_other_rows(self):
        projs = sample_projects()
        pk = self.picker(projs, dirty={'trab1': True}, tasks={'trab2': 3})
        text = [plain(l) for l in pk.frame(60, 100)]
        rows = [l for l in text if 'trab' in l and '│' in l]
        self.assertEqual(len(rows), 6)
        self.assertFalse(any('Cosa de trabajo' in l for l in rows))   # la descripción NO va en la lista
        self.assertIn('●', next(l for l in rows if 'trab1' in l))
        self.assertIn(' 3 ', next(l for l in rows if 'trab2' in l))
        self.assertNotIn('●', next(l for l in rows if 'trab0' in l))

    def test_description_and_aliases_shown_for_highlighted_only(self):
        projs = sample_projects()
        pk = self.picker(projs)
        pk.handle('DOWN')
        text = '\n'.join(plain(l) for l in pk.frame(60, 100))
        self.assertIn('Cosa de trabajo 0', text)
        self.assertNotIn('Cosa de trabajo 1', text)
        for _ in range(10):
            pk.handle('DOWN')
        self.assertIn('aka casa', '\n'.join(plain(l) for l in pk.frame(60, 100)))

    def test_match_is_highlighted_in_the_row(self):
        pk = self.picker()
        self.type(pk, 'pers2')
        row = next(l for l in pk.frame(60, 100) if 'pers2' in l and '│' in l)
        self.assertIn(nl.C.UNDERLINE if False else nl.C.REVERSE, row)       # es la fila seleccionada
        self.assertIn(f'{nl.C.RESET}{nl.C.REVERSE}{nl.C.BOLD}{nl.C.YELLOW}pers2', row)

    def test_layout_does_not_jump_while_filtering(self):
        pk = self.picker(sample_projects(14, 14))
        before = [plain(l) for l in pk.frame(50, 100)]
        self.type(pk, 'trab1')
        after = [plain(l) for l in pk.frame(50, 100)]
        self.assertEqual(len(before), len(after))
        self.assertEqual(before[-1].split('Select:')[0], after[-1].split('Select:')[0])
        self.assertTrue(after[-1].endswith('Select: trab1'))
        self.assertIn('/29', plain(after[-2]))

    def test_tall_terminal_shows_logo_and_menu_short_one_does_not(self):
        tall = '\n'.join(plain(l) for l in self.picker().frame(60, 100))
        self.assertIn('Quick Actions', tall)
        short = '\n'.join(plain(l) for l in self.picker(sample_projects(14, 14)).frame(24, 100))
        self.assertNotIn('Quick Actions', short)
        self.assertIn('n nuevo', short)                            # las letras siguen a la vista


class CliCompatTests(unittest.TestCase):
    """`--list` es contrato de scripts: sigue siendo «  N. alias» en el orden del JSON."""
    def test_list_keeps_json_order_and_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            projects = [proj('zeta', '~/PycharmProjects/z').to_dict(), proj('alfa', '~/dev-chirho/a').to_dict()]
            (Path(tmp) / 'projects.json').write_text(json.dumps(projects))
            (Path(tmp) / 'apps').mkdir()
            (Path(tmp) / 'scripts').mkdir()                          # que init_private_directory no imprima nada
            env = dict(os.environ, NEXUS_PRIVATE_DIR=tmp)
            res = subprocess.run([sys.executable, str(HERE / 'nexus-launcher.py'), '--list'],
                                 capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual([plain(l) for l in res.stdout.split('\n') if l.strip()],
                             ['Available Projects:', '  1. zeta', '  2. alfa'])

    def test_unknown_project_is_an_error_with_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'projects.json').write_text('[]')
            env = dict(os.environ, NEXUS_PRIVATE_DIR=tmp)
            res = subprocess.run([sys.executable, str(HERE / 'nexus-launcher.py'), 'nope'],
                                 capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
            self.assertEqual(res.returncode, 1)
            self.assertIn("'nope' not found", plain(res.stdout))

    def test_get_project_by_number_and_alias_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'projects.json'
            path.write_text(json.dumps([proj('zeta', '~/x').to_dict(), proj('alfa', '~/y', aliases=['a']).to_dict()]))
            mgr = nl.ProjectManager(str(path))
            self.assertEqual(mgr.get_project('1').alias, 'zeta')          # número = orden del JSON, no el de pantalla
            self.assertEqual(mgr.get_project('ALFA').alias, 'alfa')
            self.assertEqual(mgr.get_project('a').alias, 'alfa')


if __name__ == '__main__':
    unittest.main()
