import csv
import hashlib
import hmac
import io
import os
import secrets
import sqlite3
from collections import defaultdict
from datetime import timedelta
from fractions import Fraction
from functools import wraps
from pathlib import Path

import click
from flask import (Flask, Response, abort, current_app, flash, g, redirect,
                   render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from event import MAX_SCORE, RUBRIC, load_teams, weighted_score


ROOT = Path(__file__).resolve().parent
FIELDS = ", ".join(item.key for item in RUBRIC)
SCORE_COLUMNS = ", ".join(
    f"{item.key} INTEGER NOT NULL CHECK(typeof({item.key}) = 'integer' AND {item.key} BETWEEN 0 AND 5)"
    for item in RUBRIC
)


def connect(filename):
    connection = sqlite3.connect(filename, timeout=12)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def initialize(filename):
    db = connect(filename)
    try:
        db.executescript(f"""
            CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS judges (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, code_hash TEXT NOT NULL UNIQUE,
                invitation_request TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS judge_registrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, invitation_request TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS panel_codes (
                judge_id INTEGER PRIMARY KEY REFERENCES judges(id) ON DELETE CASCADE,
                code_hash TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS scorecards (
                judge_id INTEGER NOT NULL REFERENCES judges(id), team_number INTEGER NOT NULL,
                {SCORE_COLUMNS}, revision INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(judge_id, team_number)
            );
        """)
        with db:
            # Keep existing IDs on upgrade. Each ID and invitation belongs to one
            # registration, even after its judge is removed and a request is replayed.
            db.execute("INSERT OR IGNORE INTO judge_registrations(id, invitation_request) "
                       "SELECT id, invitation_request FROM judges")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('session_key', ?)", (secrets.token_hex(32),))
            db.execute("INSERT OR IGNORE INTO settings VALUES ('score_round', '0')")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('panel_generation', '0')")
            key = db.execute("SELECT value FROM settings WHERE name='session_key'").fetchone()[0]
            # Earlier versions stored only a hash. Give those judges a shareable code
            # for the same account, while allowing their previously issued code at sign-in.
            missing = db.execute("SELECT id, code_hash FROM judges WHERE id NOT IN "
                                 "(SELECT judge_id FROM panel_codes)").fetchall()
            for judge in missing:
                index_panel_code(db, key, judge["id"], judge["code_hash"])
            return key
    finally:
        db.close()


def database():
    if "database" not in g:
        g.database = connect(current_app.config["DATABASE"])
    return g.database


def setting(name):
    row = database().execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
    return row["value"] if row else None


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def code_hash(code):
    normalized = "".join(code.split()).replace("-", "").upper()
    return hashlib.sha256(normalized.encode()).hexdigest()


def panel_code(key, judge_seed):
    # Legacy accounts use their original code hash as the seed. Newly issued or
    # rotated codes use a random seed, so the dashboard can reproduce the code.
    message = b"judging/panel-code/v1\0" + bytes.fromhex(judge_seed)
    raw = hmac.digest(key.encode(), message, "sha256")[:8].hex().upper()
    return "-".join(raw[i:i+4] for i in range(0, len(raw), 4))


def index_panel_code(db, key, judge_id, judge_seed):
    code = panel_code(key, judge_seed)
    db.execute("INSERT INTO panel_codes(judge_id, code_hash) VALUES (?, ?) "
               "ON CONFLICT(judge_id) DO UPDATE SET code_hash=excluded.code_hash", (judge_id, code_hash(code)))
    return code


def sign_in(**identity):
    session.clear()
    session.permanent = True
    session.update(identity)


def judge_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        db = database()
        # Keep authorization and the score read/write in the same panel and round.
        db.execute("BEGIN IMMEDIATE" if request.method == "POST" else "BEGIN")
        g.judge = db.execute("SELECT id, name FROM judges WHERE id=? AND "
                             "(SELECT value FROM settings WHERE name='panel_generation')=?",
                             (session.get("judge_id"), session.get("panel_generation", "0"))).fetchone()
        if g.judge is None:
            if "judge_id" in session:
                session.clear()
            return redirect(url_for("index"))
        return view(*args, **kwargs)
    return wrapped


def organizer_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("organizer_token") or session["organizer_token"] != setting("organizer_token"):
            return redirect(url_for("organizer_login"))
        return view(*args, **kwargs)
    return wrapped


def sheets_for(judge_id):
    rows = database().execute("SELECT * FROM scorecards WHERE judge_id=?", (judge_id,))
    return {row["team_number"]: row for row in rows}


def first_unscored(sheets, after_order=0):
    teams = current_app.config["TEAMS"]
    ordered = teams[after_order:] + teams[:after_order]
    return next((team for team in ordered if team.number not in sheets), None)


def progress_url(sheets, after_order=0):
    team = first_unscored(sheets, after_order)
    return url_for("scorecard", number=team.number) if team else url_for("complete")


def ranking_snapshot():
    db = database()
    db.execute("BEGIN")
    try:
        judges = db.execute("""
            SELECT j.id, j.name, j.code_hash, COUNT(s.team_number) AS saved
            FROM judges j LEFT JOIN scorecards s ON s.judge_id=j.id
            GROUP BY j.id ORDER BY j.name COLLATE NOCASE, j.id
        """).fetchall()
        totals = defaultdict(list)
        for sheet in db.execute("SELECT * FROM scorecards"):
            totals[sheet["team_number"]].append(weighted_score(sheet))
    finally:
        db.rollback()  # End the read snapshot before rendering.
    rows = []
    for team in current_app.config["TEAMS"]:
        scores = totals[team.number]
        mean = Fraction(sum(scores), len(scores)) if scores else None
        rows.append(dict(team=team, count=len(scores), mean=mean, rank=None))
    rows.sort(key=lambda row: (row["mean"] is None, -(row["mean"] or 0), row["team"].order))
    previous = rank = None
    for position, row in enumerate(rows, 1):
        if row["mean"] is not None:
            if row["mean"] != previous:
                rank = position
                previous = row["mean"]
            row["rank"] = rank
    return judges, rows


def csv_response(filename, header, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(header)
    for row in rows:
        writer.writerow(["'" + cell if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@"))
                         else cell for cell in row])
    return Response("\ufeff" + output.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def create_app(config=None):
    instance = Path(os.environ.get("JUDGING_INSTANCE", ROOT / "instance")).resolve()
    app = Flask(__name__, instance_path=str(instance))
    app.config.from_mapping(DATABASE=instance / "judging.sqlite3", TEAMS=load_teams(ROOT / "data"),
                            SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                            PERMANENT_SESSION_LIFETIME=timedelta(days=7), MAX_CONTENT_LENGTH=16384)
    app.config.update(config or {})
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    app.secret_key = initialize(app.config["DATABASE"])
    teams = app.config["TEAMS"]
    by_number = {team.number: team for team in teams}
    app.jinja_env.globals.update(rubric=RUBRIC, maximum=MAX_SCORE, teams=teams,
                                 csrf_token=csrf_token, weighted_score=weighted_score,
                                 new_request_id=lambda: secrets.token_urlsafe(18))
    app.jinja_env.filters["mean_points"] = lambda mean: f"{float(mean):.2f}" if mean is not None else "—"

    @app.teardown_appcontext
    def close_database(_error):
        db = g.pop("database", None)
        if db is not None:
            db.close()

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            supplied = request.form.get("_csrf", "")
            token = session.get("_csrf")
            if not token or not secrets.compare_digest(supplied.encode(), token.encode()):
                abort(400, "This form has expired. Reopen the page and try again.")

    @app.after_request
    def response_headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.errorhandler(sqlite3.OperationalError)
    def database_error(error):
        if "locked" not in str(error).lower() and "busy" not in str(error).lower():
            raise error
        return render_template("message.html", heading="Please try again",
                               message="The scorebook is busy. Go back and submit the form again."), 503, {"Retry-After": "3"}

    @app.errorhandler(400)
    @app.errorhandler(409)
    def form_error(error):
        return render_template("message.html", heading="Check your scorecard", message=error.description), error.code

    @app.cli.command("set-admin")
    @click.password_option(prompt="Organizer password (at least 12 characters)")
    def set_admin(password):
        """Set or change the organizer password without displaying it."""
        if len(password) < 12:
            raise click.ClickException("Use at least 12 characters.")
        db = database()
        with db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)",
                           [("admin_hash", generate_password_hash(password)),
                            ("organizer_token", secrets.token_hex(24))])
        click.echo("Organizer password saved. Open /admin to register your judges.")

    @app.cli.command("replace-code")
    @click.argument("judge_id", type=int)
    def replace_code(judge_id):
        """Issue a replacement code for an existing judge, keeping saved scores."""
        seed = secrets.token_hex(32)
        db = database()
        with db:
            db.execute("BEGIN IMMEDIATE")
            judge = db.execute("SELECT name FROM judges WHERE id=?", (judge_id,)).fetchone()
            if judge is None:
                raise click.ClickException("Judge ID not found.")
            db.execute("UPDATE judges SET code_hash=? WHERE id=?", (seed, judge_id))
            code = index_panel_code(db, app.secret_key, judge_id, seed)
        click.echo(f"{judge['name']} · {code}")

    @app.route("/", methods=["GET", "POST"])
    def index():
        if session.get("judge_id"):
            return redirect(url_for("resume"))
        if request.method == "POST":
            digest = code_hash(request.form.get("code", ""))
            judge = database().execute("""
                SELECT id, (SELECT value FROM settings WHERE name='panel_generation') AS generation
                FROM judges WHERE id IN (
                    SELECT judge_id FROM panel_codes WHERE code_hash=?
                    UNION ALL SELECT id FROM judges WHERE code_hash=?
                )
            """, (digest, digest)).fetchone()
            if judge is None:
                return render_template("entry.html", error="That code was not recognized. Check the code from your organizer."), 401
            sign_in(judge_id=judge["id"], panel_generation=judge["generation"])
            return redirect(url_for("resume"), code=303)
        return render_template("entry.html")

    @app.post("/sign-out")
    def logout():
        session.clear()
        return redirect(url_for("index"), code=303)

    @app.get("/score")
    @judge_only
    def resume():
        return redirect(progress_url(sheets_for(g.judge["id"])))

    @app.route("/score/<int:number>", methods=["GET", "POST"])
    @judge_only
    def scorecard(number):
        team = by_number.get(number)
        if team is None:
            abort(404)
        db = database()
        score_round = setting("score_round")
        sheets = sheets_for(g.judge["id"])
        saved = sheets.get(number)
        error = None
        values = saved if saved is not None else {}
        if request.method == "POST":
            # A form opened before the upgrade belongs to the original round.
            if request.form.get("score_round", "0") != score_round:
                abort(409, "The organizer reset all scores. Reopen the scorebook to enter scores for the new round.")
            revision = request.form.get("revision", type=int)
            if revision == 0 and saved is not None:
                return redirect(progress_url(sheets), code=303)
            if revision != (saved["revision"] if saved is not None else 0):
                abort(409, "Another tab saved this sheet. Reopen it to review the latest scores before editing.")
            values = {}
            for item in RUBRIC:
                choices = request.form.getlist(item.key)
                if len(choices) == 1 and choices[0] in ("0", "1", "2", "3", "4", "5"):
                    values[item.key] = int(choices[0])
            if len(values) == len(RUBRIC):
                parameters = [values[item.key] for item in RUBRIC]
                if saved is not None:
                    updates = ", ".join(f"{item.key}=?" for item in RUBRIC)
                    db.execute(f"UPDATE scorecards SET {updates}, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
                               "WHERE judge_id=? AND team_number=?", (*parameters, g.judge["id"], number))
                else:
                    placeholders = ", ".join("?" for _ in RUBRIC)
                    db.execute(f"INSERT INTO scorecards (judge_id,team_number,{FIELDS}) VALUES (?,?,{placeholders})",
                               (g.judge["id"], number, *parameters))
                db.commit()
                flash(f"{team.name} saved · {weighted_score(values)} / {MAX_SCORE}")
                sheets[number] = values
                if saved is not None and len(sheets) < len(teams):
                    return redirect(url_for("scorecard", number=number), code=303)
                return redirect(progress_url(sheets, after_order=team.order), code=303)
            db.rollback()
            error = "Choose one score from 0 to 5 for each of the six criteria."
        return render_template("scorecard.html", team=team, saved=saved, sheets=sheets, score_round=score_round,
                               values=values, error=error), 422 if error else 200

    @app.get("/complete")
    @judge_only
    def complete():
        sheets = sheets_for(g.judge["id"])
        if first_unscored(sheets):
            return redirect(progress_url(sheets))
        return render_template("complete.html", sheets=sheets)

    @app.route("/admin/login", methods=["GET", "POST"])
    def organizer_login():
        if session.get("organizer_token") and session["organizer_token"] == setting("organizer_token"):
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            stored = setting("admin_hash")
            if not stored or not check_password_hash(stored, request.form.get("password", "")):
                return render_template("entry.html", organizer=True, error="The organizer password was not recognized."), 401
            sign_in(organizer_token=setting("organizer_token"))
            return redirect(url_for("dashboard"), code=303)
        return render_template("entry.html", organizer=True)

    @app.get("/admin")
    @organizer_only
    def dashboard():
        score_round = setting("score_round")
        generation = setting("panel_generation")
        judges, ranking = ranking_snapshot()
        submitted = sum(row["count"] for row in ranking)
        panel = [dict(id=j["id"], name=j["name"], saved=j["saved"],
                      login_code=panel_code(app.secret_key, j["code_hash"])) for j in judges]
        return render_template("dashboard.html", judges=panel, ranking=ranking, submitted=submitted, generation=generation,
                               final=bool(judges) and submitted == len(teams) * len(judges), score_round=score_round)

    @app.post("/admin/reset-scores")
    @organizer_only
    def reset_scores():
        db = database()
        with db:
            # A repeated confirmation from an old dashboard must never clear the new round.
            updated = db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 "
                                 "WHERE name='score_round' AND value=?", (request.form.get("score_round"),))
            if updated.rowcount != 1:
                flash("Scores were already reset. Review the current round before resetting again.")
                return redirect(url_for("dashboard"), code=303)
            removed = db.execute("DELETE FROM scorecards").rowcount
        flash(f"Reset complete. Cleared {removed} saved scorecard{'s' if removed != 1 else ''}.")
        return redirect(url_for("dashboard"), code=303)

    @app.post("/admin/clear-judges")
    @organizer_only
    def clear_judges():
        db = database()
        with db:
            updated = db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 "
                                 "WHERE name='panel_generation' AND value=?", (request.form.get("panel_generation"),))
            if updated.rowcount != 1:
                flash("The panel has changed. Review the current judges before clearing it again.")
                return redirect(url_for("dashboard"), code=303)
            db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='score_round'")
            db.execute("DELETE FROM scorecards")
            removed = db.execute("DELETE FROM judges").rowcount
            db.execute("DELETE FROM judge_registrations")
        flash(f"Removed {removed} judge{'s' if removed != 1 else ''} and cleared their scorecards.")
        return redirect(url_for("dashboard"), code=303)

    @app.post("/admin/judges")
    @organizer_only
    def add_judge():
        name = request.form.get("name", "").strip()
        invitation = request.form.get("invitation", "")
        if not (1 <= len(name) <= 80 and 1 <= len(invitation) <= 64):
            abort(400, "Enter a judge name of up to 80 characters and try again.")
        seed = secrets.token_hex(32)
        db = database()
        with db:
            db.execute("BEGIN IMMEDIATE")
            if request.form.get("panel_generation", "0") != setting("panel_generation"):
                flash("The panel was cleared. Open a fresh form to add this judge.")
                return redirect(url_for("dashboard"), code=303)
            registration = db.execute("INSERT INTO judge_registrations(invitation_request) VALUES(?) "
                                      "ON CONFLICT(invitation_request) DO NOTHING", (invitation,))
            if registration.rowcount:
                judge_id = registration.lastrowid
                db.execute("INSERT INTO judges(id,name,code_hash,invitation_request) VALUES(?,?,?,?)",
                           (judge_id, name, seed, invitation))
                code = index_panel_code(db, app.secret_key, judge_id, seed)
        if registration.rowcount:
            flash({"name": name, "code": code}, "invitation")
        return redirect(url_for("dashboard"), code=303)

    @app.post("/admin/judges/<int:judge_id>/remove")
    @organizer_only
    def remove_judge(judge_id):
        db = database()
        with db:
            db.execute("BEGIN IMMEDIATE")
            judge = db.execute("SELECT name FROM judges WHERE id=?", (judge_id,)).fetchone()
            if judge is None:
                flash("This judge is no longer on the panel.")
                return redirect(url_for("dashboard"), code=303)
            db.execute("DELETE FROM scorecards WHERE judge_id=?", (judge_id,))
            db.execute("DELETE FROM judges WHERE id=?", (judge_id,))
        flash(f"Removed {judge['name']} (judge #{judge_id}) and their scores.")
        return redirect(url_for("dashboard"), code=303)

    @app.get("/admin/judges/<int:judge_id>")
    @organizer_only
    def judge_detail(judge_id):
        judge = database().execute("SELECT id, name FROM judges WHERE id=?", (judge_id,)).fetchone()
        if judge is None:
            abort(404)
        return render_template("judge_detail.html", judge=judge, sheets=sheets_for(judge_id))

    @app.get("/admin/ranking.csv")
    @organizer_only
    def export_ranking():
        judges, ranking = ranking_snapshot()
        return csv_response("team-ranking.csv",
                            ["Rank", "Presentation order", "Team #", "Team", "Judges scored", "Judges registered", "Mean out of 70"],
                            ((r["rank"], r["team"].order, r["team"].number, r["team"].name, r["count"],
                              len(judges), f'{float(r["mean"]):.6f}' if r["mean"] is not None else "") for r in ranking))

    @app.get("/admin/scorecards.csv")
    @organizer_only
    def export_sheets():
        rows = database().execute("SELECT s.*, j.name FROM scorecards s JOIN judges j ON j.id=s.judge_id "
                                  "ORDER BY j.id, s.team_number").fetchall()
        return csv_response("judge-scorecards.csv", ["Judge ID", "Judge", "Presentation order", "Team #", "Team",
                            *(item.label for item in RUBRIC), "Weighted total out of 70", "Saved (UTC)"],
                            ((s["judge_id"], s["name"], by_number[s["team_number"]].order, s["team_number"],
                              by_number[s["team_number"]].name, *(s[item.key] for item in RUBRIC),
                              weighted_score(s), s["updated_at"]) for s in rows))

    return app
