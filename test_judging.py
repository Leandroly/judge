"""Exercise the full judging flow against a separate, temporary database."""
import csv
import io
import re
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import code_hash, create_app
from event import RUBRIC


ORDER = [12, 14, 8, 6, 9, 13, 15, 18, 3, 11, 7, 5, 1, 10, 4, 2, 17, 16]


def field(page, name):
    return re.search(r'name="' + name + r'" value="([^"]+)"', page.get_data(as_text=True))[1]


def post(client, route, page, data):
    return client.post(route, data={**data, "_csrf": field(page, "_csrf")})


def csv_rows(response):
    return list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))


class EventTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = {"TESTING": True, "DATABASE": Path(directory.name) / "test.sqlite3"}
        self.app = create_app(self.config)
        self.admin = self.app.test_client()
        password = "only-for-an-isolated-test"
        result = self.app.test_cli_runner().invoke(args=["set-admin"], input=f"{password}\n{password}\n")
        self.assertEqual(result.exit_code, 0, result.output)
        page = self.admin.get("/admin/login")
        self.assertEqual(post(self.admin, "/admin/login", page, {"password": password}).status_code, 303)

    def invite(self, name):
        page = self.admin.get("/admin")
        data = {"name": name, "invitation": field(page, "invitation"),
                "panel_generation": field(page, "panel_generation")}
        self.assertEqual(post(self.admin, "/admin/judges", page, data).status_code, 303)
        invited = self.admin.get("/admin")
        return re.search(r"<code>([A-F0-9-]+)</code>", invited.get_data(as_text=True))[1]

    def login(self, code, app=None):
        client = (app or self.app).test_client()
        response = post(client, "/", client.get("/"), {"code": code.lower().replace("-", " ")})
        self.assertEqual(response.status_code, 303)
        return client

    def submit(self, client, number, scores, version=None):
        path = f"/score/{number}"
        page = client.get(path)
        data = dict(zip((item.key for item in RUBRIC), scores))
        data["revision"] = field(page, "revision") if version is None else version
        data["score_round"] = field(page, "score_round")
        return post(client, path, page, data)

    def test_roster_order_and_full_panel(self):
        teams = self.app.config["TEAMS"]
        self.assertEqual([team.number for team in teams], ORDER)
        self.assertEqual(sum(len(team.members) for team in teams), 64)
        self.assertIn("Josh Koehler", teams[0].members)
        first = self.login(self.invite("Panelist One"))
        second = self.login(self.invite("Panelist Two"))
        for idx, team_number in enumerate(ORDER):
            for client, regular in ((first, [2] * 6), (second, [4] * 6)):
                scores = regular
                if idx == 0:
                    scores = [0, 1, 2, 3, 4, 5] if client is first else [5] * 6
                if idx == 1:
                    scores = [0] * 6
                response = self.submit(client, team_number, scores)
                expected = "/score/" + str(ORDER[idx+1]) if idx+1 < len(ORDER) else "/complete"
                self.assertEqual((response.status_code, response.location), (303, expected))
            if idx == 0:
                interim = csv_rows(self.admin.get("/admin/ranking.csv"))
                self.assertEqual(interim[1]["Mean out of 70"], "")
                self.assertEqual(interim[1]["Rank"], "")
                self.assertIn(b"Provisional ranking", self.admin.get("/admin").data)
        self.assertIn(b"Judging complete", first.get("/complete").data)
        self.assertIn(b"Final ranking", self.admin.get("/admin").data)
        ranking = csv_rows(self.admin.get("/admin/ranking.csv"))
        self.assertEqual((ranking[0]["Team"], ranking[0]["Mean out of 70"]), ("NestWatch", "53.000000"))
        self.assertTrue(all(row["Rank"] == "2" for row in ranking[1:-1]))
        self.assertEqual((ranking[-1]["Team"], ranking[-1]["Mean out of 70"], ranking[-1]["Rank"]),
                         ("RackSmart", "0.000000", "18"))
        detail = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual(len(detail), 36)
        sheet = next(row for row in detail if row["Team"] == "NestWatch" and row["Judge"] == "Panelist One")
        self.assertEqual(sheet["Weighted total out of 70"], "36")
        self.assertEqual([sheet[item.label] for item in RUBRIC], list("012345"))
        self.assertIn(b"Panelist One", self.admin.get("/admin/judges/1").data)

    def test_resume_validation_access_and_edits(self):
        code = self.invite("Test judge")
        client = self.login(code)
        self.assertEqual(client.get("/score/18").status_code, 200)
        self.assertEqual(client.get("/score/999").status_code, 404)
        self.assertEqual(client.post("/score/12", data={"revision": "0"}).status_code, 400)
        self.assertEqual(self.submit(client, 12, [5, 5]).status_code, 422)
        self.assertEqual(self.submit(client, 12, [5, 5, 5, 5, 5, 6]).status_code, 422)
        self.assertEqual(client.get("/score").location, "/score/12")
        self.assertEqual(client.get("/admin/scorecards.csv").location, "/admin/login")
        self.assertEqual(self.submit(client, 12, [5] * 6).status_code, 303)
        restored = create_app(self.config)
        other = self.login(code, restored)
        self.assertEqual(other.get("/score").location, "/score/14")
        self.assertEqual(self.submit(other, 12, [4] * 6, version=1).status_code, 303)
        self.assertEqual(self.submit(client, 12, [2] * 6, version=1).status_code, 409)
        detail = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual((len(detail), detail[0]["Weighted total out of 70"]), (1, "56"))
        replaced = self.app.test_cli_runner().invoke(args=["replace-code", "1"])
        self.assertEqual(replaced.exit_code, 0)
        replacement = re.search(r"([0-9A-F]{4}(?:-[0-9A-F]{4}){3})", replaced.output)[1]
        guest = self.app.test_client()
        self.assertEqual(post(guest, "/", guest.get("/"), {"code": code}).status_code, 401)
        self.assertEqual(self.login(replacement).get("/score").location, "/score/14")

    def test_jump_to_any_team_and_edit_without_an_extra_vote(self):
        client = self.login(self.invite("Mobile judge"))
        initial = client.get("/score/12").get_data(as_text=True)
        self.assertEqual([int(n) for n in re.findall(r'<a href="/score/(\d+)"', initial)], ORDER)
        self.assertNotIn(b"Save final scorecard", client.get("/score/16").data)
        self.assertEqual(self.submit(client, 16, [2] * 6).location, "/score/12")
        self.assertEqual(self.submit(client, 18, [1] * 6).location, "/score/3")
        self.assertEqual(self.submit(client, 16, [4] * 6).location, "/score/16")
        self.assertEqual(field(client.get("/score/16"), "revision"), "2")
        rows = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual({r["Team"]: r["Weighted total out of 70"] for r in rows},
                         {"Flexfold": "56", "VenueFlow": "14"})
        for number in reversed(ORDER[1:]):
            if number not in (16, 18):
                self.submit(client, number, [3] * 6)
        self.assertIn(b"Save final scorecard", client.get("/score/12").data)
        self.assertEqual(self.submit(client, 12, [0] * 6).location, "/complete")
        self.assertEqual(self.submit(client, 16, [5] * 6).location, "/complete")
        self.assertEqual(len(csv_rows(self.admin.get("/admin/scorecards.csv"))), 18)

    def test_reset_clears_only_scores_and_rejects_previous_round_forms(self):
        codes = [self.invite("First judge"), self.invite("Second judge")]
        first, second = [self.login(code) for code in codes]
        self.submit(first, 12, [1] * 6)
        self.submit(second, 18, [4] * 6)
        old_edit = first.get("/score/12")
        old_blank = second.get("/score/16")
        path = "/admin/reset-scores"
        page = self.admin.get("/admin")
        reset = {"score_round": field(page, "score_round")}
        self.assertIn(b"Confirm reset", page.data)
        self.assertEqual(self.admin.get(path).status_code, 405)
        self.assertEqual(self.admin.post(path, data=reset).status_code, 400)
        self.assertEqual(post(first, path, old_edit, reset).location, "/admin/login")
        guest = self.app.test_client()
        self.assertEqual(post(guest, path, guest.get("/"), reset).location, "/admin/login")
        self.assertEqual(len(csv_rows(self.admin.get("/admin/scorecards.csv"))), 2)

        self.assertEqual(post(self.admin, path, page, reset).location, "/admin")
        self.assertIn(b"0 of 36 scorecards saved across 2 registered judges", self.admin.get("/admin").data)
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv")), [])
        self.assertTrue(all(not row["Rank"] and not row["Mean out of 70"]
                            for row in csv_rows(self.admin.get("/admin/ranking.csv"))))
        restarted = create_app(self.config)
        for code in codes:
            self.assertEqual(self.login(code, restarted).get("/score").location, "/score/12")

        scores = {item.key: "5" for item in RUBRIC}
        self.assertEqual(post(second, "/score/16", old_blank, {**scores, "revision": "0", **reset}).status_code, 409)
        self.assertEqual(post(second, "/score/16", old_blank, {**scores, "revision": "0"}).status_code, 409)
        self.assertEqual(self.submit(first, 12, [3] * 6).status_code, 303)
        self.assertEqual(post(first, "/score/12", old_edit, {**scores, "revision": "1", **reset}).status_code, 409)
        self.assertEqual(post(self.admin, path, page, reset).location, "/admin")
        rows = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual([r["Weighted total out of 70"] for r in rows], ["42"])

    def test_upgrading_preserves_existing_scores_and_open_forms(self):
        code = self.invite("Returning judge")
        client = self.login(code)
        self.submit(client, 12, [4] * 6)
        # The deployed schema predates the score_round setting and hidden form field.
        db = sqlite3.connect(self.config["DATABASE"])
        try:
            with db:
                db.execute("DELETE FROM settings WHERE name='score_round'")
        finally:
            db.close()
        upgraded = self.login(code, create_app(self.config))
        page = upgraded.get("/score/12")
        self.assertEqual(field(page, "revision"), "1")
        self.assertEqual(field(page, "score_round"), "0")
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv"))[0]["Weighted total out of 70"], "56")
        old_form = {"revision": "1", **{item.key: "5" for item in RUBRIC}}
        self.assertEqual(post(upgraded, "/score/12", page, old_form).status_code, 303)
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv"))[0]["Weighted total out of 70"], "70")

    def test_simultaneous_saves_and_duplicate_invitation(self):
        page = self.admin.get("/admin")
        data = {"name": "Concurrent judge", "invitation": field(page, "invitation")}
        post(self.admin, "/admin/judges", page, data)
        post(self.admin, "/admin/judges", page, data)
        page = self.admin.get("/admin")
        self.assertIn(b"1 registered judge.", page.data)
        code = re.search(r"<code>([A-F0-9-]+)</code>", page.get_data(as_text=True))[1]
        clients = [self.login(code), self.login(code), self.login(self.invite("Another judge"))]
        with ThreadPoolExecutor(max_workers=3) as pool:
            saves = [pool.submit(self.submit, client, 12, [index] * 6, 0) for index, client in enumerate(clients, 1)]
            self.assertTrue(all(save.result().status_code == 303 for save in saves))
        detail = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual(len(detail), 2)
        self.assertIn(detail[0]["Weighted total out of 70"], ("14", "28"))
        self.assertEqual(detail[1]["Weighted total out of 70"], "42")

    def test_panel_codes_are_persistent_and_private_and_legacy_codes_still_work(self):
        original = self.invite("Original panelist")
        judge = self.login(original)
        self.submit(judge, 12, [3] * 6)
        self.assertIn(original.encode(), self.admin.get("/admin").data)
        # Recreate the data and hash-only schema left by the previous release.
        db = sqlite3.connect(self.config["DATABASE"])
        try:
            with db:
                db.execute("DROP TABLE panel_codes")
                db.execute("UPDATE judges SET code_hash=? WHERE id=1", (code_hash(original),))
                db.execute("DELETE FROM settings WHERE name='panel_generation'")
        finally:
            db.close()
        restored = create_app(self.config)
        page = self.admin.get("/admin")
        displayed = re.search(r'Login code <code>([A-F0-9-]+)</code>', page.get_data(as_text=True))[1]
        for code in (original, displayed):
            client = self.login(code, restored)
            self.assertEqual(client.get("/score").location, "/score/14")
            self.assertNotIn(displayed.encode(), client.get("/score/12").data)
            self.assertEqual(client.get("/admin").location, "/admin/login")
        create_app(self.config)
        self.assertIn(displayed.encode(), self.admin.get("/admin").data)
        for route in ("/admin/ranking.csv", "/admin/scorecards.csv"):
            self.assertNotIn(displayed.encode(), self.admin.get(route).data)
        replaced = self.app.test_cli_runner().invoke(args=["replace-code", "1"])
        self.assertEqual(replaced.exit_code, 0)
        new_code = re.search(r"([0-9A-F]{4}(?:-[0-9A-F]{4}){3})", replaced.output)[1]
        self.assertIn(new_code.encode(), self.admin.get("/admin").data)
        self.assertEqual(self.login(new_code).get("/score").location, "/score/14")
        guest = self.app.test_client()
        for code in (original, displayed):
            self.assertEqual(post(guest, "/", guest.get("/"), {"code": code}).status_code, 401)

    def test_remove_panel_invalidates_codes_sessions_and_stale_admin_forms(self):
        first_code, second_code = self.invite("One"), self.invite("Two")
        first, second = self.login(first_code), self.login(second_code)
        self.submit(first, 12, [4] * 6)
        self.submit(second, 18, [2] * 6)
        # A signed pre-upgrade session contains only a judge ID and still must be revoked.
        with first.session_transaction() as cookie:
            del cookie["panel_generation"]
        score_page = first.get("/score/12")
        path = "/admin/clear-judges"
        page = self.admin.get("/admin")
        generation = {"panel_generation": field(page, "panel_generation")}
        self.assertEqual(self.admin.get(path).status_code, 405)
        self.assertEqual(self.admin.post(path, data=generation).status_code, 400)
        self.assertEqual(post(first, path, score_page, generation).location, "/admin/login")
        self.assertEqual(len(csv_rows(self.admin.get("/admin/scorecards.csv"))), 2)
        self.assertEqual(post(self.admin, path, page, generation).location, "/admin")
        self.assertIn(b"0 registered judges", self.admin.get("/admin").data)
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv")), [])
        ranks = csv_rows(self.admin.get("/admin/ranking.csv"))
        self.assertEqual(len(ranks), 18)
        self.assertTrue(all(r["Judges registered"] == "0" and not r["Rank"] for r in ranks))
        guest = self.app.test_client()
        for code in (first_code, second_code):
            self.assertEqual(post(guest, "/", guest.get("/"), {"code": code}).status_code, 401)
        post(self.admin, "/admin/judges", page, {**generation, "name": "Stale", "invitation": field(page, "invitation")})
        self.assertIn(b"0 registered judges", self.admin.get("/admin").data)
        fresh = self.login(self.invite("New judge"))
        self.submit(fresh, 12, [5] * 6)
        self.assertEqual(first.get("/score/12").location, "/")
        self.assertEqual(second.get("/score", follow_redirects=True).request.path, "/")
        self.assertEqual(post(self.admin, path, page, generation).location, "/admin")
        self.assertEqual([r["Judge"] for r in csv_rows(self.admin.get("/admin/scorecards.csv"))], ["New judge"])

    def test_remove_one_judge_preserves_other_scores_and_revokes_only_the_target(self):
        keep_code = self.invite("Sam")
        original_form = self.admin.get("/admin")
        invitation = {"name": "Sam", "invitation": field(original_form, "invitation"),
                      "panel_generation": field(original_form, "panel_generation")}
        post(self.admin, "/admin/judges", original_form, invitation)
        removed_code = re.search(r"<code>([A-F0-9-]+)</code>", self.admin.get("/admin").get_data(as_text=True))[1]
        keep, removed = self.login(keep_code), self.login(removed_code)
        self.submit(keep, 12, [5] * 6)
        self.submit(removed, 12, [1] * 6)
        self.submit(removed, 18, [3] * 6)
        old_sheet = removed.get("/score/12")
        page = self.admin.get("/admin")
        path = "/admin/judges/2/remove"
        self.assertIn(f'action="{path}"'.encode(), page.data)
        self.assertIn(b"Sam (judge #2)", page.data)
        self.assertEqual(self.admin.get(path).status_code, 405)
        self.assertEqual(self.admin.post(path).status_code, 400)
        guest = self.app.test_client()
        self.assertEqual(post(guest, path, guest.get("/"), {}).location, "/admin/login")
        self.assertEqual(post(removed, path, old_sheet, {}).location, "/admin/login")
        self.assertEqual(len(csv_rows(self.admin.get("/admin/scorecards.csv"))), 3)

        self.assertEqual(post(self.admin, path, page, {}).location, "/admin")
        self.assertEqual(self.admin.get("/admin/judges/2").status_code, 404)
        dashboard = self.admin.get("/admin")
        self.assertIn(keep_code.encode(), dashboard.data)
        self.assertNotIn(removed_code.encode(), dashboard.data)
        self.assertIn(b"1 of 18 scorecards saved across 1 registered judge", dashboard.data)
        ranks = {row["Team"]: row for row in csv_rows(self.admin.get("/admin/ranking.csv"))}
        self.assertEqual(ranks["NestWatch"]["Mean out of 70"], "70.000000")
        self.assertEqual(ranks["VenueFlow"]["Rank"], "")
        self.assertEqual(self.login(keep_code).get("/score").location, "/score/14")
        self.assertEqual(post(guest, "/", guest.get("/"), {"code": removed_code}).status_code, 401)

        # Replaying the invitation, or the removal after issuing a fresh invitation,
        # must not recreate the account or transfer its old session to the new judge.
        post(self.admin, "/admin/judges", original_form, invitation)
        self.assertIn(b"1 registered judge.", self.admin.get("/admin").data)
        replacement = self.login(self.invite("Sam"))
        with replacement.session_transaction() as cookie:
            replacement_id = cookie["judge_id"]
        self.assertGreater(replacement_id, 2)
        self.submit(replacement, 18, [4] * 6)
        self.assertEqual(post(self.admin, path, page, {}).location, "/admin")
        old_data = {"score_round": field(old_sheet, "score_round"), "revision": "0",
                    **{item.key: "2" for item in RUBRIC}}
        self.assertEqual(post(removed, "/score/14", old_sheet, old_data).location, "/")
        self.assertEqual(self.submit(keep, 14, [4] * 6).status_code, 303)
        rows = csv_rows(self.admin.get("/admin/scorecards.csv"))
        self.assertEqual([(r["Judge ID"], r["Team #"]) for r in rows],
                         [("1", "12"), ("1", "14"), (str(replacement_id), "18")])

    def test_existing_panel_migrates_and_last_judge_can_be_removed(self):
        code = self.invite("Original")
        original = self.login(code)
        self.submit(original, 12, [5] * 6)
        db = sqlite3.connect(self.config["DATABASE"])
        try:
            with db:
                db.execute("DROP TABLE judge_registrations")
        finally:
            db.close()
        upgraded = create_app(self.config)
        self.assertEqual(self.login(code, upgraded).get("/score").location, "/score/14")
        page = self.admin.get("/admin")
        self.assertEqual(post(self.admin, "/admin/judges/1/remove", page, {}).status_code, 303)
        self.assertIn(b"0 registered judges", self.admin.get("/admin").data)
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv")), [])
        create_app(self.config)
        new_judge = self.login(self.invite("Next panelist"))
        self.assertEqual(original.get("/score").location, "/")
        self.assertEqual(self.submit(new_judge, 12, [3] * 6).status_code, 303)
        self.assertEqual(csv_rows(self.admin.get("/admin/scorecards.csv"))[0]["Judge ID"], "2")

    def test_rubric_is_on_scorecards_only_and_explains_the_scale_and_weights(self):
        judge = self.login(self.invite("Rubric reader"))
        self.submit(judge, 12, [0, 3, 0, 0, 0, 0])
        sheet = judge.get("/score/12").get_data(as_text=True)
        guest = self.app.test_client()
        for route in ("/", "/admin/login"):
            page = guest.get(route).get_data(as_text=True)
            self.assertNotIn("Scoring rubric", page)
            self.assertNotIn("Technical approach", page)
            self.assertNotIn('aria-label="Rating scale"', page)
        for score, label in enumerate(("No evidence", "Minimal evidence", "Limited evidence",
                                       "Adequate evidence", "Strong evidence", "Fully meets the criterion")):
            self.assertIn(f"<strong>{score}</strong> {label}", sheet)
        self.assertIn("3 × 4 = 12 of 20 points", sheet)
        self.assertIn("70 points in total", sheet)
        for criterion in RUBRIC:
            self.assertIn(f"{criterion.label} <strong>×{criterion.weight}</strong>", sheet)
            self.assertIn(f"Weight {criterion.weight} · {5 * criterion.weight} pts max", sheet)
        self.assertIn("data-points>3 × 4 = 12 of 20 points", sheet)
        self.assertIn("data-points>0 × 3 = 0 of 15 points", sheet)


if __name__ == "__main__":
    unittest.main()
