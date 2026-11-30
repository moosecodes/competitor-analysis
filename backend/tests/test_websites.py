import pytest

from app.websites import normalize_website


@pytest.mark.parametrize(
    ("typed", "website"),
    [
        ("nvidia.com", "nvidia.com"),
        ("  NVIDIA.com  ", "nvidia.com"),
        ("https://www.nvidia.com/en-us/", "nvidia.com"),
        ("http://nvidia.com:443/?q=1#top", "nvidia.com"),
        ("www.nvidia.com.", "nvidia.com"),
        ("aws.amazon.com", "aws.amazon.com"),
        ("bbc.co.uk", "bbc.co.uk"),
        ("münchen.de", "xn--mnchen-3ya.de"),
    ],
)
def test_websites_are_reduced_to_their_host(typed: str, website: str) -> None:
    assert normalize_website(typed) == website


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "NVIDIA",
        "not a website.com",
        "localhost",
        "nvidia.c0m",
        "-nvidia.com",
        "x" * 64 + ".com",
        "ftp://nvidia.com",
        "https://user:pass@nvidia.com",
        "javascript:alert(1)",
        "https://nvidia.com:99999",
    ],
)
def test_anything_else_is_refused_with_a_message(typed: str) -> None:
    with pytest.raises(ValueError, match="website"):
        normalize_website(typed)


@pytest.mark.parametrize("typed", ["192.168.0.1", "https://[::1]/", "10.0.0.1"])
def test_ip_addresses_are_refused(typed: str) -> None:
    with pytest.raises(ValueError, match="not an IP address"):
        normalize_website(typed)
