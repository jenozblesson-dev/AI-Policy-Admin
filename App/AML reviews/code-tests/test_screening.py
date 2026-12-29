"""SCN-01, 02, 03 and 05: comparing names with the two lists."""
import unittest
from datetime import date

from helpers import LISTS, client, person
from app import names, records, screening

LISTED = records.load_lists(LISTS)


def entry(name="Anton Brandt", **more):
    return {"id": "S-900", "list": "Sanctions", "name": name, "others": [], "born": date(1966, 7, 2),
            "nationality": "Austria", "outside_uk": None, "role": None, "link": None} | more


def screen(who, lists=LISTED):
    return [(m["id"], m["suggestion"]) for m in screening.screen(client(people=[who]), lists)]


class SimilarNames(unittest.TestCase):
    def test_small_changes_are_similar(self):
        for one, other in [("Viktor Dressen", "Victor Dresen"), ("Zoë Brännström", "Zoe Brannstrom"),
                           ("Amina Karroubi-Lane", "Amina Karroubi"), ("Sir Alastair Penhallow", "ALASTAIR PENHALLOW"),
                           ("Peter Osei-Wright", "Peter Osei Wright"), ("Dressen Viktor", "Viktor Dressen")]:
            with self.subTest(one=one, other=other):
                self.assertTrue(names.similar(one, other))

    def test_other_names_are_not_similar(self):
        self.assertFalse(names.similar("Harriet Colwell", "Viktor Dressen"))

    def test_any_part_of_the_family_name_counts_even_a_short_one(self):
        self.assertTrue(names.similar("Mei Ng-Harper", "Joseph Ng"))

    def test_companies_are_compared_without_their_ending(self):
        self.assertTrue(names.similar_companies("Orsova Maritime Trading Ltd", "Orsova Maritime Trading SA"))
        self.assertFalse(names.similar_companies("Quayside Marine Supplies Ltd", "Orsova Maritime Trading SA"))


class Suggestion(unittest.TestCase):
    def test_same_name_and_date_of_birth(self):
        self.assertEqual(screen(person("Viktor Dressen", born=date(1967, 4, 11), nationality="Germany")), [("S-001", "possible match")])

    def test_missing_date_of_birth(self):  # SCN-02
        self.assertEqual(screen(person("Amina Karroubi-Lane", born=None, nationality=None)), [("S-007", "possible match")])

    def test_other_date_of_birth_and_nationality(self):
        self.assertEqual(screen(person("Victor Dresen", born=date(1989, 11, 27))), [("S-001", "false match")])

    def test_other_date_of_birth_alone_is_not_enough(self):
        self.assertEqual(screen(person("Anton Brandt", born=date(1980, 1, 1), nationality="Austria"), [entry()]), [("S-900", "possible match")])

    def test_a_missing_nationality_does_not_count_as_different(self):
        self.assertEqual(screen(person("Anton Brandt", born=date(1980, 1, 1), nationality=None), [entry()]), [("S-900", "possible match")])

    def test_other_date_of_birth_and_first_name(self):
        self.assertEqual(screen(person("Heidi Brandt", born=date(1980, 1, 1), nationality="Austria"), [entry()]), [("S-900", "false match")])

    def test_an_initial_is_not_a_different_first_name(self):
        self.assertEqual(screen(person("A. Brandt", born=date(1980, 1, 1), nationality="Austria"), [entry()]), [("S-900", "possible match")])

    def test_an_initial_on_the_list_is_not_used_when_the_list_has_the_full_first_name(self):
        lists = [entry(others=["A. Brandt"])]
        self.assertEqual(screen(person("Agnes Brandt", born=date(1980, 1, 1), nationality="Austria"), lists), [("S-900", "false match")])
        only_initial = [entry(name="A. Brandt")]
        self.assertEqual(screen(person("Agnes Brandt", born=date(1980, 1, 1), nationality="Austria"), only_initial), [("S-900", "possible match")])

    def test_family_name_first(self):  # C25, SCN-05
        self.assertEqual(screen(person("Dressen Viktor", born=date(1967, 4, 11), nationality="Germany")), [("S-001", "possible match")])

    def test_another_spelling_on_the_list_is_used(self):
        self.assertEqual(screen(person("Toni Zeller", born=None), [entry(others=["Toni Zeller"])]), [("S-900", "possible match")])

    def test_a_person_is_not_compared_with_a_company_by_its_last_word(self):
        self.assertEqual(screen(person("Nora Harding", born=None)), [])


class Company(unittest.TestCase):
    def test_a_listed_company_is_a_possible_match(self):
        c = client("Company", people=[], name="Orsova Shipping Ltd")
        self.assertEqual([(m["who"], m["id"], m["suggestion"]) for m in screening.screen(c, LISTED)],
                         [("Orsova Shipping Ltd", "S-003", "possible match")])


class Result(unittest.TestCase):
    def result(self, *people):
        return screening.result(screening.screen(client(people=list(people)), LISTED))

    def test_possible_sanctions_match_is_on_hold_for_the_mlro(self):  # SCN-03
        r = self.result(person("Viktor Dressen", born=date(1967, 4, 11), nationality="Germany"))
        self.assertEqual((r["sanctions"], r["status"], r["approver"]), (True, "On hold", "MLRO"))

    def test_possible_pep_match_is_not_on_hold(self):
        r = self.result(person("Lucien Vautrin", born=date(1964, 2, 28), nationality="France"))
        self.assertEqual((r["sanctions"], r["pep"], r["status"]), (False, True, None))

    def test_false_match_changes_nothing(self):
        r = self.result(person("Victor Dresen", born=date(1989, 11, 27)))
        self.assertEqual((r["sanctions"], r["pep"], r["status"]), (False, False, None))

    def test_family_of_a_pep_is_named(self):
        found = screening.screen(client(people=[person("Celeste Vautrin", born=date(1995, 10, 19), nationality="France")]), LISTED)
        self.assertEqual({m["id"]: m["link"] for m in found}["P-004"], "Daughter of P-003")


if __name__ == "__main__":
    unittest.main()
