from backend.utils.hebrew import HEBREW_BLOCK_RE, contains_hebrew, is_hebrew


def test_contains_hebrew():
    assert contains_hebrew("\u05e9\u05d1\u05ea")
    assert contains_hebrew("Shabbat \u05e9\u05d1\u05ea")
    assert not contains_hebrew("Shabbat 123")
    assert not contains_hebrew("")
    assert not contains_hebrew(None)
    assert is_hebrew("\u05d0")


def test_niqqud_alone_is_not_a_letter_but_block_matches():
    assert not contains_hebrew("\u05b0")
    assert HEBREW_BLOCK_RE.search("\u05b0")
    assert not contains_hebrew("\ufb2a")
