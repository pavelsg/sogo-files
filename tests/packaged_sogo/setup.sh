#!/bin/bash
set -euo pipefail

# The fixture creates databases and replaces the package configuration.
if [[ ! -f /.dockerenv || ! -f /etc/sogo-files-disposable-fixture ]]; then
  echo "Run the SOGo probe only in its disposable Docker image." >&2
  exit 1
fi

preview=false
if [[ $# -ne 0 ]]; then
  if [[ $# -ne 1 || $1 != --preview || ! -f /etc/sogo-files-local-preview ]]; then
    echo "Use --preview only with the disposable preview image." >&2
    exit 1
  fi
  preview=true
fi

install -d -o mysql -g mysql /run/mysqld
install -d -o sogo -g sogo /run/sogo /var/log/sogo /var/spool/sogo
mariadb_args=()
if $preview; then
  preview_db=/run/sogo-files-preview/mysql
  install -d -o mysql -g mysql "$preview_db"
  mariadb-install-db --user=mysql --datadir="$preview_db" --skip-test-db >/tmp/mariadb-install.log 2>&1 \
    || { cat /tmp/mariadb-install.log >&2; exit 1; }
  mariadb_args+=(--datadir="$preview_db")
fi
mariadbd --user=mysql --bind-address=127.0.0.1 --console "${mariadb_args[@]}" >/tmp/mariadb.log 2>&1 &
mariadb_pid=$!
for attempt in $(seq 1 50); do
  if mariadb --skip-ssl -NBe "SELECT 1" >/dev/null 2>&1; then break; fi
  if ! kill -0 "$mariadb_pid" 2>/dev/null || [[ $attempt -eq 50 ]]; then
    tail -40 /tmp/mariadb.log >&2
    exit 1
  fi
  sleep .2
done
fixture_hash=$(openssl passwd -6 -salt sogofixture testPasswordForDocker)
mariadb --skip-ssl <<SQL
CREATE DATABASE sogodb;
CREATE DATABASE sogoauth;
CREATE USER 'sogo'@'127.0.0.1' IDENTIFIED BY 'dummyfixture';
GRANT ALL ON sogodb.* TO 'sogo'@'127.0.0.1';
GRANT SELECT ON sogoauth.* TO 'sogo'@'127.0.0.1';
CREATE TABLE sogoauth.sogo_view (
 c_uid VARCHAR(255) PRIMARY KEY,
 c_name VARCHAR(255),
 c_cn VARCHAR(255),
 c_password VARCHAR(255),
 mail VARCHAR(255),
 domain VARCHAR(255),
 c_webmail CHAR(1),
 c_calendar CHAR(1),
 c_login CHAR(1)
);
INSERT INTO sogoauth.sogo_view VALUES
 ('alex@one.test','alex@one.test','Alex One','{SHA512-CRYPT}${fixture_hash}','alex@one.test','one.test','y','y','y'),
 ('alex@two.test','alex@two.test','Alex Two','{SHA512-CRYPT}${fixture_hash}','alex@two.test','two.test','y','y','y');
SQL
cat >/etc/sogo/sogo.conf <<'SOGO'
{
 WOPort = "127.0.0.1:20000";
 WOWorkersCount = 2;
 SOGoTimeZone = "UTC";
 SOGoMemcachedHost = "127.0.0.1:11211";
 SOGoSessionTimeout = 30;
 SOGoAuthenticationType = "";
 SOGoTrustProxyAuthentication = NO;
 SOGoEnableDomainBasedUID = YES;
 SOGoDomainsVisibility = ();
 SOGoLoginModule = Mail;
 SOGoEnablePublicAccess = NO;
 SOGoIMAPServer = "imap://127.0.0.1:143";
 MySQL4Encoding = "utf8mb4";
 MySQL4SSLEnabled = NO;
 SOGoProfileURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_user_profile";
 OCSFolderInfoURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_folder_info";
 OCSSessionsFolderURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_sessions_folder";
 OCSEMailAlarmsFolderURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_alarms_folder";
 OCSCacheFolderURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_cache_folder";
 OCSStoreURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_store";
 OCSAclURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_acl";
 OCSAdminURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogodb/sogo_admin";
 SOGoUserSources = (
  {
   type = sql;
   id = fixture_mail;
   displayName = "Domain directory";
   viewURL = "mysql://sogo:dummyfixture@127.0.0.1:3306/sogoauth/sogo_view";
   canAuthenticate = YES;
   authenticationFilter = "c_login = 'y'";
   isAddressBook = YES;
   DomainFieldName = domain;
   userPasswordAlgorithm = "sha512-crypt";
   prependPasswordScheme = YES;
   ModulesConstraints = { Mail = { c_webmail = y; }; Calendar = { c_calendar = y; }; };
  }
 );
}
SOGO
if $preview; then
  mariadb --skip-ssl <<'SQL'
CREATE DATABASE sogo_files;
CREATE USER 'sogo_files'@'127.0.0.1' IDENTIFIED BY 'local-fixture-only';
GRANT ALL ON sogo_files.* TO 'sogo_files'@'127.0.0.1';
SQL
  bash /source/deploy/install-frontend.sh >/dev/null
  sed -i '/^ SOGoLoginModule = Mail;/r /dev/stdin' /etc/sogo/sogo.conf <<'SOGO_PREVIEW'
 SOGoUIAdditionalJSFiles = ("js/sogo-files/files.js");
 SOGoMailComposeWindow = inline;
 SOGoDraftsFolderName = Drafts;
 SOGoSentFolderName = Sent;
 SOGoTrashFolderName = Trash;
 SOGoSMTPServer = "smtp://127.0.0.1:2525";
SOGO_PREVIEW
fi
chown root:sogo /etc/sogo/sogo.conf
chmod 640 /etc/sogo/sogo.conf
memcached -m 16 -p 11211 -U 0 -l 127.0.0.1 -u memcache &
runuser -u sogo -- /usr/sbin/sogod -WONoDetach YES -WOPidFile /run/sogo/sogo.pid -WOLogFile /var/log/sogo/sogo.log &
sleep 1
if $preview; then
  exec bash /source/dev/start.sh
fi
dpkg-query -W sogo libsope1
PYTHONPATH=/source PYTHONDONTWRITEBYTECODE=1 python3 /source/tests/packaged_sogo/probe.py || { tail -100 /var/log/sogo/sogo.log; exit 1; }
