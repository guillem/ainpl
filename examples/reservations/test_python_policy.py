import unittest

from python_policy import book_result, cancel_plan


class ReservationPolicyTests(unittest.TestCase):
    def test_booking_results(self) -> None:
        for actor, owner, inserted, expected in [
            (2, 2, True, 1),
            (2, 2, False, 2),
            (3, 2, False, 3),
            (3, 2, True, 0),
            (2, 0, False, 0),
            (0, 2, True, 0),
        ]:
            with self.subTest(actor=actor, owner=owner, inserted=inserted):
                self.assertEqual(book_result(actor, owner, inserted), expected)

    def test_cancellation_results(self) -> None:
        for confirmed in (False, True):
            for actor, owner, expected in [
                (2, 2, 4 if confirmed else 7),
                (2, 0, 5),
                (3, 2, 6),
                (0, 0, 0),
                (2, -1, 0),
            ]:
                with self.subTest(actor=actor, owner=owner, confirmed=confirmed):
                    self.assertEqual(cancel_plan(actor, owner, confirmed), expected)


if __name__ == "__main__":
    unittest.main()
