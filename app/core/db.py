"""データベース接続とカード情報の照会"""

import logging
import os

import psycopg
from dotenv import load_dotenv
from psycopg_pool import ConnectionPool

from app.core.cache import acespec_ids_cache, pokemon_card_cache
from app.core.constants import ACESPEC_SUFFIX, split_attacks
from app.core.errors import DeckError

logger = logging.getLogger(__name__)

load_dotenv()

host = os.getenv("DB_HOSTNAME")
port = os.getenv("DB_PORT")
user = os.getenv("DB_USER_NAME")
password = os.getenv("DB_USER_PASSWORD")
dbname = os.getenv("DB_NAME")
dsn = "host={} port={} user={} password={} dbname={} sslmode=disable".format(
    host, port, user, password, dbname
)

pool = ConnectionPool(
    conninfo=dsn,
    min_size=5,
    max_size=10,
    timeout=5,
)


def _query(sql, params):
    """プールの接続で SELECT を1本流し、全行を返す。

    PostgreSQL が再起動すると(apt の更新で needrestart が再起動することがある)、プールに
    残った接続は切れたままになり、それを引いた要求が失敗する。2026-12-02 には 3 秒の再起動の
    あと、切れた接続を全部捨て終わるまで 10 回 500 を返した。

    接続切れ(OperationalError)で失敗したら、pool.check() で待機中の接続をまとめて点検して
    切れたものを捨て、1 回だけやり直す。流すのは読み取りだけなのでやり直しても害はない。

    ConnectionPool の check= 引数(貸し出しのたびに確かめる)は使わない。切れた接続を見つける
    たびに 1 秒・2 秒…と待ちを延ばすため、切れた接続が min_size 本あると timeout(5 秒)に
    かかり、最初の要求が 5 秒待って失敗する(開発用 DB で確認)。
    """

    def run():
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()

    try:
        return run()
    except psycopg.OperationalError as e:
        logger.warning(f"DB 接続が切れていたので、プールの接続を点検してやり直す: {e}")
        pool.check()
        return run()


def fetch_pokemon_cards(card_ids):
    """pokemon_cardsテーブルから複数カードの特性とワザを一括取得する。

    N+1クエリを避けるため、``WHERE id = ANY(%s)`` で1回のクエリにまとめる。

    Args:
        card_ids: カードIDのイテラブル（str/intが混在していても可）。
    Returns:
        {card_id(int): (ability, attacks)} の辞書。
        abilityは特性文字列、attacksはワザ名のリスト（ワザを持たないカードは空リスト）。
    Raises:
        DeckError: いずれかのIDのレコードが見つからない場合（500）。
    """
    # 重複を排除しつつint化する
    ids = sorted({int(card_id) for card_id in card_ids})

    if not ids:
        return {}

    # まずキャッシュから引き、未ヒットのIDだけをDBへ問い合わせる
    result = {}
    missing_ids = []
    for card_id in ids:
        cached = pokemon_card_cache.get(card_id)
        if cached is not None:
            result[card_id] = cached
        else:
            missing_ids.append(card_id)

    if missing_ids:
        sql = "SELECT id, ability, attack FROM pokemon_cards WHERE id = ANY(%s)"
        rows = _query(sql, (missing_ids,))

        for row in rows:
            value = (row[1], split_attacks(row[2]))
            result[row[0]] = value
            # 取得できたカードはキャッシュに格納する
            pokemon_card_cache[row[0]] = value

    # 取得できなかったIDがあれば従来と同じく500として扱う
    not_found = [card_id for card_id in ids if card_id not in result]
    if not_found:
        logger.error(f"Record not found: pokemon_cards.id={not_found}")
        raise DeckError()

    return result


def fetch_pokemon_card(card_id):
    """pokemon_cardsテーブルから単一カードの特性とワザを取得する。

    一括取得版 :func:`fetch_pokemon_cards` の薄いラッパー。

    Returns:
        (ability, attacks): abilityは特性文字列、attacksはワザ名のリスト。
    Raises:
        DeckError: レコードが見つからない場合（500）。
    """
    return fetch_pokemon_cards([card_id])[int(card_id)]


# 集合ひとつしか持たないので、キャッシュのキーは固定で構わない
_ACESPEC_IDS_CACHE_KEY = "acespec_ids"


def fetch_acespec_ids():
    """ACE SPECカードのIDの集合をcardsテーブルから取得する。

    デッキ結果ページ側のカード名は、ACE SPECでも "(ACE SPEC)" の目印が付かないこと
    がある（例: リッチエネルギー）。一方cardsテーブルのカード名には必ず付いているため、
    判定はマスタ側を情報源とする。

    ほぼ不変のデータなので、結果はTTL付きでキャッシュして毎回のクエリを避ける。

    Returns:
        set[int]: ACE SPECカードのIDの集合。
    """
    cached = acespec_ids_cache.get(_ACESPEC_IDS_CACHE_KEY)
    if cached is not None:
        return cached

    sql = "SELECT id FROM cards WHERE card_name LIKE %s"
    acespec_ids = {row[0] for row in _query(sql, (f"%{ACESPEC_SUFFIX}%",))}

    acespec_ids_cache[_ACESPEC_IDS_CACHE_KEY] = acespec_ids
    logger.info(f"[acespec_ids] cache store count={len(acespec_ids)}")

    return acespec_ids
