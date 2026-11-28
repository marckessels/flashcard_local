
import streamlit as st
import streamlit_hotkeys as hotkeys
import json, csv, io, sqlite3, hashlib, random
import uuid
from datetime import datetime, date
from pathlib import Path

DB = str(Path(__file__).with_name("studyflash_local.db"))
DEFAULT_USER = "dochter"
BUNDLED_PACKAGE = Path(__file__).with_name("shared_decks.json")
# Old deck name -> new name. Progress rows and stored decks are moved over once.
DECK_RENAMES = {"bergenzee": "Aardrijkskunde - Begrippen hoofdstuk 2"}
# Decks that are no longer shown, even if an old copy is still in the database.
REMOVED_DECKS = {"Latijn - Castor et Pollux 6", "Engels - Nederlands (voorbeeld)"}
OTHER_SUBJECT = "Overig"

st.set_page_config(page_title="StudyFlash Local", page_icon="📚", layout="wide")

st.markdown("""
<style>
@media (max-width: 768px) {
    .main .block-container {
        padding-top: 0.75rem !important;
        padding-left: 0.75rem !important;
        padding-right: 0.75rem !important;
    }
    h3 { font-size: 1.25rem !important; }
}
</style>
""", unsafe_allow_html=True)

def db():
    c = sqlite3.connect(DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def rename_decks(c):
    tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for old, new in DECK_RENAMES.items():
        for table in ("progress", "stamp_progress", "vocabulary_progress", "vocabulary_rounds"):
            if table in tables:
                c.execute(f"UPDATE OR IGNORE {table} SET deck=? WHERE deck=?", (new, old))
        row = c.execute("SELECT deck_json FROM shared_decks WHERE name=?", (old,)).fetchone()
        if row:
            if not c.execute("SELECT 1 FROM shared_decks WHERE name=?", (new,)).fetchone():
                deck_data = json.loads(row["deck_json"])
                deck_data["name"] = new
                c.execute("INSERT INTO shared_decks(name, deck_json, updated_at) VALUES(?,?,?)",
                          (new, json.dumps(deck_data, ensure_ascii=False), datetime.now().isoformat()))
            c.execute("DELETE FROM shared_decks WHERE name=?", (old,))

def init_db():
    c = db()
    c.execute("""CREATE TABLE IF NOT EXISTS progress(
        user TEXT NOT NULL, deck TEXT NOT NULL, card_id TEXT NOT NULL,
        due TEXT NOT NULL, interval REAL NOT NULL DEFAULT 0,
        ease REAL NOT NULL DEFAULT 2.5, reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0, last_quality INTEGER,
        PRIMARY KEY(user, deck, card_id))""")
    columns = [row[1] for row in c.execute("PRAGMA table_info(progress)")]
    if "user" not in columns:
        c.execute("ALTER TABLE progress RENAME TO progress_legacy")
        c.execute("""CREATE TABLE progress(
            user TEXT NOT NULL, deck TEXT NOT NULL, card_id TEXT NOT NULL,
            due TEXT NOT NULL, interval REAL NOT NULL DEFAULT 0,
            ease REAL NOT NULL DEFAULT 2.5, reps INTEGER NOT NULL DEFAULT 0,
            lapses INTEGER NOT NULL DEFAULT 0, last_quality INTEGER,
            PRIMARY KEY(user, deck, card_id))""")
        c.execute("""INSERT INTO progress
            (user, deck, card_id, due, interval, ease, reps, lapses)
            SELECT ?, deck, card_id, due, interval, ease, reps, lapses
            FROM progress_legacy""", (DEFAULT_USER,))
        c.execute("DROP TABLE progress_legacy")
    columns = [row[1] for row in c.execute("PRAGMA table_info(progress)")]
    if "last_quality" not in columns:
        c.execute("ALTER TABLE progress ADD COLUMN last_quality INTEGER")
    c.execute("""CREATE TABLE IF NOT EXISTS shared_decks(
        name TEXT PRIMARY KEY,
        deck_json TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS stamp_progress(
        user TEXT NOT NULL, deck TEXT NOT NULL, card_id TEXT NOT NULL,
        correct INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user, deck, card_id))""")
    columns = [row[1] for row in c.execute("PRAGMA table_info(stamp_progress)")]
    if "wrong" not in columns:
        c.execute("ALTER TABLE stamp_progress ADD COLUMN wrong INTEGER NOT NULL DEFAULT 0")
    rename_decks(c)
    c.commit()
    return c

if "db_connection" not in st.session_state:
    st.session_state.db_connection = init_db()
CONN = st.session_state.db_connection

def ensure_stamp_progress(user, deck, cards):
    for card in cards:
        CONN.execute("""INSERT OR IGNORE INTO stamp_progress(user, deck, card_id, correct)
                        VALUES(?,?,?,0)""", (user, deck, str(card["id"])))
    CONN.commit()

def remaining_stamp_ids(user, deck):
    return [row["card_id"] for row in CONN.execute(
        "SELECT card_id FROM stamp_progress WHERE user=? AND deck=? AND correct=0",
        (user, deck))]

def mark_stamp(user, deck, card_id, correct):
    CONN.execute("""UPDATE stamp_progress SET correct=?, wrong=wrong+?
                    WHERE user=? AND deck=? AND card_id=?""",
                 (1 if correct else 0, 0 if correct else 1, user, deck, str(card_id)))
    CONN.commit()

def reset_stamp(user, deck):
    CONN.execute("UPDATE stamp_progress SET correct=0 WHERE user=? AND deck=?", (user, deck))
    CONN.commit()

def mistakes_by_card(user, deck):
    """card_id -> (wrong, right), summed over Woordjes (both directions) and Stampen."""
    totals = {}
    if CONN.execute("SELECT name FROM sqlite_master WHERE name='vocabulary_progress'").fetchone():
        for row in CONN.execute("""SELECT card_id, SUM(attempts), SUM(correct) FROM vocabulary_progress
                                   WHERE user=? AND deck=? GROUP BY card_id""", (user, deck)):
            attempts, correct = row[1] or 0, row[2] or 0
            totals[row[0]] = (max(attempts - correct, 0), correct)
    for row in CONN.execute("SELECT card_id, wrong FROM stamp_progress WHERE user=? AND deck=?",
                            (user, deck)):
        wrong, right = totals.get(row[0], (0, 0))
        totals[row[0]] = (wrong + (row[1] or 0), right)
    return totals

def load_package(upload):
    raw = upload.getvalue()
    name = upload.name.lower()
    if name.endswith(".json"):
        data = json.loads(raw.decode("utf-8"))
    elif name.endswith(".csv"):
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        data = {"decks":[{"name":"Imported CSV","cards":[
            {"id":str(i+1),"front":r.get("front",""),"back":r.get("back",""),
             "tags":[x.strip() for x in r.get("tags","").split("|") if x.strip()]}
            for i,r in enumerate(rows)
        ]}]}
    else:
        raise ValueError("Gebruik JSON of CSV.")
    if "decks" not in data:
        raise ValueError("JSON moet een 'decks' array bevatten.")
    if not isinstance(data['decks'], list) or not data['decks']:
        raise ValueError('Het pakket moet minstens één deck bevatten.')
    names = set()
    for item in data['decks']:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not item['name'].strip():
            raise ValueError('Elk deck moet een naam hebben.')
        if item['name'] in names:
            raise ValueError('Decknamen moeten uniek zijn.')
        names.add(item['name'])
        if not isinstance(item.get('cards'), list):
            raise ValueError('Elk deck moet een cards-lijst hebben.')
        ids = set()
        for card in item['cards']:
            if not isinstance(card, dict) or any(not isinstance(card.get(k), str) or not card[k].strip() for k in ('front', 'back')):
                raise ValueError('Elke kaart moet een niet-lege front en back hebben.')
            card['id'] = str(card.get('id') or 'user-' + uuid.uuid4().hex)
            if card['id'] in ids:
                raise ValueError('Kaart-ID’s moeten uniek zijn binnen een deck.')
            ids.add(card['id'])
    return data

def save_package(data):
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")

def save_shared_deck(deck_data):
    CONN.execute("""INSERT INTO shared_decks(name, deck_json, updated_at)
                    VALUES(?,?,?)
                    ON CONFLICT(name) DO UPDATE SET
                    deck_json=excluded.deck_json, updated_at=excluded.updated_at""",
                 (deck_data["name"], json.dumps(deck_data, ensure_ascii=False),
                  datetime.now().isoformat()))
    CONN.commit()

def save_shared_package(data):
    for deck_data in data.get("decks", []):
        save_shared_deck(deck_data)

def cards_for(deck):
    for d in st.session_state.data["decks"]:
        if d["name"] == deck:
            return d.get("cards", [])
    return []

def current_deck():
    names = [d["name"] for d in st.session_state.data["decks"]]
    if not names:
        return None
    if st.session_state.get("deck") not in names:
        st.session_state.deck = names[0]
    return st.session_state.deck

def subject_of(name):
    """'Duits - Lektion 3' -> ('Duits', 'Lektion 3'); names without ' - ' go to Overig."""
    subject, sep, rest = name.partition(" - ")
    return (subject.strip(), rest.strip()) if sep and rest.strip() else (OTHER_SUBJECT, name)

def select_deck(name):
    st.session_state.deck = name

def default_package():
    if BUNDLED_PACKAGE.exists():
        data = json.loads(BUNDLED_PACKAGE.read_text(encoding="utf-8"))
    else:
        data = {
        "schema_version": 1,
        "source": {"generated_by":"ChatGPT","created":datetime.now().isoformat()},
        "decks": [{
            "name":"Demo",
            "description":"Voorbeelddeck",
            "cards":[
                {"id":"demo-1","front":"Wat is spaced repetition?","back":"Een leermethode waarbij je informatie op oplopende intervallen herhaalt.","tags":["leren"]},
                {"id":"demo-2","front":"Wat doet de hippocampus?","back":"Hij speelt een belangrijke rol bij het vormen en consolideren van nieuwe herinneringen.","tags":["biologie"]}
            ],
            "summary":"Dit is een demo. Importeer een door ChatGPT gemaakt JSON-pakket om je eigen cursus te gebruiken."
        }]
        }
    decks_by_name = {d["name"]: d for d in data.get("decks", [])}
    for row in CONN.execute("SELECT deck_json FROM shared_decks"):
        stored_deck = json.loads(row["deck_json"])
        decks_by_name[stored_deck["name"]] = stored_deck
    data["decks"] = [d for name, d in decks_by_name.items() if name not in REMOVED_DECKS]
    return data

if "data" not in st.session_state:
    st.session_state.data = default_package()

if "pending_deck" in st.session_state:
    st.session_state.deck = st.session_state.pop("pending_deck")

with st.sidebar:
    user = st.text_input("Gebruiker", value=st.session_state.get("user", DEFAULT_USER)).strip()
    user = user or DEFAULT_USER
    st.session_state.user = user
    deck = current_deck()
    subjects = {}
    for d in st.session_state.data["decks"]:
        subject, title = subject_of(d["name"])
        subjects.setdefault(subject, []).append((d["name"], title))
    for subject in sorted(subjects, key=lambda s: (s == OTHER_SUBJECT, s.casefold())):
        decks_in_subject = subjects[subject]
        with st.expander(f"📁 {subject}", expanded=any(name == deck for name, _ in decks_in_subject)):
            for name, title in decks_in_subject:
                st.button(title, key=f"deck_{name}", on_click=select_deck, args=(name,),
                          type="primary" if name == deck else "secondary",
                          use_container_width=True)
    st.divider()
    with st.expander("📦 Importeren en exporteren"):
        up = st.file_uploader("Importeer ChatGPT-pakket", type=["json","csv"])
        if up:
            upload_key = f"{up.name}:{hashlib.sha256(up.getvalue()).hexdigest()}"
            if st.session_state.get("last_imported_upload") != upload_key:
                try:
                    imported_data = load_package(up)
                    save_shared_package(imported_data)
                    st.session_state.data = default_package()
                    names = [d["name"] for d in imported_data["decks"]]
                    st.session_state.deck = names[0] if names else None
                    st.session_state.last_imported_upload = upload_key
                    st.success("Pakket geïmporteerd.")
                except Exception as e:
                    st.error(f"Import mislukt: {e}")
        st.download_button("⬇️ Exporteer studiepakket",
                           save_package(st.session_state.data),
                           file_name="studyflash_package.json",
                           mime="application/json")
    st.caption("StudyFlash Local is een onafhankelijke hobby-/prototype-app en niet verbonden aan Studyflash GmbH.")

deck = current_deck()
if not deck:
    st.warning("Geen deck gevonden.")
    st.stop()
cards = cards_for(deck)
screen = st.radio("Scherm", ["🌍 Woordjes","📝 Stampen","📊 Overzicht","✏️ Kaarten"],
                  horizontal=True, key="screen", label_visibility="collapsed")

if screen == "🌍 Woordjes":
    from vocabulary_ui import render
    render(st.session_state.data, deck, user, CONN, save_shared_deck)

if screen == "📝 Stampen":
    ensure_stamp_progress(user, deck, cards)
    stamp_marker = f"{user}:{deck}"
    if st.session_state.get("stamp_marker") != stamp_marker:
        stamp_queue = remaining_stamp_ids(user, deck)
        random.shuffle(stamp_queue)
        st.session_state.stamp_queue = stamp_queue
        st.session_state.stamp_marker = stamp_marker
        st.session_state.stamp_reveal = False
    valid_stamp_ids = {str(c["id"]) for c in cards}
    remaining_ids = set(remaining_stamp_ids(user, deck)) & valid_stamp_ids
    stamp_queue = [cid for cid in st.session_state.get("stamp_queue", []) if cid in remaining_ids]
    for cid in remaining_ids:
        if cid not in stamp_queue:
            stamp_queue.append(cid)
    st.session_state.stamp_queue = stamp_queue
    if not stamp_queue:
        st.success(f"🎉 Stampen klaar: alle {len(cards)} kaarten zijn juist beantwoord.")
        if st.button("Opnieuw stampen"):
            reset_stamp(user, deck)
            st.session_state.stamp_marker = None
            st.rerun()
    else:
        # No text inputs on this screen, so hotkeys cannot swallow typing.
        hotkeys.activate([hotkeys.hk("flip", code="Space", prevent_default=True)], key="stamp_keys")
        card_by_id = {str(c["id"]): c for c in cards}
        q = card_by_id[stamp_queue[0]]
        st.caption(f"Nog {len(remaining_ids)} van {len(cards)}")
        st.markdown(f"### {q['front']}")
        if not st.session_state.get("stamp_reveal",False):
            if (st.button("Toon antwoord (spatiebalk)", type="primary")
                    or hotkeys.pressed("flip", key="stamp_keys")):
                st.session_state.stamp_reveal = True
                st.rerun()
        else:
            st.info(q["back"])
            x,y = st.columns(2)
            if x.button("✓ Juist"):
                mark_stamp(user, deck, q["id"], True)
                stamp_queue.pop(0)
                st.session_state.stamp_queue = stamp_queue
                st.session_state.stamp_reveal = False
                st.rerun()
            if y.button("✗ Fout"):
                mark_stamp(user, deck, q["id"], False)
                stamp_queue.append(stamp_queue.pop(0))
                st.session_state.stamp_queue = stamp_queue
                st.session_state.stamp_reveal = False
                st.rerun()

if screen == "📊 Overzicht":
    totals = mistakes_by_card(user, deck)
    rows = [{"Woord": c["front"], "Vertaling": c["back"],
             "Fout": totals.get(str(c["id"]), (0, 0))[0],
             "Goed": totals.get(str(c["id"]), (0, 0))[1]}
            for c in cards]
    rows = [r for r in rows if r["Fout"] or r["Goed"]]
    if not rows:
        st.info("Nog niets geoefend in dit deck.")
    else:
        rows.sort(key=lambda r: (-r["Fout"], r["Goed"], r["Woord"].casefold()))
        st.caption("Woorden die je het vaakst fout had staan bovenaan (Woordjes en Stampen samen).")
        st.dataframe(rows, use_container_width=True, hide_index=True,
                     height=min(38 + 35 * len(rows), 700))

if screen == "✏️ Kaarten":
    from vocabulary_ui import render_import
    render_import(st.session_state.data, save_shared_deck)

    with st.expander("➕ Nieuwe kaart maken"):
        new_front = st.text_input("Voorkant / vraag", key="new_front")
        new_back = st.text_area("Achterkant / antwoord", key="new_back")
        new_tags = st.text_input("Tags (komma's)", key="new_tags")
        if st.button("Kaart toevoegen", type="primary"):
            if not new_front.strip() or not new_back.strip():
                st.error("Vul zowel de voorkant als de achterkant in.")
            else:
                cards.append({
                    "id": "user-" + uuid.uuid4().hex,
                    "front": new_front.strip(),
                    "back": new_back.strip(),
                    "tags": [x.strip() for x in new_tags.split(",") if x.strip()],
                    "source": "user"
                })
                save_shared_deck(next(d for d in st.session_state.data["decks"] if d["name"] == deck))
                st.success("Kaart toegevoegd.")
                st.rerun()

    with st.expander("✏️ Kaarten bewerken of verwijderen"):
        if cards:
            selected_id = st.selectbox("Kies kaart", [str(c["id"]) for c in cards],
                                       format_func=lambda cid: next(c["front"] for c in cards if str(c["id"]) == cid),
                                       key=f"edit_card_{deck}")
            idx = next(i for i, c in enumerate(cards) if str(c["id"]) == selected_id)
            card = cards[idx]
            with st.container():
                f = st.text_input("Voorkant", card["front"], key=f"f{deck}{selected_id}")
                b = st.text_area("Achterkant", card["back"], key=f"b{deck}{selected_id}")
                tags = st.text_input("Tags (komma's)", ", ".join(card.get("tags",[])), key=f"t{deck}{selected_id}")
                c1, c2 = st.columns(2)
                if c1.button("Opslaan", key=f"s{deck}{selected_id}"):
                    if not f.strip() or not b.strip():
                        st.error("Vul beide kanten in.")
                        st.stop()
                    card["front"], card["back"] = f.strip(),b.strip()
                    card["tags"] = [x.strip() for x in tags.split(",") if x.strip()]
                    save_shared_deck(next(d for d in st.session_state.data["decks"] if d["name"] == deck))
                    st.rerun()
                if c2.button("🗑️ Verwijderen", key=f"d{deck}{selected_id}"):
                    cid = str(card["id"])
                    cards.pop(idx)
                    if CONN.execute("SELECT name FROM sqlite_master WHERE name='vocabulary_progress'").fetchone():
                        CONN.execute("DELETE FROM vocabulary_progress WHERE deck=? AND card_id=?", (deck, cid))
                    CONN.execute("DELETE FROM progress WHERE deck=? AND card_id=?", (deck, cid))
                    CONN.execute("DELETE FROM stamp_progress WHERE deck=? AND card_id=?", (deck, cid))
                    CONN.commit()
                    save_shared_deck(next(d for d in st.session_state.data["decks"] if d["name"] == deck))
                    st.rerun()
    st.caption("Gebruik | voor alternatieven (één is genoeg) en , voor delen die je allemaal moet geven.")
