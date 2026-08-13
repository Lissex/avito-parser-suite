import csv
import tempfile
import unittest
from pathlib import Path

from avito_parsers.cli import _articles_from_file


class CliArticleInputTests(unittest.TestCase):
    def test_reads_plain_text_articles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "articles.txt"
            path.write_text("AAA111\n\nBBB222\n", encoding="utf-8")
            self.assertEqual(_articles_from_file(path), ["AAA111", "BBB222"])

    def test_reads_named_csv_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "articles.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["article", "name"])
                writer.writeheader()
                writer.writerow({"article": "AAA111", "name": "Part"})
            self.assertEqual(_articles_from_file(path), ["AAA111"])


if __name__ == "__main__":
    unittest.main()
