"""Grounding rules: what a generator says is checked in code, whoever the generator is."""
import unittest
from unittest import mock

import support
from relens.ai import answer, search
from relens.ai.answer import Claim, Draft, ExtractiveGenerator, GenerationError, ask, redact, verify

EVIDENCE = [{"key": "R1", "review_id": "id-1", "text": "Pin tụt nhanh, dùng 5 tiếng là hết", "aspect": "BATTERY", "sentiment": "Negative"},
            {"key": "R2", "review_id": "id-2", "text": "Pin trâu dùng cả ngày", "aspect": "BATTERY", "sentiment": "Positive"}]
STATISTICS = {"aspects": [{"aspect": "BATTERY", "reviews_mentioning": 420, "reviews_total": 1000,
                           "counts": {"Positive": 250, "Neutral": 20, "Negative": 150},
                           "percent": {"Positive": 59.5, "Neutral": 4.8, "Negative": 35.7}}]}


def draft(statement="Pin tụt nhanh", review="R1", quote="Pin tụt nhanh", summary="Pin gây tranh cãi.", enough=True):
    return Draft(enough_evidence=enough, summary=summary, claims=[Claim(statement=statement, review=review, quote=quote)])


class FakeGenerator:
    name = "fake"

    def __init__(self, make):
        self.make, self.seen = make, []

    def draft(self, question, evidence, statistics):
        self.seen.append((question, evidence, statistics))
        return self.make(evidence), {"input_tokens": 10, "output_tokens": 5}


class VerificationTests(unittest.TestCase):
    def reasons(self, candidate):
        accepted, rejected, _ = verify(candidate, EVIDENCE, STATISTICS)
        return len(accepted), [r["reason"] for r in rejected]

    def test_exact_quote_from_the_cited_review_is_accepted(self):
        accepted, rejected, summary_ok = verify(draft(), EVIDENCE, STATISTICS)
        self.assertEqual((accepted[0]["review_id"], accepted[0]["sentiment"]), ("id-1", "Negative"))
        self.assertEqual((rejected, summary_ok), ([], True))

    def test_case_and_unicode_form_do_not_matter_but_words_do(self):
        import unicodedata
        self.assertEqual(self.reasons(draft(quote=unicodedata.normalize("NFD", "PIN TỤT  nhanh"))), (1, []))
        self.assertEqual(self.reasons(draft(quote="pin tụt rất nhanh")), (0, ["quote_not_in_review"]))

    def test_unsupported_citations_are_rejected(self):
        self.assertEqual(self.reasons(draft(review="R9")), (0, ["unknown_review"]))
        self.assertEqual(self.reasons(draft(quote="Pin trâu dùng cả ngày")), (0, ["quote_not_in_review"]))   # real quote, wrong review
        self.assertEqual(self.reasons(draft(quote="pin")), (0, ["quote_not_in_review"]))                     # too short to prove anything
        self.assertEqual(self.reasons(draft(quote="")), (0, ["quote_not_in_review"]))

    def test_numbers_must_come_from_the_review_or_the_statistics(self):
        self.assertEqual(self.reasons(draft(statement="Pin chỉ được 5 tiếng")), (1, []))
        self.assertEqual(self.reasons(draft(statement="35,7% người dùng chê pin")), (1, []))
        self.assertEqual(self.reasons(draft(statement="82% người dùng chê pin")), (0, ["unsupported_number"]))

    def test_invented_number_in_the_summary_is_detected(self):
        self.assertTrue(verify(draft(summary="Có 420 review nói về pin."), EVIDENCE, STATISTICS)[2])
        self.assertFalse(verify(draft(summary="Có 900 review nói về pin."), EVIDENCE, STATISTICS)[2])

    def test_contact_details_are_removed(self):
        self.assertEqual(redact("gọi 0912 345 678 hoặc a.b@mail.vn"), "gọi [số điện thoại] hoặc [email]")
        self.assertEqual(redact("+84912345678"), "[số điện thoại]")
        self.assertEqual(redact("máy 5000mah giá 12990000"), "máy 5000mah giá 12990000")


