"""What the app keeps on this laptop, in one SQLite file: the nightly checks, the work list, the judgements that people made on the source of wealth, the reviews, the decisions and the record."""
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from app import llm, record

TABLES = """
CREATE TABLE IF NOT EXISTS nightly_checks (id INTEGER PRIMARY KEY, at TEXT NOT NULL, day TEXT UNIQUE, clients INTEGER NOT NULL, notes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS work_list (client TEXT PRIMARY KEY, name TEXT, reasons TEXT NOT NULL, last_rating TEXT, next_review TEXT,
    status TEXT NOT NULL, approver TEXT, place INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS kept_judgements (client TEXT PRIMARY KEY, code TEXT NOT NULL, judgement TEXT NOT NULL, reason TEXT, by TEXT NOT NULL, "on" TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY, client TEXT NOT NULL, started_by TEXT NOT NULL, state TEXT NOT NULL, finished INTEGER NOT NULL DEFAULT 0, problem TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_unfinished_review ON reviews (client) WHERE finished = 0;
CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY, review INTEGER NOT NULL, client TEXT NOT NULL, at TEXT NOT NULL, day TEXT NOT NULL, choice TEXT NOT NULL,
    status TEXT NOT NULL, who TEXT NOT NULL, reason TEXT NOT NULL, notes TEXT NOT NULL, rating TEXT NOT NULL, next_review TEXT, record TEXT, matches TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS decisions_no_change BEFORE UPDATE ON decisions BEGIN SELECT RAISE(ABORT, 'a choice cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT, 'a choice cannot be deleted'); END;
CREATE TABLE IF NOT EXISTS match_marks (id INTEGER PRIMARY KEY, client TEXT NOT NULL, who TEXT NOT NULL, entry TEXT NOT NULL, result TEXT NOT NULL, was TEXT NOT NULL,
    by TEXT NOT NULL, reason TEXT NOT NULL, record TEXT NOT NULL, entry_code TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS second_checks (decision INTEGER PRIMARY KEY, by TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS added_papers (id TEXT PRIMARY KEY, client TEXT NOT NULL, review INTEGER NOT NULL, person TEXT, kind TEXT NOT NULL, issued TEXT, expires TEXT, file TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS new_cases (client TEXT PRIMARY KEY, pass_number INTEGER NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS new_files (client TEXT NOT NULL, paper TEXT NOT NULL, file TEXT NOT NULL, code TEXT NOT NULL, PRIMARY KEY (client, paper));
CREATE TABLE IF NOT EXISTS new_calls (id INTEGER PRIMARY KEY, client TEXT NOT NULL, pass_number INTEGER NOT NULL, day TEXT NOT NULL, new_business TEXT, aml_team TEXT, called TEXT, recorded_by TEXT);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
""" + record.TABLE
TO_REVIEW, ASK, APPROVED, REJECTED = "To review", "Waiting for papers", "Approved", "Rejected"
AUTO, WAITING, NOT_JUDGED = "Approved automatically", "Waiting for decision", "Waiting for the source of wealth"
STILL_OPEN = (None, ASK, WAITING)  # the last choice of a review that a person can still decide on
LAST_PLACE = 9
REPLACED = -1  # reviews.finished: New clients passed the case on again, so this review and its decision no longer count
BY_ITSELF = "New clients"  # reviews.started_by: nobody in the AML team started this review
ASKED = "Asked for"  # in the notes of a decision: what New clients must bring
NEW = "new-client-papers"  # the folder beside the database, for the files from New clients
ADDED = "added-papers"  # the folder beside the database, for the papers that New Business added


def _now():
    return datetime.now().isoformat(timespec="milliseconds")


def _decision(row):
    return dict(row) | {"notes": json.loads(row["notes"]), "matches": json.loads(row["matches"])}


def new_state(client):
    """A review before its first step."""
    return {"client": client, "done": [], "not_done": {}, "second": [], "readings": [], "differences": [], "matches": [],
            "note_gives_order": None, "wealth": None, "facts": None, "wealth_code": None, "fixed": None, "report": None, "extras": [], "rounds": [], "changes": [], "findings_seen": 0, "seconds": 0, "model": llm.MODEL}


