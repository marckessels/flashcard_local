import json
import random
import streamlit as st
from vocabulary import parse_pairs, make_deck, matches, display_answer, split_card_id


def render_import(data, save_deck):
    with st.expander('Woordenlijst importeren of plakken'):
        name = st.text_input('Naam woordenlijst', key='v_name')
        a, b = st.columns(2)
        source = a.text_input('Taal voorkant', 'NL', key='v_source')
        target = b.text_input('Taal achterkant', 'EN', key='v_target')
        upload = st.file_uploader('Woordenlijst CSV / JSON', type=['csv', 'json'], key='v_file')
        text = st.text_area('Of plak woordparen', placeholder='huis = house\nfiets = bicycle | bike', key='v_paste')
        st.caption('Twee kolommen: nl,en (of source,target). Zonder kopregel kan ook. Plakken: tab, ; of =. Alternatieven: |.')
        if st.button('Woordenlijst toevoegen', key='v_import'):
            try:
                if any(d['name'] == name.strip() for d in data['decks']):
                    raise ValueError('Deze decknaam bestaat al. Kies een nieuwe naam.')
                content = upload.getvalue().decode('utf-8-sig') if upload else text
                kind = 'json' if upload and upload.name.lower().endswith('.json') else 'paste'
                created = make_deck(name, parse_pairs(content, kind), source, target)
                save_deck(created)
                data['decks'].append(created)
                st.session_state.pending_deck = created['name']
                st.rerun()
            except (ValueError, UnicodeError) as error:
                st.error(str(error))


def render(current, user, conn, save_deck):
    deck = current['name']
    if current.get('kind') != 'vocabulary':
        st.info('Dit deck is nog geen woordenlijst. Nieuwe woordenlijsten importeer je via Kaarten.')
        with st.form('v_convert'):
            source = st.text_input('Bron­taal', 'NL')
            target = st.text_input('Doeltaal', 'EN')
            if st.form_submit_button('Gebruik dit deck als woordenlijst'):
                if source.strip() and target.strip():
                    current.update(kind='vocabulary', source_language=source.strip(), target_language=target.strip())
                    save_deck(current)
                    st.rerun()
                st.error('Vul beide talen in.')
        return
    exercise(current, user, deck, conn)


@st.fragment
def exercise(current, user, deck, conn):
    cards = current['cards']
    languages = (current.get('source_language', 'NL'), current.get('target_language', 'EN'))
    # Settings stay collapsed so the practice screen has as little distraction as possible.
    settings = st.expander('⚙️ Instellingen')
    with settings:
        direction = st.radio('Oefenrichting', [0, 1], format_func=lambda n: f'{languages[n]} → {languages[1-n]}', horizontal=True, key='v_direction')
        mode = st.radio('Oefenvorm', ['Flashcards', 'Antwoord typen'], horizontal=True, key='v_mode')
        accents = st.checkbox('Accenten negeren bij antwoordcontrole', key='v_accents')
        st.caption('Staan er meerdere betekenissen, geef ze dan allemaal (volgorde maakt niet uit, scheiden met komma of spatie). '
                   'Tekst tussen haakjes mag je weglaten. Hoofdletters en extra spaties tellen niet mee; spelling, lidwoorden en accenten wel.')
    conn.execute('''CREATE TABLE IF NOT EXISTS vocabulary_progress(
        user TEXT, deck TEXT, card_id TEXT, direction INTEGER, attempts INTEGER DEFAULT 0,
        correct INTEGER DEFAULT 0, PRIMARY KEY(user,deck,card_id,direction))''')
    conn.commit()
    # A mix saves its round under the mix name; answers go to the real decks (see record).
    conn.execute('''CREATE TABLE IF NOT EXISTS vocabulary_rounds(
        user TEXT, deck TEXT, direction INTEGER, mode TEXT, state TEXT NOT NULL,
        PRIMARY KEY(user,deck,direction,mode))''')
    context = (user, deck, direction, mode)
    marker = (context, accents, json.dumps(cards, ensure_ascii=False))
    if st.session_state.get('v_marker') != marker:
        st.session_state.update(v_marker=marker, v_context=context, v_ready=False,
                                v_input='', v_empty=False, v_reveal=False)
    if not st.session_state.v_ready:
        saved = conn.execute('SELECT state FROM vocabulary_rounds WHERE user=? AND deck=? AND direction=? AND mode=?', context).fetchone()
        if saved:
            st.info('Er staat een eerdere oefenronde klaar voor deze gebruiker, richting en oefenvorm.')
            st.button('Verdergaan met vorige sessie', key='v_resume', on_click=start_round,
                      args=(conn, cards, json.loads(saved[0])))
            st.button('Helemaal opnieuw beginnen', key='v_start_over', on_click=start_round, args=(conn, cards, None))
            return
        start_round(conn, cards, None)
    with settings:
        st.button('Helemaal opnieuw beginnen', key='v_start_over', on_click=start_round, args=(conn, cards, None))
    queue = st.session_state.v_queue
    previous = st.session_state.get('v_last_answer')
    if mode == 'Antwoord typen' and previous:
        correct, answer, prompt, expected = previous
        if correct:
            st.success(f'Goed! {prompt} = {answer}')
        else:
            st.error(f'Nog oefenen. {prompt} — jij: {answer} — goed: {display_answer(expected)}')
            st.button('Toch goed rekenen', key='v_override', on_click=override_answer, args=(conn,))
    if not queue:
        st.success('Oefenronde afgerond.')
        st.button('Nieuwe woordenronde', on_click=start_round, args=(conn, cards, None))
    else:
        card = next(c for c in cards if c['id'] == queue[0])
        front, back = ('front', 'back') if direction == 0 else ('back', 'front')
        st.caption(f'Nog {len(queue)}')
        st.subheader(card[front].split('|')[0].strip())
        feedback = st.session_state.v_feedback
        if mode == 'Antwoord typen':
            answer_key = 'v_input'
            with st.form('v_answer', clear_on_submit=True):
                st.text_input('Jouw vertaling', key=answer_key)
                st.form_submit_button('Controleer antwoord', on_click=check_answer,
                                      args=(answer_key, card[back], accents, conn, user, deck, card['id'], direction, card[front], st.session_state.v_turn))
            if st.session_state.get('v_empty'):
                st.warning('Typ eerst een antwoord.')
        elif mode == 'Flashcards':
            if not st.session_state.v_reveal:
                st.button('Draai woordkaart om', on_click=reveal)
            else:
                st.info(display_answer(card[back]))
                for label, correct in [('Juist onthouden', True), ('Nog oefenen', False)]:
                    st.button(label, on_click=grade_flashcard,
                              args=(conn, user, deck, card['id'], direction, correct))


