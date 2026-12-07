"""URL canonicalisation and identifiers (design section 7.1): examples and edge cases."""

from __future__ import annotations

import pytest

from careerseer.ids import PSL_SNAPSHOT_SHA256, company_id, posting_id, psl_snapshot_sha256
from careerseer.urls import (
    canonical_url,
    is_tracking_param,
    normalize_host,
    normalize_percent,
    normalize_url,
    url_host,
    url_origin,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://Example.COM", "https://example.com/"),
        ("https://example.com:443/a#section", "https://example.com/a"),
        ("http://example.com:80/", "http://example.com/"),
        ("https://example.com:8443/", "https://example.com:8443/"),
        ("https://user:secret@example.com/x", "https://example.com/x"),
        ("https://example.com/a?b=2&a=1", "https://example.com/a?a=1&b=2"),
        (
            "https://boards.greenhouse.io/acme/jobs/123?gh_src=abc&utm_medium=x&gh_jid=123",
            "https://boards.greenhouse.io/acme/jobs/123?gh_jid=123",
        ),
        ("https://jobs.lever.co/acme/1?lever-source[]=LinkedIn", "https://jobs.lever.co/acme/1"),
        ("https://example.com/a?ref=x&source=y&UTM_Campaign=z", "https://example.com/a"),
        ("https://example.com/%7euser/%41%2f", "https://example.com/~user/A%2F"),
        ("https://example.com/a b?q=a b+c", "https://example.com/a%20b?q=a%20b%20c"),
        ("https://example.com/100%", "https://example.com/100%25"),
        ("https://münchen.example/job", "https://xn--mnchen-3ya.example/job"),
        ("https://[2001:DB8::1]:8080/x", "https://[2001:db8::1]:8080/x"),
        ("https://example.com./", "https://example.com/"),
        ("https://example.com/x?flag", "https://example.com/x?flag="),
    ],
)
def test_canonical_url_examples(raw: str, expected: str) -> None:
    assert canonical_url(raw) == expected


def test_normalize_url_keeps_tracking_params_and_removes_named_ones() -> None:
    url = "https://api.example.com/search?utm_source=x&app_key=SECRET&q=data"
    assert normalize_url(url) == "https://api.example.com/search?app_key=SECRET&q=data&utm_source=x"
    assert normalize_url(url, remove_params={"APP_KEY"}) == (
        "https://api.example.com/search?q=data&utm_source=x"
    )


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://example.com/",
        "example.com/path",
        "https:///nohost",
        "https://example.com:99999/",
        "https://exa mple.com/",
        "https://[zz::1]/",
        "https://example.com/\ud800",
    ],
)
def test_canonical_url_rejects_invalid(bad: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - several messages
        canonical_url(bad)


def test_normalize_host() -> None:
    assert normalize_host("WWW.Example.COM.") == "www.example.com"
    assert normalize_host("[::1]") == "::1"
    with pytest.raises(ValueError, match="invalid"):
        normalize_host("")
    with pytest.raises(ValueError, match="internationalised"):
        normalize_host("ü" * 80 + ".example")


def test_percent_and_tracking_helpers() -> None:
    assert normalize_percent("%7e%2f%zz") == "~%2F%25zz"
    assert is_tracking_param("utm_term")
    assert is_tracking_param(" Ref ")
    assert not is_tracking_param("gh_jid")
    assert url_host("https://Jobs.Example.org:8443/a") == "jobs.example.org"
    assert url_origin("https://Jobs.Example.org:8443/a?b") == "https://jobs.example.org:8443"


def test_posting_id_from_stable_source_id() -> None:
    pid = posting_id("greenhouse", "4012345")
    assert pid == posting_id("greenhouse", " 4012345 ")
    assert pid != posting_id("lever", "4012345")
    assert pid.startswith("p_")
    assert len(pid) == 18


def test_posting_id_from_url_ignores_tracking() -> None:
    plain = posting_id("web", url="https://careers.example.com/jobs/7")
    tracked = posting_id("web", "", url="HTTPS://careers.example.com/jobs/7?utm_source=x#apply")
    assert plain == tracked
    assert plain == posting_id("search", url="https://careers.example.com/jobs/7")


@pytest.mark.parametrize(
    ("source", "ref", "url"), [("Bad Name", "1", None), ("web", None, None), ("web", "  ", None)]
)
def test_posting_id_rejects_invalid(source: str, ref: str | None, url: str | None) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - several messages
        posting_id(source, ref, url=url)


@pytest.mark.parametrize(
    ("website", "expected"),
    [
        ("https://careers.example.com/jobs", "example.com"),
        ("www.example.co.uk", "example.co.uk"),
        ("HTTPS://Shop.Example.CH./", "example.ch"),
        ("https://jobs.münchen-beispiel.de", "xn--mnchen-beispiel-zvb.de"),
        ("acme.github.io", "github.io"),
    ],
)
def test_company_id_is_registrable_domain(website: str, expected: str) -> None:
    assert company_id(website) == expected


@pytest.mark.parametrize("bad", ["", "   ", "https://127.0.0.1/", "[::1]", "localhost", "https://"])
def test_company_id_rejects_non_domains(bad: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - several messages
        company_id(bad)


def test_public_suffix_snapshot_is_pinned() -> None:
    assert psl_snapshot_sha256() == PSL_SNAPSHOT_SHA256
