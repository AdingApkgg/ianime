"""从站外检查四部重排日漫的公开目录。只读，不触发解析或播放。"""
from datetime import date
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


SITE = "https://anime.saop.cc"
CLIENT = "iAnime-ChapterCheck/1.0 (+https://github.com/AdingApkgg/ianime)"
TARGETS = {899: (254, 352), 2166: (275, 302, 342), 40388: (1, 93), 18692: (56,)}
LIMIT = 2 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_chapters(client, subject):
    # 自报巡检客户端，不借用浏览器标识。遇拒绝直接停止，保留边缘诊断信息。
    path = f"/api/v1/series/bgm-{subject}/chapters"
    req = Request(SITE + path, headers={"User-Agent": CLIENT, "Accept": "application/json"})
    try:
        with client.open(req, timeout=20) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ValueError(f"{path} 未返回正常 JSON")
            raw = response.read(LIMIT + 1)
    except HTTPError as exc:
        with exc:
            ray = exc.headers.get("cf-ray", "-")
            detail = " (Cloudflare 1010)" if exc.code == 403 and b"1010" in exc.read(4096) else ""
            raise ValueError(f"{path} HTTP {exc.code}{detail}, cf-ray={ray}") from exc
    if len(raw) > LIMIT:
        raise ValueError(f"{path} 响应过大")
    return json.loads(raw)


def validate(subject, rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("正篇目录为空或格式错误")
    chapters, numbers = set(), set()
    last = 0
    required = set(TARGETS[subject])
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("章节类型错误")
        key, chapter, number = (row.get(k) for k in ("episode_key", "chapter_id", "number"))
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal()
                or key.startswith("0") or int(key) <= last or type(chapter) is not int
                or chapter <= 0 or chapter in chapters or type(number) is not int
                or not 1 <= number <= 99999 or number in numbers
                or not isinstance(row.get("title"), str) or "air_date" not in row):
            raise ValueError("章节标识、排序或字段异常")
        if row["air_date"] is not None:
            if not isinstance(row["air_date"], str):
                raise ValueError("放送日期类型错误")
            date.fromisoformat(row["air_date"])
        last = int(key)
        chapters.add(chapter)
        numbers.add(number)
        required.discard(last)
    if required:
        raise ValueError(f"缺少受保护的正篇 {sorted(required)}")


def main():
    client = build_opener(NoRedirect())
    for subject in TARGETS:
        try:
            rows = read_chapters(client, subject)
            validate(subject, rows)
        except (ValueError, OSError, URLError) as exc:
            raise SystemExit(f"bgm-{subject} 检查失败，{exc}") from exc
        print(f"bgm-{subject} HTTP 200, chapters={len(rows)}")


if __name__ == "__main__":
    main()
