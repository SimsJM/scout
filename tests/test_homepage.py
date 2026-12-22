import pytest

from scout.homepage import is_homepage, site_of


@pytest.mark.parametrize(
    "url",
    [
        "https://argos.co.uk",
        "https://www.argos.co.uk/",
        "http://myvue.com",
        "HTTPS://WWW.Argos.CO.UK/",
        "https://argos.co.uk./",  # a trailing dot is the same host
        "https://bücher.de/",
        "https://BÜCHER.de/",
        "https://xn--bcher-kva.de/",
        "https://www.com/",  # the registrable domain is itself called www
        "https://www.ck/",  # a Public Suffix List exception (!www.ck)
    ],
)
def test_homepages(url):
    assert is_homepage(url) is True


@pytest.mark.parametrize(
    "url",
    [
        # not just the front page
        "https://argos.co.uk/search",
        "https://argos.co.uk//",
        "https://argos.co.uk/?q=x",
        "https://argos.co.uk?q=x",
        "https://argos.co.uk/?",
        "https://argos.co.uk?",
        "https://argos.co.uk/#top",
        "https://argos.co.uk/#",
        "https://argos.co.uk:8443/",
        "https://argos.co.uk:443/",
        "https://argos.co.uk:/",
        "https://user:pw@argos.co.uk/",
        "https://@argos.co.uk/",
        # other subdomains
        "https://shop.argos.co.uk/",
        "https://www.www.argos.co.uk/",
        "https://secret.evil.com/",
        # public suffixes, and domains anyone can register under a private one
        "https://co.uk/",
        "https://foo.ck/",
        "https://kobe.jp/",  # listed only as *.kobe.jp
        "https://github.io/",
        "https://jamie.github.io/",
        "https://www.jamie.github.io/",
        "https://www.github.io/",
        "https://x.blogspot.com/",
        "https://user.compute.estate/",  # private wildcard: *.compute.estate
        "https://www.user.compute.estate/",
        # not a public host
        "https://192.0.2.1/",
        "https://3221225985/",
        "https://0xc0000201/",
        "http://[::1]/",
        "http://localhost/",
        "https://intranet/",
        "https://router.local/",
        "https://nas.internal/",
        "https://argos.notarealtld/",
        # other schemes, or none
        "ftp://argos.co.uk/",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "argos.co.uk",
        "//argos.co.uk/",
        "https:argos.co.uk",
        "https:///argos.co.uk/",
        "http\u017f://argos.co.uk/",  # a long s, which Unicode matching treats as an s
        # parsers disagree about these, so they're refused
        "https://argos.co.uk\\@evil.com/",
        "https://evil.com\\.argos.co.uk/",
        "https://argos.co.uk/\n",
        " https://argos.co.uk/",
        "https://ar\tgos.co.uk/",
        "https://argos.co.uk\u00a0/",
        "https://argos.co.uk\u2003/",
        "https://argos%2eco.uk/",
        "https://argos.co.uk../",
        "https://.argos.co.uk/",
        "https://-argos.co.uk/",
        "https://argos。co。uk/",
        "https://straße.de/",  # older IDNA opens strasse.de, browsers open another site
        "https://ａrgos.co.uk/",
        "https://ar\u00adgos.co.uk/",
        "https://evil.c℀.uk/",
        # junk
        "",
        "https://",
        "://",
        "https://[bad",
        "\x00",
        "\ud800",
        "https://\ud800.com/",
        "https://" + "a" * 64 + ".com/",
        "https://" + "a." * 200 + "com/",
        "https://" + "ü" * 1_000_000 + ".com/",
        "x" * 1_000_000,
        None,
        42,
        b"https://argos.co.uk",
    ],
)
def test_everything_else(url):
    assert is_homepage(url) is False


def test_a_backslash_cannot_disguise_the_site():
    assert site_of("https://evil.com\\@good.com/x") is None
    assert site_of("https://good.com/a\\b?c\\d") == "good.com"
