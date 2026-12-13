"""Unit tests for scrypt password hashing (no Docker needed)."""

from services.api_service.auth.passwords import DUMMY_PASSWORD_HASH, hash_password, verify_password


def test_hash_has_the_documented_format():
    stored = hash_password("correct horse battery")
    parts = stored.split("$")
    assert parts[0] == "scrypt"
    assert len(parts) == 6
    assert "correct horse battery" not in stored


def test_correct_password_verifies():
    stored = hash_password("correct horse battery")
    assert verify_password("correct horse battery", stored) is True


def test_wrong_password_is_rejected():
    stored = hash_password("correct horse battery")
    assert verify_password("Correct horse battery", stored) is False
    assert verify_password("", stored) is False


def test_same_password_gets_a_different_salt_each_time():
    assert hash_password("same-password") != hash_password("same-password")


def test_malformed_hashes_never_verify():
    assert verify_password("anything", "") is False
    assert verify_password("anything", "plain-text-password") is False
    assert verify_password("anything", "bcrypt$1$2$3$abc$def") is False
    assert verify_password("anything", "scrypt$notanumber$8$1$abc$def") is False
    assert verify_password("anything", "scrypt$16384$8$1$%%%$def") is False
    # absurd cost parameters are refused instead of eating memory
    assert verify_password("anything", "scrypt$1073741824$8$1$AAAA$AAAA") is False


def test_dummy_hash_never_matches_common_passwords():
    assert verify_password("change-me-now", DUMMY_PASSWORD_HASH) is False


def test_seed_hash_from_migration_matches_the_dev_password():
    seed = "scrypt$16384$8$1$iiPDREr37GdqjQjd10e8Xw==$cauCbwx0sUGR3qCGIZXw3Q4I/xdxW1dlnPFBHsjRcsk="
    assert verify_password("change-me-now", seed) is True
