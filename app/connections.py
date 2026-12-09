"""Ephemeral user-supplied database connections.

Credentials are accepted per request and are never written to disk or logged.
For a public deployment, require users to supply a read-only DB account and
use TLS. This MVP intentionally does not persist connection secrets.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse
import ipaddress
import os
import socket

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

ALLOWED_SCHEMES = {"postgresql", "postgresql+psycopg", "mysql+pymysql"}


@dataclass
class ConnectionCheck:
    ok: bool
    dialect: str
    message: str


def normalize_database_url(database_url: str) -> str:
    value = database_url.strip()
    parsed = urlparse(value)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ValueError("Supported connection URL schemes: postgresql://, postgresql+psycopg://, mysql+pymysql://.")
    if not parsed.hostname:
        raise ValueError("The database URL must include a hostname.")
    if not parsed.username:
        raise ValueError("The database URL must include a username.")
    # Public deployments must not become an SSRF tunnel into localhost,
    # private networks, or cloud metadata endpoints. Local development can
    # explicitly opt in to private hosts with ALLOW_PRIVATE_DB_HOSTS=true.
    if os.getenv("ALLOW_PRIVATE_DB_HOSTS", "false").lower() != "true":
        host = parsed.hostname
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(host, parsed.port or 5432)}
        except OSError:
            addresses = set()
        if not addresses:
            raise ValueError("The database hostname could not be resolved.")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global:
                raise ValueError("Private, local, and link-local database hosts are disabled on this deployment.")
    return value



def create_user_engine(database_url: str) -> Engine:
    url = normalize_database_url(database_url)
    parsed = urlparse(url)
    connect_args = {}

    if parsed.scheme == "postgresql":
        url = url.replace(
            "postgresql://",
            "postgresql+psycopg://",
            1
        )

    if parsed.scheme.startswith("postgresql"):
        host = (parsed.hostname or "").lower()

        if host in {"localhost", "127.0.0.1", "::1"}:
            connect_args["sslmode"] = "prefer"
        else:
            connect_args["sslmode"] = "require"

        connect_args["prepare_threshold"] = None

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        pool_recycle=300,
        connect_args=connect_args,
        hide_parameters=True,
    )



def test_connection(database_url: str) -> ConnectionCheck:
    engine = create_user_engine(database_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return ConnectionCheck(True, engine.dialect.name, "Connection successful.")
    finally:
        engine.dispose()
