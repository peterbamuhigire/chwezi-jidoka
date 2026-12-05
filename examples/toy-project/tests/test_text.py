"""Starting tests for the toy project. The agent adds the tests that TASK-001 asks for."""
import unittest

import toy.text


class ImportTests(unittest.TestCase):
    """The package imports; this keeps the slice gate green before any work is done."""

    def test_module_imports(self):
        """toy.text exposes slugify."""
        self.assertTrue(callable(toy.text.slugify))


if __name__ == '__main__':
    unittest.main()