class AskTests(support.ServiceProject, unittest.TestCase):
    def setUp(self):
        # The threshold belongs to the E5 model; the test embedder has another scale.
        self.addCleanup(setattr, search, "MIN_SIMILARITY", search.MIN_SIMILARITY)
        search.MIN_SIMILARITY = 0.80
        self.index = self.service.index

    def test_extractive_answer_quotes_real_reviews_from_both_sides(self):
        result = ask(self.index, "pin có trâu không?")
        self.assertEqual((result["status"], result["generator"], result["aspects"]), ("answered", "extractive", ["BATTERY"]))
        text = dict(zip(self.index.ids, self.index.texts, strict=True))
        for claim in result["claims"]:
            self.assertIn(answer.normalize(claim["quote"]), answer.normalize(text[claim["review_id"]]))
        self.assertEqual({c["sentiment"] for c in result["claims"]}, {"Positive", "Negative"})

    def test_question_about_complaints_cites_complaints(self):
        worst = sorted((r for r in self.service.statistics()["aspects"] if r["aspect"] != "GENERAL"), key=lambda r: -r["counts"]["Negative"])
        real = self.index.search
        for question in ["người dùng chê điều gì nhất ở máy này?", "nguoi dung che dieu gi nhat o may nay?"]:
            search_first = {**self.index.search(question, 8), "in_scope": True, "filter": {"aspects": [], "sentiment": None}}
            fake = mock.Mock(side_effect=lambda q, k=10, first=search_first, **kw: real(q, k, **kw) if kw else first)
            with mock.patch.object(self.index, "search", fake):
                result = ask(self.index, question)
            self.assertEqual({c["sentiment"] for c in result["claims"]}, {"Negative"})
            self.assertEqual({c["aspect"] for c in result["claims"]}, {r["aspect"] for r in worst[:3]})
            self.assertNotIn("Được khen", result["summary"])

    def test_question_about_praise_for_one_aspect(self):
        self.assertEqual(ask(self.index, "pin được khen thế nào?")["status"], "out_of_scope")       # only for the test embedder
        search.MIN_SIMILARITY = 0
        result = ask(self.index, "pin được khen thế nào?")
        self.assertEqual({(c["aspect"], c["sentiment"]) for c in result["claims"]}, {("BATTERY", "Positive")})

    def test_off_topic_question_never_reaches_the_generator(self):
        generator = FakeGenerator(lambda e: draft())
        result = ask(self.index, "thời tiết đà nẵng hôm nay", generator)
        self.assertEqual((result["status"], result["claims"], generator.seen), ("out_of_scope", [], []))

    def test_only_verified_claims_are_returned(self):
        def mixed(evidence):
            good = Claim(statement="Có người nói về pin", review="R1", quote=evidence[0]["clause"])
            bad = Claim(statement="Máy này nổ pin", review="R2", quote="máy bị nổ pin khi sạc")
            return Draft(enough_evidence=True, summary="98% người dùng bị nổ pin.", claims=[good, bad])
        result = ask(self.index, "pin có trâu không?", FakeGenerator(mixed))
        self.assertEqual((len(result["claims"]), [r["reason"] for r in result["rejected_claims"]]), (1, ["quote_not_in_review"]))
        self.assertEqual(result["summary"], "Có người nói về pin")        # the summary with an invented number is dropped

    def test_no_surviving_claim_means_no_answer(self):
        result = ask(self.index, "pin có trâu không?", FakeGenerator(lambda e: draft(quote="câu này không có trong review nào")))
        self.assertEqual((result["status"], result["summary"], result["claims"]), ("insufficient_evidence", None, []))

    def test_generator_may_decline(self):
        result = ask(self.index, "pin có trâu không?", FakeGenerator(lambda e: Draft(enough_evidence=False, summary="", claims=[])))
        self.assertEqual((result["status"], result["summary"]), ("insufficient_evidence", None))

    def test_failed_generator_falls_back_and_says_so(self):
        class Broken:
            name = "broken"

            def draft(self, *_):
                raise GenerationError("rate limited")
        result = ask(self.index, "pin có trâu không?", Broken())
        self.assertEqual((result["status"], result["generator"], result["fallback_reason"]), ("answered", "extractive", "rate limited"))

    def test_statistics_cover_the_index_not_the_retrieved_sample(self):
        row = ask(self.index, "pin có trâu không?")["statistics"]["aspects"][0]
        self.assertEqual(row["reviews_total"], len(self.index))
        self.assertEqual(sum(row["counts"].values()), row["reviews_mentioning"])
        self.assertGreater(row["reviews_mentioning"], 50)


class SearchTests(support.ServiceProject, unittest.TestCase):
    def test_tags_keep_the_requested_polarity(self):
        found = self.service.search("pin tụt nhanh", 10)
        self.assertEqual(found["filter"], {"aspects": ["BATTERY"], "sentiment": "Negative"})
        for hit in found["hits"]:
            battery = [a for a in self.service.analyze([hit["text"]])[0] if a["aspect"] == "BATTERY"]
            self.assertEqual(battery[0]["sentiment"], "Negative", hit["text"])

    def test_question_without_opinion_does_not_filter_by_polarity(self):
        self.assertIsNone(self.service.search("pin có trâu không?")["filter"]["sentiment"])

    def test_explicit_filter_wins_over_the_detected_one(self):
        found = self.service.search("pin tụt nhanh", 5, ["CAMERA"], "Positive")
        self.assertEqual(found["filter"], {"aspects": ["CAMERA"], "sentiment": "Positive"})

    def test_results_are_repeatable_and_unique(self):
        first, second = (self.service.search("camera chụp ảnh", 20)["hits"] for _ in range(2))
        self.assertEqual(first, second)
        self.assertEqual(len({h["review_id"] for h in first}), len(first))

    def test_index_refuses_tampering_and_another_model(self):
        import json
        import shutil
        copy = self.root.parent / "tampered"
        self.addCleanup(shutil.rmtree, copy)
        shutil.copytree(self.root / "data/index", copy / "data/index")
        shutil.copytree(self.root / "reports", copy / "reports")
        model, model_id = self.service.model, self.service.manifest["model_id"]
        with self.assertRaisesRegex(ValueError, "champion changed"):
            search.load_index(copy, model, "0" * 64, support.HashEmbedder())
        index_id = json.loads((copy / "reports/index_latest.json").read_text())["index_id"]
        vectors = copy / "data/index/v1" / index_id / "vectors.f32"
        raw = bytearray(vectors.read_bytes())
        raw[0] ^= 1
        vectors.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "modified"):
            search.load_index(copy, model, model_id, support.HashEmbedder())


class OfflineTests(unittest.TestCase):
    def test_extractive_generator_has_no_claim_without_evidence(self):
        made, usage = ExtractiveGenerator().draft("pin?", [], STATISTICS)
        self.assertEqual((made.enough_evidence, made.claims, usage), (False, [], {}))


if __name__ == "__main__":
    unittest.main()
