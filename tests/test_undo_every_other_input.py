"""The other half of the specs of test_undo_every_input."""
import unittest

from tests import test_undo_every_input


class UndoEveryOtherInput(test_undo_every_input.UndoEveryInput):
    PART = 1


if __name__ == "__main__":
    unittest.main()
