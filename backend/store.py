"""Persist Nextcloud account bindings in the bridge's private MySQL or MariaDB database."""

import ipaddress
import json
import re
import ssl
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated
from urllib.parse import parse_qsl, unquote, urlsplit

import pymysql
from cryptography.fernet import Fernet, InvalidToken
from pymysql.constants import ER
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, ValidationError


_OWNER_LENGTH = 512
_IdentityText = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=_OWNER_LENGTH)]
_DATABASE = re.compile(r'[a-z][a-z0-9_]{0,62}')
_USER = re.compile(r'[a-z][a-z0-9_-]{0,31}')
_DNS_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
_ENCODED_PASSWORD = re.compile(r'(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2})+')
_DSN_ERROR = 'MYSQL_DSN must provide a MySQL host, port, database, user, password, and TLS mode'


class StoreError(RuntimeError):
    """Report a database or decryption error without including private inputs."""


class Credential(BaseModel):
    """Carry Nextcloud's login name, app password and internal user ID."""

    model_config = ConfigDict(strict=True, frozen=True, extra='forbid')

    login: Annotated[str, StringConstraints(min_length=1)]
    password: Annotated[SecretStr, Field(min_length=1)]
    uid: _IdentityText


class _Binding(BaseModel):
    """Authenticate the association between an encrypted credential and its owner."""

    model_config = ConfigDict(strict=True, extra='forbid')

    owner: _IdentityText
    credential: Credential


def _owner_bytes(owner: str) -> bytes:
    """Require a bounded, printable mailbox identifier at the persistence boundary.

    Args:
        owner: Verified SOGo mailbox identifier supplied by the session adapter.

    Returns:
        The UTF-8 bytes used for exact key comparisons in MySQL or MariaDB.

    Raises:
        ValueError: If the identifier is empty, oversized, or contains whitespace
            or nonprinting characters.
    """
    if not isinstance(owner, str) or not 1 <= len(owner) <= _OWNER_LENGTH:
        raise ValueError('Invalid SOGo mailbox identifier')
    if any(not character.isprintable() or character.isspace() for character in owner):
        raise ValueError('Invalid SOGo mailbox identifier')
    return owner.encode('utf-8')


def _valid_host(host: str) -> bool:
    """Accept explicit unscoped IP addresses and DNS names for the SQL server."""
    if '%' in host:
        return False
    try:
        return not ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return len(host) <= 253 and all(_DNS_LABEL.fullmatch(label) for label in host.split('.'))


@dataclass(frozen=True)
class _DatabaseSettings:
    """Carry validated driver settings and keep the password out of object reprs."""

    host: str
    port: int
    database: str
    user: str
    password: SecretStr
    tls: ssl.SSLContext | None

    @classmethod
    def parse(cls, dsn: str) -> '_DatabaseSettings':
        """Parse an explicit TCP DSN and configure the requested TLS policy.

        Args:
            dsn: MySQL URL including port and tls=disabled or tls=verify-identity.
                An optional absolute CA path is valid with tls=verify-identity.

        Returns:
            Validated settings for this deployment's dedicated database.

        Raises:
            ValueError: If the DSN or configured CA file is invalid.
        """
        if not isinstance(dsn, str) or not 1 <= len(dsn) <= 8192 or '#' in dsn:
            raise ValueError(_DSN_ERROR)
        if (
            not dsn.startswith('mysql://') or any(not 33 <= ord(char) <= 126 for char in dsn)
            or re.search(r'%(?![0-9A-Fa-f]{2})', dsn)
        ):
            raise ValueError(_DSN_ERROR)
        try:
            url = urlsplit(dsn)
            host, port = url.hostname, url.port
            options = parse_qsl(url.query, strict_parsing=True, errors='strict', max_num_fields=2)
            database, user, encoded = url.path.removeprefix('/'), url.username, url.password
            if (
                not host or not _valid_host(host) or not port
                or not _DATABASE.fullmatch(database) or not user or not _USER.fullmatch(user)
                or not encoded or not _ENCODED_PASSWORD.fullmatch(encoded)
            ):
                raise ValueError(_DSN_ERROR)
            authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
            if url.netloc.rpartition('@')[2].lower() != authority:
                raise ValueError(_DSN_ERROR)
            password = unquote(encoded, errors='strict')
            if not 16 <= len(password) <= 256 or any(char in password for char in ('\x00', '\r', '\n')):
                raise ValueError(_DSN_ERROR)
        except ValueError:
            raise ValueError(_DSN_ERROR) from None
        settings = dict(options)
        if len(settings) != len(options) or set(settings) - {'tls', 'ca'}:
            raise ValueError('MYSQL_DSN accepts only unique tls and ca options')
        mode, ca = settings.get('tls'), settings.get('ca')
        if mode not in ('disabled', 'verify-identity'):
            raise ValueError('MYSQL_DSN tls must be disabled or verify-identity')
        if ca is not None and (mode != 'verify-identity' or not PurePosixPath(ca).is_absolute()):
            raise ValueError('MYSQL_DSN ca must be an absolute path used with tls=verify-identity')
        # Older drivers can fall back to plaintext even with an explicit SSL context.
        if mode == 'verify-identity' and pymysql.VERSION[:2] < (1, 2):
            raise ValueError('MYSQL_DSN tls=verify-identity requires PyMySQL 1.2 or newer')
        try:
            tls = ssl.create_default_context(cafile=ca) if mode == 'verify-identity' else None
        except (OSError, ValueError):
            raise ValueError('MYSQL_DSN could not load its database CA trust') from None
        return cls(host=host, port=port, database=database, user=user, password=SecretStr(password), tls=tls)


