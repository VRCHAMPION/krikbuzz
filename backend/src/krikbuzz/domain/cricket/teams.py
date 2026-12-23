"""Default simulated teams and team/setup validation.

All names are fictional. The squads follow a credible T20 shape: two openers, a top-order
batter, a middle order, a wicketkeeper, three all-rounders and specialist bowlers.
"""

from krikbuzz.domain.cricket.bowling import schedule_is_feasible
from krikbuzz.domain.cricket.errors import InvalidTeam
from krikbuzz.domain.cricket.models import (
    BowlingStyle,
    MatchSetup,
    Player,
    Role,
    Team,
)
from krikbuzz.domain.cricket.state import MAX_BOWLER_OVERS, MAX_OVERS

SQUAD_SIZE = 11
MIN_BOWLERS = 5  # 5 x 4 overs is exactly one innings


def _batter(pid: str, name: str, pos: int, bat: int, power: int, rot: int, aggr: int) -> Player:
    return Player(pid, name, Role.BATTER, pos, bat, power, rot, aggr)


def _keeper(pid: str, name: str, pos: int, bat: int, power: int, rot: int, aggr: int) -> Player:
    return Player(pid, name, Role.WICKETKEEPER, pos, bat, power, rot, aggr)


def _bowler(
    pid: str,
    name: str,
    role: Role,
    pos: int,
    bat: tuple[int, int, int, int],
    bowl: tuple[int, int, int],
    style: BowlingStyle,
) -> Player:
    batting, power, rotation, aggression = bat
    bowling, discipline, wicket_taking = bowl
    return Player(
        pid, name, role, pos, batting, power, rotation, aggression,
        bowling, discipline, wicket_taking, style,
    )  # fmt: skip


def indus_monsoons() -> Team:
    p = "mon"
    return Team(
        id=p,
        name="Indus Monsoons",
        code="MON",
        players=(
            _batter(f"{p}-01", "Aarav Khanna", 1, 80, 74, 66, 72),
            _batter(f"{p}-02", "Vihaan Deshmukh", 2, 76, 70, 70, 68),
            _batter(f"{p}-03", "Kabir Malhotra", 3, 82, 68, 78, 55),
            _batter(f"{p}-04", "Dev Iyengar", 4, 74, 78, 62, 70),
            _keeper(f"{p}-05", "Ishaan Bhatt", 5, 68, 76, 60, 78),
            _bowler(f"{p}-06", "Rudra Chauhan", Role.ALL_ROUNDER, 6, (66, 82, 55, 80), (58, 52, 55), BowlingStyle.MEDIUM_PACE),
            _bowler(f"{p}-07", "Tanmay Joshi", Role.ALL_ROUNDER, 7, (62, 60, 64, 60), (70, 74, 62), BowlingStyle.OFF_SPIN),
            _bowler(f"{p}-08", "Parth Nambiar", Role.ALL_ROUNDER, 8, (48, 52, 50, 58), (72, 68, 70), BowlingStyle.PACE),
            _bowler(f"{p}-09", "Yash Rathore", Role.BOWLER, 9, (30, 38, 35, 55), (82, 72, 84), BowlingStyle.PACE),
            _bowler(f"{p}-10", "Siddharth Menon", Role.BOWLER, 10, (25, 30, 30, 40), (78, 76, 76), BowlingStyle.LEG_SPIN),
            _bowler(f"{p}-11", "Zayan Qureshi", Role.BOWLER, 11, (22, 28, 28, 35), (76, 70, 74), BowlingStyle.PACE),
        ),
    )  # fmt: skip


