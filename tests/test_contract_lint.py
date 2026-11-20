"""The shared helpers of tests/contract.py for the optional features: the wording lint (banned words as whole words, hedge words) for COMPUTED sentences and
labels, and the status-code convention of refusals (docs/INTERFACES.md, "Status codes of refusals"). Positive and negative examples for every rule; the
sentences the program already produces must pass. Synthetic data only.   Run:  python -I -B -X utf8 tests/test_contract_lint.py
"""
import json
import sys
import types
import unittest
from http import HTTPStatus
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
from test_metrics import hand_session  # noqa: E402
from test_routes import Env  # noqa: E402
from gazewake import api_alignment, metrics, routes, session as sess  # noqa: E402,F401  (api_alignment: its PUT route is one of the write routes checked below)
from gazewake.routes import HttpError, Request, Response, route  # noqa: E402


def names(text):
    return sorted({rule for rule, _ in contract.banned_hits(text)})


class BannedWords(unittest.TestCase):
    def test_a_word_counts_only_as_a_whole_word(self):
        # words that CONTAIN a banned stem (lie, stress, emotion, mood ...) or look like one are fine
        for fine in ("client", "believe", "applies", "reliable", "relief", "alien", "seamstress", "mistress", "demotion", "loudspeaker", "smoothly", "sadistic",
                     "carousal", "panicle", "disorderly", "Heart rate rose by 8 bpm.", "The address of the folder", "distance", "feeder", "felted",
                     "HRV", "HRVRate", "GSRSignal", "EDAReading", "HTTPServerError", "ECGTrace"):
            with self.subTest(fine):
                self.assertEqual(contract.banned_hits(fine), [], fine)

    def test_banned_words_are_found_in_every_form_they_are_written_in(self):
        for text, rule in (("He was stressed out", "stress"), ("a stress response", "stress"), ("STRESS", "stress"), ("distress", "stress"), ("stress-related", "stress"),
                           ("stress_level", "stress"), ("stress_index_est", "stress"), ("stress2", "stress"), ("col_7mood", "mood"), ("StressLevel", "stress"), ("mood_score", "mood"), ("MoodScore", "mood"),
                           ("moods", "mood"), ("emotion", "emotion"), ("an emotional state", "emotion"), ("how the person felt", "feeling"), ("feelings", "feeling"),
                           ("a feeling of", "feeling"), ("anxiety", "anxiety"), ("anxious", "anxiety"), ("nervousness", "anxiety"), ("worried", "anxiety"),
                           ("a happy walk", "affect"), ("fear", "affect"), ("scared", "affect"), ("frustration", "affect"), ("arousal", "arousal"),
                           ("a lie detector", "deception"), ("the person is lying", "deception"), ("a liar", "deception"), ("he lied", "deception"),
                           ("deception", "deception"), ("truthful", "deception"), ("a diagnosis", "clinical"), ("depression", "clinical"), ("anxiety disorder", "anxiety"),
                           ("ＳＴＲＥＳＳ", "stress"), ("str​ess", "stress"), ("stre­ss", "stress")):
            with self.subTest(text):
                self.assertIn(rule, names(text), text)

    def test_an_acronym_in_front_of_a_banned_word_does_not_hide_it(self):
        """A column named after a sensor ends in a banned word as easily as it starts with one: HRV + Stress is `HRV Stress`."""
        for text, rule in (("HRVStress", "stress"), ("EDAStress", "stress"), ("EDAStressIndex", "stress"), ("GSRArousal", "arousal"), ("EDAArousalScore", "arousal"),
                           ("ECGMoodScore", "mood"), ("HRVstress", None), ("GSRARAROUSAL", None)):
            with self.subTest(text):
                if rule:
                    self.assertIn(rule, names(text), text)
                else:
                    self.assertEqual(names(text), [], text + ": a banned word with letters on both sides is not a whole word")
        self.assertEqual(len(contract.check_banned_words(contract.strings_of({"HRVStress": 3, "HRVRate": 4}, keys=True))), 1)

    def test_every_rule_has_a_name_a_reason_and_an_example_that_passes_and_one_that_fails(self):
        examples = {"emotion": ("demotion", "emotions"), "feeling": ("felted", "felt"), "mood": ("smoothly", "mood"), "stress": ("seamstress", "stressors"),
                    "anxiety": ("panicle", "anxious"), "affect": ("sadistic", "sadness"), "arousal": ("carousal", "aroused"), "deception": ("client", "deceptive"),
                    "clinical": ("disorderly", "syndrome")}
        self.assertEqual({r.name for r in contract.BANNED_WORDS}, set(examples))
        self.assertEqual(len({r.name for r in contract.BANNED_WORDS}), len(contract.BANNED_WORDS))
        for rule in contract.BANNED_WORDS:
            with self.subTest(rule.name):
                self.assertGreater(len(rule.reason), 20, "a banned word comes with its reason")
                passing, failing = examples[rule.name]
                self.assertNotIn(rule.name, names(passing), passing)
                self.assertIn(rule.name, names(failing), failing)

    def test_the_place_sense_of_lie_is_allowed_the_other_senses_are_not(self):
        for fine in ("The walk lies outside the recording", "This stretch lies outside the recording, so there is nothing to count.", "3 rows lie far outside the recording",
                     "The route lies between two streets", "the gap lies in the middle", "lying inside the window", "lies partly outside", "it lies within a minute"):
            with self.subTest(fine):
                self.assertEqual(contract.banned_hits(fine), [], fine)
        for bad in ("The person lies about the route", "the participant lied", "lies.", "does not lie", "A lie detector", "he is lying to us", "lies to the researcher"):
            with self.subTest(bad):
                self.assertEqual(names(bad), ["deception"], bad)

    def test_a_place_sentence_outside_the_list_is_flagged_and_the_message_says_how_to_reword_it(self):
        """The list of place words is short on purpose (a longer one, such as 'lies to', would let 'lies to the researcher' through), so a computed sentence like
        'The start lies 5 m away' is flagged, and the message tells the author to write 'is' or 'is located'."""
        problems = contract.check_banned_words("The start lies 5 m away", where="note")
        self.assertEqual(len(problems), 1)
        self.assertIn("is located", problems[0])
        self.assertEqual(contract.check_banned_words("The start is 5 m away"), [])
        self.assertEqual(contract.check_banned_words("The start lies 5 m away", exempt=["The start lies 5 m away"]), [])

    def test_the_message_names_the_word_the_rule_and_the_reason(self):
        problems = contract.check_banned_words(["Mean stress level 3", "A fine sentence."], where="note")
        self.assertEqual(len(problems), 1)
        self.assertIn("note[0]", problems[0])
        self.assertIn("'stress'", problems[0])
        self.assertIn("cannot say", problems[0])
        self.assertEqual(contract.check_banned_words("Fine."), [])
        self.assertEqual(len(contract.check_banned_words(["stress mood"])), 2)
        self.assertEqual(contract.check_banned_words([3]), ["text[0]: not a text"])
        with self.assertRaises(AssertionError):
            contract.assert_ok(problems)

    def test_a_static_caveat_is_cut_out_but_the_computed_part_is_still_checked(self):
        caveat = "A rising level says nothing about how the person felt."
        computed = "Heart rate was about 8 bpm higher in this stretch. " + caveat
        self.assertNotEqual(contract.check_banned_words(computed), [])
        self.assertEqual(contract.check_banned_words(computed, exempt=[caveat]), [])
        self.assertNotEqual(contract.check_banned_words("The person felt tense. " + caveat, exempt=[caveat]), [], "the caveat's exemption covers the caveat only")
        self.assertEqual(contract.check_wording({"note": computed}, exempt=[caveat]), [])

    def test_strings_of_walks_a_json_value_and_can_include_the_field_names(self):
        value = {"label": "Hot spot", "rows": [{"stress_est": 3, "note": "fine"}, ("a", "b")], "n": 5, "ok": True}
        self.assertEqual(contract.strings_of(value), ["Hot spot", "fine", "a", "b"])
        self.assertEqual(contract.strings_of(value, keys=True), ["label", "Hot spot", "rows", "stress_est", "note", "fine", "a", "b", "n", "ok"])
        self.assertEqual(contract.check_banned_words(contract.strings_of(value)), [])
        self.assertEqual(len(contract.check_banned_words(contract.strings_of(value, keys=True))), 1, "a header name is covered when the test passes the keys")


