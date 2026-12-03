"""DB 接続が切れていたときのやり直し

PostgreSQL が再起動すると、プールに残った接続は切れたままになる。2026-12-02 には
3 秒の再起動のあと、切れた接続を引いた要求が 10 回 500 を返した。_query は接続切れ
(OperationalError)で失敗したら pool.check() で接続を点検し、1 回だけやり直す。
ここではプールを偽物に差し替えて、その動きだけを固定する(実 DB には繋がない)。
"""

import psycopg
import pytest

from app.core import db


class FakeCursor:
    def __init__(self, outcome):
        self.outcome = outcome

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        if isinstance(self.outcome, Exception):
            raise self.outcome

    def fetchall(self):
        return self.outcome


class FakeConnection:
    def __init__(self, outcome):
        self.outcome = outcome

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor(self.outcome)


class FakePool:
    """connection() のたびに outcomes を先頭から 1 つずつ使う(例外なら execute で投げる)"""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.connections = 0
        self.checks = 0

    def connection(self):
        self.connections += 1
        return FakeConnection(self.outcomes.pop(0))

    def check(self):
        self.checks += 1


@pytest.fixture
def fake_pool(monkeypatch):
    def install(outcomes):
        pool = FakePool(outcomes)
        monkeypatch.setattr(db, "pool", pool)
        return pool

    return install


def test_接続が生きていればそのまま返す(fake_pool):
    pool = fake_pool([[(1,)]])
    assert db._query("SELECT 1", ()) == [(1,)]
    assert (pool.connections, pool.checks) == (1, 0)


def test_接続切れなら点検して1回だけやり直す(fake_pool):
    pool = fake_pool([psycopg.OperationalError("server closed the connection"), [(1,)]])
    assert db._query("SELECT 1", ()) == [(1,)]
    assert (pool.connections, pool.checks) == (2, 1)


def test_やり直しも失敗したらそのまま投げる(fake_pool):
    pool = fake_pool(
        [psycopg.OperationalError("down"), psycopg.OperationalError("still down")]
    )
    with pytest.raises(psycopg.OperationalError, match="still down"):
        db._query("SELECT 1", ())
    assert (pool.connections, pool.checks) == (2, 1)


def test_接続切れ以外のエラーはやり直さない(fake_pool):
    # SQL の誤りなどは何度流しても同じなので、点検もやり直しもしない
    pool = fake_pool([psycopg.ProgrammingError("syntax error")])
    with pytest.raises(psycopg.ProgrammingError):
        db._query("SELECT", ())
    assert (pool.connections, pool.checks) == (1, 0)
