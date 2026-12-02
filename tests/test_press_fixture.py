from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from desk.runtime import connect_database
from press import fixture


class PressFixtureTest(unittest.TestCase):
    def test_reclamp_and_press_supply_independent_readings(self):
        with closing(connect_database(':memory:')) as database:
            fixture.initialize(database)
            with self.assertRaises(LookupError):
                fixture.strike(database)
            first_clamp = fixture.mount(database, 'paper-4', 'N')
            first = fixture.strike(database, 'seen')
            second_clamp = fixture.mount(database, 'paper-4', 'S')
            self.assertNotEqual(first_clamp.number, second_clamp.number)
            self.assertEqual(fixture.read_clamp(database), second_clamp)
            second = fixture.strike(database, 'seen')
            self.assertEqual(fixture.impressions(database), (first, second))
            self.assertEqual((first.sheet, first.label), (second.sheet, second.label))
            strips = [fixture.read_strip(database, number) for number in fixture.tray(database)]
            self.assertEqual(len(strips), 2)
            self.assertEqual({(s.sheet, s.label, s.mark) for s in strips},
                             {('paper-4', 'seen', 'N'), ('paper-4', 'seen', 'S')})
            with self.assertRaises(LookupError):
                fixture.read_strip(database, 'unknown')

    def test_strip_keeps_the_direction_at_pressure_after_reopen(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'press.sqlite3'
            with closing(connect_database(path)) as database:
                fixture.initialize(database)
                fixture.mount(database, 'paper-4', 'N')
                strike = fixture.strike(database, 'replay')
                number, = fixture.tray(database)
                fixture.mount(database, 'paper-4', 'S')
            with closing(connect_database(path)) as database:
                fixture.initialize(database)
                self.assertEqual(fixture.read_clamp(database).mark, 'S')
                self.assertEqual(fixture.impressions(database), (strike,))
                self.assertEqual(fixture.read_strip(database, number),
                                 fixture.PaperStrip(number, 'paper-4', 'replay', 'N'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
