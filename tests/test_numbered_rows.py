import unittest

from profile_manager import _parse_registration_line


class NumberedRowsTests(unittest.TestCase):
    def test_optional_number_preserves_email_password_and_source(self):
        for prefix in ('', '1. ', '  12.\t'):
            row = prefix + '123.demo@example.org | 2. secret | extra'
            with self.subTest(prefix=prefix):
                account = _parse_registration_line(row, 1)
                self.assertEqual(account.email, '123.demo@example.org')
                self.assertEqual(account.password, '2. secret')
                self.assertEqual(account.raw_line, row)