"""Property tests (design sections 7.1 and 23): canonicalisation is idempotent and stable."""

from __future__ import annotations

import string

from hypothesis import assume, given
from hypothesis import strategies as st

from careerseer.ids import company_id, posting_id
from careerseer.urls import TRACKING_PARAMS, canonical_url, normalize_url

_label = st.text(alphabet=string.ascii_letters + string.digits, min_size=1, max_size=10)
_host = st.builds(
    lambda labels, tld: ".".join([*labels, tld]),
    st.lists(_label, min_size=1, max_size=3),
    st.sampled_from(["com", "org", "de", "co.uk", "ch", "io"]),
)
_segment = st.text(min_size=0, max_size=12)
_param_name = st.one_of(
    st.text(alphabet=string.ascii_lowercase + "_-", min_size=1, max_size=8),
    st.sampled_from(sorted(TRACKING_PARAMS)),
    st.builds(lambda s: "utm_" + s, st.text(alphabet=string.ascii_lowercase, max_size=5)),
)
_params = st.lists(st.tuples(_param_name, st.text(max_size=10)), max_size=5)


@st.composite
def urls(draw: st.DrawFn) -> str:
    from urllib.parse import quote, urlencode

    scheme = draw(st.sampled_from(["http", "https", "HTTPS", "Http"]))
    host = draw(_host)
    host = "".join(draw(st.sampled_from([c.upper(), c.lower()])) for c in host)
    port = draw(st.sampled_from(["", ":80", ":443", ":8080"]))
    path = "/".join(quote(seg, safe="") for seg in draw(st.lists(_segment, max_size=4)))
    query = urlencode(draw(_params))
    fragment = draw(st.sampled_from(["", "#top", "#a?b"]))
    return f"{scheme}://{host}{port}/{path}{'?' + query if query else ''}{fragment}"


@given(urls())
def test_canonical_url_is_idempotent(url: str) -> None:
    once = canonical_url(url)
    assert canonical_url(once) == once


@given(st.text(max_size=60))
def test_canonical_url_is_idempotent_on_arbitrary_text(text: str) -> None:
    for candidate in (text, "https://example.com/" + text, "https://example.com/?" + text):
        try:
            once = canonical_url(candidate)
        except ValueError:
            continue
        assert canonical_url(once) == once


@given(urls(), st.randoms(use_true_random=False))
def test_canonical_url_ignores_parameter_order(url: str, random: object) -> None:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    shuffled = list(pairs)
    random.shuffle(shuffled)  # type: ignore[attr-defined]
    reordered = urlunsplit(parts._replace(query=urlencode(shuffled)))
    assert canonical_url(reordered) == canonical_url(url)


@given(urls(), st.sampled_from(sorted(TRACKING_PARAMS)), st.text(max_size=8))
def test_tracking_parameters_never_change_identity(url: str, name: str, value: str) -> None:
    separator = "&" if "?" in url.split("#")[0] else "?"
    base, _, fragment = url.partition("#")
    from urllib.parse import quote

    tracked = f"{base}{separator}{name}={quote(value)}{'#' + fragment if fragment else ''}"
    assert canonical_url(tracked) == canonical_url(url)


@given(urls())
def test_canonical_url_has_lower_case_scheme_and_host_and_no_fragment(url: str) -> None:
    from urllib.parse import urlsplit

    parts = urlsplit(canonical_url(url))
    assert parts.scheme in {"http", "https"}
    assert parts.netloc == parts.netloc.lower()
    assert parts.fragment == ""
    assert not any(name.startswith("utm_") for name in parts.query.split("&"))


@given(urls())
def test_normalize_url_is_idempotent(url: str) -> None:
    once = normalize_url(url)
    assert normalize_url(once) == once


@given(st.text(min_size=1, max_size=20), st.text(min_size=1, max_size=20))
def test_posting_id_is_stable_and_well_formed(source_tail: str, ref: str) -> None:
    assume(ref.strip())
    source = "src" + "".join(c for c in source_tail.lower() if c in string.ascii_lowercase)
    pid = posting_id(source, ref)
    assert pid == posting_id(source, ref)
    assert len(pid) == 18
    assert set(pid[2:]) <= set(string.ascii_lowercase + "234567")


@given(_host, st.sampled_from(["", "www.", "careers.", "a.b."]))
def test_company_id_is_idempotent_and_ignores_subdomains(host: str, prefix: str) -> None:
    domain = company_id(host)
    assert company_id(domain) == domain
    assert company_id(f"https://{prefix}{domain}/jobs") == domain