def record(conn, user, deck, cid, direction, correct):
    deck, cid = split_card_id(deck, cid)
    conn.execute('''INSERT INTO vocabulary_progress(user,deck,card_id,direction,attempts,correct)
        VALUES(?,?,?,?,1,?) ON CONFLICT(user,deck,card_id,direction) DO UPDATE SET
        attempts=attempts+1, correct=vocabulary_progress.correct+excluded.correct''', (user,deck,str(cid),direction,int(correct)))
    conn.commit()


def advance(queue, correct):
    cid = queue.pop(0)
    if not correct:
        queue.append(cid)
    st.session_state.update(v_feedback=None, v_reveal=False, v_empty=False, v_turn=st.session_state.v_turn+1)




def check_answer(key, expected, accents, conn, user, deck, cid, direction, prompt, turn):
    answer = st.session_state.get(key, '')
    st.session_state.v_empty = not answer.strip()
    if answer.strip() and turn == st.session_state.v_turn:
        correct = matches(answer, expected, accents)
        record(conn, user, deck, cid, direction, correct)
        advance(st.session_state.v_queue, correct)
        st.session_state.v_last_answer = (correct, answer, prompt, expected)
        st.session_state.v_last_cid = str(cid)
        st.session_state[key] = ''
        save_round(conn)


def reveal():
    st.session_state.v_reveal = True


def grade_flashcard(conn, user, deck, cid, direction, correct):
    record(conn, user, deck, cid, direction, correct)
    advance(st.session_state.v_queue, correct)
    save_round(conn)


def start_round(conn, cards, saved):
    valid = {str(c['id']) for c in cards}
    if saved is None:
        queue = list(valid)
        random.shuffle(queue)
        saved = {'queue': queue, 'turn': 0}
    else:
        queue = [cid for cid in saved['queue'] if cid in valid]
        queue.extend(str(c['id']) for c in cards if str(c['id']) not in saved.get('known', []))
    st.session_state.update(v_ready=True, v_queue=queue, v_turn=saved.get('turn', 0),
                            v_last_answer=saved.get('last_answer'), v_last_cid=saved.get('last_cid'),
                            v_known=list(valid), v_feedback=None, v_input='', v_reveal=False, v_empty=False)
    save_round(conn)


def save_round(conn):
    state = {'queue': st.session_state.v_queue, 'turn': st.session_state.v_turn,
             'last_answer': st.session_state.get('v_last_answer'),
             'last_cid': st.session_state.get('v_last_cid'), 'known': st.session_state.v_known}
    conn.execute('INSERT OR REPLACE INTO vocabulary_rounds(user,deck,direction,mode,state) VALUES(?,?,?,?,?)',
                 (*st.session_state.v_context, json.dumps(state, ensure_ascii=False)))
    conn.commit()


def override_answer(conn):
    previous = st.session_state.get('v_last_answer')
    if not previous or previous[0]:
        return
    user, deck, direction, mode = st.session_state.v_context
    cid = st.session_state.v_last_cid
    real_deck, real_cid = split_card_id(deck, cid)
    conn.execute('UPDATE vocabulary_progress SET correct=correct+1 WHERE user=? AND deck=? AND direction=? AND card_id=?',
                 (user, real_deck, direction, real_cid))
    st.session_state.v_queue = [item for item in st.session_state.v_queue if str(item) != cid]
    st.session_state.v_last_answer = (True, *previous[1:])
    st.session_state.v_input = ''
    st.session_state.v_turn += 1
    save_round(conn)
