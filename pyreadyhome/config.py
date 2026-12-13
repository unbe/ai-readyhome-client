"""Configuration defaults for pyreadyhome."""

from ._version import __version__

DEFAULT_GRAPHQL_URL = "https://wwz.v2.api.htb.services/graphql/"
DEFAULT_USER_AGENT = f"pyreadyhome/{__version__}"
DEFAULT_ACCEPT_LANGUAGE = "en-US"
DEFAULT_LOGIN_TOKEN = (
    "eyJhbGciOiJSUzUxMiIsInR5cCI6IkpXVCJ9."
    "eyJzY29wZSI6IklOSSIsImlhdCI6MTY4Nzg1ODI1MCwiYXVkIjpbIjhiZjY1M2FhLTUwMDktNGY2NC1iYzFmLWZjOTgwMzBiYjIxZSJdLCJpc3MiOiJ3d3oudjIuYXBpLmh0Yi5zZXJ2aWNlcyJ9."
    "5ExEgeRownc_tO-WmPhwFbbvSUHdm5gbFznPNR_vZJuPgEH7mrD-yBv3hlUPo5aqTDmYDqj6XuMj2FnFZCoFydzfY-_A9k9vkyyx4vPaeJGe1tvd7oMuIA8Q9yfTffRF8cb8k1DDVeCgQvnTOTqw3HM5zGDwcpKkQ_ENVly0O-s"
)
DEFAULT_TIMEOUT = 30.0
