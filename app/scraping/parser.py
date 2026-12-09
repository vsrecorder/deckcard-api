"""デッキ結果ページのHTMLパース"""

import html
import logging
import re

from bs4 import BeautifulSoup

from app.core.errors import DeckError

logger = logging.getLogger(__name__)


def _item_pattern(key):
    """script内の `PCGDECK.<key>[番号]='値'` を抽出する正規表現を生成する。

    値はJS文字列リテラルなので、``\\'`` によるエスケープを考慮して
    エスケープされていない ``'`` までを1つの値として取り出す。
    """
    return re.compile(rf"{key}\[(\d+)\]\s*=\s*'((?:[^'\\]|\\.)*)'")


_NAME_PATTERN = _item_pattern("searchItemNameAlt")
_IMAGE_PATTERN = _item_pattern("searchItemCardPict")


def _unescape(value):
    """script内の値からJSエスケープとHTMLエンティティを解除する。

    カード名は ``ゲンガー&amp;ミミッキュGX`` のようにHTMLエンティティ化されて
    埋め込まれているため、``&`` などへ復元する必要がある。
    """
    # JSのバックスラッシュエスケープ（\' など）を解除する
    value = re.sub(r"\\(.)", r"\1", value)

    return html.unescape(value)


# デッキコードが存在しないときに公式サイトが返すエラーページの目印。
#
# 存在しないデッキコードでも、キャッシュ配信元(WebAccel)が404を返したあとに
# フォールバックした公式サイトは HTTP 200 で「デッキコードエラー」ページを返す。
# このページも <script> が2つ・inputArea が1つあるため解析自体は通ってしまい、
# カードが0枚のまま「60枚でない」として 500 になっていた(存在しないコードは
# クライアントの誤りなので、本来は 404 が正しい)。
# 表示文言は該当メッセージが本文中に2度現れる。両方の目印が揃ったときだけ not found と判定する。
_DECK_NOT_FOUND_MARKERS = ("デッキコードエラー", "は見つかりません")


def is_deck_not_found(html_text):
    """デッキコードが存在しないエラーページか判定する。

    正規のデッキ結果ページには現れない目印が揃ったときだけ True を返す。
    """
    return all(marker in html_text for marker in _DECK_NOT_FOUND_MARKERS)


# 正規のデッキ結果ページには、カードごとに `PCGDECK.searchItemName[番号]='…'` が並ぶ。
# 公式サイトは混雑時(「ただいま、アクセスが集中しております。」)やメンテナンス時にも
# HTTP 200 で別のページを返し、取り込みバッチがそれをキャッシュ配信元へ保存してしまうことがある
# (2026-11-25 に 4 件保存され、<script> の数の検査で 500 を返し続けた)。
# カード情報を含まないページは一時的な障害として扱えるよう、ここで見分ける。
# 取り込みバッチ・core-apiserver の保存前の検査も同じ目印を使っている。
_CARD_DATA_MARKER = "PCGDECK.searchItemName["

_TITLE_PATTERN = re.compile(r"<title>(.*?)</title>", re.S)


def has_card_data(html_text):
    """デッキ結果ページとしてカード情報を含むか判定する。"""
    return _CARD_DATA_MARKER in html_text


def page_title(html_text):
    """ログ用に HTML の title を取り出す(無ければ空文字)。"""
    m = _TITLE_PATTERN.search(html_text)
    return m.group(1).strip() if m else ""


def parse_card_dicts(bs):
    """カード名辞書と画像辞書を抽出する。

    Returns:
        (card_name_dict, card_image_dict): いずれも {カードID(str): 値} の辞書。
    Raises:
        DeckError: 想定した ``<script>`` タグ数でない場合（500）。
    """
    scripts = bs.find_all("script", attrs={"type": "", "src": ""})

    if len(scripts) != 2:
        logger.error(
            f"Unexpected <script> tag count: expected = 2, actual = {len(scripts)}"
        )
        raise DeckError()

    text = str(scripts[-1])

    # `;` で分割してから走査すると、カード名に含まれるHTMLエンティティ（`&amp;`）の
    # 末尾の `;` で値が途切れてしまうため、script全体に対して直接マッチさせる
    card_name_dict = {
        card_id: _unescape(value) for card_id, value in _NAME_PATTERN.findall(text)
    }
    card_image_dict = {
        card_id: _unescape(value) for card_id, value in _IMAGE_PATTERN.findall(text)
    }

    return card_name_dict, card_image_dict


def get_input_area(bs):
    """inputArea要素をパースしたBeautifulSoupを返す。

    Raises:
        DeckError: inputArea要素が1個でない場合（500）。
    """
    areas = bs.find_all(id="inputArea")

    if len(areas) != 1:
        logger.error(
            f"Unexpected 'inputArea' id count: expected = 1, actual = {len(areas)}"
        )
        raise DeckError()

    return BeautifulSoup(str(areas[0]), "html.parser")


def parse_card_counts(value):
    """input要素のvalue文字列を {カードID(str): 枚数(int)} の辞書に変換する。"""
    return {
        k: int(v)
        for k, v in (
            val.rsplit("_", 1)[0].split("_") for val in value.split("-")
        )
    }
