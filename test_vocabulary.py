import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from vocabulary import parse_pairs, matches, make_deck


class VocabularyTests(unittest.TestCase):
    def test_import_formats(self):
        for text, kind in [('nl,en\nhuis,house\nfiets,bike', 'csv'),
                           ('huis = house\nfiets = bike', 'paste'),
                           ('nl;en\nhuis;house\nfiets;bike', 'csv'),
                           ('huis\thouse\nfiets\tbike', 'paste'),
                           (json.dumps({'pairs': [{'nl':'huis', 'en':'house'}, {'nl':'fiets','en':'bike'}]}), 'json')]:
            cards = parse_pairs(text, kind)
            self.assertEqual([c['back'] for c in cards], ['house', 'bike'])
            self.assertEqual(len({c['id'] for c in cards}), 2)

    def test_validation(self):
        for text in ['', 'nl,en', 'huis,', 'huis,house,extra', 'huis=house|']:
            with self.assertRaises(ValueError):
                parse_pairs(text)
        with self.assertRaises(ValueError):
            parse_pairs('{"pairs":[{"nl":3,"en":"three"}]}', 'json')
        self.assertEqual(len(parse_pairs('huis=house\nhuis=house')), 1)

    def test_answer_matching(self):
        self.assertTrue(matches('  BIKE! ', 'bicycle | bike'))
        self.assertTrue(matches('ice   cream', 'ice cream'))
        self.assertTrue(matches('don’t', "don't"))
        self.assertFalse(matches('cafe', 'café'))
        self.assertTrue(matches('cafe', 'café', True))
        self.assertFalse(matches('house', 'the house'))
        self.assertFalse(matches('bkie', 'bike'))
        self.assertFalse(matches('', 'bike'))

    def test_all_parts_required(self):
        expected = 'in het buitenland, naar het buitenland'
        self.assertFalse(matches('in het buitenland', expected))
        for answer in ['in het buitenland, naar het buitenland', 'naar het buitenland,in het buitenland',
                       'in het buitenland naar het buitenland', 'in het buitenland ,  naar het buitenland']:
            self.assertTrue(matches(answer, expected), answer)
        self.assertTrue(matches('die Hunde, der Hund', 'der Hund, die Hunde'))
        self.assertFalse(matches('der Hund', 'der Hund, die Hunde'))
        # Text in brackets is optional; commas inside brackets do not split.
        self.assertTrue(matches('to forget', 'to forget (forgot - forgotten)'))
        self.assertTrue(matches('to forget (forgot - forgotten)', 'to forget (forgot - forgotten)'))
        self.assertTrue(matches('is', '(hij, zij, het, er) is | bestaat'))
        self.assertTrue(matches('de balpen', 'de (bal)pen'))
        self.assertTrue(matches('the Mediterranean Sea', 'the Mediterranean (Sea)'))

    def test_app_workflow_and_existing_study(self):
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            for name in ('app.py', 'vocabulary.py', 'vocabulary_ui.py'):
                shutil.copy(root / name, folder / name)
            at = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            self.assertFalse(at.exception)
            self.assertFalse(any(b.key == 'v_import' for b in at.button))
            for screen in ('📝 Stampen', '📊 Overzicht'):
                at.radio(key='screen').set_value(screen).run()
                self.assertFalse(at.exception)
            # Create a vocabulary deck without replacing the study deck.
            at.radio(key='screen').set_value('✏️ Kaarten').run()
            at.text_input(key='v_name').set_value('Testwoorden')
            at.text_area(key='v_paste').set_value('fiets=bicycle | bike')
            at.button(key='v_import').click().run()
            self.assertFalse(at.exception)
            self.assertEqual(len(at.session_state.data['decks']), 2)
            at.radio(key='screen').set_value('🌍 Woordjes').run()
            at.radio(key='v_mode').set_value('Antwoord typen').run()
            next(x for x in at.text_input if x.label == 'Jouw vertaling').set_value('wrong')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            self.assertTrue(any('Nog oefenen' in e.value for e in at.error))
            self.assertEqual(len(at.session_state.v_queue), 1)
            self.assertEqual(next(x for x in at.text_input if x.label == 'Jouw vertaling').value, '')
            self.assertFalse(any(b.label == 'Volgend woord' for b in at.button))
            # Rerunning feedback must not count twice.
            at.run()
            next(x for x in at.text_input if x.label == 'Jouw vertaling').set_value(' BIKE! ')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            self.assertTrue(any('Goed!' in e.value for e in at.success))
            self.assertEqual(at.session_state.v_queue, [])
            at.radio(key='v_direction').set_value(1).run()
            self.assertEqual(len(at.session_state.v_queue), 1)
            next(x for x in at.text_input if x.label == 'Jouw vertaling').set_value('fiets')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            self.assertFalse(at.exception)
            at.radio(key='v_mode').set_value('Flashcards').run()
            next(b for b in at.button if b.label == 'Draai woordkaart om').click().run()
            self.assertTrue(any(e.value == 'fiets' for e in at.info))
            next(b for b in at.button if b.label == 'Juist onthouden').click().run()
            self.assertFalse(at.exception)
            conn = sqlite3.connect(folder / 'studyflash_local.db')
            self.assertEqual(conn.execute('SELECT attempts,correct FROM vocabulary_progress WHERE direction=0').fetchone(), (2,1))
            self.assertEqual(conn.execute('SELECT attempts,correct FROM vocabulary_progress WHERE direction=1').fetchone(), (2,2))
            conn.close()
            # Data persists after a new session.
            fresh = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            self.assertFalse(fresh.exception)
            self.assertEqual(len(fresh.session_state.data['decks']), 2)
            fresh.button(key='deck_Testwoorden').click().run()
            self.assertEqual(fresh.session_state.deck, 'Testwoorden')
            fresh.radio(key='screen').set_value('📊 Overzicht').run()
            self.assertFalse(fresh.exception)
            self.assertEqual(fresh.dataframe[0].value.iloc[0]['Fout'], 1)
            fresh.radio(key='screen').set_value('✏️ Kaarten').run()
            fresh.text_input(key='new_front').set_value('huis')
            fresh.text_area(key='new_back').set_value('house')
            next(b for b in fresh.button if b.label == 'Kaart toevoegen').click().run()
            self.assertFalse(fresh.exception)
            self.assertEqual(len(fresh.session_state.data['decks'][1]['cards']), 2)
            cid = fresh.session_state.data['decks'][1]['cards'][1]['id']
            fresh.selectbox(key='edit_card_Testwoorden').set_value(cid).run()
            fresh.text_input(key=f'fTestwoorden{cid}').set_value('het huis')
            fresh.button(key=f'sTestwoorden{cid}').click().run()
            self.assertEqual(fresh.session_state.data['decks'][1]['cards'][1]['front'], 'het huis')
            fresh.button(key=f'dTestwoorden{cid}').click().run()
            self.assertFalse(fresh.exception)
            self.assertEqual(len(fresh.session_state.data['decks'][1]['cards']), 1)

    def test_large_deck_only_renders_active_screen(self):
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            for name in ('app.py', 'vocabulary.py', 'vocabulary_ui.py'):
                shutil.copy(root / name, folder / name)
            cards = parse_pairs('\n'.join(f'woord{i}=word{i}' for i in range(288)))
            (folder / 'shared_decks.json').write_text(json.dumps({'decks': [make_deck('Groot', cards)]}), encoding='utf-8')
            at = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            self.assertFalse(at.exception)
            self.assertFalse(any(x.key == 'new_front' for x in at.text_input))
            at.radio(key='screen').set_value('🌍 Woordjes').run()
            at.radio(key='v_mode').set_value('Antwoord typen').run()
            self.assertFalse(at.exception)
            self.assertLess(len(at.text_input) + len(at.text_area) + len(at.button), 20)

            # A vocabulary answer must not touch the regular study tables.
            statements = []
            at.session_state.db_connection.set_trace_callback(statements.append)
            next(x for x in at.text_input if x.label == 'Jouw vertaling').set_value('wrong')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            self.assertFalse(at.exception)
            self.assertFalse(any('INSERT OR IGNORE INTO progress' in x or 'stamp_progress' in x for x in statements))
            at.session_state.db_connection.set_trace_callback(None)
            at.radio(key='screen').set_value('✏️ Kaarten').run()
            self.assertFalse(at.exception)
            self.assertEqual(sum(x.label == 'Voorkant' for x in at.text_input), 1)
            self.assertLess(len(at.text_input) + len(at.text_area) + len(at.button), 20)

    def test_override_resume_and_restart(self):
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            for name in ('app.py', 'vocabulary.py', 'vocabulary_ui.py'):
                shutil.copy(root / name, folder / name)
            cards = parse_pairs('fiets=bike\nhuis=house')
            (folder / 'shared_decks.json').write_text(json.dumps({'decks': [make_deck('Woorden', cards)]}), encoding='utf-8')
            at = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            at.radio(key='screen').set_value('🌍 Woordjes').run()
            at.radio(key='v_mode').set_value('Antwoord typen').run()
            at.text_input(key='v_input').set_value('andere juiste vertaling')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            cid = at.session_state.v_last_cid
            at.button(key='v_override').click().run()
            self.assertFalse(at.exception)
            self.assertNotIn(cid, at.session_state.v_queue)
            self.assertEqual(len(at.session_state.v_queue), 1)
            self.assertTrue(at.session_state.v_last_answer[0])
            at.run()
            row = at.session_state.db_connection.execute('SELECT attempts,correct FROM vocabulary_progress WHERE card_id=?', (cid,)).fetchone()
            self.assertEqual(tuple(row), (1, 1))
            remaining = list(at.session_state.v_queue)
            fresh = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            fresh.radio(key='screen').set_value('🌍 Woordjes').run()
            fresh.radio(key='v_mode').set_value('Antwoord typen').run()
            self.assertFalse(any(x.label == 'Jouw vertaling' for x in fresh.text_input))
            fresh.button(key='v_resume').click().run()
            self.assertFalse(fresh.exception)
            self.assertEqual(fresh.session_state.v_queue, remaining)
            self.assertTrue(fresh.session_state.v_last_answer[0])
            fresh.button(key='v_start_over').click().run()
            self.assertFalse(fresh.exception)
            self.assertEqual(len(fresh.session_state.v_queue), 2)
            self.assertIsNone(fresh.session_state.v_last_answer)

    def test_folders_stampen_and_deck_rename(self):
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            for name in ('app.py', 'vocabulary.py', 'vocabulary_ui.py'):
                shutil.copy(root / name, folder / name)
            decks = [make_deck('Duits - Lektion 3', parse_pairs('hond=Hund')),
                     make_deck('Duits - Lektion 6', parse_pairs('kat=Katze')),
                     make_deck('Latijn - Castor et Pollux 6', parse_pairs('amare=houden van')),
                     make_deck('Aardrijkskunde - Begrippen hoofdstuk 2', parse_pairs('bergdal=valley'))]
            (folder / 'shared_decks.json').write_text(json.dumps({'decks': decks}), encoding='utf-8')
            # An old database still knows the deck under its previous name.
            conn = sqlite3.connect(folder / 'studyflash_local.db')
            conn.execute('CREATE TABLE stamp_progress(user TEXT NOT NULL, deck TEXT NOT NULL, card_id TEXT NOT NULL, correct INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user, deck, card_id))')
            conn.execute('INSERT INTO stamp_progress VALUES(?,?,?,1)', ('dochter', 'bergenzee', 'x'))
            conn.commit()
            conn.close()
            at = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            self.assertFalse(at.exception)
            names = [d['name'] for d in at.session_state.data['decks']]
            self.assertNotIn('Latijn - Castor et Pollux 6', names)
            self.assertEqual([e.label for e in at.sidebar.expander if e.label.startswith('📁')],
                             ['📁 Aardrijkskunde', '📁 Duits'])
            self.assertEqual(at.button(key='deck_Duits - Lektion 6').label, 'Lektion 6')
            row = at.session_state.db_connection.execute(
                "SELECT deck FROM stamp_progress WHERE card_id='x'").fetchone()
            self.assertEqual(row[0], 'Aardrijkskunde - Begrippen hoofdstuk 2')
            at.button(key='deck_Duits - Lektion 6').click().run()
            at.radio(key='screen').set_value('📝 Stampen').run()
            self.assertFalse(at.exception)
            next(b for b in at.button if b.label.startswith('Toon antwoord')).click().run()
            next(b for b in at.button if b.label == '✗ Fout').click().run()
            self.assertFalse(at.exception)
            at.radio(key='screen').set_value('📊 Overzicht').run()
            self.assertEqual(at.dataframe[0].value.iloc[0]['Woord'], 'kat')
            self.assertEqual(at.dataframe[0].value.iloc[0]['Fout'], 1)

    def test_mix_decks_in_folder(self):
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).parent
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            for name in ('app.py', 'vocabulary.py', 'vocabulary_ui.py'):
                shutil.copy(root / name, folder / name)
            decks = [make_deck('Engels - House', parse_pairs('huis=house')),
                     make_deck('Engels - Traffic', parse_pairs('weg=road')),
                     make_deck('Engels - Food', parse_pairs('vis=fish'))]
            (folder / 'shared_decks.json').write_text(json.dumps({'decks': decks}), encoding='utf-8')
            at = AppTest.from_file(str(folder / 'app.py'), default_timeout=20).run()
            at.toggle(key='mixmode_Engels').set_value(True).run()
            self.assertTrue(at.button(key='mixstart_Engels').disabled)
            at.checkbox(key='mix_Engels - House').check()
            at.checkbox(key='mix_Engels - Traffic').check().run()
            at.button(key='mixstart_Engels').click().run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state.mix, ['Engels - House', 'Engels - Traffic'])
            # Woordjes asks the words of both decks and stores answers on the real deck.
            at.radio(key='screen').set_value('🌍 Woordjes').run()
            at.radio(key='v_mode').set_value('Antwoord typen').run()
            self.assertEqual(len(at.session_state.v_queue), 2)
            at.text_input(key='v_input').set_value('wrong')
            next(b for b in at.button if b.label == 'Controleer antwoord').click().run()
            at.button(key='v_override').click().run()
            self.assertFalse(at.exception)
            conn = at.session_state.db_connection
            rows = conn.execute('SELECT deck, card_id, attempts, correct FROM vocabulary_progress').fetchall()
            self.assertEqual(len(rows), 1)
            real = {d['name']: d['cards'][0]['id'] for d in decks}
            self.assertIn(rows[0][0], ('Engels - House', 'Engels - Traffic'))
            self.assertEqual((rows[0][1], rows[0][2], rows[0][3]), (real[rows[0][0]], 1, 1))
            # Stampen and Overzicht work per real deck too.
            at.radio(key='screen').set_value('📝 Stampen').run()
            self.assertIn('Nog 2 van 2', [c.value for c in at.caption])
            next(b for b in at.button if b.label.startswith('Toon antwoord')).click().run()
            next(b for b in at.button if b.label == '✗ Fout').click().run()
            self.assertFalse(at.exception)
            stamp_decks = {r[0] for r in conn.execute('SELECT deck FROM stamp_progress')}
            self.assertEqual(stamp_decks, {'Engels - House', 'Engels - Traffic'})
            at.radio(key='screen').set_value('📊 Overzicht').run()
            self.assertFalse(at.exception)
            self.assertEqual(set(at.dataframe[0].value['Deck']), {'House', 'Traffic'})
            # Cards cannot be edited in a mix; no virtual deck is ever saved.
            at.radio(key='screen').set_value('✏️ Kaarten').run()
            self.assertFalse(at.exception)
            self.assertFalse(any(x.key == 'new_front' for x in at.text_input))
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM shared_decks').fetchone()[0], 0)
            # Picking a single deck ends the mix.
            at.toggle(key='mixmode_Engels').set_value(False).run()
            at.button(key='deck_Engels - Food').click().run()
            self.assertEqual(at.session_state.mix, [])
            self.assertEqual(at.session_state.deck, 'Engels - Food')


if __name__ == '__main__':
    unittest.main()

