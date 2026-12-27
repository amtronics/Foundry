import unittest

from main import count_words


class CountWordsTests(unittest.TestCase):
    def test_blank_input(self):
        self.assertEqual(count_words(""), 0)
        self.assertEqual(count_words(" \t\n"), 0)

    def test_mixed_whitespace(self):
        self.assertEqual(count_words("  one  two\nthree "), 3)
