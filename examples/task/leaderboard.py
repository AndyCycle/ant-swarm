def rank_players(players):
    """Return players ordered by their current points, highest first."""
    return sorted(players, key=lambda player: player["score"], reverse=True)
