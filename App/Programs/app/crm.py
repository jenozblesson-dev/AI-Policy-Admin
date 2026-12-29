"""A small stand-in for the CRM. It gives what the CRM's link gives: the client, linked people,
contact details, support notes, permissions, pauses, and "open complaint: yes or no".

It is a practice copy in its own file, made once from the client files. Those files are only read. The AML columns
(last review, last rating, staff note) are not named here, so they never enter this tool.
"""
import sqlite3
from datetime import date
from pathlib import Path

from app import refusals
from app.rules import rule
from app.stand_in import NoAnswer, StandIn
from app.starting import day_text, sheet

PROJECTS = Path(__file__).resolve().parent.parent.parent
AML_DATA = PROJECTS / "AML reviews" / "data"
COMPLAINTS_DATA = PROJECTS / "Shared" / "Clients"

CLIENT = {"Client ID": "client_id", "Client name": "client_name", "Client type": "client_type", "Product": "product"}
CONTACT = {"Client ID": "client_id", "Main contact": "main_contact", "Email address": "email", "Phone number": "phone"}
PERSON = {"Person ID": "person_id", "Client ID": "client_id", "Role": "role", "Full name": "full_name", "Date of birth": "date_of_birth"}
TABLES = (
    """CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, client_name TEXT, client_type TEXT, product TEXT, main_contact TEXT,
        email TEXT, email_changed_on TEXT, email_before TEXT, phone TEXT, phone_changed_on TEXT, phone_before TEXT,
        letters_paused_until TEXT, open_complaint INTEGER NOT NULL DEFAULT 0)""",
    "CREATE TABLE IF NOT EXISTS people (person_id TEXT PRIMARY KEY, client_id TEXT, role TEXT, full_name TEXT, date_of_birth TEXT)",
    # A note or a permission counts after Client Care has confirmed it
    "CREATE TABLE IF NOT EXISTS support_notes (row INTEGER PRIMARY KEY, client_id TEXT, what_we_do TEXT, confirmed INTEGER)",
    "CREATE TABLE IF NOT EXISTS permissions (row INTEGER PRIMARY KEY, client_id TEXT, full_name TEXT, kind TEXT, confirmed INTEGER)",
)


def _rows(file, name, columns):
    return [{ours: day_text(row[theirs]) for theirs, ours in columns.items()} for row in sheet(name, file)]


class Crm:
    def __init__(self, file, silent):
        """silent() gives the words for a page when the CRM does not answer. The tool opens also then."""
        self.database = StandIn(file, silent)
        try:
            self.database.make(*TABLES)
            self._copy_once()
        except (sqlite3.Error, NoAnswer) as problem:
            refusals.note(refusals.STAND_IN, problem)  # each question says it again

    def problem(self):
        """The message when the CRM does not answer now, or None."""
        return self.database.problem("clients")

    def _copy_once(self):
        if self.database.rows("SELECT 1 FROM clients LIMIT 1"):
            return
        records, extra = AML_DATA / "client-records.xlsx", COMPLAINTS_DATA / "extra-clients.xlsx"
        clients = _rows(records, "Clients", CLIENT) + _rows(extra, "Clients", CLIENT)
        contacts = {row["client_id"]: row for row in _rows(COMPLAINTS_DATA / "client-contacts.xlsx", "Contacts", CONTACT)}
        people = _rows(records, "People", PERSON) + _rows(extra, "People", PERSON)
        with self.database.change() as db:
            for part, rows in (("clients", [row | contacts[row["client_id"]] for row in clients]), ("people", people)):
                for row in rows:
                    db.execute(f"INSERT INTO {part} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            # Leonard Ashcombe asked for large print on 9 November 2026. The CRM prepares this note, and Client Care has not confirmed it yet
            db.execute("INSERT INTO support_notes (client_id, what_we_do, confirmed) VALUES ('FW2002', 'Letters in large print', 0)")

    def clients(self):
        return {row["client_id"]: row for row in self.database.rows("SELECT * FROM clients ORDER BY client_id")}

    def client(self, client_id):
        return next(iter(self.database.rows("SELECT * FROM clients WHERE client_id = ?", [client_id])), None)

    def names(self):
        """The full names of all clients and the people around them."""
        return [row["full_name"] for row in self.database.rows("SELECT full_name FROM people")]

    def add_practice_client(self, client, people):
        """For the test copy: a client that the CRM would know after an application."""
        with self.database.change() as db:
            db.execute(f"INSERT OR IGNORE INTO clients ({', '.join(client)}) VALUES ({', '.join('?' * len(client))})", list(client.values()))
            for no, (name, role, born) in enumerate(people, 1):
                db.execute("INSERT OR IGNORE INTO people VALUES (?, ?, ?, ?, ?)", [f"{client['client_id']}-{no}", client["client_id"], role, name, born])

    def take_new_client(self, client_id, product, client, people):
        """The details of a client from the section "New clients". The CRM knows them already, and this stand-in learns them here."""
        with self.database.change() as db:
            db.execute("INSERT OR IGNORE INTO clients (client_id) VALUES (?)", [client_id])
            for name, value in {"product": product, **client}.items():
                db.execute(f"UPDATE clients SET {name} = ? WHERE client_id = ?", [value, client_id])
            db.execute("DELETE FROM people WHERE client_id = ?", [client_id])
            for who in people:
                db.execute("INSERT INTO people (person_id, client_id, role, full_name, date_of_birth) VALUES (?, ?, ?, ?, ?)", [who["person_id"], client_id, who["role"], who["full_name"], who["date_of_birth"]])

    def people(self, client_id):
        return self.database.rows("SELECT * FROM people WHERE client_id = ? ORDER BY person_id", [client_id])

    @staticmethod
    def changed_lately(day, today):
        """A phone number or email address that changed a short time ago is not trusted yet (rule contact_details_new_for_days)."""
        return bool(day) and (today - date.fromisoformat(day)).days <= rule("contact_details_new_for_days", today)

    def permission(self, client_id, full_name):
        """A permission or power of attorney that Client Care has confirmed."""
        rows = self.database.rows("SELECT * FROM permissions WHERE client_id = ? AND full_name = ? AND confirmed", [client_id, full_name])
        return rows[0] if rows else None

    def support_notes(self, client_id):
        """Also those that Client Care has not confirmed yet."""
        return self.database.rows("SELECT * FROM support_notes WHERE client_id = ?", [client_id])

    def permissions(self, client_id):
        return self.database.rows("SELECT * FROM permissions WHERE client_id = ?", [client_id])

    def waiting_permissions(self, client_id):
        return self.database.rows("SELECT * FROM permissions WHERE client_id = ? AND NOT confirmed", [client_id])
