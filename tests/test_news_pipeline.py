import unittest
from datetime import timezone

from scripts.collect_rss import (
    ImageMetadataParser,
    deduplicate_news,
    image_backfill_sort_key,
    parse_news_datetime,
    title_similarity,
    usable_image_url,
    valid_url,
)


class NewsPipelineTests(unittest.TestCase):
    def test_valid_url_accepts_http_and_https_only(self):
        self.assertEqual(valid_url("https://example.com/a"), "https://example.com/a")
        self.assertEqual(valid_url("http://example.com/a"), "http://example.com/a")
        self.assertEqual(valid_url("javascript:alert(1)"), "")
        self.assertEqual(valid_url("not-a-url"), "")

    def test_generic_and_google_news_images_are_rejected(self):
        self.assertEqual(usable_image_url("https://news.google.com/image.jpg"), "")
        self.assertEqual(usable_image_url("https://example.com/logo.png"), "")
        self.assertEqual(
            usable_image_url("https://cdn.example.com/story/photo.jpg"),
            "https://cdn.example.com/story/photo.jpg",
        )

    def test_title_similarity_is_bounded(self):
        score = title_similarity("Gaziantep'te önemli gelişme", "Gaziantep'te önemli gelişme")
        self.assertEqual(score, 1.0)
        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 1.0)

    def test_duplicate_news_from_different_sources_is_merged(self):
        items = [
            {"title": "Gaziantep belediyesi yeni projeyi açıkladı", "source": "Kaynak A", "link": "https://a.test/1", "collected_at": "2027-01-01T10:00:00+00:00"},
            {"title": "Gaziantep belediyesi yeni projeyi açıkladı", "source": "Kaynak B", "link": "https://b.test/1", "collected_at": "2027-01-01T09:00:00+00:00"},
        ]
        result = deduplicate_news(items)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["trend_score"], 2)
        self.assertEqual(set(result[0]["trend_sources"]), {"Kaynak A", "Kaynak B"})

    def test_datetime_is_normalized_to_utc(self):
        parsed = parse_news_datetime("2027-01-01T12:00:00+03:00")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertEqual(parsed.hour, 9)

    def test_invalid_datetime_returns_none(self):
        self.assertIsNone(parse_news_datetime("not-a-date"))

    def test_image_backfill_prioritizes_untried_and_newer_stories(self):
        newer = {"date": "2027-01-01T11:00:00+00:00"}
        older = {"date": "2027-01-01T09:00:00+00:00"}
        attempted = {"date": "2027-01-01T12:00:00+00:00", "image_last_attempt": "2027-01-01T12:00:00+00:00"}
        self.assertLess(image_backfill_sort_key(newer), image_backfill_sort_key(older))
        self.assertLess(image_backfill_sort_key(newer), image_backfill_sort_key(attempted))

    def test_image_metadata_parser_reads_open_graph_image(self):
        parser = ImageMetadataParser()
        parser.feed('<meta property="og:image" content="https://cdn.example.com/news.jpg">')
        self.assertIn("https://cdn.example.com/news.jpg", parser.images)


if __name__ == "__main__":
    unittest.main()
