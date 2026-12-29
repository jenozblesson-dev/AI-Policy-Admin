"""RSK-02 to RSK-04: the points, the rating and the approver."""
import unittest

from helpers import client
from app import rating, review, screening

NOTHING = screening.result([])


def match(suggestion="possible match", **more):
    return {"who": "Ada Finch", "id": "P-900", "list": "PEP", "name": "Ada Finch", "suggestion": suggestion, "outside_uk": True, "role": None, "link": None} | more


class Points(unittest.TestCase):
    def test_the_five_factors(self):  # RSK-02
        c = client("Company", country="Kenya", met="Remote", amount=180000)
        r = rating.rate(c, "Partly clear", NOTHING)
        self.assertEqual(r["points"], {"Client type": 2, "Country": 3, "Source of wealth": 2, "How we met the client": 1, "Amount": 2})
        self.assertEqual((r["total"], r["rating"]), (10, "High"))

    def test_nine_is_standard(self):
        c = client("Company", country="Kenya", met="In person", amount=180000)
        self.assertEqual(rating.rate(c, "Partly clear", NOTHING)["rating"], "Standard")

    def test_the_edges_of_the_amount(self):
        for amount, points in ((99999, 1), (100000, 2), (500000, 2), (500001, 3)):
            with self.subTest(amount=amount):
                self.assertEqual(rating.rate(client(amount=amount), "Clear", NOTHING)["points"]["Amount"], points)


class Overrides(unittest.TestCase):
    def rate(self, c, *matches, judgement="Clear"):
        return rating.rate(c, judgement, screening.result(list(matches)))

    def test_high_risk_country_is_always_high(self):  # RSK-03
        r = self.rate(client(country="Myanmar"))
        self.assertEqual((r["total"], r["rating"], r["why"]), (7, "High", ["Myanmar is a high risk country, so the rating is always High."]))

    def test_pep_from_outside_the_uk_is_always_high(self):
        self.assertEqual(self.rate(client(), match())["rating"], "High")

    def test_uk_pep_follows_the_points(self):
        self.assertEqual(self.rate(client(), match(outside_uk=False))["rating"], "Standard")

    def test_a_false_match_changes_nothing(self):
        self.assertEqual(self.rate(client(), match("false match"))["rating"], "Standard")

    def test_possible_sanctions_match_has_no_rating(self):
        self.assertEqual(self.rate(client(), match(list="Sanctions"))["rating"], "On hold")

    def test_no_rating_without_the_amount_the_source_or_a_known_country(self):  # RSK-04
        for c, judgement in ((client(amount=None), "Clear"), (client(), "Not enough information"), (client(), None), (client(country="Norway"), "Clear")):
            with self.subTest(judgement=judgement, amount=c["amount"], country=c["country"]):
                r = self.rate(c, judgement=judgement)
                self.assertEqual((r["rating"], r["total"]), ("Cannot rate yet", None))


class Approver(unittest.TestCase):
    def test_who_decides(self):
        for given, expected in ((("Standard", NOTHING, "Active"), "AML Analyst"), (("High", NOTHING, None), "MLRO"),
                                (("Standard", screening.result([match(outside_uk=False)]), None), "MLRO"),
                                (("On hold", NOTHING, None), "MLRO"), (("Standard", NOTHING, "Closed on 1 May 2026"), "MLRO"),
                                (("Cannot rate yet", NOTHING, None), None)):
            with self.subTest(given=given[0], company=given[2]):
                self.assertEqual(rating.approver(*given), expected)


class FixedResults(unittest.TestCase):
    def test_high_client_needs_evidence_of_wealth(self):
        c = client(country="Myanmar")
        r = review.fixed_results(c, [c], [], "Clear", None, None)
        self.assertEqual((r["rating"], r["missing"], r["approver"]), ("High", ["Source of wealth evidence missing"], "MLRO"))

    def test_without_a_judgement_the_last_rating_decides_the_papers(self):  # RSK-04
        c = client(last_rating="High")
        r = review.fixed_results(c, [c], [], None, None, None)
        self.assertEqual((r["points"], r["rating"], r["why"], r["missing"], r["approver"]),
                         (None, "Cannot rate yet", ["A person must judge the source of wealth first."], ["Source of wealth evidence missing"], None))

    def test_a_product_that_is_not_allowed_stops_the_review(self):
        c = client("Trust", product="Personal Pension")
        r = review.fixed_results(c, [c], [], "Clear", None, None)
        self.assertEqual((r["rating"], r["stop"], r["level"], r["missing"]), ("Stopped", "A trust cannot hold a Personal Pension.", None, []))

    def test_a_changed_rating_is_reported(self):
        c = client(country="Myanmar")
        self.assertTrue(review.fixed_results(c, [c], [], "Clear", None, None)["changed"])
        self.assertFalse(review.fixed_results(client(), [], [], "Clear", None, None)["changed"])


if __name__ == "__main__":
    unittest.main()
