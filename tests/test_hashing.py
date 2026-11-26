from digest_common.hashing import entry_hash, short_id


def test_entry_hash_is_deterministic():
    assert entry_hash("https://example.com/a") == entry_hash("https://example.com/a")


def test_entry_hash_differs_for_different_input():
    assert entry_hash("https://example.com/a") != entry_hash("https://example.com/b")


def test_entry_hash_strips_whitespace():
    assert entry_hash("  https://example.com/a  ") == entry_hash("https://example.com/a")


def test_entry_hash_is_hex_sha256():
    h = entry_hash("https://example.com/a")
    assert len(h) == 64
    int(h, 16)  # no lanza ValueError si es hex válido


def test_short_id_is_prefix_of_full_hash():
    guid = "https://example.com/a"
    assert entry_hash(guid).startswith(short_id(guid))


def test_short_id_default_length():
    assert len(short_id("https://example.com/a")) == 10


def test_short_id_custom_length():
    assert len(short_id("https://example.com/a", length=6)) == 6
