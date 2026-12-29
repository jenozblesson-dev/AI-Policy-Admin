"""CHK-01 to CHK-05, on small made-up clients."""
import unittest
from datetime import date

from helpers import client, paper, person
from app import checks

OWNERS = [person("Ada Finch", "Director and owner", id="T1-1", share=75),
          person("Ben Moss", "Owner", id="T1-2", share=25)]


def company(**more):
    papers = [paper("Certificate of incorporation"), paper("List of directors"), paper("List of owners"),
              paper("Company register check")]
    return client("Company", people=OWNERS, papers=papers, **more)


def firm(**more):
    c = company(regulated=True, wealth="The firm's own reserves, shown in its yearly accounts.", **more)
    c["papers"].append(paper("Regulator register check"))
    return c


def texts(problems):
    return [p["text"] for p in problems]


class Product(unittest.TestCase):
    def test_a_trust_cannot_hold_an_isa(self):
        self.assertEqual(checks.product(client("Trust", product="Stocks and Shares ISA")),
                         "A trust cannot hold a Stocks and Shares ISA.")

    def test_joint_clients_cannot_hold_a_pension(self):
        self.assertEqual(checks.product(client("Joint clients", product="Personal Pension")),
                         "Joint clients cannot hold a Personal Pension.")

    def test_an_individual_can_hold_an_isa(self):
        self.assertIsNone(checks.product(client(product="Stocks and Shares ISA")))


class SecondRecord(unittest.TestCase):
    def other(self, name, born=date(1980, 1, 2), role="Client"):
        return client(id="T2", people=[person(name, role, id="T2-1", client="T2", born=born)])

    def test_same_date_of_birth_and_a_middle_name_added(self):
        found = checks.second_records(client(), [client(), self.other("Ada Mary Finch")])
        self.assertEqual([f["client"] for f in found], ["T2"])

    def test_same_name_but_another_date_of_birth(self):
        self.assertEqual(checks.second_records(client(), [self.other("Ada Finch", date(1981, 1, 2))]), [])

    def test_same_date_of_birth_but_another_name(self):
        self.assertEqual(checks.second_records(client(), [self.other("Omar Reyes")]), [])

    def test_no_date_of_birth_is_never_a_match(self):
        c = client(people=[person(born=None)])
        self.assertEqual(checks.second_records(c, [self.other("Ada Finch", None)]), [])


class Level(unittest.TestCase):
    good = {"permission": "Active", "rating": "Standard", "pep": False, "sanctions": False}

    def level(self, c, **facts):
        return checks.level(c, self.good | facts)

    def test_all_conditions_true(self):
        self.assertEqual(self.level(firm()), ("Fewer papers", []))

    def test_each_condition_that_fails_gives_the_full_set(self):
        for c, facts in [(company(), {}), (firm(country="Kuwait"), {}), (firm(), {"permission": "Ended on 30 September 2026"}),
                         (firm(), {"permission": None}), (firm(), {"rating": "High"}), (firm(), {"rating": None}),
                         (firm(), {"pep": True}), (firm(), {"sanctions": True}), (firm() | {"wealth": "Money of our clients."}, {})]:
            with self.subTest(country=c["country"], facts=facts):
                result, reasons = self.level(c, **facts)
                self.assertEqual(result, "Full set")
                self.assertEqual(len(reasons), 1)


class Papers(unittest.TestCase):
    def missing(self, c, level="Full set", high=False, pep=False):
        return texts(checks.papers(c, level, wealth_evidence=high or pep))

    def test_nothing_missing(self):
        self.assertEqual(self.missing(client()), [])

    def test_last_valid_day_counts(self):  # CHK-05
        c = client(papers=[paper("Passport", "T1-1", expires=date(2027, 1, 4)),
                           paper("Proof of address", "T1-1", issued=date(2026, 10, 4))])
        self.assertEqual(self.missing(c), [])

    def test_one_day_too_late(self):
        c = client(papers=[paper("Passport", "T1-1", expires=date(2027, 1, 3)),
                           paper("Proof of address", "T1-1", issued=date(2026, 10, 3))])
        self.assertEqual(self.missing(c), ["Ada Finch: passport expired 3 January 2027",
                                           "Ada Finch: proof of address too old (3 October 2026)"])

    def test_a_newer_paper_replaces_an_expired_one(self):
        c = client(papers=[paper("Passport", "T1-1", expires=date(2026, 1, 1)),
                           paper("Driving licence", "T1-1", expires=date(2030, 1, 1)), paper("Proof of address", "T1-1")])
        self.assertEqual(self.missing(c), [])

    def test_each_joint_client_needs_papers(self):
        c = client("Joint clients", people=[person(), person("Ben Moss", id="T1-2")],
                   papers=[paper("Passport", "T1-1", expires=date(2031, 1, 1)), paper("Proof of address", "T1-1")])
        self.assertEqual(self.missing(c), ["Ben Moss: photo ID missing", "Ben Moss: proof of address missing"])

    def test_owner_with_exactly_25_percent_needs_no_id(self):
        self.assertEqual(self.missing(company()), ["Ada Finch: photo ID missing", "Ada Finch: proof of address missing"])

    def test_fewer_papers_leaves_out_the_owners_only(self):
        self.assertEqual(self.missing(firm(), "Fewer papers"), [])
        c = firm()
        c["papers"] = [p for p in c["papers"] if p["kind"] != "Company register check"]
        self.assertEqual(self.missing(c, "Fewer papers"), ["Company register check missing"])

    def test_old_register_check(self):
        c = firm()
        c["papers"][-1]["issued"] = date(2026, 9, 1)
        self.assertEqual(self.missing(c, "Fewer papers"),
                         ["Regulator register check too old (1 September 2026)"])

    def test_birth_certificate_only_for_a_child_beneficiary(self):
        for born, role, expected in [(date(2015, 6, 1), "Beneficiary", []),
                                     (date(2009, 1, 5), "Beneficiary", []),
                                     (date(2009, 1, 4), "Beneficiary", ["Ada Finch: photo ID missing"]),
                                     (date(2015, 6, 1), "Trustee", ["Ada Finch: photo ID missing"])]:
            c = client("Trust", people=[person(role=role, born=born)],
                       papers=[paper("Trust deed"), paper("Birth certificate", "T1-1"), paper("Proof of address", "T1-1")])
            with self.subTest(born=born, role=role):
                self.assertEqual(self.missing(c), expected)

    def test_source_of_wealth_evidence_for_high_and_pep(self):
        for facts in ({"high": True}, {"pep": True}):
            self.assertEqual(self.missing(client(), **facts), ["Source of wealth evidence missing"])

    def test_missing_details(self):
        c = client(people=[person(born=None, nationality=None)], amount=None, wealth="Not given yet.")
        self.assertEqual(texts(checks.details(c)),
                         ["Ada Finch: date of birth missing", "Ada Finch: nationality missing",
                          "Amount missing", "Source of wealth missing"])


if __name__ == "__main__":
    unittest.main()