class Hedging(unittest.TestCase):
    def test_a_sentence_that_interprets_the_data_needs_a_hedge(self):
        for bad in ("The heart rate rose because the person was tired.", "This means the person noticed the sign.", "The rise was caused by the hill.",
                    "Attention was on the shop window.", "The level shows that the person reacted.", "The values reflect effort."):
            with self.subTest(bad):
                self.assertTrue(contract.is_interpreting(bad), bad)
                self.assertEqual(len(contract.check_hedged(bad)), 1, bad)
        for good in ("The heart rate may have risen because of the hill.", "The rise was probably caused by the hill.", "This could mean that the person noticed the sign.",
                     "The values seem to reflect effort.", "The rise is inferred to reflect the hill.", "It is about 20 % of the stretch and may be due to the shade.",
                     "The level was not measured; it means little."):
            with self.subTest(good):
                self.assertEqual(contract.check_hedged(good), [], good)

    def test_a_plain_number_or_count_is_not_an_interpretation(self):
        for plain in ("Heart rate rose by 8 bpm during the walk.", "Mean heart rate was 78 bpm.", "12 fixations were counted.", "The walk lasted 31 minutes.",
                      "This stretch is shorter than 5 seconds, so no rates per minute are given."):
            with self.subTest(plain):
                self.assertFalse(contract.is_interpreting(plain), plain)
                self.assertEqual(contract.check_hedged(plain), [], plain)

    def test_the_hedge_must_be_in_the_same_sentence(self):
        text = "It may rain later. The rise was caused by the hill."
        problems = contract.check_hedged(text)
        self.assertEqual(len(problems), 1)
        self.assertIn("The rise was caused by the hill.", problems[0])
        self.assertEqual(contract.check_hedged("The rise may be caused by the hill. It was steep."), [])

    def test_only_a_lower_case_may_is_a_hedge_and_may_is_not_the_month(self):
        self.assertFalse(contract.has_hedge("In May 2026 the rise was caused by heat."))
        self.assertEqual(len(contract.check_hedged("In May 2026 the rise was caused by heat.")), 1)
        self.assertTrue(contract.has_hedge("This may be too short."))
        for word in ("might", "could", "can", "about", "roughly", "inferred", "estimated", "likely", "probably", "seems", "appears", "not measured", "Not   measured"):
            with self.subTest(word):
                self.assertTrue(contract.has_hedge(f"The value is {word} right"), word)
        for word in ("mayor", "cannot", "canal", "aboutface"):
            with self.subTest(word):
                self.assertFalse(contract.has_hedge(f"The {word} is right"), word)

    def test_the_check_proves_that_a_hedge_word_is_present_not_that_it_hedges_the_claim(self):
        """A known limit, written down so that nobody takes the check for more than it is: 'about' and 'can' count in any use. If the owner narrows the word list,
        these two sentences should start to fail and this test is changed with it."""
        for loose in ("This means the person was distracted about the sign.", "The rise was caused by the hill, which can be seen on the map."):
            with self.subTest(loose):
                self.assertTrue(contract.is_interpreting(loose))
                self.assertTrue(contract.has_hedge(loose))
                self.assertEqual(contract.check_hedged(loose), [])

    def test_when_the_test_knows_a_sentence_interprets_every_sentence_must_be_hedged(self):
        self.assertEqual(len(contract.check_hedged("Mean heart rate was 78 bpm.", only_interpreting=False)), 1)
        self.assertEqual(contract.check_hedged("Mean heart rate was about 78 bpm.", only_interpreting=False), [])
        self.assertEqual(len(contract.check_hedged(["Level one.", "Level two may differ."], only_interpreting=False)), 1)

    def test_a_column_name_is_hedged_by_its_est_ending(self):
        self.assertEqual(contract.check_hedged(["pitch_est_Hz", "sound_level_est [dBFS]", "sound_above_background_est [0-1]"], only_interpreting=False), [])
        self.assertEqual(len(contract.check_hedged(["pitch_Hz"], only_interpreting=False)), 1)

    def test_the_two_checks_together(self):
        out = {"note": "The rise was caused by the hill.", "label": "Stress hot spot"}
        problems = contract.check_wording(out)
        self.assertEqual(len(problems), 2)
        self.assertEqual(len(contract.check_wording(out, hedge=False)), 1)
        self.assertEqual(contract.check_wording({"note": "The rise may be caused by the hill.", "label": "Hot spot"}), [])


