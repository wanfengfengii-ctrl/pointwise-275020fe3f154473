"""Raw local press controls and readings for workshop exercises."""
from dataclasses import dataclass
import sqlite3
from uuid import uuid4

from paper.records import transaction


@dataclass(frozen=True)
class ClampReading:
    number: int
    sheet: str
    mark: str


@dataclass(frozen=True)
class Impression:
    number: int
    sheet: str
    label: str | None


@dataclass(frozen=True)
class PaperStrip:
    number: str
    sheet: str
    label: str | None
    mark: str


def initialize(database: sqlite3.Connection) -> None:
    with transaction(database, write=True):
        database.execute('''
            CREATE TABLE IF NOT EXISTS fixture_clamps (
                number INTEGER PRIMARY KEY,
                sheet TEXT NOT NULL,
                mark TEXT NOT NULL CHECK (mark IN ('N', 'S'))
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS fixture_impressions (
                number INTEGER PRIMARY KEY,
                sheet TEXT NOT NULL,
                label TEXT
            )
        ''')
        database.execute('''
            CREATE TABLE IF NOT EXISTS fixture_strips (
                number TEXT PRIMARY KEY,
                sheet TEXT NOT NULL,
                label TEXT,
                mark TEXT NOT NULL CHECK (mark IN ('N', 'S'))
            ) WITHOUT ROWID
        ''')


def mount(database: sqlite3.Connection, sheet: str, mark: str) -> ClampReading:
    if not isinstance(sheet, str) or not sheet.strip():
        raise ValueError('请提供印张号。')
    if mark not in ('N', 'S'):
        raise ValueError('装向标只能是 N 或 S。')
    with transaction(database, write=True):
        cursor = database.execute('INSERT INTO fixture_clamps (sheet, mark) VALUES (?, ?)',
                                  (sheet, mark))
        return ClampReading(cursor.lastrowid, sheet, mark)


def read_clamp(database: sqlite3.Connection) -> ClampReading:
    row = database.execute('''
        SELECT number, sheet, mark FROM fixture_clamps ORDER BY number DESC LIMIT 1
    ''').fetchone()
    if row is None:
        raise LookupError('印台尚未装夹。')
    return ClampReading(*row)


def strike(database: sqlite3.Connection, label: str | None = None) -> Impression:
    if label is not None and (not isinstance(label, str) or not label.strip()):
        raise ValueError('条记须为非空文字，或留空。')
    with transaction(database, write=True):
        clamp = read_clamp(database)
        cursor = database.execute('INSERT INTO fixture_impressions (sheet, label) VALUES (?, ?)',
                                  (clamp.sheet, label))
        database.execute('''
            INSERT INTO fixture_strips (number, sheet, label, mark) VALUES (?, ?, ?, ?)
        ''', (uuid4().hex, clamp.sheet, label, clamp.mark))
        return Impression(cursor.lastrowid, clamp.sheet, label)


def impressions(database: sqlite3.Connection) -> tuple[Impression, ...]:
    rows = database.execute('SELECT number, sheet, label FROM fixture_impressions ORDER BY number')
    return tuple(Impression(*row) for row in rows)


def read_strip(database: sqlite3.Connection, number: str) -> PaperStrip:
    row = database.execute('''
        SELECT number, sheet, label, mark FROM fixture_strips WHERE number = ?
    ''', (number,)).fetchone()
    if row is None:
        raise LookupError('无法读出这张随纸边条。')
    return PaperStrip(*row)


def tray(database: sqlite3.Connection) -> tuple[str, ...]:
    """List the physical slips for the operator in a rehearsal, in no press order."""
    return tuple(row[0] for row in database.execute('SELECT number FROM fixture_strips ORDER BY number'))
