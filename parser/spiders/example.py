import json
import re
from urllib.parse import unquote
import os
from dotenv import load_dotenv

import scrapy

load_dotenv()

class WikiMoviesSpider(scrapy.Spider):
    name = "wiki_movies"

    allowed_domains = ["ru.wikipedia.org", "www.omdbapi.com"]

    start_urls = [
        "https://ru.wikipedia.org/wiki/Категория:Фильмы_по_алфавиту",
    ]

    custom_settings = {
        "ROBOTSTXT_OBEY": False,
        "DOWNLOAD_DELAY": 0.3,
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": 0.3,
        "AUTOTHROTTLE_MAX_DELAY": 3.0,
        "USER_AGENT": "wiki-movies-scraper (edu; contact: you@example.com)",
        "FEED_EXPORT_ENCODING": "utf-8",
        "LOG_LEVEL": "INFO",
    }

    max_category_pages = None

    omdb_api_key = os.getenv("OMDB_API_KEY")

    RU_NAMESPACES = {
        "Служебная",
        "Special",
        "Категория",
        "Файл",
        "Википедия",
        "Портал",
        "Шаблон",
        "Справка",
        "Участник",
        "Обсуждение",
        "MediaWiki",
        "Проект",
        "Книга",
        "Модуль",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen_film_urls = set()

        key_from_settings = os.getenv("OMDB_API_KEY")
        if key_from_settings:
            self.omdb_api_key = key_from_settings

    def parse(self, response):
        for a in response.css("#mw-pages .mw-category-group li a"):
            href = a.attrib.get("href", "")
            title = (a.css("::text").get() or "").strip()

            if not href or not title:
                continue
            if not self._is_article_link(href):
                continue

            film_url = response.urljoin(href)

            if film_url in self.seen_film_urls:
                continue
            self.seen_film_urls.add(film_url)

            yield response.follow(
                film_url,
                callback=self.parse_film,
                meta={
                    "film_title": title,
                    "film_url": film_url,
                    "source_category_page": response.url,
                },
            )

        pages_done = response.meta.get("pages_done", 1)
        if self.max_category_pages is not None and pages_done >= self.max_category_pages:
            return

        next_href = response.xpath(
            "//div[@id='mw-pages']//a[contains(normalize-space(.), 'Следующая страница')]/@href"
        ).get()

        if next_href:
            yield response.follow(
                next_href,
                callback=self.parse,
                meta={"pages_done": pages_done + 1},
            )

    def parse_film(self, response):
        film_title = response.meta["film_title"]
        film_url = response.meta["film_url"]
        source_category_page = response.meta["source_category_page"]

        genre = self._infobox_value(response, ["Жанр", "Жанры"])
        director = self._infobox_value(response, ["Режиссёр", "Режиссер", "Режиссёр-постановщик", "Режиссёр фильма"])
        country = self._infobox_value(response, ["Страна", "Страны", "Страна производства"])

        year_raw = (
            self._infobox_value(response, ["Год"])
            or self._infobox_value(response, ["Дата выхода", "Премьера", "Выход фильма", "Премьера в мире"])
        )
        year = self._extract_year(year_raw)

        imdb_id = self._extract_imdb_id(response)

        item = {
            "title": film_title,
            "url": film_url,
            "genre": genre,
            "director": director,
            "country": country,
            "year": year,
            "imdb_id": imdb_id,
            "imdb_rating": None,
            "source_category_page": source_category_page,
        }

        if self.omdb_api_key and imdb_id:
            omdb_url = f"https://www.omdbapi.com/?i={imdb_id}&apikey={self.omdb_api_key}&r=json"
            yield scrapy.Request(
                omdb_url,
                callback=self.parse_omdb,
                meta={"item": item},
                dont_filter=True,
            )
        else:
            yield item

    def parse_omdb(self, response):
        item = response.meta["item"]
        try:
            data = json.loads(response.text)
        except Exception:
            yield item
            return

        rating = data.get("imdbRating")
        if rating and rating != "N/A":
            item["imdb_rating"] = rating

        yield item

    def _is_article_link(self, href: str) -> bool:
        if not href.startswith("/wiki/"):
            return False

        href_clean = href.split("#", 1)[0].split("?", 1)[0]
        title_part = unquote(href_clean[len("/wiki/"):])

        if ":" in title_part:
            prefix = title_part.split(":", 1)[0]
            if prefix in self.RU_NAMESPACES:
                return False

        return True

    def _infobox_value(self, response, labels):
        for label in labels:
            td = response.xpath(
                f"//table[contains(@class,'infobox')]//tr[th[normalize-space()='{label}']]/td"
            )
            if not td:
                continue

            parts = td.xpath(
                ".//text()[normalize-space() and not(ancestor::style) and not(ancestor::script) and not(ancestor::sup)]"
            ).getall()

            value = " ".join(p.strip() for p in parts if p and p.strip())
            value = self._clean_text(value)

            if value:
                return value

        return None

    def _clean_text(self, s: str) -> str:
        if not s:
            return s
        s = re.sub(r"\[[^\]]+\]", "", s)
        s = " ".join(s.split())
        return s.strip() or None

    def _extract_year(self, s: str):
        if not s:
            return None
        m = re.search(r"\b(18\d{2}|19\d{2}|20\d{2})\b", s)
        return m.group(1) if m else None

    def _extract_imdb_id(self, response):
        hrefs = response.xpath(
            "//table[contains(@class,'infobox')]//a[contains(@href,'imdb.com/title')]/@href | "
            "//a[contains(@href,'imdb.com/title')]/@href"
        ).getall()

        for h in hrefs:
            m = re.search(r"(tt\d{5,10})", h)
            if m:
                return m.group(1)

        text = " ".join(response.xpath("//table[contains(@class,'infobox')]//text()").getall())
        m = re.search(r"\b(tt\d{5,10})\b", text)
        return m.group(1) if m else None
