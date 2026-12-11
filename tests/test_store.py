"""Verify credential validation and persistence on a disposable MariaDB or MySQL database."""

import os
import ssl
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pymysql
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from backend.store import AccountStore, Credential, StoreError


@pytest.fixture
def db():
    """Initialize an explicitly selected test database and clean up fixture rows."""
    dsn = os.environ.get('SOGO_FILES_TEST_MYSQL_DSN')
    if not dsn:
        pytest.skip('Set SOGO_FILES_TEST_MYSQL_DSN to an empty disposable test database')
    key = Fernet.generate_key().decode()
    name = f'files-test-{uuid4().hex}'
    owners = (f'{name}@one.example', f'{name}@two.example', f'{name.upper()}@one.example')
    store = AccountStore(dsn, key)
    store.initialize()
    try:
        yield dsn, key, owners, store
    finally:
        for owner in owners:
            store.delete(owner)


def test_configuration_and_credentials_are_validated():
    """Reject implicit database configuration and hide the password in model output."""
    key = Fernet.generate_key().decode()
    with pytest.raises(ValueError, match='MYSQL_DSN'):
        AccountStore('dbname=files', key)
    with pytest.raises(ValueError, match='CREDENTIAL_KEY'):
        AccountStore('mysql://files:fixture-password@localhost:3306/files?tls=disabled', 'invalid')
    with pytest.raises(ValidationError):
        Credential(login='cloud-user', password='', uid='cloud-uid')
    credential = Credential(login='cloud-user', password='an-app-password', uid='cloud-uid')
    assert 'an-app-password' not in repr(credential)
    assert 'an-app-password' not in credential.model_dump_json()


@pytest.mark.parametrize('dsn', [
    'postgresql://files:fake-secret-for-tests@db:5432/files?tls=disabled',
    'mysql://files:fake-secret-for-tests@db/files?tls=disabled',
    'mysql://files:fake-secret-for-tests@db:3306/files',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=verify-ca',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=disabled&tls=verify-identity',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=disabled&ca=/tmp/ca.pem',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=verify-identity&ca=ca.pem',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=disabled&socket=/tmp/other.sock',
    'mysql://files:fake-secret-for-tests@db:3306/files?tls=disabled#fragment',
    'mysql://files:fake-secret-for-tests%xx@db:3306/files?tls=disabled',
    'mysql://files:fake-secret-for-tests%00@db:3306/files?tls=disabled',
    'mysql://files:too-short@db:3306/files?tls=disabled',
    'mysql://files:fake-secret-for-tests@0.0.0.0:3306/files?tls=disabled',
    'mysql://files:fake-secret-for-tests@[::1]trailing:3306/files?tls=disabled',
])
def test_invalid_dsn_errors_hide_passwords(dsn):
    """Reject incorrect connection strings without echoing private data."""
    with pytest.raises(ValueError, match='MYSQL_DSN') as error:
        AccountStore(dsn, Fernet.generate_key().decode())
    assert 'fake-secret' not in str(error.value)


@pytest.mark.parametrize('mode', ['disabled', 'verify-identity'])
def test_driver_uses_explicit_tls_and_decodes_credentials(monkeypatch, mode):
    """Configure the driver with the selected TLS policy and UTF-8 credentials."""
    def recorded_connection(**settings):
        return settings

    monkeypatch.setattr(pymysql, 'VERSION', (1, 2, 4, 'final'))
    monkeypatch.setattr(pymysql, 'connect', recorded_connection)
    key = Fernet.generate_key().decode()
    store = AccountStore(f'mysql://files:p%C3%A5ss%40%21%25-and-suffix@[::1]:3306/files?tls={mode}', key)
    settings = store._connect()
    assert settings['host'] == '::1'
    assert settings['password'] == 'påss@!%-and-suffix'.encode()
    assert settings['database'] == 'files'
    if mode == 'disabled':
        assert settings['ssl_disabled'] and settings['ssl'] is None
    else:
        context = settings['ssl']
        assert not settings['ssl_disabled']
        assert context.check_hostname
        assert context.verify_mode == ssl.CERT_REQUIRED


def test_old_driver_rejects_verify_identity(monkeypatch):
    """Reject verified TLS on driver releases that can downgrade to plaintext."""
    monkeypatch.setattr(pymysql, 'VERSION', (1, 1, 1, 'final', 1))
    dsn = 'mysql://files:fixture-password@localhost:3306/files?tls=verify-identity'
    with pytest.raises(ValueError, match='requires PyMySQL 1.2 or newer'):
        AccountStore(dsn, Fernet.generate_key().decode())


def test_store_persists_independent_encrypted_credentials(db):
    """Reopen the store and isolate two SOGo mailboxes with different domains."""
    dsn, key, (one, two, upper), store = db
    first = Credential(login='cloud-login', password='first-app-password', uid='cloud-user')
    second = Credential(login='other-login', password='other-app-password', uid='other-user')
    assert store.get(one) is None
    assert store.put(one, first)
    assert store.get(two) is None
    assert store.put(two, second)
    assert store.get(upper) is None
    assert store.put(upper, second)

    reopened = AccountStore(dsn, key)
    reopened.initialize()
    assert reopened.get(one) == first
    assert reopened.get(two) == second
    assert reopened.get(upper) == second
    with store._connect() as connection, connection.cursor() as cursor:
        cursor.execute('SELECT credential FROM sogo_files_accounts WHERE owner = %s', (one.encode(),))
        row = cursor.fetchone()
    assert row is not None
    assert b'first-app-password' not in row[0]
    assert b'cloud-login' not in row[0]
    assert b'cloud-user' not in row[0]

    reopened.delete(one)
    reopened.delete(one)
    assert reopened.get(one) is None
    assert reopened.get(two) == second


def test_store_rejects_wrong_keys_and_owner_mismatches(db):
    """Fail closed when the encryption key or encrypted owner has changed."""
    dsn, _, (one, two, _), store = db
    credential = Credential(login='cloud-login', password='an-app-password', uid='cloud-user')
    assert store.put(one, credential)
    with pytest.raises(StoreError, match='Could not verify'):
        AccountStore(dsn, Fernet.generate_key().decode()).get(one)
    with store._connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            '''INSERT INTO sogo_files_accounts (owner, credential)
               SELECT %s, credential FROM sogo_files_accounts WHERE owner = %s''',
            (two.encode(), one.encode()),
        )
        connection.commit()
    with pytest.raises(StoreError, match='Could not verify'):
        store.get(two)
    assert store.get(one) == credential


def test_parallel_connect_preserves_the_first_grant(db):
    """Two concurrent writers cannot overwrite an existing Nextcloud connection."""
    _, _, (owner, _, _), store = db
    credentials = [
        Credential(login='first-login', password='first-password', uid='first-user'),
        Credential(login='other-login', password='other-password', uid='other-user'),
    ]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda credential: store.put(owner, credential), credentials))
    assert results.count(True) == 1
    assert store.get(owner) == credentials[results.index(True)]
