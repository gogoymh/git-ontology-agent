"""test_ways_of_saying in English, a module of its own so that the two run at the same time."""
import unittest

from tests import test_ways_of_saying as ways


class English(ways.EverySpec, unittest.TestCase):
    def test_english(self):
        self.check("en")


if __name__ == "__main__":
    unittest.main()
