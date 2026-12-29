"""A small stand-in for the onboarding tool. It gives what onboarding's list `ready-for-core-admin` will
give: one line for each client whose application was approved. It is a file of its own, and the list starts empty."""
import sqlite3

from app import refusals
from app.exact import from_pence, to_pence
from app.rules import rule
from app.stand_in import StandIn

# Application PA-05 of onboarding's practice set
COMPANY = {"client_id": "FW3001", "client_name": "Greyfold Pumps Ltd", "client_type": "Company", "product": "Investment Account", "main_contact": "Anselm Greyfold",
           "email": "anselm.greyfold@mail.example", "phone": "07700 900405"}
PEOPLE = (("Anselm Greyfold", "Director and owner", "1968-03-09"), ("Bridget Sallowby", "Director and owner", "1975-11-15"), ("Corey Penwick", "Owner", "1988-06-01"))


class Onboarding:
    def __init__(self, file):
        self.database = StandIn(file, lambda: "Onboarding does not answer.")  # no page asks it, and only new accounts wait
        try:
            self.database.make("""CREATE TABLE IF NOT EXISTS ready_for_core_admin (client_id TEXT, product TEXT, opened TEXT, option TEXT, first_payment INTEGER, opening_charge INTEGER,
                PRIMARY KEY (client_id, product, opened))""")
        except sqlite3.Error as problem:
            refusals.note(refusals.STAND_IN, problem)  # the next look at the list says it again

    def ready_for_core_admin(self):
        return [row | {"first_payment": from_pence(row["first_payment"]), "opening_charge": row["opening_charge"] and from_pence(row["opening_charge"])}
                for row in self.database.rows("SELECT * FROM ready_for_core_admin ORDER BY opened, client_id")]

    def add(self, client_id, product, opened, option, first_payment, opening_charge):
        with self.database.change() as db:
            db.execute("INSERT OR IGNORE INTO ready_for_core_admin VALUES (?, ?, ?, ?, ?, ?)",
                       [client_id, product, f"{opened}", option, to_pence(first_payment), opening_charge and to_pence(opening_charge)])

    def open_practice_company(self, crm, day, option="Steady"):
        """For the test copy: what the CRM and the list hold after onboarding has opened the account of PA-05."""
        crm.add_practice_client(COMPANY, PEOPLE)
        self.add(COMPANY["client_id"], COMPANY["product"], day, option, 40000, rule("company_opening", day))
