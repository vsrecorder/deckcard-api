"""カード情報を含まないページ(混雑時など)を 503 にするテスト(ネットワークに依存しない)"""

import pytest
from fastapi.responses import JSONResponse

from app.scraping import fetcher
from app.scraping.parser import has_card_data, page_title

DECK_CODE = "ypyyXX-hWlm6J-pppyyM"

# 本物のページから、判定に使う部分だけを残した見本
NORMAL_PAGE = (
    "<html><head><title>デッキを保存 | ポケモンカードゲーム公式ホームページ</title></head><body>"
    "<script>PCGDECK.searchItemName[42372]='ギラティナVSTAR(S12a 111/172)';"
    "PCGDECK.searchItemNameAlt[42372]='ギラティナVSTAR';</script></body></html>"
)

# 2026-11-25 にキャッシュ配信元へ保存されてしまった混雑時のページ(HTTP 200 で返る)
BUSY_PAGE = (
    "<html><head><title>ただいま、アクセスが集中しております。 | ポケモンカードゲーム公式ホームページ"
    "</title></head><body><h1>ERROR</h1></body></html>"
)

MAINTENANCE_PAGE = "<html><body><p>現在メンテナンスをしております</p></body></html>"

NOT_FOUND_PAGE = (
    "<html><body><h2>デッキコードエラー</h2>"
    "<ul><li>入力されたデッキコード[aaaaaa-aaaaaa-aaaaaa]は見つかりません</li></ul></body></html>"
)


class FakeResponse:
    def __init__(self, text, status_code=200, url="https://example.invalid/deck"):
        self.text = text
        self.status_code = status_code
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError("このテストでは 200 しか返さない")


@pytest.fixture
def serve(monkeypatch):
    """キャッシュ配信元への取得が text を返すように差し替える。"""

    def _serve(text):
        monkeypatch.setattr(fetcher._session, "get", lambda *a, **kw: FakeResponse(text))

    return _serve


def test_normal_page_is_returned(serve):
    serve(NORMAL_PAGE)

    res = fetcher.fetch_deck_html(DECK_CODE)

    assert not isinstance(res, JSONResponse)
    assert res.text == NORMAL_PAGE


@pytest.mark.parametrize("page", [BUSY_PAGE, MAINTENANCE_PAGE, "<html></html>"])
def test_page_without_card_data_returns_503(serve, page, caplog):
    serve(page)

    res = fetcher.fetch_deck_html(DECK_CODE)

    assert isinstance(res, JSONResponse)
    assert res.status_code == 503
    # どのデッキの保存内容が壊れているか、ログから追えること
    assert DECK_CODE in caplog.text


def test_busy_page_title_is_logged(serve, caplog):
    serve(BUSY_PAGE)

    fetcher.fetch_deck_html(DECK_CODE)

    assert "ただいま、アクセスが集中しております。" in caplog.text


def test_not_found_page_still_returns_404(serve):
    """存在しないデッキコードのページもカード情報を含まないが、従来どおり 404 にする。"""
    serve(NOT_FOUND_PAGE)

    res = fetcher.fetch_deck_html(DECK_CODE)

    assert isinstance(res, JSONResponse)
    assert res.status_code == 404


def test_has_card_data_and_page_title():
    assert has_card_data(NORMAL_PAGE) is True
    assert has_card_data(BUSY_PAGE) is False
    # searchItemNameAlt だけでは目印にならない(`[` の前が Alt)
    assert has_card_data("PCGDECK.searchItemNameAlt[1]='x'") is False
    assert page_title(BUSY_PAGE).startswith("ただいま、アクセスが集中しております。")
    assert page_title("<html></html>") == ""
