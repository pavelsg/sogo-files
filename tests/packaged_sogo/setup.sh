#!/bin/bash
set -euo pipefail

# The fixture creates databases and replaces the package configuration.
if [[ ! -f /.dockerenv || ! -f /etc/sogo-files-disposable-fixture ]]; then
  echo "Run the SOGo probe only in its disposable Docker image." >&2
  exit 1
fi

install -d -o mysql -g mysql /run/mysqld
install -d -o sogo -g sogo /run/sogo /var/log/sogo /var/spool/sogo
mariadbd --user=mysql --bind-address=127.0.0.1 --console >/tmp/mariadb.log 2>&1 &
for attempt in $(seq 1 50); do
  if mariadb --skip-ssl -NBe "SELECT 1" >/dev/null 2>&1; then break; fi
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
chown root:sogo /etc/sogo/sogo.conf
chmod 640 /etc/sogo/sogo.conf
memcached -m 16 -p 11211 -U 0 -l 127.0.0.1 -u memcache &
runuser -u sogo -- /usr/sbin/sogod -WONoDetach YES -WOPidFile /run/sogo/sogo.pid -WOLogFile /var/log/sogo/sogo.log &
sleep 1
dpkg-query -W sogo libsope1
PYTHONPATH=/source PYTHONDONTWRITEBYTECODE=1 python3 /source/tests/packaged_sogo/probe.py || { tail -100 /var/log/sogo/sogo.log; exit 1; }
