"""Twenty thousand characters of anything are answered within the three seconds of CPU time a user would wait."""
import unittest

from tests.test_misreads import QUOTE, longest


class VeryLongMessages(unittest.TestCase):
    def test_twenty_thousand_characters(self):
        self.assertEqual(longest(self, 20000, QUOTE), [])


if __name__ == "__main__":
    unittest.main()