class Replaced(Exception):
    """The review no longer counts, so the agent stops working on it."""


def _text(day):
    return day.isoformat() if day else None


class Store:
    def __init__(self, file):
        self.file = Path(file)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db, db:
            db.executescript(TABLES)
            if "read_by" not in [column["name"] for column in db.execute("PRAGMA table_info(added_papers)")]:  # a database from before 26 December 2026
                db.execute("ALTER TABLE added_papers ADD COLUMN read_by TEXT")
            # Cases that were rejected before the page "Calls" was there. Later ones get their line at once
            db.execute("""INSERT INTO new_calls (client, pass_number, day) SELECT c.client, c.pass_number, d.day FROM new_cases c
                          JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE review = (SELECT MAX(id) FROM reviews WHERE client = c.client AND finished >= 0))
                          WHERE d.status = ? AND c.client NOT IN (SELECT client FROM new_calls)""", (REJECTED,))

    def _open(self):
        db = sqlite3.connect(self.file, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def save_check(self, at, day, rows, notes):
        """Saves one nightly check and its work list. day is the day that a daily check is for, or None when a person started it.

        Returns False, and changes nothing, when the daily check of that day is already there.
        """
        with closing(self._open()) as db, db:
            try:
                db.execute("INSERT INTO nightly_checks (at, day, clients, notes) VALUES (?, ?, ?, ?)", (at.isoformat(timespec="seconds"), _text(day), len(rows), json.dumps(notes)))
            except sqlite3.IntegrityError:
                return False
            db.execute("DELETE FROM work_list WHERE status = ?", (TO_REVIEW,))  # an open review keeps its row
            db.execute("UPDATE work_list SET reasons = '[]'")  # an open review shows only the reasons that are still true
            for row in rows:
                db.execute("""INSERT INTO work_list (client, name, reasons, last_rating, next_review, status, approver, place) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                              ON CONFLICT (client) DO UPDATE SET reasons = excluded.reasons, place = excluded.place, next_review = excluded.next_review""",
                           (row["client"], row["name"], json.dumps(row["reasons"]), row["last_rating"], _text(row["next_review"]), TO_REVIEW, row["approver"], row["place"]))
        return True

    def nightly_checks(self):
        """Every check, the newest first."""
        with closing(self._open()) as db:
            return [dict(row) | {"notes": json.loads(row["notes"])} for row in db.execute("SELECT * FROM nightly_checks ORDER BY id DESC")]

    def work_list(self):
        with closing(self._open()) as db:
            rows = db.execute("SELECT * FROM work_list ORDER BY place, next_review IS NULL, next_review, client").fetchall()
        return [dict(row) | {"reasons": json.loads(row["reasons"]), "next_review": date.fromisoformat(row["next_review"]) if row["next_review"] else None} for row in rows]

    def open_review(self, client, name, last_rating, next_review, approver, status):
        """Gives a client one row with an open review. Its reasons stay, if it was on the list."""
        with closing(self._open()) as db, db:
            db.execute("""INSERT INTO work_list (client, name, reasons, last_rating, next_review, status, approver, place) VALUES (?, ?, '[]', ?, ?, ?, ?, ?)
                          ON CONFLICT (client) DO UPDATE SET status = excluded.status, approver = excluded.approver""",
                       (client, name, last_rating, _text(next_review), status, approver, LAST_PLACE))

    def set_status(self, client, status, approver=None, review=None):
        """With the number of a review: not when that review was replaced in this moment."""
        with closing(self._open()) as db, db:
            db.execute("UPDATE work_list SET status = ?, approver = COALESCE(?, approver) WHERE client = ? AND (? IS NULL OR EXISTS (SELECT 1 FROM reviews WHERE id = ? AND finished >= 0))", (status, approver, client, review, review))

    def kept_judgement(self, client):
        """The last judgement of a person on the source of wealth, or None. code tells for which words and papers it was made (wealth.py)."""
        with closing(self._open()) as db:
            row = db.execute("SELECT * FROM kept_judgements WHERE client = ?", (client,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _keep(db, client, kept):
        db.execute("INSERT OR REPLACE INTO kept_judgements VALUES (?, ?, ?, ?, ?, ?, ?)", (client, *(kept[name] for name in ("code", "judgement", "reason", "by", "on", "amount"))))

    def keep_judgement(self, client, kept):
        with closing(self._open()) as db, db:
            self._keep(db, client, kept)

    def start_review(self, client, started_by, state, who=None):
        """The number of the new review, or of the one that is not finished yet. started_by is a sign-in name, and who is what the record shows."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM reviews WHERE client = ? AND finished = 0", (client,)).fetchone()
            if row:
                db.execute("UPDATE reviews SET problem = NULL WHERE id = ?", (row["id"],))
                return row["id"]
            number = db.execute("INSERT INTO reviews (client, started_by, state) VALUES (?, ?, ?)", (client, started_by, json.dumps(state))).lastrowid
            record.add(db, _now(), client, number, None, "Review started", who or started_by, {})
            return number

    def save_step(self, review, state, number, step, who, details, finished):
        """Saves the state after a step together with its entry in the record, so both are there or neither."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("UPDATE reviews SET state = ?, finished = ? WHERE id = ? AND finished = 0", (json.dumps(state, ensure_ascii=False), int(finished), review)).rowcount:
                raise Replaced
            record.add(db, _now(), state["client"], review, number, step, who, details)

    def review(self, number):
        with closing(self._open()) as db:
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (number,)).fetchone()
        return dict(row) | {"state": {"changes": []} | json.loads(row["state"])} if row else None  # an older review has no list of changes

    def last_review(self, client, finished=True):
        """The newest review of a client. With finished=False, also one that the agent is still working on."""
        with closing(self._open()) as db:
            row = db.execute("SELECT id FROM reviews WHERE client = ? AND finished >= ? ORDER BY id DESC LIMIT 1", (client, int(finished))).fetchone()
        return self.review(row["id"]) if row else None

    def unfinished_reviews(self):
        """The numbers of the reviews to go on with. A review that stopped because of a problem waits for a person."""
        with closing(self._open()) as db:
            return [row["id"] for row in db.execute("SELECT id FROM reviews WHERE finished = 0 AND problem IS NULL ORDER BY id")]

    def stop_review(self, number, problem):
        with closing(self._open()) as db, db:
            db.execute("UPDATE reviews SET problem = ? WHERE id = ? AND finished = 0", (problem, number))

    def decisions(self, number):
        """The choices that people made on one review, the first one first."""
        with closing(self._open()) as db:
            return [_decision(row) for row in db.execute("SELECT * FROM decisions WHERE review = ? ORDER BY id", (number,))]

    def closed(self):
        """The last approval or rejection of each client."""
        with closing(self._open()) as db:
            rows = db.execute("SELECT * FROM decisions WHERE id IN (SELECT MAX(d.id) FROM decisions d JOIN reviews r ON r.id = d.review WHERE d.status <> ? AND r.finished = 1 GROUP BY d.client)", (ASK,)).fetchall()
        return {row["client"]: _decision(row) for row in rows if row["status"] != WAITING}  # an approval that was opened again does not count

    def last_choice(self, client):
        """The last choice about a client in any review, or None."""
        with closing(self._open()) as db:
            row = db.execute("SELECT * FROM decisions WHERE client = ? ORDER BY id DESC LIMIT 1", (client,)).fetchone()
        return _decision(row) if row else None

    def automatic_approvals(self):
        """Every automatic approval. The first, and then every fifth one after it, needs a second check by a person."""
        with closing(self._open()) as db:
            rows = db.execute("""SELECT d.*, r.state, c.by AS checked_by, (SELECT MAX(id) FROM decisions WHERE review = d.review) = d.id AND r.finished = 1 AS counts
                                 FROM decisions d JOIN reviews r ON r.id = d.review LEFT JOIN second_checks c ON c.decision = d.id WHERE d.status = ? ORDER BY d.id""", (AUTO,)).fetchall()
        return [{"id": row["id"], "review": row["review"], "client": row["client"], "day": date.fromisoformat(row["day"]), "next_review": date.fromisoformat(row["next_review"]),
                 "title": json.loads(row["state"])["report"][0]["lines"][0]["finding"], "opened_again": not row["counts"],
                 "second_check": f"done by {row['checked_by']}" if row["checked_by"] else "needed" if place % 5 == 0 else None} for place, row in enumerate(rows)]

    def save_second_check(self, approval, who, reason):
        """approval is an item of automatic_approvals. Returns False when somebody else was first."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("INSERT OR IGNORE INTO second_checks VALUES (?, ?, ?)", (approval["id"], who, reason)).rowcount == 0:
                return False
            record.add(db, _now(), approval["client"], approval["review"], None, "Second check done", who, {"result": {"reason": reason}})
            return True

    @staticmethod
    def _is_open(db, client, number, choices, changes, after=STILL_OPEN):
        """True when this is still the newest review of the client, without a newer choice or change by somebody else. after is what the last choice may be."""
        newest = db.execute("SELECT id, finished, state FROM reviews WHERE client = ? AND finished >= 0 ORDER BY id DESC LIMIT 1", (client,)).fetchone()
        made = [row["status"] for row in db.execute("SELECT status FROM decisions WHERE review = ? ORDER BY id", (number,))]
        return newest is not None and newest["id"] == number and newest["finished"] == 1 and len(made) == choices and (made[-1] if made else None) in after and len(json.loads(newest["state"]).get("changes", [])) == changes

    def marks(self, client):
        """What people decided about the matches of a client, the newest last."""
        with closing(self._open()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM match_marks WHERE client = ? ORDER BY id", (client,))]

    def folder_of(self, file, folder):
        """Where this paper of a client is: in our own folder when New Business added it, and otherwise in the folder of the client papers."""
        return self.file.parent if file.startswith((ADDED + "/", NEW + "/")) else folder

    # ---- the cases from New clients (newclients.py) ----

    def cases(self, client=None):
        """Each case with its files, and with the last choice of its newest review that counts: status, decision and notes. All from one moment."""
        with closing(self._open()) as db:
            db.execute("BEGIN")
            rows = db.execute("""SELECT c.client, c.body, r.id AS review, d.status, d.id AS decision, d.notes FROM new_cases c
                                 LEFT JOIN reviews r ON r.id = (SELECT MAX(id) FROM reviews WHERE client = c.client AND finished >= 0)
                                 LEFT JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE review = r.id) AND r.finished = 1
                                 WHERE ? IS NULL OR c.client = ? ORDER BY c.client""", (client, client)).fetchall()
            files = {}
            for row in db.execute("SELECT * FROM new_files"):
                files.setdefault(row["client"], {})[row["paper"]] = {"file": row["file"], "code": row["code"]}
        return [dict(row) | {"body": json.loads(row["body"]), "files": files.get(row["client"], {})} for row in rows]

    def case(self, client):
        return next(iter(self.cases(client)), None)

    def take_case(self, body, day):
        """Saves a case with a higher pass number than before, and nothing else. day is today, for a rejection that stands and needs a new call. The earlier reviews no longer count. Only a rejection stays, until a person opens the review again."""
        client, number = body["client_id"], body["pass_number"]
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            held = db.execute("SELECT pass_number FROM new_cases WHERE client = ?", (client,)).fetchone()
            if held and held["pass_number"] >= number:
                return
            newest = db.execute("""SELECT (SELECT status FROM decisions WHERE review = r.id ORDER BY id DESC LIMIT 1) AS status FROM reviews r
                                   WHERE client = ? AND finished >= 0 ORDER BY id DESC LIMIT 1""", (client,)).fetchone()
            db.execute("DELETE FROM work_list WHERE client = ?", (client,))
            if not newest or newest["status"] != REJECTED:
                db.execute("UPDATE reviews SET finished = ? WHERE client = ?", (REPLACED, client))
            db.execute("INSERT OR REPLACE INTO new_cases VALUES (?, ?, ?, ?)", (client, number, json.dumps(body, ensure_ascii=False), _now()))
            again = "Passed on by New clients" if number == 1 else "Passed on again by New clients"
            record.add(db, _now(), client, None, None, again, BY_ITSELF, {})
            if newest and newest["status"] == REJECTED:
                self._list(db, client, body, [again], TO_REVIEW)
                self._want_a_call(db, client, number, day)
            self._start_when_complete(db, client)

    def take_file(self, client, paper, file, code):
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO new_files VALUES (?, ?, ?, ?)", (client, paper, file, code))
            self._start_when_complete(db, client)

    # A call of the Head of New Business with the AML team (calls.py). A line without "called" is still wanted

    @staticmethod
    def _want_a_call(db, client, pass_number, day):
        db.execute("INSERT INTO new_calls (client, pass_number, day) VALUES (?, ?, ?)", (client, pass_number, day.isoformat() if isinstance(day, date) else day))

    def calls_wanted(self):
        """The newest wanted call of each client, with the case. day is the first day on which it was asked for."""
        with closing(self._open()) as db:
            rows = db.execute("""SELECT MAX(w.id) AS id, w.client, MIN(w.day) AS day, c.body FROM new_calls w JOIN new_cases c ON c.client = w.client
                                 WHERE w.called IS NULL GROUP BY w.client ORDER BY MAX(w.id)""").fetchall()
        return [dict(row) | {"body": json.loads(row["body"])} for row in rows]

    def call_wanted(self, client):
        return next((one for one in self.calls_wanted() if one["client"] == client), None)

    def last_call(self, client):
        with closing(self._open()) as db:
            row = db.execute("SELECT * FROM new_calls WHERE client = ? AND called IS NOT NULL ORDER BY id DESC LIMIT 1", (client,)).fetchone()
        return dict(row) if row else None

    def save_call(self, client, newest, call, who):
        """One call settles all that is wanted for this client. Returns False, and saves nothing, when newest is no longer the newest."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT MAX(id) AS id FROM new_calls WHERE client = ? AND called IS NULL", (client,)).fetchone()["id"] != newest:
                return False
            db.execute("UPDATE new_calls SET new_business = ?, aml_team = ?, called = ?, recorded_by = ? WHERE client = ? AND called IS NULL",
                       (call["new_business"], call["aml_team"], call["called"], who, client))
            record.add(db, _now(), client, None, None, "Call recorded", who, {"input": {"from New Business": call["new_business"], "from the AML team": call["aml_team"], "day and time": call["called"]}})
            return True

    @staticmethod
    def _list(db, client, body, reasons, status):
        db.execute("INSERT OR REPLACE INTO work_list (client, name, reasons, last_rating, next_review, status, approver, place) VALUES (?, ?, ?, NULL, NULL, ?, NULL, ?)",
                   (client, body["client"]["client_name"], json.dumps(reasons), status, LAST_PLACE))

    def _start_when_complete(self, db, client):
        """Starts the review of a case by itself, once for each pass, when the last file is here."""
        body = json.loads(db.execute("SELECT body FROM new_cases WHERE client = ?", (client,)).fetchone()["body"])
        here = {row["paper"] for row in db.execute("SELECT paper FROM new_files WHERE client = ?", (client,))}
        if any(p["paper_id"] not in here for p in body["papers"]) or db.execute("SELECT 1 FROM reviews WHERE client = ? AND finished >= 0", (client,)).fetchone():
            return
        number = db.execute("INSERT INTO reviews (client, started_by, state) VALUES (?, ?, ?)", (client, BY_ITSELF, json.dumps(new_state(client)))).lastrowid
        record.add(db, _now(), client, number, None, "Review started", BY_ITSELF, {})
        self._list(db, client, body, ["New client"], "Agent working")

    def note_once(self, client, step, who, details):
        """One entry in the record, and not again when the same thing is tried every minute."""
        if not any(e["step"] == step and e.get("input") == details["input"] for e in self.record(client)):
            self.note(client, None, step, who, details)

    def added_papers(self):
        """The papers that New Business added, for each client, with the same fields as a paper in the client records."""
        found = {}
        with closing(self._open()) as db:
            for row in db.execute("SELECT id, client, person, kind, issued, expires, file, read_by FROM added_papers ORDER BY review, id"):
                dates = {name: date.fromisoformat(row[name]) if row[name] else None for name in ("issued", "expires")}
                found.setdefault(row["client"], []).append(dict(row) | dates | {"read_by": json.loads(row["read_by"]) if row["read_by"] else None})
        return found

    def save_change(self, number, changes, choices, state, finished, status, approver, step, who, details, mark=None, judged=False, paper=None):
        """Saves a correction or an added paper with its entry in the record. Returns False, and saves nothing, when somebody else was first.

        judged is True when a person judged the source of wealth, or corrected it. The judgement is kept only when the review is decided (save_decision).
        Until then the older one counts no more, so a new review cannot pass by what this person said."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not self._is_open(db, state["client"], number, choices, changes):
                return False
            db.execute("UPDATE reviews SET state = ?, finished = ? WHERE id = ?", (json.dumps(state, ensure_ascii=False), int(finished), number))
            db.execute("UPDATE work_list SET status = ?, approver = ? WHERE client = ?", (status, approver, state["client"]))
            if mark:
                db.execute(f"INSERT INTO match_marks ({', '.join(mark)}) VALUES ({', '.join('?' * len(mark))})", list(mark.values()))
            if judged:
                db.execute("UPDATE kept_judgements SET code = '' WHERE client = ?", (state["client"],))
            if paper:
                row = paper | {"review": number, "issued": _text(paper["issued"]), "expires": _text(paper["expires"]), "read_by": json.dumps(paper["read_by"], ensure_ascii=False) if paper.get("read_by") else None}
                db.execute(f"INSERT INTO added_papers ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            record.add(db, _now(), state["client"], number, None, step, who, details)
            return True

    def save_decision(self, number, seen, changes, made, after=STILL_OPEN, listed=None, kept=None):
        """Saves a choice with its entry in the record. Returns False, and saves nothing, when somebody else was first.

        listed is the row for the work list, when the choice opens a review again: (name, last rating, next review, approver).
        kept is the judgement on the source of wealth that the next review can use."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not self._is_open(db, made["client"], number, seen, changes, after):
                return False
            at = _now()
            row = made | {"review": number, "at": at, "notes": json.dumps(made["notes"], ensure_ascii=False), "matches": json.dumps(made["matches"])}
            db.execute(f"INSERT INTO decisions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            record.add(db, at, made["client"], number, None, f"Decision: {made['choice']}", made["who"], {
                "status": made["status"], "next_review": made["next_review"], "result": {"reason": made["reason"], "how each finding was settled": made["notes"], "rating": made["rating"]}})
            if kept:
                self._keep(db, made["client"], kept)
            if made["status"] == REJECTED and (case := db.execute("SELECT pass_number FROM new_cases WHERE client = ?", (made["client"],)).fetchone()):
                self._want_a_call(db, made["client"], case["pass_number"], made["day"])
            if made["status"] == ASK:
                db.execute("UPDATE work_list SET status = ? WHERE client = ?", (ASK, made["client"]))
            else:
                db.execute("DELETE FROM work_list WHERE client = ?", (made["client"],))
            if listed:
                name, last_rating, next_review, approver = listed
                db.execute("INSERT INTO work_list (client, name, reasons, last_rating, next_review, status, approver, place) VALUES (?, ?, '[]', ?, ?, ?, ?, ?)",
                           (made["client"], name, last_rating, _text(next_review), made["status"], approver, LAST_PLACE))
            return True

    def _setting(self, name, at_the_start):
        with closing(self._open()) as db:
            row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return (row["value"] if row else at_the_start) == "yes"

    def _set(self, name, value, step, who):
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, "yes" if value else "no"))
            record.add(db, _now(), "", None, None, step, who, {})

    def mlro_away(self):
        return self._setting("mlro away", "no")

    def set_mlro_away(self, away, who):
        self._set("mlro away", away, "The MLRO was marked as away" if away else "The MLRO was marked as back", who)

    def automatic(self):
        """Whether clean reviews are approved automatically. It is on at the start."""
        return self._setting("automatic approval", "yes")

    def set_automatic(self, on, who):
        self._set("automatic approval", on, f"Automatic approval was switched {'on' if on else 'off'}", who)

    def note(self, client, review, step, who, details):
        """One entry in the record that changes nothing else."""
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record.add(db, _now(), client, review, None, step, who, details)

    def record(self, client=None, review=None):
        with closing(self._open()) as db:
            return record.entries(db, client, review)

    def first_changed_entry(self):
        with closing(self._open()) as db:
            return record.first_changed(db)
