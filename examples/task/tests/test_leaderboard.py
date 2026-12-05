import unittest

from leaderboard import rank_players


class LeaderboardTests(unittest.TestCase):
    def test_new_points_field(self):
        players = [{"name": "Ada", "points": 9}, {"name": "Lin", "points": 15}]
        self.assertEqual([p["name"] for p in rank_players(players)], ["Lin", "Ada"])

    def test_empty_board(self):
        self.assertEqual(rank_players([]), [])


if __name__ == "__main__":
    unittest.main()
