"""Exercise the full judging flow against a separate, temporary database."""
import csv
import io
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import create_app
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
        data = {"name": name, "invitation": field(page, "invitation")}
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

    def test_resume_order_validation_access_and_edits(self):
        code = self.invite("Test judge")
        client = self.login(code)
        page = client.get("/score/12")
        self.assertEqual(client.get("/score/18").location, "/score/12")
        self.assertEqual(post(client, "/score/18", page, {"revision": "0"}).status_code, 409)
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


if __name__ == "__main__":
    unittest.main()
