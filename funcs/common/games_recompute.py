"""Write Ben's daily game stats to the stats table.

Only ``player == "ben"`` results are ever read here. Comparisons with other
players are computed on read (see games_stats) and never written, so no
stats-table item can expose a roommate, even one flipped public by mistake.
New keys start private, since put_stat defaults ``public`` to False.
"""

from datetime import date

from common.games_parse import GAMES
from common.games_stats import compute_game_stats, compute_overall_stats
from common.games_table import list_results, reparse_stale_results
from common.stats_table import put_stat

OWNER = "ben"
SOURCE = "scheduled summary from game results in activity table"


def recompute_games(game: str | None = None, today: date | None = None) -> dict:
    """Re-parse stale results, then recompute and write stats for one game
    (or all of them, plus the cross-game ``games.all.*`` stats).

    Returns ``{"reparsed": n, "stats": {stat_key: value}}``.
    """
    reparsed = reparse_stale_results(game)

    written: dict = {}
    everything: list[dict] = []
    for g in (game,) if game else GAMES:
        results = list_results(game=g, player=OWNER)
        everything.extend(results)
        for key, value in compute_game_stats(g, results, today=today).items():
            written[f"games.{g}.{key}"] = value

    if game is None:
        for key, value in compute_overall_stats(everything, today=today).items():
            written[f"games.all.{key}"] = value

    for stat_key, value in written.items():
        put_stat(stat_key=stat_key, value=value, source=SOURCE)

    return {"reparsed": reparsed, "stats": written}
