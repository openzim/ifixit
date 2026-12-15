import unittest.mock
from http import HTTPStatus
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlparse

import pytest
import requests

from ifixit2zim.utils import IFixitRequestClient, fatal_code


def _make_response(status_code: int, payload: Any = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response.url = "https://www.ifixit.com/api/2.0/guides/148903"
    if payload is not None:
        response._content = payload  # pyright: ignore[reportPrivateUsage]
    return response


def _make_client() -> IFixitRequestClient:
    configuration = SimpleNamespace(
        main_url=urlparse("https://www.ifixit.com"),
        api_key=None,
        request_timeout=10,
    )
    return IFixitRequestClient(cast(Any, configuration))


@pytest.mark.parametrize(
    "exc",
    [
        requests.exceptions.Timeout("timed out"),
        requests.exceptions.ConnectionError("reset"),
        requests.exceptions.HTTPError(response=_make_response(429)),
        requests.exceptions.HTTPError(response=_make_response(503)),
    ],
)
def test_fatal_code_retries_transient_errors(exc: Exception) -> None:
    assert fatal_code(exc) is False


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_fatal_code_gives_up_on_client_errors(status_code: int) -> None:
    exc = requests.exceptions.HTTPError(response=_make_response(status_code))
    assert fatal_code(exc) is True


@pytest.mark.parametrize("transient_status", [429, 500, 502, 503])
def test_get_api_content_retries_transient_http_status(transient_status: int) -> None:
    client = _make_client()
    responses = [
        _make_response(transient_status),
        _make_response(HTTPStatus.OK, b'{"guideid": 148903}'),
    ]

    with (
        unittest.mock.patch(
            "ifixit2zim.utils.requests.get", side_effect=responses
        ) as mock_get,
        unittest.mock.patch("time.sleep"),
    ):
        result = client.get_api_content("/guides/148903")

    assert result == {"guideid": 148903}
    assert mock_get.call_count == 2


@pytest.mark.parametrize("status_code", [403, 404])
def test_get_api_content_returns_none_without_retry_on_client_error(
    status_code: int,
) -> None:
    client = _make_client()

    with unittest.mock.patch(
        "ifixit2zim.utils.requests.get",
        return_value=_make_response(status_code),
    ) as mock_get:
        result = client.get_api_content("/guides/148903")

    assert result is None
    assert mock_get.call_count == 1
