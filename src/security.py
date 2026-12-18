import ipaddress
import socket
from urllib.parse import urlparse


def validate_public_url(url: str) -> str:
    value = url.strip()
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Enter a valid http or https website URL")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError("Private and local websites are not allowed")
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None)]
        except OSError as exc:
            raise ValueError("Website host could not be resolved") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private and local network addresses are not allowed")
    return value


def safe_get(requests_module, url: str, **kwargs):
    """Validate initial URL and every redirect destination before following it."""
    from requests import Request
    current = validate_public_url(url)
    session = requests_module.Session()
    for _ in range(6):
        response = session.get(current, allow_redirects=False, timeout=12, **kwargs)
        if response.is_redirect or response.is_permanent_redirect:
            target = response.headers.get("Location")
            if not target:
                return response
            from urllib.parse import urljoin
            current = validate_public_url(urljoin(current, target))
            continue
        return response
    raise ValueError("Too many website redirects")
