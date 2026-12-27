"""公开巡检只用合成响应做 CI 回归，不向线上站点发送请求。"""
from email.message import Message
from io import BytesIO
import json
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from check_chapters import NoRedirect, read_chapters, validate


def chapter(n):
    return dict(episode_key=str(n), chapter_id=7000+n, number=n, title="", air_date=None)


def response(body, mime="application/json"):
    value = BytesIO(body)
    value.status = 200
    value.headers = Message()
    value.headers["Content-Type"] = mime
    return value


class PublicChapters(unittest.TestCase):
    def test_identifies_application_and_accepts_non_contiguous_numbers(self):
        rows = [chapter(254), chapter(352)]
        client = Mock()
        client.open.return_value = response(json.dumps(rows).encode())
        validate(899, read_chapters(client, 899))
        req = client.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://anime.saop.cc/api/v1/series/bgm-899/chapters")
        self.assertEqual(req.get_method(), "GET")
        self.assertTrue(req.get_header("User-agent").startswith("iAnime-ChapterCheck/"))
        self.assertEqual(req.get_header("Accept"), "application/json")

    def test_no_retry_or_redirect(self):
        client = Mock()
        client.open.side_effect = HTTPError("https://anime.saop.cc", 403, "Forbidden",
                                            {"cf-ray": "test"}, BytesIO(b"error code: 1010"))
        with self.assertRaisesRegex(ValueError, "HTTP 403.*1010.*cf-ray=test"):
            read_chapters(client, 899)
        client.open.assert_called_once()
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "/"))

    def test_rejects_html_and_wrong_episode_identity(self):
        client = Mock()
        client.open.return_value = response(b"<html/>", "text/html")
        with self.assertRaises(ValueError):
            read_chapters(client, 899)
        for rows in ([], [chapter(254)], [chapter(352), chapter(254)],
                     [chapter(254), dict(chapter(352), chapter_id=7254)],
                     [chapter(254), dict(chapter(352), number=254)],
                     [chapter(254), dict(chapter(352), episode_key="0352")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                validate(899, rows)
