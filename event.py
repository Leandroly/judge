import csv
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Criterion:
    key: str
    label: str
    weight: int
    description: str


RUBRIC = (
    Criterion("problem", "Problem statement", 1, "How clearly does the team define the problem, who faces it, and what a successful solution must achieve?"),
    Criterion("approach", "Technical approach", 4, "How well does the team justify its design choices and apply engineering methods to solve the problem?"),
    Criterion("validation", "Test and validation", 3, "How convincingly do the tests and their results show that the design meets its stated requirements?"),
    Criterion("value_prop", "Value proposition", 1, "How convincingly does the proof of concept demonstrate value for the intended users?"),
    Criterion("deliverable", "Deliverable", 2, "How complete and functional is the prototype, system, or other deliverable the team set out to build?"),
    Criterion("appendix", "Appendix", 3, "How well do the supporting calculations, data, and documentation substantiate the team's claims?"),
)
MAX_SCORE = 5 * sum(item.weight for item in RUBRIC)


@dataclass(frozen=True)
class Team:
    order: int
    number: int
    name: str
    members: tuple[str, ...]
    drive_url: str = ""
    judge_notes: str = ""


def load_teams(directory: Path) -> tuple[Team, ...]:
    # The supplied roster has blocks of team numbers above columns of names.
    rosters = {}
    columns = {}
    with (directory / "groups.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream):
            cells = {i: value.strip() for i, value in enumerate(row) if value.strip()}
            if not cells:
                continue
            matches = [re.fullmatch(r"(?:Team\s*)?(\d+)", cell, re.I) for cell in cells.values()]
            if all(matches):
                columns = dict(zip(cells, (int(match[1]) for match in matches)))
                for number in columns.values():
                    if number in rosters:
                        raise ValueError(f"Repeated roster header for team {number}.")
                    rosters[number] = []
            else:
                for column, name in cells.items():
                    if column not in columns:
                        raise ValueError(f"Roster name without a team header: {name}")
                    rosters[columns[column]].append(name)

    with (directory / "presentation_order.csv").open(encoding="utf-8-sig", newline="") as stream:
        teams = tuple(Team(order, int(row["team_number"]), row["team_name"].strip(),
                           tuple(rosters[int(row["team_number"])]),
                           row.get("drive_url", "").strip(), row.get("judge_notes", "").strip())
                      for order, row in enumerate(csv.DictReader(stream), 1))
    numbers = {team.number for team in teams}
    if (not teams or len(numbers) != len(teams) or numbers != set(rosters)
            or any(not team.members or not team.name for team in teams)):
        raise ValueError("Check team numbers, names, and members in both event CSV files.")
    for team in teams:
        if team.drive_url:
            link = urlsplit(team.drive_url)
            if link.scheme != "https" or not link.netloc:
                raise ValueError(f"Team {team.number}: drive_url must be a complete HTTPS URL.")
    return teams


def weighted_score(sheet):
    return sum(sheet[item.key] * item.weight for item in RUBRIC)
