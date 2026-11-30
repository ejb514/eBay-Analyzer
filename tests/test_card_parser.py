import pytest

from app.card_parser import match, merge_query, parse_title, search_keywords


@pytest.mark.parametrize("title,key", [
    ("2020 Panini Prizm Joe Burrow #307 PSA 10 GEM MINT", "PSA 10"),
    ("2020 Prizm Joe Burrow RC PSA GEM MT 10", "PSA 10"),
    ("Joe Burrow Prizm Rookie PSA10", "PSA 10"),
    ("2018 Luka Doncic Prizm BGS 9.5 Gem Mint", "BGS 9.5"),
    ("Luka Doncic Prizm Beckett 9.5", "BGS 9.5"),
    ("Luka Doncic Prizm BGS 10 Black Label", "BGS 10 BL"),
    ("Luka Doncic Prizm BGS Pristine 10", "BGS 10"),
    ("1986 Fleer Michael Jordan #57 SGC 8.5", "SGC 8.5"),
    ("Charizard Base Set CGC 9.5 Mint+", "CGC 9.5"),
    ("Charizard Base Set CSG 9", "CGC 9"),
    ("Pikachu Illustrator TAG 10", "TAG 10"),
    ("Mickey Mantle 1952 Topps PSA Authentic", "PSA AUTH"),
    ("Ken Griffey Jr 1989 Upper Deck #1 PSA 9 OC", "PSA 9 (OC)"),
    ("2020 Panini Prizm Joe Burrow #307 Rookie RC", "RAW"),
    ("2020 PSA Prizm draft picks Burrow", "RAW"),   # "PSA" next to a year must not read as a grade
])
def test_grade_key(title, key):
    assert parse_title(title).grade_key == key


def test_identity_attributes():
    a = parse_title("2021 Prizm Ja'Marr Chase Silver #/99 Auto RPA #12 PSA 9")
    assert a.serial_of == 99 and a.auto and a.year == "2021" and a.card_number == "12"
    assert a.grader == "PSA" and a.grade == "9"


def test_junk_listings_flagged():
    for t in ["Joe Burrow Prizm lot of 5", "Joe Burrow REPRINT rookie", "Joe Burrow custom card", "Prizm hobby box"]:
        assert parse_title(t).junk


def test_graded_never_matches_raw_and_grades_never_mix():
    q = parse_title("2020 Prizm Joe Burrow #307 PSA 10")
    assert match(q, parse_title("2020 Panini Prizm Joe Burrow #307 RC PSA 10 Gem Mint")).ok
    assert not match(q, parse_title("2020 Panini Prizm Joe Burrow #307 RC")).ok
    assert not match(q, parse_title("2020 Panini Prizm Joe Burrow #307 RC PSA 9")).ok
    assert not match(q, parse_title("2020 Panini Prizm Joe Burrow #307 RC BGS 10")).ok
    assert not match(q, parse_title("2020 Panini Prizm Joe Burrow #307 RC SGC 10")).ok
    raw = parse_title("2020 Prizm Joe Burrow #307")
    assert match(raw, parse_title("2020 Panini Prizm Joe Burrow #307 Rookie RC")).ok
    assert not match(raw, parse_title("2020 Panini Prizm Joe Burrow #307 PSA 10")).ok
    assert not match(raw, parse_title("2020 Panini Prizm Joe Burrow #307 graded slab")).ok


def test_black_label_and_qualifier_separate():
    bl = parse_title("Luka Doncic Prizm #280 BGS 10 Black Label")
    assert not match(bl, parse_title("Luka Doncic Prizm #280 BGS 10 Pristine")).ok
    psa9 = parse_title("Griffey 1989 Upper Deck #1 PSA 9")
    assert not match(psa9, parse_title("Griffey 1989 Upper Deck #1 PSA 9 OC")).ok


def test_parallel_auto_year_number_must_agree():
    q = parse_title("2020 Prizm Joe Burrow #307 PSA 10")
    assert not match(q, parse_title("2020 Prizm Joe Burrow #307 Silver /99 PSA 10")).ok
    assert not match(q, parse_title("2020 Prizm Joe Burrow #307 Auto PSA 10")).ok
    assert not match(q, parse_title("2021 Prizm Joe Burrow #307 PSA 10")).ok
    assert not match(q, parse_title("2020 Prizm Joe Burrow #308 PSA 10")).ok
    assert not match(q, parse_title("2020 Prizm Justin Herbert #325 PSA 10")).ok


def test_explicit_grader_overrides_title():
    q = merge_query("2020 Prizm Joe Burrow #307 PSA 10", "BGS", "9.5")
    assert q.grade_key == "BGS 9.5"
    assert merge_query("2020 Prizm Joe Burrow #307 PSA 10", "RAW").grade_key == "RAW"


def test_search_keywords_normalises_grade():
    q = parse_title("Joe Burrow Prizm #307 PSA GEM MT 10")
    assert search_keywords("Joe Burrow Prizm #307 PSA GEM MT 10", q) == "Joe Burrow Prizm #307 PSA 10"