def outback_falcons() -> Team:
    p = "fal"
    return Team(
        id=p,
        name="Outback Falcons",
        code="FAL",
        players=(
            _batter(f"{p}-01", "Lachlan Pemberton", 1, 80, 76, 62, 76),
            _batter(f"{p}-02", "Cooper Hallett", 2, 74, 72, 66, 70),
            _batter(f"{p}-03", "Riley Tarrant", 3, 80, 66, 76, 52),
            _batter(f"{p}-04", "Hayden Brockman", 4, 72, 74, 62, 66),
            _keeper(f"{p}-05", "Finn Ashworth", 5, 70, 80, 58, 80),
            _bowler(f"{p}-06", "Mason Garrity", Role.ALL_ROUNDER, 6, (68, 80, 58, 78), (60, 54, 58), BowlingStyle.MEDIUM_PACE),
            _bowler(f"{p}-07", "Callum Whitford", Role.ALL_ROUNDER, 7, (60, 58, 62, 58), (72, 72, 64), BowlingStyle.LEFT_ARM_SPIN),
            _bowler(f"{p}-08", "Nate Ridley", Role.ALL_ROUNDER, 8, (46, 54, 48, 58), (74, 66, 72), BowlingStyle.PACE),
            _bowler(f"{p}-09", "Jordan Fenwick", Role.BOWLER, 9, (30, 36, 34, 52), (84, 74, 86), BowlingStyle.PACE),
            _bowler(f"{p}-10", "Archer Dunmore", Role.BOWLER, 10, (24, 30, 28, 40), (76, 78, 74), BowlingStyle.LEG_SPIN),
            _bowler(f"{p}-11", "Beau Kincaid", Role.BOWLER, 11, (20, 28, 26, 34), (78, 72, 76), BowlingStyle.PACE),
        ),
    )  # fmt: skip


def cape_strikers() -> Team:
    p = "cap"
    return Team(
        id=p,
        name="Cape Strikers",
        code="CAP",
        players=(
            _batter(f"{p}-01", "Ruan Delport", 1, 80, 72, 64, 74),
            _batter(f"{p}-02", "Sipho Ntuli", 2, 75, 70, 68, 70),
            _batter(f"{p}-03", "Kobus Brandt", 3, 78, 66, 76, 52),
            _batter(f"{p}-04", "Thando Mabaso", 4, 73, 76, 62, 68),
            _keeper(f"{p}-05", "Jaco Venter", 5, 69, 78, 60, 78),
            _bowler(f"{p}-06", "Warrick Pienaar", Role.ALL_ROUNDER, 6, (67, 80, 56, 79), (60, 56, 58), BowlingStyle.MEDIUM_PACE),
            _bowler(f"{p}-07", "Neo Mthembu", Role.ALL_ROUNDER, 7, (60, 58, 62, 58), (70, 72, 62), BowlingStyle.OFF_SPIN),
            _bowler(f"{p}-08", "Dirk Lombard", Role.ALL_ROUNDER, 8, (47, 54, 48, 57), (74, 66, 72), BowlingStyle.PACE),
            _bowler(f"{p}-09", "Anele Zulu", Role.BOWLER, 9, (30, 36, 34, 52), (85, 73, 86), BowlingStyle.PACE),
            _bowler(f"{p}-10", "Ethan Marais", Role.BOWLER, 10, (24, 30, 28, 40), (75, 78, 73), BowlingStyle.LEG_SPIN),
            _bowler(f"{p}-11", "Mpho Sithole", Role.BOWLER, 11, (20, 28, 26, 34), (80, 72, 78), BowlingStyle.PACE),
        ),
    )  # fmt: skip


def thames_royals() -> Team:
    p = "tha"
    return Team(
        id=p,
        name="Thames Royals",
        code="THA",
        players=(
            _batter(f"{p}-01", "Oliver Ashcroft", 1, 79, 73, 64, 74),
            _batter(f"{p}-02", "Harry Whitlock", 2, 75, 70, 68, 68),
            _batter(f"{p}-03", "Edward Pemberley", 3, 81, 66, 78, 54),
            _batter(f"{p}-04", "Jack Thorncombe", 4, 73, 77, 62, 70),
            _keeper(f"{p}-05", "Henry Fothergill", 5, 69, 77, 60, 78),
            _bowler(f"{p}-06", "Charlie Radcliffe", Role.ALL_ROUNDER, 6, (66, 80, 56, 78), (59, 53, 57), BowlingStyle.MEDIUM_PACE),
            _bowler(f"{p}-07", "Rory Kingsley", Role.ALL_ROUNDER, 7, (61, 59, 63, 59), (71, 73, 63), BowlingStyle.LEFT_ARM_SPIN),
            _bowler(f"{p}-08", "Tom Hargreaves", Role.ALL_ROUNDER, 8, (49, 53, 50, 58), (72, 70, 70), BowlingStyle.OFF_SPIN),
            _bowler(f"{p}-09", "Sam Wetherby", Role.BOWLER, 9, (31, 37, 35, 53), (83, 73, 85), BowlingStyle.PACE),
            _bowler(f"{p}-10", "Alfie Cranmer", Role.BOWLER, 10, (25, 30, 30, 40), (77, 77, 75), BowlingStyle.LEG_SPIN),
            _bowler(f"{p}-11", "Freddie Goodwin", Role.BOWLER, 11, (21, 28, 27, 35), (77, 71, 75), BowlingStyle.PACE),
        ),
    )  # fmt: skip


