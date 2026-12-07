from datetime import date, datetime, timezone

from jobs.news import clean_name, clean_title, headline_matches, parse_articles, query_for, week_windows


def test_clean_name_strips_legal_suffixes():
    assert clean_name("HDFC Bank Limited") == "HDFC Bank"
    assert clean_name("Larsen & Toubro Ltd.") == "Larsen & Toubro"
    assert clean_name("Some Holdings Pvt. Ltd.") == "Some Holdings"
    assert clean_name("Infosys") == "Infosys"


def test_clean_title_fixes_gdelt_spacing():
    assert clean_title("Sensex , Nifty extend losses ; HDFC Bank down 2 %") == "Sensex, Nifty extend losses; HDFC Bank down 2%"
    assert clean_title("Rate - hike fears ( again )") == "Rate-hike fears (again)"
    assert clean_title("TCS Q2 results : profit rises") == "TCS Q2 results: profit rises"
    assert clean_title("raise Rs 1, 000 crore at 9. 25 % yield") == "raise Rs 1,000 crore at 9.25% yield"
    assert clean_title("Q2. 3 firms rise") == "Q2.3 firms rise"  # known limit: digit-dot-digit is always joined
    assert clean_title("Sales up 5%. 2027 outlook") == "Sales up 5%. 2027 outlook"  # not between two digits


def test_headline_must_name_the_company():
    assert headline_matches("HDFC Bank shares rise after results", "HDFC Bank", "HDFCBANK")
    assert not headline_matches("Banks rally as HDFC Securities upgrades sector", "HDFC Bank", "HDFCBANK")
    assert headline_matches("HDFCBANK hits 52-week high", "HDFC Bank", "HDFCBANK")
    # Case-sensitive, whole phrase: an ordinary word in lower case doesn't count.
    assert not headline_matches("An eternal question for markets", "Eternal", "ETERNAL")
    assert headline_matches("Eternal shares jump 5%", "Eternal", "ETERNAL")
    assert not headline_matches("TCSL announces dividend", "Tata Consultancy Services", "TCS")
    # Short tickers are too ambiguous to match on their own.
    assert not headline_matches("LT rates steady", "Larsen & Toubro", "LT")


def test_parse_articles_reads_gdelt_json():
    payload = {
        "articles": [
            {"url": "https://x.in/a", "title": "Infosys wins deal , shares up", "seendate": "20261201T093000Z", "domain": "x.in"},
            {"url": "https://x.in/b", "title": "no date"},
            {"url": "", "title": "no url", "seendate": "20261201T093000Z"},
        ]
    }
    arts = parse_articles(payload)
    assert len(arts) == 1
    assert arts[0].title == "Infosys wins deal, shares up"
    assert arts[0].seen_at == datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
    assert parse_articles({}) == []


def test_week_windows_cover_the_range_without_overlap():
    w = week_windows(date(2026, 11, 4), date(2026, 11, 20))  # Wed .. Fri
    assert w == [
        (date(2026, 11, 2), date(2026, 11, 8)),  # starts on the Monday, so the key is stable
        (date(2026, 11, 9), date(2026, 11, 15)),
        (date(2026, 11, 16), date(2026, 11, 20)),
    ]


def test_query_quotes_the_name():
    assert query_for("HDFC Bank") == '"HDFC Bank" sourcecountry:india sourcelang:english'


# --- sentiment (pure part; the model itself is exercised by a live run, not in unit tests) ---

from decimal import Decimal  # noqa: E402

from jobs.sentiment import to_row  # noqa: E402


def test_to_row_score_is_pos_minus_neg():
    pos, neg, neu, label, score = to_row({"positive": 0.7, "negative": 0.1, "neutral": 0.2})
    assert (pos, neg, neu, label) == (Decimal("0.7"), Decimal("0.1"), Decimal("0.2"), "positive")
    assert score == Decimal("0.6")
    assert to_row({"positive": 0.05, "negative": 0.05, "neutral": 0.9})[3:] == ("neutral", Decimal("0"))
    assert to_row({"positive": 0.0, "negative": 1.0, "neutral": 0.0})[4] == Decimal("-1")