class TheProgramsOwnSentencesPass(unittest.TestCase):
    """A rule that blocks a sentence the program already says would make every later feature fight it: the notes of the metrics, the sentences about the walk
    and the alignment sentences must pass both checks, and the lint must be able to tell them from the banned ones."""

    @classmethod
    def corpus(cls):
        texts = [metrics.WALK_OUTSIDE_NOTE, metrics.WALK_POINT_NOTE, metrics.WALK_CLIPPED_NOTE, metrics.GPS_NOISE_NOTE, metrics.SEGMENT_POINT_NOTE,
                 metrics.SEGMENT_CLIPPED_NOTE, metrics.SEGMENT_OUTSIDE_NOTE, metrics.SEGMENT_NO_WALK_NOTE, *metrics.HOW_COMPUTED.values()]
        texts += [v for k, v in vars(sess).items() if k.startswith("ALIGN_") and isinstance(v, str)]
        s = hand_session(duration_ms=60000.0)
        for t0, t1 in ((2000.0, 7000.0), (0.0, 60000.0), (-5000.0, 3000.0), (50000.0, 90000.0), (70000.0, 80000.0), (1000.0, 2000.0)):
            m = metrics.compute(s, t0, t1)
            texts += m["notes"]
            texts.append(metrics.gaze_density(s, t0, t1)["note"])
            texts += [x["label"] for x in m["signals"]]
        return texts

    def test_there_is_something_to_check(self):
        texts = self.corpus()
        self.assertGreater(len(texts), 30)
        self.assertTrue(any("lies outside" in t for t in texts), "the spatial 'lies' of the program's own notes is part of the corpus")

    def test_no_banned_word_in_what_the_program_already_says(self):
        self.assertEqual(contract.check_banned_words(self.corpus()), [])

    def test_no_unhedged_interpretation_in_what_the_program_already_says(self):
        self.assertEqual(contract.check_hedged(self.corpus()), [])

    def test_the_sentences_about_clocks_are_hedged_and_the_exact_one_is_not_an_interpretation(self):
        for name, text in vars(sess).items():
            if name.startswith("ALIGN_") and isinstance(text, str) and name not in ("ALIGN_EYE", "ALIGN_UNKNOWN"):
                with self.subTest(name):
                    self.assertTrue(contract.has_hedge(text), text)