def all_teams() -> tuple[Team, Team, Team, Team]:
    """The four fictional sides that rotate through the endless match stream (SIM-002.5)."""
    return indus_monsoons(), outback_falcons(), cape_strikers(), thames_royals()


def default_teams() -> tuple[Team, Team]:
    """The original fixture pair; kept stable so deterministic tests do not change."""
    return indus_monsoons(), outback_falcons()


def _check_rating(team: Team, player: Player, name: str, value: int, low: int) -> None:
    if not low <= value <= 100:
        raise InvalidTeam(f"{team.name}: {player.name} has {name}={value}, expected {low}-100")


def validate_team(team: Team) -> None:
    """Raise InvalidTeam unless the team can field a full, legal T20 innings."""
    players = team.players
    if len(players) != SQUAD_SIZE:
        raise InvalidTeam(f"{team.name}: needs exactly {SQUAD_SIZE} players, has {len(players)}")
    if len({p.id for p in players}) != len(players):
        raise InvalidTeam(f"{team.name}: player ids must be unique")
    if len({p.name for p in players}) != len(players):
        raise InvalidTeam(f"{team.name}: player names must be unique")
    if sorted(p.batting_position for p in players) != list(range(1, SQUAD_SIZE + 1)):
        raise InvalidTeam(f"{team.name}: batting positions must be exactly 1-{SQUAD_SIZE}")

    for p in players:
        for name in ("batting", "power", "rotation", "aggression"):
            _check_rating(team, p, name, getattr(p, name), 1)
        for name in ("bowling", "discipline", "wicket_taking"):
            _check_rating(team, p, name, getattr(p, name), 0)
        if p.can_bowl:
            if p.discipline == 0 or p.wicket_taking == 0 or p.style is None:
                raise InvalidTeam(
                    f"{team.name}: bowler {p.name} needs discipline, wicket-taking and a style"
                )
        elif p.discipline or p.wicket_taking or p.style is not None:
            raise InvalidTeam(
                f"{team.name}: {p.name} has bowling attributes but a bowling rating of 0"
            )

    keepers = [p for p in players if p.role is Role.WICKETKEEPER]
    if len(keepers) != 1:
        raise InvalidTeam(f"{team.name}: needs exactly one wicketkeeper, has {len(keepers)}")
    if keepers[0].can_bowl:
        raise InvalidTeam(f"{team.name}: the wicketkeeper cannot bowl")

    bowlers = team.bowler_ids
    if len(bowlers) < MIN_BOWLERS:
        raise InvalidTeam(f"{team.name}: needs at least {MIN_BOWLERS} bowlers, has {len(bowlers)}")
    quotas = (MAX_BOWLER_OVERS,) * len(bowlers)
    if not schedule_is_feasible(quotas, None, MAX_OVERS):
        raise InvalidTeam(f"{team.name}: bowlers cannot legally complete {MAX_OVERS} overs")


def validate_setup(setup: MatchSetup) -> None:
    if setup.cycle_no < 1:
        raise InvalidTeam("cycle number must be 1 or higher")
    if setup.team_a.id == setup.team_b.id:
        raise InvalidTeam("a match needs two different teams")
    validate_team(setup.team_a)
    validate_team(setup.team_b)
    shared = {p.id for p in setup.team_a.players} & {p.id for p in setup.team_b.players}
    if shared:
        raise InvalidTeam(f"teams share player ids: {sorted(shared)}")
    if setup.toss_winner_id not in (setup.team_a.id, setup.team_b.id):
        raise InvalidTeam("the toss winner must be one of the two teams")
