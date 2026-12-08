"""Swiss Zefix adapter shell. Credentials/access are requested before implementation."""

from careerseer.sources.base import SourcePolicy


class Zefix:
    """Policy-only placeholder; no requests are issued until access is provisioned."""

    name = "zefix"
    policy = SourcePolicy(
        terms_url="https://www.bj.admin.ch/en/handelsregister-zefix-und-regix",
        request_hosts=("www.zefix.admin.ch",),
        auth="basic",
        min_interval_s=1.0,
        cost_per_request=0.0,
        access_class="official",
        requires_opt_in=False,
    )