class GateRefusals(unittest.TestCase):
    def test_the_four_statuses_with_error_and_code_pass(self):
        for status in (400, 409, 412, 413):
            with self.subTest(status):
                self.assertEqual(contract.check_gate_refusal(status, {"error": "Please confirm first.", "code": "not_confirmed"}), [])
        self.assertEqual(contract.check_gate_refusal(409, {"error": "Somebody saved in between.", "code": "stale_revision", "revision": 7}), [], "other fields are allowed")

    def test_a_stock_sentence_is_not_the_features_own_wording(self):
        """The server fills in the name of the status ('Precondition Failed') when an HttpError has no message and no default sentence exists, and the default for
        409 talks about the annotations: neither tells the person anything about the feature, and the page shows `error` word for word."""
        for status, error, switched_off in ((412, "Precondition Failed", False), (503, "Service Unavailable", True), (400, "Bad Request", False), (409, "Conflict", False),
                                            (409, routes.MESSAGES[409], False), (409, routes.MESSAGES[409].upper(), False), (412, "  precondition failed  ", False)):
            with self.subTest(status=status, error=error):
                problems = contract.check_gate_refusal(status, {"error": error, "code": "not_confirmed"}, switched_off=switched_off)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("not the feature's own sentence", problems[0])

    def test_the_error_must_be_a_whole_sentence(self):
        for error in ("Refused.", "Please confirm first", "Please confirm first,", "please"):
            with self.subTest(error):
                problems = contract.check_gate_refusal(412, {"error": error, "code": "not_confirmed"})
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("whole sentence", problems[0])
        for error in ("Please confirm first.", "Did you mean to save this?", "Nothing was saved!", "  Please confirm first.  "):
            with self.subTest(error):
                self.assertEqual(contract.check_gate_refusal(412, {"error": error, "code": "not_confirmed"}), [])

    def test_the_program_s_own_default_sentences_for_412_and_503_pass(self):
        """routes.MESSAGES has plain sentences for these two so that a bare HttpError(412) or HttpError(503) does not show the name of the status."""
        self.assertEqual(contract.check_gate_refusal(412, {"error": routes.MESSAGES[412], "code": "not_confirmed"}), [])
        self.assertEqual(contract.check_gate_refusal(503, {"error": routes.MESSAGES[503], "code": "switched_off"}, switched_off=True), [])
        for status in (412, 503):
            self.assertNotIn(routes.MESSAGES[status].lower(), {s.phrase.lower() for s in HTTPStatus})

    def test_403_and_404_are_refused_because_the_page_turns_them_into_window_closed(self):
        for status in (403, 404):
            with self.subTest(status):
                problems = contract.check_gate_refusal(status, {"error": "Please confirm first.", "code": "not_confirmed"})
                self.assertEqual(len(problems), 1)
                self.assertIn("window was closed", problems[0])

    def test_503_is_for_switched_off_only(self):
        body = {"error": "This is switched off.", "code": "switched_off"}
        self.assertEqual(contract.check_gate_refusal(503, body, switched_off=True), [])
        self.assertEqual(len(contract.check_gate_refusal(503, body)), 1)
        self.assertEqual(len(contract.check_gate_refusal(500, body, switched_off=True)), 1)

    def test_413_is_a_gate_status_for_something_that_is_too_big_and_only_the_listed_four_pass(self):
        self.assertEqual(contract.GATE_STATUSES, (400, 409, 412, 413))
        too_big = {"error": "The audio file is too heavy to analyse on this PC.", "code": "work_too_big"}
        self.assertEqual(contract.check_gate_refusal(413, too_big), [])
        self.assertEqual(contract.check_gate_response(types.SimpleNamespace(status=413, json=lambda: too_big)), [])
        for status in (402, 410, 414, 416, 429):
            self.assertTrue(contract.check_gate_refusal(status, too_big), status)

    def test_other_statuses_and_bad_bodies_are_refused(self):
        good = {"error": "Please confirm first.", "code": "not_confirmed"}
        for status in (200, 201, 204, 401, 405, 415, 422, 500, None, "400"):
            with self.subTest(status):
                self.assertTrue(contract.check_gate_refusal(status, good), status)
        for body in (None, [], "text", 5, {}, {"error": "x"}, {"code": "x_y"}, {"error": "", "code": "not_confirmed"}, {"error": "  ", "code": "not_confirmed"},
                     {"error": 5, "code": "not_confirmed"}, {"error": "Fine.", "code": "NotConfirmed"}, {"error": "Fine.", "code": "x"}, {"error": "Fine.", "code": "has space"},
                     {"error": "Fine.", "code": 4}, {"error": "Traceback (most recent call last):", "code": "boom"}, {"error": "a" * 401, "code": "too_long"},
                     {"error": "Line one.\nLine two.", "code": "two_lines"}):
            with self.subTest(body):
                self.assertTrue(contract.check_gate_refusal(400, body), body)

    def test_a_response_object_is_read_through_status_and_json(self):
        ok = types.SimpleNamespace(status=412, json=lambda: {"error": "Please confirm first.", "code": "not_confirmed"})
        self.assertEqual(contract.check_gate_response(ok), [])

        def broken():
            raise ValueError("no json")
        self.assertTrue(contract.check_gate_response(types.SimpleNamespace(status=400, json=broken)))
        self.assertTrue(contract.check_gate_response(types.SimpleNamespace(status=404, json=lambda: {"error": "x", "code": "ab"})))


