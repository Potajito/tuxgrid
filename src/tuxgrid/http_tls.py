"""Shared TLS helpers trusting distribution CA bundles explicitly.

AppImage-packaged Python builds can bundle an OpenSSL whose compiled-in trust
directory does not match the host distribution. Loading common system CA paths
explicitly ensures HTTPS requests succeed across Debian, Ubuntu, Fedora, RHEL,
Arch, and openSUSE while preserving ``SSL_CERT_FILE`` and ``SSL_CERT_DIR``.
"""
from __future__ import annotations

from collections.abc import Iterable
import os
import ssl

DEFAULT_CA_LOCATIONS: tuple[str, ...] = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL, Arch
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
    "/etc/ssl/cert.pem",  # Fedora, openSUSE
    "/etc/ssl/certs",
    "/etc/pki/tls/certs",
)


def create_ssl_context(ca_locations: Iterable[str] | None = None) -> ssl.SSLContext:
    """Create a client TLS context that also loads host system CA locations."""
    context = ssl.create_default_context()
    locations = DEFAULT_CA_LOCATIONS if ca_locations is None else ca_locations
    for location in locations:
        try:
            if os.path.isdir(location):
                context.load_verify_locations(capath=location)
            elif os.path.isfile(location):
                context.load_verify_locations(cafile=location)
        except (OSError, ssl.SSLError):
            continue
    return context


def find_system_ca_locations(ca_locations: Iterable[str] | None = None) -> list[str]:
    """Return existing system CA bundle files or certificate directories."""
    locations = DEFAULT_CA_LOCATIONS if ca_locations is None else ca_locations
    candidates: list[str] = []
    for env_var in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        value = os.environ.get(env_var)
        if value:
            candidates.append(value)
    candidates.extend(locations)

    found: list[str] = []
    seen: set[str] = set()
    for location in candidates:
        if not location or location in seen:
            continue
        try:
            if os.path.isfile(location) or os.path.isdir(location):
                seen.add(location)
                found.append(location)
        except OSError:
            continue
    return found


def has_system_ca_bundle(ca_locations: Iterable[str] | None = None) -> bool:
    """Return True if a host CA bundle exists or the TLS context loads CAs."""
    if find_system_ca_locations(ca_locations):
        return True
    try:
        return bool(create_ssl_context(ca_locations).get_ca_certs())
    except (OSError, ssl.SSLError):
        return False