class AccountStore:
    """Manage one separately authorized Nextcloud connection per SOGo mailbox."""

    def __init__(self, dsn: str, key: str) -> None:
        """Validate the bridge's explicitly configured database and encryption key.

        Args:
            dsn: MySQL URL for the private database and dedicated application user.
            key: URL-safe base64 Fernet key kept separately from the database.

        Raises:
            ValueError: If either private input is missing or malformed.
        """
        self._settings = _DatabaseSettings.parse(dsn)
        if not isinstance(key, str):
            raise ValueError('CREDENTIAL_KEY must be a Fernet key')
        try:
            self._box = Fernet(key.encode('ascii'))
        except (ValueError, UnicodeError):
            raise ValueError('CREDENTIAL_KEY must be a Fernet key') from None

    def _connect(self) -> pymysql.Connection:
        """Open a bounded connection that callers close at transaction end."""
        settings = self._settings
        return pymysql.connect(
            host=settings.host, port=settings.port, database=settings.database, user=settings.user,
            password=settings.password.get_secret_value().encode('utf-8'),
            ssl=settings.tls, ssl_disabled=settings.tls is None,
            connect_timeout=5, read_timeout=10, write_timeout=10, autocommit=False,
            charset='utf8mb4', binary_prefix=True,
        )

    def _execute(self, statement: str, values: tuple[bytes, ...] = ()) -> tuple | None:
        """Execute a statement and commit before reporting its optional first row."""
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(statement, values)
            row = cursor.fetchone() if cursor.description else None
            connection.commit()
            return row

    def initialize(self) -> None:
        """Create the initial schema in the already provisioned database.

        Raises:
            StoreError: If the database cannot initialize the binding table.
        """
        try:
            # UTF-8 owner bytes avoid case-folding and collation equivalences.
            # The index accommodates four bytes per character within InnoDB's limit.
            self._execute(
                f'''CREATE TABLE IF NOT EXISTS sogo_files_accounts (
                    owner VARBINARY({_OWNER_LENGTH * 4}) PRIMARY KEY,
                    credential MEDIUMBLOB NOT NULL
                ) ENGINE=InnoDB ROW_FORMAT=DYNAMIC'''
            )
        except pymysql.Error:
            raise StoreError('Could not initialize the credential database') from None

    def get(self, owner: str) -> Credential | None:
        """Retrieve and authenticate the encrypted credential for one mailbox.

        Args:
            owner: Verified SOGo mailbox identifier.

        Returns:
            The decoded Nextcloud credential, or None for an unlinked mailbox.

        Raises:
            StoreError: If the database is unavailable or the binding cannot be
                decrypted and verified with the configured key.
        """
        name = _owner_bytes(owner)
        try:
            row = self._execute('SELECT credential FROM sogo_files_accounts WHERE owner = %s', (name,))
        except pymysql.Error:
            raise StoreError('Could not read the credential database') from None
        if row is None:
            return None
        try:
            binding = _Binding.model_validate_json(self._box.decrypt(row[0]))
            if binding.owner != owner:
                raise InvalidToken()
        except (InvalidToken, ValidationError):
            raise StoreError('Could not verify the saved Nextcloud connection') from None
        return binding.credential

    def put(self, owner: str, credential: Credential) -> bool:
        """Atomically create a binding while preserving a pre-existing grant.

        Args:
            owner: Verified SOGo mailbox identifier.
            credential: Newly authorized Nextcloud credential.

        Returns:
            True if the connection was saved, or False if the owner already had
            a binding.

        Raises:
            StoreError: If the database cannot persist the binding.
        """
        name = _owner_bytes(owner)
        if not isinstance(credential, Credential):
            raise ValueError('Invalid Nextcloud credential')
        binding = {
            'owner': owner,
            'credential': {
                'login': credential.login,
                'password': credential.password.get_secret_value(),
                'uid': credential.uid,
            },
        }
        encrypted = self._box.encrypt(json.dumps(binding).encode())
        try:
            self._execute(
                'INSERT INTO sogo_files_accounts (owner, credential) VALUES (%s, %s)',
                (name, encrypted),
            )
        except pymysql.IntegrityError as exc:
            if exc.args and exc.args[0] == ER.DUP_ENTRY:
                return False
            raise StoreError('Could not save the Nextcloud connection') from None
        except pymysql.Error:
            raise StoreError('Could not save the Nextcloud connection') from None
        return True

    def delete(self, owner: str) -> None:
        """Remove an owner's local binding, even if it is already absent.

        Args:
            owner: Verified SOGo mailbox identifier.

        Raises:
            StoreError: If the database cannot remove the binding.
        """
        name = _owner_bytes(owner)
        try:
            self._execute('DELETE FROM sogo_files_accounts WHERE owner = %s', (name,))
        except pymysql.Error:
            raise StoreError('Could not remove the Nextcloud connection') from None