class OnTheRealServer(unittest.TestCase):
    """The same rules against a running server: the code travels with HttpError(..., fields=...), and the Origin check happens only where req.json() is called."""

    @classmethod
    def setUpClass(cls):
        cls.snapshot = routes.Snapshot()
        cls.snapshot.__enter__()
        rid = r"api/rec/(?P<rid>[0-9a-f]{16})/"

        @route("POST", rid + "gate_refuses_412")
        def refuses(req: Request) -> Response:
            req.json()
            raise HttpError(412, "Please confirm first.", fields={"code": "not_confirmed"})

        @route("POST", rid + "gate_refuses_403")
        def refuses_wrongly(req: Request) -> Response:
            req.json()
            raise HttpError(403, "Please confirm first.", fields={"code": "not_confirmed"})

        @route("POST", rid + "gate_off")
        def off(req: Request) -> Response:
            req.json()
            raise HttpError(503, "This is switched off.", fields={"code": "switched_off"})

        @route("POST", rid + "gate_default_412")
        def refuses_without_a_message(req: Request) -> Response:
            req.json()
            raise HttpError(412, fields={"code": "not_confirmed"})                       # the sentence comes from routes.MESSAGES

        @route("POST", rid + "gate_default_503")
        def off_without_a_message(req: Request) -> Response:
            req.json()
            raise HttpError(503, fields={"code": "switched_off"})

        @route("POST", rid + "gate_default_409")
        def conflicts_without_a_message(req: Request) -> Response:
            req.json()
            raise HttpError(409, fields={"code": "changed"})                              # the default for 409 talks about the annotations

        @route("POST", rid + "gate_status_name")
        def says_the_name_of_the_status(req: Request) -> Response:
            req.json()
            raise HttpError(412, "Precondition Failed", fields={"code": "not_confirmed"})   # what the server said for 412 before it had a sentence

        @route("POST", rid + "gate_reads_body")
        def reads_body(req: Request) -> Response:
            req.json()
            return Response.json({"done": True})

        @route("POST", rid + "gate_forgets_body")
        def forgets_body(req: Request) -> Response:
            return Response.json({"done": True})                                          # acts without req.json(): any web page could start it

        cls.env = Env(n=1)
        cls.rid = cls.env.rid
        cls.origin = f"http://127.0.0.1:{cls.env.port}"

    @classmethod
    def tearDownClass(cls):
        cls.env.close()
        cls.snapshot.__exit__(None, None, None)

    def post(self, what, body="{}"):
        return self.env.request("POST", f"api/rec/{self.rid}/{what}", body=body, headers={"Content-Type": "application/json", "Origin": self.origin})

    def send(self, method, rel, body, headers):
        return self.env.request(method, rel, body=body, headers=headers)

    def test_a_refusal_with_a_code_follows_the_convention(self):
        r = self.post("gate_refuses_412")
        self.assertEqual((r.status, r.json()), (412, {"error": "Please confirm first.", "code": "not_confirmed"}))
        self.assertEqual(contract.check_gate_response(r), [])
        r = self.post("gate_off")
        self.assertEqual(r.status, 503)
        self.assertEqual(contract.check_gate_response(r, switched_off=True), [])

    def test_a_refusal_without_a_message_shows_the_programs_own_plain_sentence(self):
        r = self.post("gate_default_412")
        self.assertEqual((r.status, r.json()), (412, {"error": routes.MESSAGES[412], "code": "not_confirmed"}))
        self.assertEqual(contract.check_gate_response(r), [])
        r = self.post("gate_default_503")
        self.assertEqual((r.status, r.json()), (503, {"error": routes.MESSAGES[503], "code": "switched_off"}))
        self.assertEqual(contract.check_gate_response(r, switched_off=True), [])

    def test_a_stock_sentence_is_caught_on_the_real_server(self):
        r = self.post("gate_default_409")
        self.assertEqual((r.status, r.json()["error"]), (409, routes.MESSAGES[409]))
        self.assertTrue(any("not the feature's own sentence" in p for p in contract.check_gate_response(r)))
        r = self.post("gate_status_name")
        self.assertEqual((r.status, r.json()["error"]), (412, "Precondition Failed"))
        self.assertTrue(any("not the feature's own sentence" in p for p in contract.check_gate_response(r)))

    def test_a_refusal_with_403_is_caught(self):
        r = self.post("gate_refuses_403")
        self.assertEqual(r.status, 403)
        self.assertTrue(any("window was closed" in p for p in contract.check_gate_response(r)))

    def test_the_server_refuses_a_foreign_origin_with_403_and_that_one_is_deliberate(self):
        r = self.env.request("POST", f"api/rec/{self.rid}/gate_reads_body", body="{}", headers={"Content-Type": "application/json", "Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)

    def test_a_route_that_reads_its_body_first_passes_the_write_route_check(self):
        self.assertEqual(contract.check_write_route_guarded(self.send, f"api/rec/{self.rid}/gate_reads_body", self.origin), [])
        for what in ("annotations", "alignment"):
            self.assertEqual(contract.check_write_route_guarded(self.send, f"api/rec/{self.rid}/{what}", self.origin, method="PUT"), [], f"the built-in write route {what} as well")

    def test_a_route_that_never_reads_a_body_is_caught(self):
        problems = contract.check_write_route_guarded(self.send, f"api/rec/{self.rid}/gate_forgets_body", self.origin)
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(all("req.json()" in p for p in problems))
        r = self.env.request("POST", f"api/rec/{self.rid}/gate_forgets_body", headers={"Origin": "http://evil.example"})
        self.assertEqual((r.status, json.loads(r.body)), (200, {"done": True}), "the trap this guards against: a body-less cross-site POST is accepted")


if __name__ == "__main__":
    unittest.main(verbosity=2)
